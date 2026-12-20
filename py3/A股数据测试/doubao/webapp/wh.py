"""数据仓库的访问层（纯 sqlite3，不依赖 pandas / akshare）。

采集在独立的 warehouse.py 里跑，Web 进程只读这张表，所以启动快、也不会因为
akshare 改名或东财限流影响页面。这里还负责用子进程拉起采集任务，
供 HTTP 接口和定时器共用。

表 daily_bar 由 warehouse.py 建，这里是只读使用：
    code, trade_date, open, high, low, close, pre_close, volume, amount,
    turnover(%), float_shares

价格是前复权，volume 单位是股，amount 是元，turnover 是百分数。
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "stock.db")
SYNC_LOG = os.path.join(BASE_DIR, "logs", "warehouse.log")

_lock = threading.Lock()
_proc = {"p": None, "started": "", "mode": ""}


def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _exists(conn):
    r = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='daily_bar'"
    ).fetchone()
    return r is not None


def status():
    """仓库概况，给前端显示「数据到哪天、多少只、多少行」"""
    if not os.path.exists(DB_PATH):
        return {"ready": False, "msg": "数据库文件不存在"}
    conn = _connect()
    try:
        if not _exists(conn):
            return {"ready": False, "msg": "还没建仓，先跑 warehouse.py"}
        # COUNT(*) 在几百万行上要全表扫，优先用建仓时写好的 meta；
        # 首末日期走 trade_date 索引，很快。
        span = conn.execute(
            "SELECT MIN(trade_date) AS first, MAX(trade_date) AS last FROM daily_bar"
        ).fetchone()
        meta = {}
        try:
            for r in conn.execute("SELECT key, value FROM warehouse_meta"):
                meta[r["key"]] = r["value"]
        except sqlite3.Error:
            pass
        rows = int(meta.get("rows") or 0)
        stocks = int(meta.get("stocks") or 0)
        if rows == 0:
            row = conn.execute(
                "SELECT COUNT(*) AS rows, COUNT(DISTINCT code) AS stocks FROM daily_bar"
            ).fetchone()
            rows, stocks = row["rows"], row["stocks"]
        return {
            "ready": bool(span["last"]),
            "rows": rows,
            "stocks": stocks,
            "first_date": span["first"] or "",
            "last_date": span["last"] or "",
            "status": meta.get("status", ""),
            "finished_at": meta.get("finished_at", ""),
            "mode": meta.get("mode", ""),
            "msg": meta.get("last_msg", ""),
        }
    finally:
        conn.close()


def daily(code, days=250, adjust_src="qfq"):
    """某只股票的日线，按日期升序。库里没有就返回空列表"""
    if not os.path.exists(DB_PATH):
        return []
    conn = _connect()
    try:
        if not _exists(conn):
            return []
        rows = conn.execute(
            "SELECT trade_date, open, high, low, close, pre_close, volume, amount, "
            "turnover, float_shares FROM daily_bar WHERE code=? "
            "ORDER BY trade_date DESC LIMIT ?", (str(code), int(days))
        ).fetchall()
        return [dict(r) for r in reversed(rows)]
    finally:
        conn.close()


def bars(code, days=250):
    """给 klinecharts 用的格式，和 stock_screener.kline_* 的返回保持一致"""
    out = []
    for r in daily(code, days):
        out.append({
            "time": r["trade_date"],
            "open": r["open"], "high": r["high"],
            "low": r["low"], "close": r["close"],
            "volume": r["volume"],
            "turnover": r["turnover"],
            "amount": r["amount"],
        })
    return out


def has_code(code):
    if not os.path.exists(DB_PATH):
        return False
    conn = _connect()
    try:
        if not _exists(conn):
            return False
        return conn.execute("SELECT 1 FROM daily_bar WHERE code=? LIMIT 1",
                            (str(code),)).fetchone() is not None
    finally:
        conn.close()


def latest_trade_date():
    """仓库里最新一天，用于判断「今天的数据到了没」"""
    if not os.path.exists(DB_PATH):
        return ""
    conn = _connect()
    try:
        if not _exists(conn):
            return ""
        r = conn.execute("SELECT MAX(trade_date) FROM daily_bar").fetchone()
        return (r[0] or "") if r else ""
    finally:
        conn.close()


# ------------------------------------------------------------------ 采集进程

def running():
    with _lock:
        p = _proc["p"]
        return bool(p) and p.poll() is None


def sync_state():
    with _lock:
        p = _proc["p"]
        st = {
            "running": bool(p) and p.poll() is None,
            "started": _proc["started"],
            "mode": _proc["mode"],
            "exit_code": (p.returncode if (p is not None and p.poll() is not None) else None),
        }
    st["progress"] = progress() if st["running"] else {}
    return st


def start_sync(mode="rebuild", days=750, workers=8, python=None):
    """拉起采集子进程，返回 (ok, msg)。

    用子进程是因为 warehouse.py 要 import pandas/akshare，不能让主进程背这个依赖，
    也不能因为 akshare 改名把 uvicorn 拖挂。

    python 参数用于指定跑采集的解释器：Web 服务用的解释器不一定装了 akshare，
    可以单独指一个装好依赖的（meta 里的 wh_python）。
    """
    with _lock:
        if _proc["p"] is not None and _proc["p"].poll() is None:
            return False, "已有采集任务在跑，等它结束"

        script = os.path.join(BASE_DIR, "warehouse.py")
        if not os.path.exists(script):
            return False, "找不到 warehouse.py"

        exe = python or sys.executable
        if not os.path.exists(exe):
            return False, "解释器不存在：%s" % exe

        os.makedirs(os.path.dirname(SYNC_LOG), exist_ok=True)
        cmd = [exe, script, "--days", str(int(days)), "--workers", str(int(workers))]
        if str(mode).lower() == "append":
            cmd.append("--append")

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        # 强制子进程用 UTF-8 输出，否则 Windows 管道下中文日志变乱码
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        with open(SYNC_LOG, "ab") as log:
            log.write(("\n===== %s 启动 %s =====\n"
                       % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                          " ".join(cmd[1:]))).encode("utf-8"))
            log.flush()
            try:
                p = subprocess.Popen(cmd, cwd=BASE_DIR, stdout=log,
                                     stderr=subprocess.STDOUT, creationflags=flags, env=env)
            except Exception as e:
                return False, "启动失败：%s" % e

        _proc.update(p=p, started=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), mode=mode)
        eta = "约 2-3 分钟" if str(mode).lower() == "append" else "约 6 分钟"
        return True, "已启动（%s，%s），%s" % (mode, os.path.basename(exe), eta)


PROGRESS_PATH = os.path.join(BASE_DIR, "logs", "wh_progress.json")


def progress():
    """采集进度（warehouse.py 每 100 只写一次）

    早期版本靠解析日志里的「500/5223 只」算百分比，但 Windows 管道下
    子进程日志是 GBK 编码，读出来是乱码，正则匹配不上，进度就永远停在 0%。
    """
    try:
        with open(PROGRESS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def log_tail(n=40):
    if not os.path.exists(SYNC_LOG):
        return []
    try:
        with open(SYNC_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            raw = f.read()
        return _decode_mixed(raw).strip().splitlines()[-max(1, min(int(n), 200)):]
    except Exception:
        return []


def _decode_mixed(raw):
    """日志文件里新旧编码是混着的：早期子进程按 GBK 写，现在强制 UTF-8。

    整段 decode 任何一种都会在两段交界处炸掉（中文变「鍚鍔」那种），
    只能逐行试：先 UTF-8，失败再 GBK。
    """
    out = []
    for ln in raw.split(b"\n"):
        for enc in ("utf-8", "gbk"):
            try:
                out.append(ln.decode(enc))
                break
            except UnicodeDecodeError:
                continue
        else:
            out.append(ln.decode("utf-8", "ignore"))
    return "\n".join(out)