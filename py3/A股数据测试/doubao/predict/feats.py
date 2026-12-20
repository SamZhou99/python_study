"""特征工程：日线 -> 「次日涨跌」特征矩阵。

原则：每一行只用到当日收盘及之前的信息，标签才看第二天，
      这样训练出来的东西才敢往实盘上套。
"""
import numpy as np
import pandas as pd

EPS = 1e-9

FEATURES = [
    # 动量 / 形态
    "ret1", "ret3", "ret5", "ret10", "ret20",
    "gap", "amp", "close_pos", "upper_shadow", "lower_shadow",
    "bias5", "bias10", "bias20", "bias60", "ma5_slope",
    # 量能
    "vol_ratio5", "vol_ratio20", "to_ratio5", "turnover", "log_amount",
    # 波动 / 强弱
    "atr14", "vol20", "rsi14", "dif", "dea", "boll_pos",
    "dist_high20", "dist_low20", "dist_high60",
    # 情绪
    "limit_up", "up_streak",
    # 相对大盘
    "rs5", "rs20",
    # 大盘环境
    "mkt_ret", "mkt_breadth", "mkt_mom5", "mkt_mom20", "mkt_to", "mkt_lu_ratio",
]


def _roll(df, col, n, how="mean"):
    """按 code 分组滚动，返回与原表 index 对齐的 Series"""
    s = getattr(df.groupby("code", sort=False)[col].rolling(n), how)()
    return s.droplevel(0).reindex(df.index)


def _roll_shift(df, col, n, shift=1, how="mean"):
    """滚动后再在组内平移，得到「不含当日」的基准，避免自己和自己比"""
    s = getattr(df.groupby("code", sort=False)[col].rolling(n), how)()
    s = s.droplevel(0).reindex(df.index)
    return df.assign(_v=s).groupby("code", sort=False)["_v"].shift(shift)


def _shift(df, col, k):
    return df.groupby("code", sort=False)[col].shift(k)


def build_features(df, market, th=0.005):
    """df 需含 code/trade_date/open/high/low/close/pre_close/volume/amount/turnover

    th: 次日涨跌超过 ±th 才算有效样本，中间的震荡直接丢掉（降噪）
    """
    if df is None or len(df) == 0:
        return pd.DataFrame()

    df = df.sort_values(["code", "trade_date"], kind="mergesort").reset_index(drop=True)
    for c in ("open", "high", "low", "close", "pre_close",
              "volume", "amount", "turnover"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")

    pre = df["pre_close"].where(df["pre_close"] > 0)

    # ---- 动量
    df["ret1"] = df["close"] / pre - 1.0
    for n in (3, 5, 10, 20):
        df["ret%d" % n] = df["close"] / _shift(df, "close", n) - 1.0
    df["gap"] = df["open"] / pre - 1.0
    df["amp"] = (df["high"] - df["low"]) / pre

    rng = (df["high"] - df["low"]).replace(0, np.nan)
    df["close_pos"] = ((df["close"] - df["low"]) / rng).fillna(0.5)
    body_hi = df[["open", "close"]].max(axis=1)
    body_lo = df[["open", "close"]].min(axis=1)
    df["upper_shadow"] = (df["high"] - body_hi) / pre
    df["lower_shadow"] = (body_lo - df["low"]) / pre

    # ---- 均线偏离
    for n in (5, 10, 20, 60):
        ma = _roll(df, "close", n)
        df["ma%d" % n] = ma
        df["bias%d" % n] = df["close"] / ma - 1.0
    df["ma5_slope"] = df["ma5"] / _shift(df, "ma5", 5) - 1.0

    # ---- 量能（分母是前 5/20 日均量，不含当日）
    df["vol_ratio5"] = df["volume"] / _roll_shift(df, "volume", 5)
    df["vol_ratio20"] = df["volume"] / _roll_shift(df, "volume", 20)
    df["to_ratio5"] = df["turnover"] / _roll_shift(df, "turnover", 5)
    df["turnover"] = df["turnover"].fillna(0.0)
    df["log_amount"] = np.log1p(df["amount"].clip(lower=0))

    # ---- 波动
    tr = np.maximum.reduce([
        (df["high"] - df["low"]).to_numpy(),
        (df["high"] - pre).abs().to_numpy(),
        (df["low"] - pre).abs().to_numpy(),
    ])
    df["_tr"] = tr
    df["atr14"] = _roll(df, "_tr", 14) / df["close"]
    df["vol20"] = _roll(df, "ret1", 20, "std")

    gain = df["ret1"].clip(lower=0)
    loss = (-df["ret1"]).clip(lower=0)
    ag = _roll(df.assign(_g=gain), "_g", 14)
    al = _roll(df.assign(_l=loss), "_l", 14)
    df["rsi14"] = 100.0 * ag / (ag + al + EPS)

    ma12 = _roll(df, "close", 12)
    ma26 = _roll(df, "close", 26)
    df["dif"] = (ma12 - ma26) / df["close"]
    df["dea"] = _roll(df.assign(_d=df["dif"]), "_d", 9)
    df["boll_pos"] = (df["close"] - df["ma20"]) / (2.0 * _roll(df, "close", 20, "std") + EPS)

    df["dist_high20"] = df["close"] / _roll(df, "high", 20, "max") - 1.0
    df["dist_low20"] = df["close"] / _roll(df, "low", 20, "min") - 1.0
    df["dist_high60"] = df["close"] / _roll(df, "high", 60, "max") - 1.0

    # ---- 情绪
    limit = np.where(df["code"].str[:2].isin(["30", "68"]).to_numpy(), 0.195, 0.095)
    df["limit_pct"] = np.where(df["code"].str[:2].isin(["30", "68"]).to_numpy(), 0.20, 0.10)
    df["limit_up"] = (df["ret1"] >= limit).astype("float64")
    up = (df["ret1"] > 0).astype("int64")
    key = df["code"] + "_" + (up == 0).cumsum().astype(str)
    df["up_streak"] = up.groupby(key).cumsum().clip(upper=6).astype("float64")

    # 连板数 / 近 5 日涨停次数：龙虎榜里的票基本都靠这两个维度区分强弱
    zt = (df["ret1"] >= limit).astype("int64")
    zkey = df["code"] + "_" + (zt == 0).cumsum().astype(str)
    df["zt_streak"] = zt.groupby(zkey).cumsum().clip(upper=10).astype("float64")
    df["zt_cnt5"] = _roll(df.assign(_z=zt), "_z", 5, "sum").fillna(0.0)

    # ---- 大盘环境（合并当天全市场统计）
    m = market.copy()
    m["mkt_mom5"] = m["mkt_ret"].rolling(5).sum()
    m["mkt_mom20"] = m["mkt_ret"].rolling(20).sum()
    m["mkt_lu_ratio"] = m["mkt_lu"] / m["n"].replace(0, np.nan)
    mcols = ["mkt_ret", "mkt_breadth", "mkt_mom5", "mkt_mom20", "mkt_to", "mkt_lu_ratio"]
    mm = m.set_index("trade_date")
    for c in mcols:
        df[c] = df["trade_date"].map(mm[c])

    df["rs5"] = df["ret5"] - df["mkt_mom5"]
    df["rs20"] = df["ret20"] - df["mkt_mom20"]
    df["ret1_vol"] = df["ret1"] / (df["atr14"] + 0.01)

    # ---- 标签：次日收益（只看，不进特征）
    df["next_ret"] = _shift(df, "close", -1) / df["close"] - 1.0
    df["label"] = np.where(df["next_ret"] >= th, 1.0,
                           np.where(df["next_ret"] <= -th, 0.0, np.nan))

    # 除零会造出 inf，树模型不吃，统一当缺失
    df[FEATURES] = df[FEATURES].replace([np.inf, -np.inf], np.nan)
    return df


STOCK_FEATURES = [c for c in FEATURES if not c.startswith("mkt_")]

# 这些字段界面和规则过滤要按「原始值」用，标准化之后不能直接展示
RAW_COLS = ["ret1", "ret5", "limit_up", "up_streak", "zt_streak",
            "bias20", "vol_ratio5", "dist_high20", "turnover"]


def norm_stats(df):
    """每个交易日、每个特征的横截面均值/标准差。

    次日涨跌主要看「这只票相对当天全市场是什么位置」，
    直接喂绝对数值会让不同行情下的分布对不上，这里按日标准化。
    """
    g = df.groupby("trade_date")
    out = {}
    for c in STOCK_FEATURES:
        m = g[c].mean()
        s = g[c].std().replace(0, np.nan)
        out[c] = (m, s)
    return out


def apply_norm(df, stats, clip=6.0):
    """用训练时保存的当日横截面统计量做标准化（同一天收盘就能算，无未来函数）"""
    for c, (m, s) in stats.items():
        if c not in df.columns:
            continue
        mm = df["trade_date"].map(m)
        ss = df["trade_date"].map(s)
        df[c] = ((df[c] - mm) / ss).clip(-clip, clip)
    return df
