"""stock.db 只读访问：日线、龙虎榜、全市场热度。

表结构见 warehouse.py / webapp/wh.py，这里只做 SELECT，不写库。
"""
import json
import os
import sqlite3
import sys
import time
import urllib.request

import pandas as pd


def _base_dir():
    """数据目录跟着「程序」走，不跟着当前命令行目录走。

    源码跑：项目根目录；打包成 exe：exe 所在目录（data/ 要和 exe 放一起）。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = _base_dir()
DB_PATH = os.path.join(BASE_DIR, "data", "stock.db")
MODEL_DIR = os.path.join(BASE_DIR, "data", "model")
NAMES_PATH = os.path.join(BASE_DIR, "data", "names.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")


def connect():
    if not os.path.exists(DB_PATH):
        raise FileNotFoundError("找不到数据仓库 %s，先跑 warehouse.py" % DB_PATH)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.execute("PRAGMA query_only=ON")
    return con


def dates(con, n=780):
    """最近 n 个交易日，升序"""
    rows = con.execute(
        "SELECT DISTINCT trade_date FROM daily_bar "
        "ORDER BY trade_date DESC LIMIT ?", (int(n),)).fetchall()
    return [r[0] for r in reversed(rows)]


def latest_trade_date(con=None):
    own = con is None
    con = con or connect()
    try:
        r = con.execute("SELECT MAX(trade_date) FROM daily_bar").fetchone()
        return (r[0] or "") if r else ""
    finally:
        if own:
            con.close()


def stock_count(con):
    return con.execute("SELECT COUNT(DISTINCT code) FROM daily_bar").fetchone()[0]


def load_bars(con, codes=None, start=None, end=None):
    """日线（前复权）。codes 为空则取全市场，注意内存"""
    sql = ("SELECT code, trade_date, open, high, low, close, pre_close, "
           "volume, amount, turnover FROM daily_bar "
           "WHERE pre_close>0 AND close>0")
    args = []
    if codes:
        codes = [str(c) for c in codes]
        sql += " AND code IN (%s)" % ",".join("?" * len(codes))
        args += codes
    if start:
        sql += " AND trade_date>=?"
        args.append(start)
    if end:
        sql += " AND trade_date<=?"
        args.append(end)
    sql += " ORDER BY code, trade_date"
    return pd.read_sql_query(sql, con, params=args)


def liquid_universe(con, n=1000, lookback=60):
    """按最近 lookback 日的日均成交额取前 n 只（训练股票池）。

    成交额越靠前，价量特征越干净、也越贴近龙虎榜里的活跃股。
    """
    ds = dates(con, lookback)
    if not ds:
        return []
    rows = con.execute(
        "SELECT code, AVG(amount) a FROM daily_bar "
        "WHERE trade_date>=? AND amount>0 GROUP BY code "
        "ORDER BY a DESC LIMIT ?", (ds[0], int(n))).fetchall()
    return [r[0] for r in rows]


def billboard_top(con, n=5):
    """最近一次龙虎榜里净买入额前 n 只"""
    scan = con.execute("SELECT MAX(scan_id) FROM billboard").fetchone()[0]
    if not scan:
        return []
    d = con.execute("SELECT trade_date FROM scan WHERE id=?", (scan,)).fetchone()
    date = d[0] if d else ""
    rows = con.execute(
        "SELECT code, name, net, reasons FROM billboard "
        "WHERE scan_id=? ORDER BY COALESCE(net,0) DESC LIMIT ?",
        (scan, int(n))).fetchall()
    out = []
    for code, name, net, reasons in rows:
        out.append({
            "code": code,
            "name": name or code,
            "net": float(net or 0),
            "reasons": reasons or "",
            "date": "%s-%s-%s" % (date[:4], date[4:6], date[6:]) if len(date) == 8 else date,
        })
    return out


def name_map(con):
    """代码 -> 名称，从选股结果和龙虎榜里凑，取最新的一条"""
    m = {}
    for code, name in con.execute(
            "SELECT code, name FROM stock_result WHERE name IS NOT NULL ORDER BY id ASC"):
        m[code] = name
    for code, name in con.execute(
            "SELECT code, name FROM billboard WHERE name IS NOT NULL ORDER BY id ASC"):
        m[code] = name
    return m


def market_series(con, start):
    """全市场每天的涨跌分布，作为「大盘环境」特征。

    这些量在任意交易日收盘后都能算出来，不会引入未来函数。
    """
    sql = """
    SELECT trade_date,
           AVG(close/pre_close - 1.0)                         AS mkt_ret,
           AVG(CASE WHEN close>pre_close THEN 1.0 ELSE 0.0 END) AS mkt_breadth,
           AVG(turnover)                                      AS mkt_to,
           SUM(CASE WHEN close/pre_close - 1.0 >=
                    (CASE WHEN substr(code,1,2) IN ('30','68')
                          THEN 0.195 ELSE 0.095 END)
                    THEN 1 ELSE 0 END)                         AS mkt_lu,
           COUNT(*)                                           AS n
    FROM daily_bar
    WHERE trade_date>=? AND pre_close>0
    GROUP BY trade_date ORDER BY trade_date
    """
    df = pd.read_sql_query(sql, con, params=[start])
    return df


def meta(con):
    try:
        return dict(con.execute("SELECT key, value FROM warehouse_meta").fetchall())
    except sqlite3.Error:
        return {}


# ------------------------------------------------------------------ 股票名称

def cached_names(max_age_days=7):
    """本地缓存的代码 -> 名称，过期就当没有"""
    try:
        if time.time() - os.path.getmtime(NAMES_PATH) > max_age_days * 86400:
            return {}
        with open(NAMES_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def fetch_names():
    """从新浪行情中心拉一次全市场名称（约 10 秒），成功就写缓存。

    界面上随便输一只票都能显示中文名，不用依赖它是否出现在龙虎榜里。
    """
    out = {}
    try:
        for page in range(1, 90):
            url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php"
                   "/Market_Center.getHQNodeData?page=%d&num=100&sort=symbol&asc=1"
                   "&node=hs_a&symbol=&_s_r_a=page" % page)
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
            arr = json.loads(urllib.request.urlopen(req, timeout=12)
                             .read().decode("utf-8", "ignore"))
            if not arr:
                break
            for it in arr:
                c = str(it.get("code") or "")
                n = it.get("name")
                if len(c) == 6 and n:
                    out[c] = n
            if len(out) >= 7000:
                break
            time.sleep(0.05)
    except Exception:
        return out
    if out:
        try:
            os.makedirs(os.path.dirname(NAMES_PATH), exist_ok=True)
            with open(NAMES_PATH, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False)
        except Exception:
            pass
    return out
