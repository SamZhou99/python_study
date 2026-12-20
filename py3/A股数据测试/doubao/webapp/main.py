"""FastAPI 入口。

启动：
    uvicorn webapp.main:app --reload --port 8000
文档：
    http://127.0.0.1:8000/docs
"""
import asyncio
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import stock_screener as ss

from . import db, scheduler, service, wh

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST_DIR = os.path.join(BASE_DIR, "frontend", "dist")

app = FastAPI(title="复盘选股工具", version="1.0.0",
              description="三日涨停 + 竞价换手 + 封单 + 资金流 的妖股概率选股工具")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _startup():
    db.init_db()
    n = service.recover_zombies()
    if n:
        print("[startup] 已把 %d 个中断的批次标记为失败" % n, flush=True)
    scheduler.start()


@app.on_event("shutdown")
async def _shutdown():
    await scheduler.stop()


# ------------------------------------------------------------------ 模型

class ScanParams(BaseModel):
    date: str = Field("", description="选股日 YYYYMMDD，留空取最近已收盘交易日")
    min_chg: float = Field(5.0, description="当日最小涨幅%")
    max_cap: float = Field(300.0, description="流通市值上限（亿）")
    bid_pct: float = Field(29.25, description="竞价换手率分位阈值%")
    bid_abs: float = Field(0.0, description="竞价换手率绝对阈值%，>0 覆盖分位模式")
    bid_pressure: bool = Field(True, description="是否启用竞价委卖>委买代理过滤")


# ------------------------------------------------------------------ 基础

@app.get("/api/health")
def health():
    return {"ok": True, "running": service.is_running(),
            "current_scan": service.current_scan_id()}


@app.get("/api/params/default")
def params_default():
    return service.default_params()


# ------------------------------------------------------------------ 选股

@app.post("/api/scan")
def create_scan(p: Optional[ScanParams] = None):
    try:
        scan_id = service.start_scan(p.model_dump() if p else {})
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"scan_id": scan_id}


@app.get("/api/scan/{scan_id}")
def scan_status(scan_id: int):
    row = db.get_scan(scan_id)
    if not row:
        raise HTTPException(404, "批次不存在")
    return row


@app.get("/api/scans")
def scans(limit: int = 30):
    return db.list_scans(limit)


@app.delete("/api/scan/{scan_id}")
def remove_scan(scan_id: int):
    db.delete_scan(scan_id)
    return {"ok": True}


@app.post("/api/scan/{scan_id}/abort")
def abort_scan(scan_id: int):
    """把卡住的批次标记为失败，让前端停止轮询。

    只改数据库状态，不强杀线程——线程在下一处进度回写时就会发现批次已结束，
    随后自行退出；正在跑的批次也能用，等于「我不等了」。
    """
    row = db.get_scan(scan_id)
    if not row:
        raise HTTPException(404, "批次不存在")
    if row.get("status") != "running":
        return {"ok": True, "status": row.get("status")}
    db.update_scan(scan_id, status="failed", stage="已手动终止",
                   message="用户手动终止（已跑到：%s）" % (row.get("stage") or "-"),
                   finished_at=db.now())
    return {"ok": True, "status": "failed"}


# ------------------------------------------------------------------ 结果

@app.get("/api/scan/{scan_id}/results")
def results(scan_id: int):
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    return db.get_results(scan_id)


@app.get("/api/scan/{scan_id}/billboard")
def billboard(scan_id: int):
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    return db.get_billboard(scan_id)


@app.get("/api/scan/{scan_id}/stats")
def stats(scan_id: int):
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    return db.get_stats(scan_id)


@app.get("/api/scan/{scan_id}/ladder")
def ladder(scan_id: int):
    """连板梯队：按连板数分组"""
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    rows = db.get_results(scan_id)
    groups = {}
    for r in rows:
        groups.setdefault(r["lbc"] or 1, []).append(r)
    return [{"lbc": k, "stocks": groups[k]} for k in sorted(groups, reverse=True)]


# ------------------------------------------------------------------ 游资席位

@app.get("/api/scan/{scan_id}/hotmoney")
def hot_money(scan_id: int):
    """按游资聚合的当日买入卖出"""
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    return db.get_hot_money(scan_id)


@app.get("/api/scan/{scan_id}/seats")
def seats(scan_id: int, hot_money: str = "", limit: int = 1000):
    """营业部席位明细，可按游资名过滤"""
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    return db.get_seats(scan_id, hot_money or None, max(20, min(limit, 2000)))


@app.get("/api/scan/{scan_id}/seat-rank")
def seat_rank(scan_id: int):
    """按股票聚合营业部席位净额，从大到小（游资动向页的「股票净额排行」）"""
    if not db.get_scan(scan_id):
        raise HTTPException(404, "批次不存在")
    return db.get_seat_rank(scan_id)


class HotMoneyMapIn(BaseModel):
    name: str = Field(..., description="游资名，如 章盟主")
    brokers: str = Field(..., description="券商关键词，逗号分隔，如 国泰海通,国泰君安")
    depts: str = Field(..., description="营业部关键词，逗号分隔，如 长宁区江苏路")
    note: str = ""
    enabled: int = 1


@app.get("/api/hotmoney/map")
def hot_money_map():
    return db.list_hot_money_map(enabled_only=False)


@app.post("/api/hotmoney/map")
def add_hot_money_map(p: HotMoneyMapIn):
    mid = db.add_hot_money_map(p.name.strip(), p.brokers.strip(), p.depts.strip(), p.note)
    return {"id": mid, "ok": True}


@app.put("/api/hotmoney/map/{mid}")
def put_hot_money_map(mid: int, p: HotMoneyMapIn):
    db.update_hot_money_map(mid, name=p.name.strip(), brokers=p.brokers.strip(),
                            depts=p.depts.strip(), note=p.note, enabled=p.enabled)
    return {"ok": True}


@app.delete("/api/hotmoney/map/{mid}")
def del_hot_money_map(mid: int):
    db.delete_hot_money_map(mid)
    return {"ok": True}


@app.post("/api/hotmoney/recalc")
def recalc_hot_money(scan_id: int = 0):
    """映射改完重算已入库批次（scan_id 留空=全部）；抓数据不需要重跑"""
    try:
        return service.recalc_hot_money(scan_id or None)
    except Exception as e:
        raise HTTPException(500, "重算失败：%s" % e)


# ------------------------------------------------------------------ 定时抓龙虎榜

class SchedulerIn(BaseModel):
    enabled: Optional[bool] = Field(None, description="是否启用自动抓取")
    run_time: Optional[str] = Field(None, description="每天几点抓，HH:MM")
    retry_min: Optional[int] = Field(None, description="没抓到数据时的重试间隔（分钟）")
    deadline: Optional[str] = Field(None, description="放弃重试的时刻，HH:MM")


@app.get("/api/scheduler")
def scheduler_state():
    return scheduler.get_state()


@app.post("/api/scheduler/config")
def scheduler_config(p: SchedulerIn):
    return scheduler.save_config(
        enabled=None if p.enabled is None else ("1" if p.enabled else "0"),
        run_time=p.run_time, retry_min=p.retry_min, deadline=p.deadline)


@app.post("/api/scheduler/run")
async def scheduler_run(date: str = "", force: bool = False):
    """立即抓一次当日龙虎榜（前端「立即抓取」按钮）"""
    try:
        return await asyncio.to_thread(scheduler.run_now, date, force)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ K 线

_KLINE_CACHE = {}
_KLINE_LOCK = threading.Lock()
_KLINE_TTL = 180


@app.get("/api/kline/{code}")
def kline(code: str, days: int = 120):
    """日线序列，供前端蜡烛图使用。

    优先读本地数据仓库（前复权 + 换手率，不走网络，毫秒级）；
    仓库里没有这只票时，回落到新浪（不复权）→ 腾讯（前复权）的在线接口。
    在线结果内存缓存 3 分钟，仓库命中则不需要缓存。
    """
    code = (code or "").strip().lower()
    if not (code.isdigit() and len(code) == 6):
        raise HTTPException(400, "股票代码必须是 6 位数字")

    days = max(20, min(int(days or 120), 400))
    now = time.time()

    # 1) 本地数据仓库
    try:
        if wh.has_code(code):
            rows = wh.daily(code, days)
            if rows:
                bars = []
                for r in rows:
                    try:
                        ts = int(datetime.strptime(r["trade_date"], "%Y-%m-%d").timestamp() * 1000)
                    except ValueError:
                        continue
                    bars.append({
                        "timestamp": ts,
                        "open": r["open"], "high": r["high"],
                        "low": r["low"], "close": r["close"],
                        "volume": r["volume"] or 0,
                        "turnover": r["turnover"] or 0,
                        "amount": r["amount"] or 0,
                        "day": r["trade_date"].replace("-", ""),
                    })
                if bars:
                    return {"code": code, "source": "warehouse", "bars": bars}
    except Exception:
        pass    # 仓库有问题不能让看图整体挂掉，继续走在线源

    with _KLINE_LOCK:
        hit = _KLINE_CACHE.get(code)
        if hit and now - hit[0] < _KLINE_TTL and len(hit[1]) >= days:
            return {"code": code, "source": "cache", "bars": hit[1][-days:]}

    rows = ss.kline_sina(code, "", datalen=days + 20)
    src = "sina"
    if not rows:
        rows = ss.kline_qq(code, datetime.now().strftime("%Y%m%d"), int(days * 1.8))
        src = "qq"
    if not rows:
        raise HTTPException(502, "日线数据源暂时不可用，稍后重试")

    bars = []
    for ds in sorted(rows):
        r = rows[ds] or {}
        o, c, h, l = r.get("open"), r.get("close"), r.get("high"), r.get("low")
        if not (o and c and h and l):
            continue
        try:
            ts = int(datetime.strptime(ds, "%Y%m%d").timestamp() * 1000)
        except ValueError:
            continue
        bars.append({
            "timestamp": ts,
            "open": o, "high": h, "low": l, "close": c,
            "volume": r.get("vol") or 0,
            "turnover": 0,
            "day": ds,
        })

    if not bars:
        raise HTTPException(502, "该股票暂无日线数据")

    with _KLINE_LOCK:
        if len(_KLINE_CACHE) > 600:
            _KLINE_CACHE.clear()
        _KLINE_CACHE[code] = (now, bars)

    return {"code": code, "source": src, "bars": bars[-days:]}


# ------------------------------------------------------------------ 分时

_MIN_CACHE = {}
_MIN_LOCK = threading.Lock()
_MIN_TTL = 60   # 盘中分时 1 分钟就变，缓存短一点
# 东财分时失败后静默一段时间，别每只票都白等它超时
_MIN_EM_COOLDOWN = [0.0]
MIN_EM_COOLDOWN_SEC = 120


@app.get("/api/minute/{code}")
def minute(code: str, days: int = 1):
    """当日分时（1 分钟 OHLC + 均价），供分时走势图使用。

    数据源：东财 trends2 优先（有均价和昨收），失败立刻退腾讯分时。
    东财这个接口会做 IP 级限流，连拉几次就断连几十分钟，所以备用源是必需的。
    注意成交量单位是「手」，不是股。
    """
    code = (code or "").strip().lower()
    if not (code.isdigit() and len(code) == 6):
        raise HTTPException(400, "股票代码必须是 6 位数字")

    days = 1 if int(days or 1) <= 1 else 5
    key = "%s_%d" % (code, days)
    now = time.time()

    with _MIN_LOCK:
        hit = _MIN_CACHE.get(key)
        if hit and now - hit[0] < _MIN_TTL:
            return hit[1]

    d = None
    src = "em"
    err_em = ""
    # 北交所（4/8/920 开头）东财 trends2 取不到，直接走腾讯分时；
    # 也别让它把东财的限流冷却（_MIN_EM_COOLDOWN）给触发掉，那会连累沪深票
    is_bj = code.startswith(("4", "8", "920"))
    if not is_bj and now >= _MIN_EM_COOLDOWN[0]:
        try:
            d = ss.minute_em(code, days)
        except Exception as e:
            err_em = str(e)[:120]
            _MIN_EM_COOLDOWN[0] = time.time() + MIN_EM_COOLDOWN_SEC
            d = None

    if (not d or not d.get("bars")):
        try:
            d = ss.minute_qq(code)
            src = "qq"
        except Exception as e:
            raise HTTPException(
                502, "分时数据源都不可用：东财 %s；腾讯 %s" % (err_em or "跳过", str(e)[:80]))

    if not d.get("bars"):
        raise HTTPException(502, "该股票暂无分时数据（可能停牌或代码有误）")

    resp = {"code": code, "source": src, "unit": "手", "note": err_em, **d}
    with _MIN_LOCK:
        if len(_MIN_CACHE) > 400:
            _MIN_CACHE.clear()
        _MIN_CACHE[key] = (now, resp)
    return resp


# ------------------------------------------------------------------ 数据仓库

@app.get("/api/warehouse/status")
def warehouse_status():
    """仓库概况 + 采集进程状态"""
    st = wh.status()
    st.update(wh.sync_state())
    return st


@app.get("/api/warehouse/daily/{code}")
def warehouse_daily(code: str, days: int = 250):
    """直接从仓库读某只股票的日线（带换手率、成交额）"""
    code = (code or "").strip().lower()
    if not (code.isdigit() and len(code) == 6):
        raise HTTPException(400, "股票代码必须是 6 位数字")
    rows = wh.daily(code, max(20, min(int(days or 250), 1500)))
    if not rows:
        raise HTTPException(404, "仓库里没有这只股票，可能还没建仓或已退市")
    return {"code": code, "count": len(rows), "bars": rows}


@app.post("/api/warehouse/sync")
def warehouse_sync(mode: str = "rebuild", days: int = 750, workers: int = 8,
                   python: str = ""):
    """后台起一个采集子进程。

    采集要 import pandas/akshare，所以放在独立进程里跑，Web 进程不背这个依赖。
    两个模式：rebuild=全量重建（前复权口径一致，8-10 分钟）；
             append=只补新日期（2-3 分钟，除权股票拼接处可能有跳空）。
    python 不传就用当前服务解释器；服务解释器没装 akshare 时，传一个装好依赖的。
    """
    exe = (python or "").strip() or db.get_meta("wh_python", "") or None
    ok, msg = wh.start_sync(mode, days, workers, exe)
    if not ok:
        raise HTTPException(409 if "在跑" in msg else 500, msg)
    return {"ok": True, "mode": mode, "days": days, "msg": msg}


@app.get("/api/warehouse/log")
def warehouse_log(lines: int = 40):
    """采集日志尾部，前端轮询用"""
    return {"lines": wh.log_tail(lines)}


@app.get("/api/warehouse/config")
def warehouse_config():
    """定时采集配置（几点跑、全量还是增量、用哪个解释器）"""
    return scheduler.wh_get_state()


@app.post("/api/warehouse/config")
def warehouse_config_set(enabled: Optional[int] = None, run_time: str = "",
                         mode: str = "", days: Optional[int] = None,
                         workers: Optional[int] = None, python: str = ""):
    st = scheduler.wh_save_config(
        enabled=None if enabled is None else str(enabled),
        run_time=run_time or None,
        mode=mode or None,
        days=days,
        workers=workers,
        python=python or None,
    )
    return st


@app.post("/api/warehouse/run")
def warehouse_run(mode: str = "", days: Optional[int] = None,
                  workers: Optional[int] = None):
    """手动立刻采一次（等价于定时任务到点）"""
    r = scheduler.wh_run_now(mode, days, workers)
    if not r.get("ok"):
        raise HTTPException(409 if "在跑" in (r.get("msg") or "") else 500, r.get("msg"))
    return r


# ------------------------------------------------------------------ 最近一次

@app.get("/api/latest")
def latest():
    """前端首屏用：拿最近一次成功的批次及其全部数据"""
    s = db.latest_done_scan()
    if not s:
        return {"scan": None}
    sid = s["id"]
    return {
        "scan": s,
        "stats": db.get_stats(sid),
        "results": db.get_results(sid),
        "billboard": db.get_billboard(sid),
    }


# ------------------------------------------------------------------ 前端静态文件

if os.path.isdir(DIST_DIR):
    app.mount("/assets", StaticFiles(directory=os.path.join(DIST_DIR, "assets")), name="assets")

    @app.get("/")
    def index():
        return FileResponse(os.path.join(DIST_DIR, "index.html"))