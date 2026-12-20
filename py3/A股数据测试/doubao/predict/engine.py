"""模型引擎：横截面 LightGBM + 滚动时间窗口验证 + 次日概率预测。

为什么不随机切分：
    股票数据是时序非平稳的，随机切训练/测试等于拿未来训练、回过去测试，
    准确率会虚高。这里统一用 walk-forward：每 20 个交易日重训一次，
    只用当时能看到的数据，预测接下来的 20 天，全部串起来才是样本外结果。

缓存：
    data/model/engine.pkl  最终模型 + 每折模型 + 大盘序列
    data/model/engine_meta.json  给界面秒读的元信息（训练日期、指标）
"""
import json
import os
import pickle
import time

import numpy as np
import pandas as pd

from . import dbdata, store
from .feats import (FEATURES, RAW_COLS, build_features, norm_stats,
                    apply_norm)

MODEL_DIR = dbdata.MODEL_DIR
MODEL_PATH = os.path.join(MODEL_DIR, "engine.pkl")
META_PATH = os.path.join(MODEL_DIR, "engine_meta.json")


# ----------------------------------------------------------------- 模型

def _new_model(seed=42):
    """优先 XGBoost；没装就退回 sklearn 的 HistGradientBoosting。

    注：lightgbm 4.7 在 Python 3.14 上 set_label 会 access violation，
    所以这里不默认走 lightgbm；装了 xgboost 就用 xgboost。
    """
    try:
        import xgboost  # noqa: F401
        from xgboost import XGBClassifier
        return XGBClassifier(
            n_estimators=220,
            max_depth=4,
            learning_rate=0.04,
            subsample=0.8,
            colsample_bytree=0.8,
            min_child_weight=80,
            reg_lambda=2.0,
            tree_method="hist",
            eval_metric="auc",
            random_state=seed,
            n_jobs=4,
        ), "xgboost"
    except ImportError:
        from sklearn.ensemble import HistGradientBoostingClassifier
        return HistGradientBoostingClassifier(
            max_iter=200,
            learning_rate=0.06,
            max_leaf_nodes=31,
            min_samples_leaf=300,
            l2_regularization=1.0,
            random_state=seed,
        ), "sklearn-hgb"


def _fit(model, X, y, w, Xv=None, yv=None):
    """带早停的训练；没有可用验证集时退化成普通拟合"""
    if Xv is not None and len(Xv) and len(np.unique(yv)) > 1:
        try:
            model.fit(X, y, sample_weight=w, eval_set=[(Xv, yv)], verbose=False)
            return model
        except Exception:
            pass
    # xgboost 开了早停却没有验证集会直接报错，这里重建一个不带早停的
    try:
        params = model.get_params()
        params.pop("early_stopping_rounds", None)
        model = type(model)(**params)
    except Exception:
        pass
    model.fit(X, y, sample_weight=w)
    return model


def _auc(y, p):
    try:
        from sklearn.metrics import roc_auc_score
        return float(roc_auc_score(y, p))
    except Exception:
        return float("nan")


# ----------------------------------------------------------------- 引擎

class Engine:
    def __init__(self, universe=1000, eval_days=250, fold_days=20,
                 th=0.005, hi=0.06, max_train=400000, seed=42):
        self.universe = int(universe)
        self.eval_days = int(eval_days)
        self.fold_days = int(fold_days)
        self.th = float(th)
        self.hi = float(hi)              # 置信门槛：|p-0.5| >= hi 才算「敢下手」
        self.max_train = int(max_train)
        self.seed = int(seed)

        self.final = None
        self.folds = []                  # [{start, end, model}]
        self.market = None
        self.stats = None                # 每日横截面均值/标准差
        self.meta = {}
        self.metrics = {}

    # ------------------------------------------------------------ 训练

    def prepare(self, progress=None):
        t0 = time.time()

        def p(msg, pct):
            if progress:
                progress(msg, pct)

        p("读取日线仓库 ...", 2)
        con = dbdata.connect()
        try:
            ds = dbdata.dates(con, 780)
            if len(ds) < 200:
                raise RuntimeError("日线数据不足 200 个交易日，无法训练")
            start, latest = ds[0], ds[-1]
            codes = dbdata.liquid_universe(con, self.universe)
            bb = dbdata.billboard_top(con, 80)
            codes = list(dict.fromkeys(codes + [b["code"] for b in bb]))
            p("股票池 %d 只，载入 %s 起的日线 ..." % (len(codes), start), 6)
            bars = dbdata.load_bars(con, codes=codes, start=start)
            market = dbdata.market_series(con, start)
            names = dbdata.name_map(con)
        finally:
            con.close()
        # 全市场榜单要显示名称，DB 里只有龙虎榜/选股结果那部分，补上全市场名称缓存
        full = dict(dbdata.cached_names() or {})
        if len(full) < 1000:
            try:
                full.update(dbdata.fetch_names() or {})
            except Exception:
                pass
        full.update(names)
        names = full

        if bars is None or len(bars) < 50000:
            raise RuntimeError("日线样本太少（%d 行）" % (0 if bars is None else len(bars)))

        p("计算特征（%d 行）..." % len(bars), 12)
        feat = build_features(bars, market, th=self.th)
        p("横截面标准化 ...", 15)
        stats = norm_stats(feat)
        feat = apply_norm(feat, stats)
        feat = feat.sort_values("trade_date", kind="mergesort")

        # 日期 -> 序号，用于给样本按「新旧」加权（老样本权重衰减，跟得上风格）
        date_rank = {d: i for i, d in enumerate(sorted(feat["trade_date"].unique()))}
        feat["_age"] = feat["trade_date"].map(date_rank)

        labeled = feat[feat["label"].notna()].copy()
        all_dates = sorted(labeled["trade_date"].unique())
        if len(all_dates) < 150:
            raise RuntimeError("有效样本日期太少")

        eval_dates = all_dates[-self.eval_days:]
        n_fold = int(np.ceil(len(eval_dates) / self.fold_days))
        rng = np.random.default_rng(self.seed)

        preds = []          # 样本外预测
        folds = []
        fold_metrics = []
        for k in range(n_fold):
            test_dates = eval_dates[k * self.fold_days:(k + 1) * self.fold_days]
            if not test_dates:
                continue
            t_start = test_dates[0]
            train = labeled[labeled["trade_date"] < t_start]
            if len(train) < 20000:
                continue

            # 训练集内部再切最后 40 天做早停验证，仍然早于测试窗口
            tr_dates = sorted(train["trade_date"].unique())
            v_dates = tr_dates[-40:]
            val = train[train["trade_date"].isin(v_dates)]
            tr = train[~train["trade_date"].isin(v_dates)]

            if len(tr) > self.max_train:
                idx = rng.choice(len(tr), self.max_train, replace=False)
                tr = tr.iloc[np.sort(idx)]

            age = max(1, date_rank[t_start]) - tr["_age"]
            w = (0.5 ** (age / 180.0)).to_numpy()

            model, _ = _new_model(self.seed)
            _fit(model,
                 tr[FEATURES].to_numpy("float64"), tr["label"].to_numpy("float64"), w,
                 val[FEATURES].to_numpy("float64"), val["label"].to_numpy("float64"))

            test = labeled[labeled["trade_date"].isin(test_dates)]
            pr = model.predict_proba(test[FEATURES].to_numpy("float64"))[:, 1]
            preds.append(pd.DataFrame({
                "code": test["code"].to_numpy(),
                "trade_date": test["trade_date"].to_numpy(),
                "p_up": pr,
                "label": test["label"].to_numpy(),
                "next_ret": test["next_ret"].to_numpy(),
            }))
            folds.append({"start": str(t_start), "end": str(test_dates[-1]), "model": model})
            fold_metrics.append({
                "start": str(t_start), "end": str(test_dates[-1]),
                "n": int(len(test)),
                "auc": _auc(test["label"].to_numpy(), pr),
                "acc": float(((pr >= 0.5) == test["label"].to_numpy()).mean()),
                "trees": int(getattr(model, "best_iteration", 0) or 0),
            })
            p("滚动验证 第 %d/%d 折（%s~%s）" % (k + 1, n_fold, t_start, test_dates[-1]),
              15 + int(70 * (k + 1) / n_fold))

        if not preds:
            raise RuntimeError("没有足够的样本做滚动验证")

        oos = pd.concat(preds, ignore_index=True)
        metrics = self._metrics(oos)
        metrics["folds"] = fold_metrics

        p("用全部历史训练最终模型 ...", 88)
        full = labeled
        if len(full) > self.max_train:
            idx = rng.choice(len(full), self.max_train, replace=False)
            full = full.iloc[np.sort(idx)]
            w = (0.5 ** ((feat["_age"].max() - full["_age"]) / 180.0)).to_numpy()
        final, backend = _new_model(self.seed)
        # 早停验证用最近 40 天
        last_dates = sorted(labeled["trade_date"].unique())[-40:]
        val = labeled[labeled["trade_date"].isin(last_dates)]
        tr = full[~full["trade_date"].isin(last_dates)]
        wv = (0.5 ** ((feat["_age"].max() - tr["_age"]) / 180.0)).to_numpy()
        _fit(final,
             tr[FEATURES].to_numpy("float64"), tr["label"].to_numpy("float64"), wv,
             val[FEATURES].to_numpy("float64"), val["label"].to_numpy("float64"))

        # 预测最新交易日的下一日
        today = feat[feat["trade_date"] == latest]
        p_next = (final.predict_proba(today[FEATURES].to_numpy("float64"))[:, 1]
                  if len(today) else np.array([]))
        pred_next = pd.DataFrame({
            "code": today["code"].to_numpy(),
            "close": today["close"].to_numpy(),
            "turnover": today["turnover"].to_numpy(),
            "p_up": p_next,
        }) if len(today) else pd.DataFrame(columns=["code", "close", "turnover", "p_up"])

        self.final = final
        self.folds = folds
        self.market = market
        self.stats = stats
        self.metrics = metrics
        self.meta = {
            "base_date": latest,
            "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "universe": len(codes),
            "samples": int(len(labeled)),
            "eval_days": self.eval_days,
            "fold_days": self.fold_days,
            "th": self.th,
            "hi": self.hi,
            "backend": backend,
            "features": FEATURES,
            "seconds": round(time.time() - t0, 1),
        }
        self.save()
        p("训练完成，用时 %.0f 秒" % (time.time() - t0), 100)
        return self.meta

    def _metrics(self, oos):
        y = oos["label"].to_numpy("float64")
        pr = oos["p_up"].to_numpy("float64")
        pred = (pr >= 0.5).astype(int)
        acc = float((pred == y).mean())
        conf = np.abs(pr - 0.5)
        m_hi = conf >= self.hi
        m_mid = (conf >= 0.03) & ~m_hi
        acc_up = float((pred[y == 1] == 1).mean()) if (y == 1).any() else float("nan")
        acc_dn = float((pred[y == 0] == 0).mean()) if (y == 0).any() else float("nan")
        return {
            "n": int(len(oos)),
            "days": int(oos["trade_date"].nunique()),
            "auc": _auc(y, pr),
            "acc": acc,
            "acc_bal": float(np.nanmean([acc_up, acc_dn])),
            "acc_up": acc_up,
            "acc_dn": acc_dn,
            "acc_hi": float((pred[m_hi] == y[m_hi]).mean()) if m_hi.sum() else float("nan"),
            "cov_hi": float(m_hi.mean()),
            "acc_mid": float((pred[m_mid] == y[m_mid]).mean()) if m_mid.sum() else float("nan"),
            "cov_mid": float(m_mid.mean()),
            "avg_p": float(pr.mean()),
            "base_rate": float(y.mean()),
        }

    # ------------------------------------------------------------ 存取

    def save(self):
        os.makedirs(MODEL_DIR, exist_ok=True)
        tmp = MODEL_PATH + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({
                "final": self.final,
                "folds": self.folds,
                "market": self.market,
                "stats": self.stats,
                "meta": self.meta,
                "metrics": self.metrics,
            }, f, protocol=4)
        os.replace(tmp, MODEL_PATH)
        with open(META_PATH, "w", encoding="utf-8") as f:
            json.dump({"meta": self.meta, "metrics": self.metrics}, f,
                      ensure_ascii=False, indent=1)

    def load(self):
        if not os.path.exists(MODEL_PATH):
            return False
        with open(MODEL_PATH, "rb") as f:
            d = pickle.load(f)
        self.final = d["final"]
        self.folds = d["folds"]
        self.market = d["market"]
        self.stats = d.get("stats")
        self.meta = d["meta"]
        self.metrics = d["metrics"]
        return True

    @staticmethod
    def read_meta():
        if not os.path.exists(META_PATH):
            return None
        try:
            with open(META_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def is_fresh(self):
        m = self.meta or (self.read_meta() or {}).get("meta") or {}
        if not m:
            return False
        con = dbdata.connect()
        try:
            return m.get("base_date") == dbdata.latest_trade_date(con)
        finally:
            con.close()

    # ------------------------------------------------------------ 预测

    def analyze(self, codes, bars_days=320):
        """给指定代码算：历史样本外预测 + 下一交易日预测。

        历史预测用的是各折当时的模型，是真·样本外，可以直接拿来验证命中率。
        """
        if self.final is None and not self.load():
            raise RuntimeError("模型还没训练")
        codes = [str(c) for c in codes]
        con = dbdata.connect()
        try:
            ds = dbdata.dates(con, bars_days + 90)
            bars = dbdata.load_bars(con, codes=codes, start=ds[0] if ds else None)
        finally:
            con.close()
        if bars is None or len(bars) == 0:
            return {}

        feat = build_features(bars, self.market, th=self.th)
        # 标准化会改掉原始量纲，界面和规则过滤要用的列先留一份 r_ 前缀
        keep = [c for c in RAW_COLS if c in feat.columns]
        raw = feat[keep].add_prefix("r_")
        if self.stats:
            feat = apply_norm(feat, self.stats)
        feat = pd.concat([feat, raw], axis=1)
        out = {}
        for code, sub in feat.groupby("code", sort=False):
            sub = sub.sort_values("trade_date")
            hist = {}
            arr = sub[FEATURES].to_numpy("float64")
            dates = sub["trade_date"].tolist()
            for fd in self.folds:
                idx = [i for i, d in enumerate(dates) if fd["start"] <= d <= fd["end"]]
                if not idx:
                    continue
                pr = fd["model"].predict_proba(arr[idx])[:, 1]
                for i, pv in zip(idx, pr):
                    hist[dates[i]] = float(pv)
            p_next, p_date = None, None
            hit = sub["trade_date"] == self.meta.get("base_date")
            if hit.any():
                p_next = float(self.final.predict_proba(
                    sub.loc[hit, FEATURES].to_numpy("float64"))[0, 1])
                p_date = str(self.meta.get("base_date"))
            out[code] = {"hist": hist, "p_next": p_next, "base_date": p_date,
                         "rows": sub.reset_index(drop=True)}
        return out

    def predict_all(self, days=90, progress=None, force=False):
        """对全市场每只票算明日 P(涨)，给「高置信榜」用。

        用的是最终模型 + 训练时存下的横截面统计量，和个股分析的算法完全一致，
        所以榜单上的概率和图上的「明日预测」是同一个数。

        算一次要 30 秒左右，结果按 (基准日, 模型) 存进 data/model/predict_cache.db，
        之后同一模型同一天直接读库，1 秒内出结果；force=True 忽略缓存重算。
        """
        if self.final is None and not self.load():
            raise RuntimeError("模型还没训练")

        def p(msg, pct):
            if progress:
                progress(msg, pct)

        base_key = self.meta.get("base_date")
        model_key = str(self.meta.get("trained_at", ""))
        if not force:
            cached = store.load(base_key, model_key)
            if cached is not None:
                p("读缓存 %s（%d 只）" % (base_key, len(cached)), 100)
                return cached

        p("载入全市场日线 ...", 4)
        con = dbdata.connect()
        try:
            ds = dbdata.dates(con, days + 90)
            bars = dbdata.load_bars(con, start=ds[0] if ds else None)
            names = dbdata.name_map(con)
        finally:
            con.close()
        full = dict(dbdata.cached_names() or {})
        if len(full) < 1000:
            try:
                full.update(dbdata.fetch_names() or {})
            except Exception:
                pass
        full.update(names)
        names = full
        if bars is None or len(bars) == 0:
            return pd.DataFrame()

        p("计算全市场特征（%d 行）..." % len(bars), 20)
        feat = build_features(bars, self.market, th=self.th)
        keep = [c for c in RAW_COLS if c in feat.columns]
        raw = feat[keep].add_prefix("r_")
        if self.stats:
            feat = apply_norm(feat, self.stats)
        feat = pd.concat([feat, raw], axis=1)

        base = self.meta.get("base_date")
        today = feat[feat["trade_date"] == base]
        if len(today) == 0:
            base = feat["trade_date"].max()
            today = feat[feat["trade_date"] == base]
        today = today.copy()

        p("预测 %d 只 ..." % len(today), 72)
        today["p_up"] = self.final.predict_proba(
            today[FEATURES].to_numpy("float64"))[:, 1]
        today["chg"] = today["close"] / today["pre_close"] - 1.0
        today["name"] = today["code"].map(names).fillna("")

        p("规则过滤 ...", 90)
        today["risk"] = ["；".join(_risk(r, self.market)) for _, r in today.iterrows()]
        to = today["r_turnover"] if "r_turnover" in today.columns else today["turnover"]
        out = today[["code", "name", "close", "chg", "amount",
                     "p_up", "risk", "r_limit_up"]].copy()
        out["turnover"] = to
        out = out[["code", "name", "close", "chg", "turnover", "amount",
                   "p_up", "risk", "r_limit_up"]]
        out["date"] = base
        out = out[out["amount"].fillna(0) > 0]
        try:
            store.save(base, out, model_key)
        except Exception:
            pass          # 缓存写失败不能影响出结果
        p("完成", 100)
        return out.reset_index(drop=True)

    def candidates(self, items):
        """给龙虎榜候选批量补上模型概率，返回原结构 + p_up"""
        codes = [i["code"] for i in items]
        res = self.analyze(codes, bars_days=120) if codes else {}
        out = []
        for it in items:
            r = res.get(it["code"]) or {}
            row = dict(it)
            row["p_up"] = r.get("p_next")
            rows = r.get("rows")
            if rows is not None and len(rows):
                last = rows.iloc[-1]
                row["close"] = float(last["close"])
                pc = float(last["pre_close"]) if pd.notna(last["pre_close"]) else 0
                row["chg"] = (float(last["close"]) / pc - 1.0) if pc else 0.0
                row["risk"] = _risk(last, self.market)
            else:
                row["close"] = None
                row["chg"] = None
                row["risk"] = []
            out.append(row)
        return out


def _risk(row, market):
    """规则过滤：模型之外再排一遍雷，返回风险标签

    优先读 r_ 前缀的原始值：特征进模型前做过横截面标准化，
    直接拿标准化后的数值判断「5 日涨超 20%」会误判。
    """
    flags = []

    def g(k, d=0.0):
        v = None
        if hasattr(row, "get"):
            v = row.get("r_" + k)
            if v is None or (isinstance(v, float) and np.isnan(v)):
                v = row.get(k)
        return d if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)
    if g("ret5") > 0.20:
        flags.append("5日涨超20%")
    if g("limit_up") >= 1:
        flags.append("今日涨停")
    if g("up_streak") >= 3 and g("zt_streak") >= 2:
        flags.append("连板")
    if g("bias20") > 0.15:
        flags.append("远高于20日线")
    if g("vol_ratio5") < 0.7:
        flags.append("缩量")
    if g("dist_high20") > -0.005:
        flags.append("20日新高")
    m20 = g("mkt_mom20")
    if m20 < -0.03:
        flags.append("大盘走弱")
    return flags


if __name__ == "__main__":
    # 命令行自检：python -m predict.engine [universe] [eval_days]
    import sys
    u = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    e = int(sys.argv[2]) if len(sys.argv) > 2 else 250
    eng = Engine(universe=u, eval_days=e)
    t = time.time()
    meta = eng.prepare(progress=lambda m, p: print("[%3d%%] %s" % (p, m), flush=True))
    print(json.dumps(meta, ensure_ascii=False, indent=1))
    print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v)
                      for k, v in eng.metrics.items()}, ensure_ascii=False, indent=1))
    print("总耗时 %.1fs" % (time.time() - t))
