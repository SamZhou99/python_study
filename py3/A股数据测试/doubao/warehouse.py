"""日线数据仓库：把全市场日线（前复权 + 换手率 + 成交额）落到 SQLite。

为什么单独一个脚本：
    akshare 依赖 pandas，塞进 Web 进程会让 uvicorn 启动变重、还要多维护一套
    依赖。这里做成独立脚本，Web 端只读 SQLite，完全不碰网络。

数据源选择（实测数据）：
    · akshare 新浪源：0.07 秒/只（8 线程），全市场约 6 分钟，带换手率和成交额，
      支持前复权 —— 用它
    · akshare 东财源：会被 IP 限流，抛 Push2RateLimitError，不用
    · baostock：5.7 秒/只且不能并发，全市场 8.6 小时，不用

为什么每天全量重建：
    前复权价格每次分红除权都会整体变化，增量追加会让新旧两段拼接处出现跳空。
    全量重建 8-10 分钟，用「写新表 + 原子替换」保证任何时刻读到的都是完整数据。
    如果只想补当天数据、不在意个别除权股票的拼接问题，可以加 --append 走增量。

用法：
    python warehouse.py                  # 全量重建，默认最近 750 个交易日
    python warehouse.py --days 500
    python warehouse.py --append         # 只补库里缺失的新日期（2-3 分钟）
    python warehouse.py --codes 600519,002467
    python warehouse.py --workers 8
"""
import argparse
import json
import os
import sqlite3
import sys
import time
import urllib.request
from datetime import datetime, timedelta

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

# 子进程的 stdout 被重定向到文件时，Python 在 Windows 上按 locale（cp936）写，
# 中文会变成乱码，前端读日志时一片「ȡȫгƱб」。统一成 UTF-8。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "data", "stock.db")

COLS = ("code", "trade_date", "open", "high", "low", "close", "pre_close",
        "volume", "amount", "turnover", "float_shares")

DDL = """CREATE TABLE {name} (
    code          TEXT    NOT NULL,
    trade_date    TEXT    NOT NULL,
    open          REAL,
    high          REAL,
    low           REAL,
    close         REAL,
    pre_close     REAL,
    volume        REAL,      -- 股
    amount        REAL,      -- 元
    turnover      REAL,      -- %
    float_shares  REAL,      -- 流通股本(股)
    PRIMARY KEY (code, trade_date)
) WITHOUT ROWID"""


PROGRESS_PATH = os.path.join(BASE, "logs", "wh_progress.json")


def _log(msg):
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def _progress(done, total, t0, mode, finished=False):
    """把进度写到一个小文件，Web 端直接读它算百分比。

    不走数据库：采集时主连接长期持有写事务，再塞一个 meta 写会抢锁；
    也不靠解析日志：日志中文在 Windows 管道下容易被 locale 编码搞坏，
    而且「新增 N 行」要等批量提交才会变，看着像卡住。
    """
    try:
        os.makedirs(os.path.dirname(PROGRESS_PATH), exist_ok=True)
        data = {
            "done": done, "total": total,
            "pct": int(done * 100 / total) if total else 0,
            "elapsed": round(time.time() - t0) if t0 else 0,
            "mode": mode, "finished": bool(finished),
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        tmp = PROGRESS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, PROGRESS_PATH)
    except Exception:
        pass


def conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


def set_meta(c, key, val):
    c.execute("CREATE TABLE IF NOT EXISTS warehouse_meta "
              "(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT OR REPLACE INTO warehouse_meta(key, value) VALUES(?,?)",
              (key, str(val)))


def stock_list(limit=6000):
    """沪深 A 股代码列表（新浪行情中心分页，不走 akshare 免得跟着改名）"""
    out, page = [], 1
    while len(out) < limit and page <= 80:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php"
               "/Market_Center.getHQNodeData?page=%d&num=100&sort=symbol&asc=1"
               "&node=hs_a&symbol=&_s_r_a=page" % page)
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
            arr = json.loads(urllib.request.urlopen(req, timeout=15)
                             .read().decode("utf-8", "ignore"))
        except Exception as e:
            _log("列表第 %d 页失败：%s" % (page, e))
            break
        if not arr:
            break
        for it in arr:
            c = str(it.get("code") or "")
            # 6=沪主板/科创板 0=深主板 3=创业板；跳过 B 股、北交所、指数
            if len(c) == 6 and c[0] in "6030":
                out.append(c)
        page += 1
        time.sleep(0.1)
    # 去重保序
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq[:limit]


_AK = {"mod": None, "fn": None, "name": None}


def _akshare():
    """akshare 1.20.46 之后大面积改过接口名，按优先级找还活着的那一个"""
    if _AK["fn"] is not None:
        return _AK["fn"]
    try:
        import akshare as ak
    except ImportError:
        raise SystemExit(
            "缺少 akshare，先装（注意用你自己的解释器）：\n"
            "  %s -m pip install akshare pandas" % sys.executable)
    for name in ("stock_zh_a_hist_sina", "stock_zh_a_daily"):
        fn = getattr(ak, name, None)
        if callable(fn):
            _AK.update(mod=ak, fn=fn, name=name)
            return fn
    raise SystemExit("akshare %s 里找不到新浪日线接口，版本可能又改名了"
                     % getattr(ak, "__version__", "?"))


def fetch_one(code, days=750):
    """拉一只的前复权日线，返回可直接入库的元组列表"""
    fn = _akshare()
    sym = ("sh" if code[0] in "69" else "sz") + code
    # 新浪接口不接受空日期，按需要的交易日数倒推一个起点（1.7 倍冗余覆盖周末和假期）
    start = (datetime.now() - timedelta(days=int(days * 1.7) + 90)).strftime("%Y%m%d")
    end = datetime.now().strftime("%Y%m%d")
    try:
        df = fn(symbol=sym, start_date=start, end_date=end, adjust="qfq")
    except Exception as e:
        if os.environ.get("WH_DEBUG"):
            _log("  %s 拉取异常：%s: %s" % (code, type(e).__name__, str(e)[:120]))
        return code, None
    if df is None or len(df) == 0:
        return code, None

    try:
        d = [str(x)[:10] for x in df["date"].tolist()]
        o = df["open"].astype(float).tolist()
        h = df["high"].astype(float).tolist()
        lo = df["low"].astype(float).tolist()
        c = df["close"].astype(float).tolist()
        v = df["volume"].astype(float).tolist()
        amt = (df["amount"].astype(float).tolist() if "amount" in df.columns
               else [0.0] * len(c))
        to = (df["turnover"].astype(float).tolist() if "turnover" in df.columns
              else [0.0] * len(c))
        fs = (df["outstanding_share"].astype(float).tolist()
              if "outstanding_share" in df.columns else [0.0] * len(c))
    except Exception:
        return code, None

    n = len(c)
    start = max(0, n - days)
    rows = []
    for i in range(start, n):
        pre = c[i - 1] if i > 0 else o[i]      # 第一根没有前收，用开盘价顶替
        rows.append((
            code, d[i], o[i], h[i], lo[i], c[i], pre,
            v[i], amt[i], round(to[i] * 100, 4), fs[i],   # turnover 转成百分数
        ))
    return code, rows or None


def _chunk_fetch(args):
    """子进程里跑：拉一小批代码，返回 [(code, rows), ...]

    必须是模块级函数，ProcessPoolExecutor 才 pickle 得了。
    """
    codes, days = args
    out = []
    for c in codes:
        out.append(fetch_one(c, days))
    return out


def iter_fetch(codes, days, workers):
    """并发拉取，逐条 yield (code, rows)。

    这里必须用「多进程」而不是多线程：akshare 的新浪接口内部用 py_mini_racer
    执行一段 JS 来还原行情，V8 引擎不是线程安全的，多线程并发会直接让进程崩掉
    （实测 8 线程时 py_mini_racer 的 mini_racer.dll 段错误）。
    多进程各有一份独立引擎，跑得稳。
    """
    n = len(codes)
    if workers <= 1 or n < 40:
        for c in codes:
            yield fetch_one(c, days)
        return

    workers = max(1, min(workers, 16))
    BATCH = 40                                 # 一批 40 只，约半分钟回一次，进度不卡
    batches = [(codes[i:i + BATCH], days) for i in range(0, n, BATCH)]
    try:
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_chunk_fetch, b) for b in batches]
            for fut in as_completed(futs):
                for item in fut.result():
                    yield item
    except Exception as e:
        _log("多进程拉取不可用（%s），回退串行" % str(e)[:80])
        for c in codes:
            yield fetch_one(c, days)


def rebuild(codes, days, workers):
    """全量重建：先写 daily_bar_new，完成后再原子替换，失败不影响原表"""
    c = conn()
    set_meta(c, "status", "running")
    set_meta(c, "started_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    c.commit()

    c.execute("DROP TABLE IF EXISTS daily_bar_new")
    c.execute(DDL.format(name="daily_bar_new"))
    c.commit()

    t0 = time.time()
    buf, total, ok, fail = [], 0, 0, 0
    BATCH = 20000

    def flush():
        nonlocal buf, total
        if not buf:
            return
        c.executemany("INSERT OR REPLACE INTO daily_bar_new "
                      "(%s) VALUES (%s)" % (",".join(COLS), ",".join("?" * len(COLS))),
                      buf)
        c.commit()
        total += len(buf)
        buf = []

    for i, (code, rows) in enumerate(iter_fetch(codes, days, workers), 1):
        if rows:
            ok += 1
            buf.extend(rows)
        else:
            fail += 1
        if len(buf) >= BATCH:
            flush()
        if i % 100 == 0:
            _progress(i, len(codes), t0, "rebuild")
        if i % 500 == 0:
            _log("  %d/%d 只，已入库 %d 行，%.0fs" % (i, len(codes), total, time.time() - t0))
    flush()
    _progress(len(codes), len(codes), t0, "rebuild")

    _log("拉取完成：成功 %d 只 / 失败 %d 只，共 %d 行，%.0fs"
         % (ok, fail, total, time.time() - t0))

    if total == 0:
        set_meta(c, "status", "error")
        set_meta(c, "last_msg", "没有拉到任何数据，保留原表")
        c.commit()
        c.close()
        return {"ok": False, "msg": "没有拉到任何数据"}

    _log("建索引 ...")
    c.execute("CREATE INDEX IF NOT EXISTS idx_dbn_date ON daily_bar_new(trade_date)")
    c.commit()

    _log("原子替换 ...")
    c.execute("BEGIN IMMEDIATE")
    c.execute("DROP TABLE IF EXISTS daily_bar")
    c.execute("ALTER TABLE daily_bar_new RENAME TO daily_bar")
    c.commit()

    done_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    set_meta(c, "status", "ok")
    set_meta(c, "finished_at", done_at)
    set_meta(c, "rows", total)
    set_meta(c, "stocks", ok)
    set_meta(c, "days", days)
    set_meta(c, "mode", "rebuild")
    set_meta(c, "last_msg", "")
    c.commit()
    c.close()
    _log("完成：%d 只 / %d 行 / 总耗时 %.0fs" % (ok, total, time.time() - t0))
    return {"ok": True, "stocks": ok, "rows": total, "seconds": round(time.time() - t0)}


def append(codes, days, workers):
    """增量：只补库里没有的新日期。快，但除权股票的新旧拼接处会有跳空"""
    c = conn()
    # 增量模式是往已有表里补，表通常已经存在；第一次跑才真正建
    c.execute(DDL.format(name="daily_bar").replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS"))
    c.execute("CREATE INDEX IF NOT EXISTS idx_dbn_date ON daily_bar(trade_date)")
    c.commit()

    last = c.execute("SELECT MAX(trade_date) FROM daily_bar").fetchone()[0] or ""
    _log("库中最晚日期 %s，开始增量补充" % (last or "（空）"))

    t0 = time.time()
    buf, total, ok = [], 0, 0

    for i, (code, rows) in enumerate(iter_fetch(codes, days, workers), 1):
        if rows:
            new = [r for r in rows if r[1] > last] if last else rows
            if new:
                buf.extend(new)
                ok += 1
        if len(buf) >= 20000:
            c.executemany("INSERT OR REPLACE INTO daily_bar (%s) VALUES (%s)"
                          % (",".join(COLS), ",".join("?" * len(COLS))), buf)
            c.commit()
            total += len(buf)
            buf = []
        if i % 100 == 0:
            _progress(i, len(codes), t0, "append")
        if i % 500 == 0:
            # 新增行数要把还没落盘的 buf 算进去，否则一直显示 0，看着像卡死
            _log("  %d/%d 只，新增 %d 行，%.0fs"
                 % (i, len(codes), total + len(buf), time.time() - t0))
    _progress(len(codes), len(codes), t0, "append")

    if buf:
        c.executemany("INSERT OR REPLACE INTO daily_bar (%s) VALUES (%s)"
                      % (",".join(COLS), ",".join("?" * len(COLS))), buf)
        c.commit()
        total += len(buf)

    set_meta(c, "status", "ok")
    set_meta(c, "finished_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    set_meta(c, "mode", "append")
    set_meta(c, "last_msg", "增量新增 %d 行" % total)
    c.commit()
    c.close()
    _log("增量完成：%d 只、新增 %d 行、%.0fs" % (ok, total, time.time() - t0))
    return {"ok": True, "stocks": ok, "rows": total, "seconds": round(time.time() - t0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=750, help="每只保留最近多少个交易日")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--codes", default="", help="只跑指定代码，逗号分隔")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 只，调试用")
    ap.add_argument("--append", action="store_true", help="增量补充，不做全量重建")
    args = ap.parse_args()

    if args.codes:
        codes = [x.strip() for x in args.codes.split(",") if x.strip()]
    else:
        _log("获取全市场股票列表 ...")
        codes = stock_list()
        _log("  %d 只" % len(codes))
        if args.limit:
            codes = codes[:args.limit]
            _log("  只跑前 %d 只" % len(codes))
    if not codes:
        _log("股票列表为空，退出")
        return 1

    # 先把上一轮残留的 100% 进度清掉，前端才不会一进来就显示已完成
    _progress(0, len(codes), time.time(), "append" if args.append else "rebuild")

    if args.append:
        r = append(codes, args.days, args.workers)
    else:
        r = rebuild(codes, args.days, args.workers)
    _progress(1, 1, 0, "append" if args.append else "rebuild", finished=True)
    _log("结果：%s" % r)
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())