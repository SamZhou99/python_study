PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 每次选股跑一个批次
CREATE TABLE IF NOT EXISTS scan (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date    TEXT    NOT NULL,          -- 选股日 YYYYMMDD
    window_days   TEXT,                      -- 三日窗口，逗号分隔
    params        TEXT,                      -- 本次参数 JSON
    status        TEXT    NOT NULL DEFAULT 'running',  -- running/done/failed
    stage         TEXT,                      -- 当前阶段文字
    progress      INTEGER NOT NULL DEFAULT 0,
    total         INTEGER NOT NULL DEFAULT 0,
    message       TEXT,
    pool_count    INTEGER DEFAULT 0,         -- 三日涨停并集
    cand_count    INTEGER DEFAULT 0,         -- 涨幅/市值过滤后
    final_count   INTEGER DEFAULT 0,         -- 最终入选
    bb_count      INTEGER DEFAULT 0,         -- 当日龙虎榜数量
    data_mode     TEXT    DEFAULT 'live',    -- live=实时 / hist=历史回看
    notes         TEXT,                      -- 数据口径说明与降级记录
    created_at    TEXT,
    finished_at   TEXT
);

-- 每只入选股票的完整数据
CREATE TABLE IF NOT EXISTS stock_result (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id          INTEGER NOT NULL,
    code             TEXT    NOT NULL,
    name             TEXT,
    chg              REAL,     -- 当日涨幅 %
    lbc              INTEGER,  -- 连板数
    float_cap        REAL,     -- 流通市值（元）
    total_cap        REAL,     -- 总市值（元）
    turnover         REAL,     -- 当日换手 %
    auction_turnover REAL,     -- 竞价换手 %
    open_gain        REAL,     -- 竞价涨幅 %
    auction_share    REAL,     -- 竞价额占全天成交额 %
    seal_amt         REAL,     -- 封单额（元）
    seal_ratio       REAL,     -- 封单/流通市值 %
    first_seal       TEXT,     -- 首封时间 HH:MM:SS
    broken_times     INTEGER,  -- 炸板次数
    vol_ratio        REAL,     -- 量比
    bid_ask_diff     INTEGER,  -- 委差
    main_net         REAL,     -- 主力净额（元）
    main_pct         REAL,     -- 主力净占比 %
    bb_net           REAL,     -- 龙虎榜净额（元）
    bb_reason        TEXT,     -- 上榜原因
    industry         TEXT,
    zt_count         INTEGER,  -- 三日内涨停次数
    score            INTEGER,
    tier             TEXT,     -- 极高/高/中/低
    detail           TEXT,     -- 评分明细 JSON
    FOREIGN KEY (scan_id) REFERENCES scan(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_result_scan  ON stock_result(scan_id);
CREATE INDEX IF NOT EXISTS idx_result_score ON stock_result(scan_id, score DESC);
CREATE INDEX IF NOT EXISTS idx_result_code  ON stock_result(code);

-- 当日龙虎榜全量（不只入选的），供「龙虎榜」视图单独展示
CREATE TABLE IF NOT EXISTS billboard (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id    INTEGER NOT NULL,
    code       TEXT    NOT NULL,
    name       TEXT,
    net        REAL,      -- 净额（元）
    buy        REAL,
    sell       REAL,
    deal       REAL,
    reasons    TEXT,
    industry   TEXT,
    in_result  INTEGER DEFAULT 0,   -- 是否同时出现在选股结果里
    FOREIGN KEY (scan_id) REFERENCES scan(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_bb_scan ON billboard(scan_id);

-- 龙虎榜营业部席位明细（只含当日榜，不含三日累计榜）
CREATE TABLE IF NOT EXISTS seat_detail (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id    INTEGER NOT NULL,
    trade_date TEXT,
    code       TEXT    NOT NULL,
    name       TEXT,
    dept_code  TEXT,
    dept_name  TEXT,
    buy        REAL,
    sell       REAL,
    net        REAL,
    side       TEXT,      -- buy/sell/both
    board      TEXT,      -- 上榜原因（当日榜）
    hot_money  TEXT,      -- 命中的游资名，空=未识别
    FOREIGN KEY (scan_id) REFERENCES scan(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_seat_scan ON seat_detail(scan_id);
CREATE INDEX IF NOT EXISTS idx_seat_dept ON seat_detail(scan_id, dept_code);
CREATE INDEX IF NOT EXISTS idx_seat_hm   ON seat_detail(scan_id, hot_money);

-- 游资每日汇总（按游资聚合后的买卖额）
CREATE TABLE IF NOT EXISTS hot_money_stat (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id     INTEGER NOT NULL,
    trade_date  TEXT,
    money_name  TEXT    NOT NULL,
    buy         REAL,
    sell        REAL,
    net         REAL,
    dept_count  INTEGER DEFAULT 0,
    stock_count INTEGER DEFAULT 0,
    stocks      TEXT,      -- 明细 JSON：[{code,name,buy,sell,net}]
    depts       TEXT,      -- 命中席位名 JSON
    FOREIGN KEY (scan_id) REFERENCES scan(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_hm_scan ON hot_money_stat(scan_id);
CREATE INDEX IF NOT EXISTS idx_hm_name ON hot_money_stat(money_name, trade_date);

-- 游资别名 ↔ 营业部映射（可编辑，改完下次跑立即生效）
CREATE TABLE IF NOT EXISTS hot_money_map (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL,   -- 游资名：章盟主
    brokers TEXT NOT NULL,   -- 券商关键词，逗号分隔：国泰海通,国泰君安
    depts   TEXT NOT NULL,   -- 营业部关键词，逗号分隔：长宁区江苏路
    note    TEXT,
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_hmm_name ON hot_money_map(name);

-- 运行时键值：定时任务配置与执行状态（不用另建配置文件，重启不丢）
CREATE TABLE IF NOT EXISTS meta (
    k   TEXT PRIMARY KEY,   -- 键，如 auto_bb_run_time
    v   TEXT,               -- 值，统一存字符串
    ts  TEXT                -- 最后修改时间
);