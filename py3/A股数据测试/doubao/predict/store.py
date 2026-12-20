"""全市场预测结果的本地缓存（SQLite）。

为什么不写进 stock.db：
    日线仓库是另一个进程（warehouse.py / webapp）在写的，而且这边连库是
    `PRAGMA query_only=ON`。预测结果放独立文件，互不干扰，删了也不影响行情。

缓存键：(基准日 date, 模型 trained_at)
    当天算过一次，之后开界面直接读，1 秒内出结果；
    重新训练模型后 trained_at 变了，旧缓存自动失效，不会拿老模型的分数糊弄。
"""
import os
import sqlite3
import threading

import pandas as pd

from . import dbdata

CACHE_PATH = os.path.join(dbdata.BASE_DIR, "data", "model", "predict_cache.db")
LOCK = threading.Lock()

COLS = ["code", "name", "close", "chg", "turnover", "amount",
        "p_up", "risk", "r_limit_up"]


def _con():
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    con = sqlite3.connect(CACHE_PATH, timeout=15)
    con.execute("""CREATE TABLE IF NOT EXISTS pred (
        date TEXT NOT NULL, code TEXT NOT NULL,
        name TEXT, close REAL, chg REAL, turnover REAL, amount REAL,
        p_up REAL, risk TEXT, r_limit_up INTEGER,
        model TEXT, created_at TEXT,
        PRIMARY KEY (date, code))""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_pred_date ON pred(date)")
    return con


def save(date, df, model, keep_days=40):
    """写一天的预测，顺手只留最近 keep_days 个日期，别让文件无限长"""
    if df is None or len(df) == 0:
        return 0
    rows = [(date, str(r["code"]), r["name"], float(r["close"]),
             float(r["chg"]) if pd.notna(r["chg"]) else None,
             float(r["turnover"]) if pd.notna(r["turnover"]) else None,
             float(r["amount"]) if pd.notna(r["amount"]) else None,
             float(r["p_up"]), r["risk"] or "",
             int(r["r_limit_up"]) if pd.notna(r["r_limit_up"]) else 0,
             model, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"))
            for _, r in df.iterrows()]
    with LOCK:
        con = _con()
        try:
            con.executemany(
                "INSERT OR REPLACE INTO pred VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            con.execute("""DELETE FROM pred WHERE date NOT IN (
                SELECT date FROM pred GROUP BY date ORDER BY date DESC
                LIMIT ?)""", (int(keep_days),))
            con.commit()
        finally:
            con.close()
    return len(rows)


def load(date, model):
    """读某天某模型的预测；没有就返回 None"""
    if not date or not os.path.exists(CACHE_PATH):
        return None
    try:
        con = sqlite3.connect(CACHE_PATH, timeout=15)
        try:
            df = pd.read_sql_query(
                "SELECT %s, date FROM pred WHERE date=? AND model=?"
                % ", ".join(COLS), con, params=(date, model))
        finally:
            con.close()
    except Exception:
        return None
    if df is None or len(df) == 0:
        return None
    # sqlite 读回来字符串列是 pd.NA，界面里 `x or y` 会炸，统一补空串
    for c in ("name", "risk", "date"):
        df[c] = df[c].fillna("")
    df["code"] = df["code"].astype("object").fillna("")
    return df[COLS + ["date"]]


def info():
    """给界面/命令行看：缓存里有哪些日期"""
    if not os.path.exists(CACHE_PATH):
        return pd.DataFrame(columns=["date", "n", "model", "created_at"])
    con = sqlite3.connect(CACHE_PATH, timeout=15)
    try:
        return pd.read_sql_query(
            "SELECT date, COUNT(*) n, MAX(model) model, MAX(created_at) created_at "
            "FROM pred GROUP BY date ORDER BY date DESC", con)
    finally:
        con.close()
