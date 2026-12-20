"""SQLite 访问层。单文件库，WAL 模式，够这个体量用。"""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "stock.db")
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")


def _connect():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_conn():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        sql = f.read()
    with get_conn() as conn:
        conn.executescript(sql)
        _migrate(conn)
    ensure_hot_money_map()


def _migrate(conn):
    """老库补字段：CREATE TABLE IF NOT EXISTS 不会给已存在的表加列"""
    want = {
        "scan": [
            ("data_mode", "TEXT DEFAULT 'live'"),
            ("notes", "TEXT"),
        ],
        "stock_result": [
            ("auction_src", "TEXT"),      # em_hist / sina_5m / 空=实时
        ],
    }
    for table, cols in want.items():
        have = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}
        for name, ddl in cols:
            if name not in have:
                conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, ddl))


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------------ scan

def create_scan(trade_date, window_days, params):
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO scan (trade_date, window_days, params, status, stage, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (trade_date, ",".join(window_days), json.dumps(params, ensure_ascii=False),
             "running", "正在探测交易日", now()))
        return cur.lastrowid


def update_scan(scan_id, **kw):
    if not kw:
        return
    cols = ", ".join("%s=?" % k for k in kw)
    with get_conn() as conn:
        conn.execute("UPDATE scan SET %s WHERE id=?" % cols, list(kw.values()) + [scan_id])


def get_scan(scan_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM scan WHERE id=?", (scan_id,)).fetchone()
        return dict(row) if row else None


def list_scans(limit=30):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM scan ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def latest_done_scan():
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM scan WHERE status='done' ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def delete_scan(scan_id):
    with get_conn() as conn:
        conn.execute("DELETE FROM scan WHERE id=?", (scan_id,))


def find_scan_by_date(trade_date):
    """某个交易日最近一个已完成批次。

    定时任务补龙虎榜时优先挂到用户白天跑的那个批次上，
    这样他刷新页面就能看到，不用重跑一遍选股。
    """
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM scan WHERE trade_date=? AND status='done'"
            " ORDER BY id DESC LIMIT 1", (trade_date,)).fetchone()
        return dict(row) if row else None


def result_codes(scan_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT code FROM stock_result WHERE scan_id=?", (scan_id,)).fetchall()
        return {r["code"] for r in rows}


# ------------------------------------------------------------------ meta

def get_meta(k, default=None):
    with get_conn() as conn:
        row = conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return row["v"] if row else default


def set_meta(k, v):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO meta (k, v, ts) VALUES (?,?,?)"
            " ON CONFLICT(k) DO UPDATE SET v=excluded.v, ts=excluded.ts",
            (k, "" if v is None else str(v), now()))


def get_meta_many(keys):
    if not keys:
        return {}
    marks = ",".join(["?"] * len(keys))
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT k, v FROM meta WHERE k IN (%s)" % marks, list(keys)).fetchall()
    return {r["k"]: r["v"] for r in rows}


# ------------------------------------------------------------------ result

RESULT_COLS = [
    "code", "name", "chg", "lbc", "float_cap", "total_cap", "turnover",
    "auction_turnover", "open_gain", "auction_share", "auction_src",
    "seal_amt", "seal_ratio",
    "first_seal", "broken_times", "vol_ratio", "bid_ask_diff", "main_net",
    "main_pct", "bb_net", "bb_reason", "industry", "zt_count", "score",
    "tier", "detail",
]


def save_results(scan_id, rows):
    if not rows:
        return
    sql = ("INSERT INTO stock_result (scan_id, %s) VALUES (%s)"
           % (", ".join(RESULT_COLS), ", ".join(["?"] * (len(RESULT_COLS) + 1))))
    with get_conn() as conn:
        conn.executemany(sql, [[scan_id] + [r.get(c) for c in RESULT_COLS] for r in rows])


def get_results(scan_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM stock_result WHERE scan_id=? ORDER BY score DESC",
            (scan_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("detail"):
            try:
                d["detail"] = json.loads(d["detail"])
            except Exception:
                d["detail"] = {}
        out.append(d)
    return out


# ------------------------------------------------------------------ 龙虎榜

def save_billboard(scan_id, rows):
    if not rows:
        return
    sql = ("INSERT INTO billboard (scan_id, code, name, net, buy, sell, deal,"
           " reasons, industry, in_result) VALUES (?,?,?,?,?,?,?,?,?,?)")
    with get_conn() as conn:
        conn.executemany(sql, rows)


def get_billboard(scan_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM billboard WHERE scan_id=? ORDER BY net DESC",
            (scan_id,)).fetchall()
        return [dict(r) for r in rows]


def clear_board(scan_id):
    """重抓前清空该批次的龙虎榜 / 席位 / 游资，保证幂等不重复累加"""
    with get_conn() as conn:
        conn.execute("DELETE FROM billboard WHERE scan_id=?", (scan_id,))
        conn.execute("DELETE FROM seat_detail WHERE scan_id=?", (scan_id,))
        conn.execute("DELETE FROM hot_money_stat WHERE scan_id=?", (scan_id,))


def clear_hot_money(scan_id):
    """只清游资汇总，保留席位明细（改映射后重算用）"""
    with get_conn() as conn:
        conn.execute("DELETE FROM hot_money_stat WHERE scan_id=?", (scan_id,))


# ------------------------------------------------------------------ 席位与游资

SEAT_COLS = ["trade_date", "code", "name", "dept_code", "dept_name",
             "buy", "sell", "net", "side", "board", "hot_money"]


def save_seats(scan_id, trade_date, rows):
    if not rows:
        return
    sql = ("INSERT INTO seat_detail (scan_id, %s) VALUES (%s)"
           % (", ".join(SEAT_COLS), ", ".join(["?"] * (len(SEAT_COLS) + 1))))
    with get_conn() as conn:
        conn.executemany(sql, [[scan_id] + [r.get(c) for c in SEAT_COLS] for r in rows])


def get_seats(scan_id, hot_money=None, limit=400):
    sql = "SELECT * FROM seat_detail WHERE scan_id=?"
    args = [scan_id]
    if hot_money:
        sql += " AND hot_money=?"
        args.append(hot_money)
    sql += " ORDER BY (buy+sell) DESC LIMIT ?"
    args.append(limit)
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _dept_kind(name):
    """营业部席位的资金属性：游资没命中时用来兜底「归属」"""
    n = name or ""
    if "机构" in n:
        return "机构"
    if "沪股通" in n or "深股通" in n:
        return "北向"
    return ""


def get_seat_rank(scan_id):
    """按股票聚合全部营业部席位的净额，净额从大到小排序。

    - 每只股票的 net = 当日全部席位（买入前五 + 卖出前五）的净额合计
    - seats 是该股票的各营业部，按各自净额从大到小排
    - hot_money 是命中的游资（去重），kinds 是未命中游资席位的属性（机构/北向）
    """
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT code, name, dept_code, dept_name, buy, sell, net, hot_money"
            " FROM seat_detail WHERE scan_id=?", (scan_id,)).fetchall()]

    groups = {}
    for r in rows:
        code = r["code"]
        g = groups.get(code)
        if g is None:
            g = groups[code] = {
                "code": code, "name": r.get("name") or code,
                "buy": 0.0, "sell": 0.0, "net": 0.0,
                "seats": [], "hot_money": [], "kinds": [],
            }
        if r.get("name"):
            g["name"] = r["name"]
        g["buy"] += r.get("buy") or 0.0
        g["sell"] += r.get("sell") or 0.0
        g["net"] += r.get("net") or 0.0

        hm = (r.get("hot_money") or "").strip()
        kind = _dept_kind(r.get("dept_name"))
        g["seats"].append({
            "dept_name": r.get("dept_name") or "",
            "buy": r.get("buy") or 0.0,
            "sell": r.get("sell") or 0.0,
            "net": r.get("net") or 0.0,
            "hot_money": hm,
            "kind": kind,
        })
        if hm and hm not in g["hot_money"]:
            g["hot_money"].append(hm)
        if not hm and kind and kind not in g["kinds"]:
            g["kinds"].append(kind)

    out = []
    for g in groups.values():
        g["seats"].sort(key=lambda s: s["net"], reverse=True)
        g["seat_count"] = len(g["seats"])
        out.append(g)
    out.sort(key=lambda x: x["net"], reverse=True)
    return out


def scans_with_seats():
    """哪些批次已经存过席位明细，改映射后需要重算它们"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT s.id, s.trade_date FROM scan s"
            " WHERE EXISTS (SELECT 1 FROM seat_detail d WHERE d.scan_id = s.id)"
            " ORDER BY s.id").fetchall()
        return [dict(r) for r in rows]


def get_seats_raw(scan_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, trade_date, code, name, dept_code, dept_name, buy, sell, net,"
            " side, board, hot_money FROM seat_detail WHERE scan_id=?",
            (scan_id,)).fetchall()
        return [dict(r) for r in rows]


def set_seat_hot_money(pairs):
    """批量改席位归属：pairs 为 [(hot_money, seat_id)]"""
    if not pairs:
        return
    with get_conn() as conn:
        conn.executemany("UPDATE seat_detail SET hot_money=? WHERE id=?", pairs)


HM_COLS = ["trade_date", "money_name", "buy", "sell", "net",
           "dept_count", "stock_count", "stocks", "depts"]


def save_hot_money(scan_id, trade_date, rows):
    if not rows:
        return
    sql = ("INSERT INTO hot_money_stat (scan_id, %s) VALUES (%s)"
           % (", ".join(HM_COLS), ", ".join(["?"] * (len(HM_COLS) + 1))))
    data = []
    for r in rows:
        data.append([
            scan_id, trade_date, r["name"], r["buy"], r["sell"], r["net"],
            r.get("dept_count", 0), r.get("stock_count", 0),
            json.dumps(r.get("stocks") or [], ensure_ascii=False),
            json.dumps(r.get("dept_names") or [], ensure_ascii=False),
        ])
    with get_conn() as conn:
        conn.executemany(sql, data)


def get_hot_money(scan_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM hot_money_stat WHERE scan_id=? ORDER BY ABS(net) DESC",
            (scan_id,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("stocks", "depts"):
            try:
                d[k] = json.loads(d.get(k) or "[]")
            except Exception:
                d[k] = []
        out.append(d)
    return out


def list_hot_money_map(enabled_only=True):
    sql = "SELECT * FROM hot_money_map"
    if enabled_only:
        sql += " WHERE enabled=1"
    sql += " ORDER BY name, id"
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql).fetchall()]


def add_hot_money_map(name, brokers, depts, note=""):
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO hot_money_map (name, brokers, depts, note, enabled)"
            " VALUES (?,?,?,?,1)", (name, brokers, depts, note))
        return cur.lastrowid


def update_hot_money_map(mid, **kw):
    allow = {k: v for k, v in kw.items() if k in ("name", "brokers", "depts", "note", "enabled")}
    if not allow:
        return
    with get_conn() as conn:
        conn.execute("UPDATE hot_money_map SET %s WHERE id=?" % ", ".join("%s=?" % k for k in allow),
                     list(allow.values()) + [mid])


def delete_hot_money_map(mid):
    with get_conn() as conn:
        conn.execute("DELETE FROM hot_money_map WHERE id=?", (mid,))


def ensure_hot_money_map():
    """首次启动把内置的游资席位映射灌进库，之后以库为准（用户可改）"""
    try:
        import stock_screener as ss
    except Exception:
        return 0
    with get_conn() as conn:
        n = conn.execute("SELECT COUNT(*) c FROM hot_money_map").fetchone()["c"]
        if n:
            return 0
        data = [[name, brokers, depts, "内置默认，可自行校准"] for name, brokers, depts in ss.DEFAULT_HOT_MONEY]
        conn.executemany(
            "INSERT INTO hot_money_map (name, brokers, depts, note, enabled) VALUES (?,?,?,?,1)",
            data)
        return len(data)


# ------------------------------------------------------------------ 统计

def get_stats(scan_id):
    """给前端概览卡片用的聚合"""
    with get_conn() as conn:
        tiers = conn.execute(
            "SELECT tier, COUNT(*) n FROM stock_result WHERE scan_id=? GROUP BY tier",
            (scan_id,)).fetchall()
        agg = conn.execute(
            "SELECT COUNT(*) n, AVG(score) s, MAX(score) mx,"
            " SUM(CASE WHEN lbc>=2 THEN 1 ELSE 0 END) lianban,"
            " SUM(CASE WHEN main_net>0 THEN 1 ELSE 0 END) inflow"
            " FROM stock_result WHERE scan_id=?", (scan_id,)).fetchone()
        inds = conn.execute(
            "SELECT industry, COUNT(*) n FROM stock_result WHERE scan_id=?"
            " AND industry IS NOT NULL AND industry<>''"
            " GROUP BY industry ORDER BY n DESC LIMIT 8", (scan_id,)).fetchall()
    tier_map = {t["tier"]: t["n"] for t in tiers}
    return {
        "count": agg["n"] or 0,
        "avg_score": round(agg["s"], 1) if agg["s"] else 0,
        "max_score": agg["mx"] or 0,
        "lianban_count": agg["lianban"] or 0,
        "inflow_count": agg["inflow"] or 0,
        "tiers": [
            {"tier": "极高", "n": tier_map.get("极高", 0)},
            {"tier": "高", "n": tier_map.get("高", 0)},
            {"tier": "中", "n": tier_map.get("中", 0)},
            {"tier": "低", "n": tier_map.get("低", 0)},
        ],
        "industries": [{"industry": r["industry"], "n": r["n"]} for r in inds],
    }