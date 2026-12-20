"""后端定时任务：收盘后自动抓当日龙虎榜 + 营业部席位 + 游资，写进 SQLite。

为什么不用 APScheduler：本项目只依赖 fastapi + uvicorn，多装一个调度库
还得在两个 Python 解释器里各装一遍。这里用 asyncio 一个 20 秒 tick 的循环，
配置和执行状态存 SQLite 的 meta 表，重启不丢、不用改配合文件。

行为：
  · 只在周一到周五、run_time（默认 18:30）到 deadline（默认 23:30）之间干活
  · 当天已经成功就不重复跑；拿到空数据（交易所还没发布）按 retry_min
    （默认 20 分钟）重试，到 deadline 就收手，第二天重新开始
  · 用户正在跑手动选股时让路，不抢接口
"""
import asyncio
import traceback
from datetime import datetime, time as dtime, timedelta

from . import db, service, wh

# 默认配置，写进 meta 表后以库为准（前端可改）
DEFAULTS = {
    "enabled": "1",
    "run_time": "18:30",
    "retry_min": "20",
    "deadline": "23:30",
}

# 日线仓库的定时采集配置（前缀不同，各行其道）
WH_DEFAULTS = {
    "enabled": "1",
    # 15:40 收盘就采，但新浪日线当天数据通常要到 17:30 之后才更新，
    # 那时拉只会拿到昨天。改成 18:00 起步，并允许失败后重试。
    "run_time": "18:00",
    # auto=平日只补新日期、周六全量重建；也可强制 rebuild / append
    "mode": "auto",
    "days": "750",
    "workers": "8",
    "retry_min": "20",       # 没拿到当天数据就隔 20 分钟再试
    "deadline": "22:30",     # 到点还拿不到就认了（多半是休市）
}

_TICK = 20          # 秒
_PREFIX = "auto_bb_"
_WHP = "wh_"

_state = {"task": None, "busy": False}


def _cfg():
    got = db.get_meta_many([_PREFIX + k for k in DEFAULTS])
    return {k: (got.get(_PREFIX + k) or dv) for k, dv in DEFAULTS.items()}


def _t(s):
    """'18:30' -> time(18,30)，写错就回落到默认"""
    try:
        h, m = str(s).split(":")
        return dtime(int(h), int(m))
    except Exception:
        return dtime(18, 30)


def _next_run(cfg=None):
    """下次执行时刻，只用于前端展示"""
    cfg = cfg or _cfg()
    if cfg["enabled"] != "1":
        return ""
    now = datetime.now()
    cand = datetime.combine(now.date(), _t(cfg["run_time"]))
    if cand <= now:
        cand += timedelta(days=1)
    while cand.weekday() >= 5:      # 周末跳过
        cand += timedelta(days=1)
    return cand.strftime("%Y-%m-%d %H:%M")


def get_state():
    cfg = _cfg()
    return {
        "enabled": cfg["enabled"] == "1",
        "run_time": cfg["run_time"],
        "retry_min": int(cfg["retry_min"] or 20),
        "deadline": cfg["deadline"],
        "next_run": _next_run(cfg),
        "last_date": db.get_meta(_PREFIX + "last_date", ""),
        "last_run": db.get_meta(_PREFIX + "last_run", ""),
        "last_status": db.get_meta(_PREFIX + "last_status", ""),
        "last_msg": db.get_meta(_PREFIX + "last_msg", ""),
        "busy": _state["busy"],
    }


def save_config(enabled=None, run_time=None, retry_min=None, deadline=None):
    for k, v in (("enabled", enabled), ("run_time", run_time),
                 ("retry_min", retry_min), ("deadline", deadline)):
        if v is not None and str(v) != "":
            db.set_meta(_PREFIX + k, v)
    return get_state()


# ------------------------------------------------------------ 日线仓库定时采集

def _wh_cfg():
    got = db.get_meta_many([_WHP + k for k in WH_DEFAULTS])
    return {k: (got.get(_WHP + k) or dv) for k, dv in WH_DEFAULTS.items()}


def _days_since(d1, d2):
    """两个 YYYY-MM-DD 相差几天，任一为空或非法返回 999"""
    try:
        a = datetime.strptime(d1, "%Y-%m-%d")
        b = datetime.strptime(d2, "%Y-%m-%d")
        return abs((b - a).days)
    except Exception:
        return 999


def wh_plan(now=None):
    """今天该用哪种采集模式，返回 (mode, 原因)。mode='skip' 表示今天不采。

    设计取舍：全量重建要把 382 万行重写一遍，6 分钟 CPU。平日没必要——
    明天只多一根 K 线，增量补上就行；除权造成的复权基准漂移是累积性的，
    一周全量修一次即可。所以平日 append、周六 rebuild。
    """
    now = now or datetime.now()
    cfg = _wh_cfg()
    force = str(cfg["mode"] or "auto").lower()
    today = now.strftime("%Y-%m-%d")

    if force in ("rebuild", "append"):
        return force, "按配置强制 %s" % force

    wd = now.weekday()                      # 0=周一 … 6=周日
    if wd <= 4:
        return "append", "平日增量（周%s）" % "一二三四五"[wd]

    # 周末：周六全量，周日只在「这周还没成功重建过」时补跑
    last_rb = db.get_meta(_WHP + "last_rebuild", "")
    if wd == 5:
        return "rebuild", "周六全量重建"
    if _days_since(last_rb, today) >= 6:
        return "rebuild", "周日补跑全量（本周尚未重建）"
    return "skip", "周日，本周已重建过"


def wh_get_state():
    cfg = _wh_cfg()
    plan_mode, plan_why = wh_plan()
    st = {
        "enabled": cfg["enabled"] == "1",
        "run_time": cfg["run_time"],
        "mode": cfg["mode"],
        "plan_mode": plan_mode,
        "plan_why": plan_why,
        "days": int(cfg["days"] or 750),
        "workers": int(cfg["workers"] or 8),
        "python": db.get_meta("wh_python", ""),
        "last_date": db.get_meta(_WHP + "last_date", ""),
        "last_rebuild": db.get_meta(_WHP + "last_rebuild", ""),
        "last_run": db.get_meta(_WHP + "last_run", ""),
        "last_status": db.get_meta(_WHP + "last_status", ""),
        "last_msg": db.get_meta(_WHP + "last_msg", ""),
    }
    st.update(wh.sync_state())
    # sync_state 里的 mode 是「正在跑的子进程用的模式」，别让它盖掉配置值
    st["proc_mode"] = st.get("mode") or ""
    st["mode"] = cfg["mode"]
    return st


def wh_save_config(enabled=None, run_time=None, mode=None, days=None,
                   workers=None, python=None):
    for k, v in (("enabled", enabled), ("run_time", run_time), ("mode", mode),
                 ("days", days), ("workers", workers)):
        if v is not None and str(v) != "":
            db.set_meta(_WHP + k, v)
    if python is not None and str(python).strip():
        db.set_meta("wh_python", str(python).strip())
    return wh_get_state()


def _wh_tick():
    """到点就拉起采集子进程；跑完后用「仓库最新日期是不是今天」判断成败

    当天行情没出来（新浪日线一般 17:30 后才更新）时会按 retry_min 重试，
    直到 deadline 才认命——多半是休市。
    """
    cfg = _wh_cfg()
    if cfg["enabled"] != "1":
        return
    now = datetime.now()
    if now.time() < _t(cfg["run_time"]):
        return
    if now.time() > dtime(23, 0):                # 太晚了就不再折腾
        return
    if wh.running():
        return

    today = now.strftime("%Y-%m-%d")
    last_date = db.get_meta(_WHP + "last_date", "")
    last_status = db.get_meta(_WHP + "last_status", "")
    last_mode = db.get_meta(_WHP + "last_mode", "")
    last_run = db.get_meta(_WHP + "last_run", "")

    # 上一次启动的进程已经结束，核对结果
    if last_status == "started" and last_date == today:
        if wh.latest_trade_date() == today:
            db.set_meta(_WHP + "last_status", "ok")
            db.set_meta(_WHP + "last_msg", "采集完成，已含 %s 数据" % today)
            return
        # 没拿到今天：还没到截止时刻就留着状态等重试，到了才定性
        retry = max(5, int(cfg["retry_min"] or 20))
        due = False
        try:
            due = (now - datetime.strptime(last_run, "%Y-%m-%d %H:%M:%S")
                   ).total_seconds() >= retry * 60
        except Exception:
            due = True
        deadline = _t(cfg["deadline"]) if cfg.get("deadline") else dtime(22, 30)

        if now.time() < deadline and due:
            db.set_meta(_WHP + "last_status", "retry")
            db.set_meta(_WHP + "last_msg",
                        "还没拿到 %s 的行情（最新 %s），%d 分钟后重试"
                        % (today, wh.latest_trade_date() or "空", retry))
            print("[scheduler] 仓库没有 %s 数据，等 %d 分钟重试" % (today, retry))
            return

        if now.time() < deadline:
            db.set_meta(_WHP + "last_status", "retry")   # 还没到下次重试点
            return

        if last_mode == "append":
            db.set_meta(_WHP + "last_status", "skip")
            db.set_meta(_WHP + "last_msg",
                        "到 %s 仍无今日行情，按休市处理，仓库最新 %s"
                        % (cfg["deadline"], wh.latest_trade_date() or "空"))
        else:
            db.set_meta(_WHP + "last_status", "error")
            db.set_meta(_WHP + "last_msg",
                        "采集结束但仓库最新日期是 %s，可能今天休市或采集中断"
                        % (wh.latest_trade_date() or "空"))
            print("[scheduler] 仓库采集结束但没拿到 %s 数据" % today)
        return

    # ok/skip 说明今天已经处理好；retry 表示还要再试一次，不能提前 return
    if last_date == today and last_status in ("ok", "skip", "error"):
        return

    plan_mode, plan_why = wh_plan(now)
    if plan_mode == "skip":
        db.set_meta(_WHP + "last_date", today)
        db.set_meta(_WHP + "last_status", "skip")
        db.set_meta(_WHP + "last_msg", plan_why)
        return

    # 仓库里已经有今天的数据（比如手动跑过），直接标成功
    if wh.latest_trade_date() == today:
        db.set_meta(_WHP + "last_date", today)
        db.set_meta(_WHP + "last_status", "ok")
        db.set_meta(_WHP + "last_msg", "仓库已包含今日数据，跳过采集")
        return

    # 已经在重试窗口里的，要等够间隔再拉，否则每 20 秒就重启一个采集进程
    if last_status == "retry" and last_date == today:
        retry = max(5, int(cfg["retry_min"] or 20))
        try:
            waited = (now - datetime.strptime(last_run, "%Y-%m-%d %H:%M:%S")).total_seconds()
        except Exception:
            waited = 10 ** 9
        if waited < retry * 60:
            return

    exe = db.get_meta("wh_python", "") or None
    ok, msg = wh.start_sync(plan_mode, int(cfg["days"]), int(cfg["workers"]), exe)
    db.set_meta(_WHP + "last_date", today)
    db.set_meta(_WHP + "last_mode", plan_mode)
    if ok and plan_mode == "rebuild":
        db.set_meta(_WHP + "last_rebuild", today)
    db.set_meta(_WHP + "last_run", now.strftime("%Y-%m-%d %H:%M:%S"))
    db.set_meta(_WHP + "last_status", "started" if ok else "error")
    db.set_meta(_WHP + "last_msg", "%s：%s" % (plan_why, msg))
    print("[scheduler] 日线仓库采集（%s）：%s" % (plan_mode, msg))


def wh_run_now(mode="", days=None, workers=None):
    """手动触发（前端按钮/接口），同步返回启动结果

    不传 mode 就按当天的计划走：平日只补新日期，周六才全量。
    这样误点一下不会白写 382 万行。
    """
    cfg = _wh_cfg()
    if not mode:
        mode, why = wh_plan()
        if mode == "skip":
            mode, why = "append", "周日已重建过，手动改为增量"
    else:
        why = "手动指定 %s" % mode

    # 增量且库里已经是今天了，没必要空跑五分钟
    today = datetime.now().strftime("%Y-%m-%d")
    if mode == "append" and wh.latest_trade_date() == today:
        return {"ok": True, "skipped": True, "mode": mode, "why": why,
                "msg": "仓库已是最新（%s），无需采集" % today}

    exe = db.get_meta("wh_python", "") or None
    ok, msg = wh.start_sync(mode, int(days or cfg["days"]),
                            int(workers or cfg["workers"]), exe)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.set_meta(_WHP + "last_date", today)
    db.set_meta(_WHP + "last_mode", mode)
    if ok and mode == "rebuild":
        db.set_meta(_WHP + "last_rebuild", today)
    db.set_meta(_WHP + "last_run", stamp)
    db.set_meta(_WHP + "last_status", "started" if ok else "error")
    db.set_meta(_WHP + "last_msg", "%s：%s" % (why, msg))
    return {"ok": ok, "msg": msg, "mode": mode, "why": why}


def run_now(trade_date="", force=False):
    """手动/定时共用的执行入口，同步阻塞（抓一轮大约几秒到二十秒）"""
    d = (trade_date or "").strip() or datetime.now().strftime("%Y%m%d")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.set_meta(_PREFIX + "last_date", d)
    db.set_meta(_PREFIX + "last_run", stamp)
    db.set_meta(_PREFIX + "last_status", "running")
    try:
        r = service.fetch_billboard(d, force=force)
        db.set_meta(_PREFIX + "last_status", "ok" if r.get("ok") else "empty")
        db.set_meta(_PREFIX + "last_msg", r.get("msg") or "")
        return r
    except Exception as e:
        traceback.print_exc()
        db.set_meta(_PREFIX + "last_status", "error")
        db.set_meta(_PREFIX + "last_msg", "%s: %s" % (type(e).__name__, e))
        raise


async def _tick():
    cfg = _cfg()
    if cfg["enabled"] != "1" or _state["busy"]:
        return

    now = datetime.now()
    if now.weekday() >= 5:
        return
    if not (_t(cfg["run_time"]) <= now.time() <= _t(cfg["deadline"])):
        return

    today = now.strftime("%Y%m%d")
    last_date = db.get_meta(_PREFIX + "last_date", "")
    last_status = db.get_meta(_PREFIX + "last_status", "")

    if last_date == today:
        if last_status == "ok":
            return
        if last_status == "running":
            return
        # 上次没拿到（未发布/出错），按 retry_min 间隔重试
        last_run = db.get_meta(_PREFIX + "last_run", "")
        try:
            gap = (now - datetime.strptime(last_run, "%Y-%m-%d %H:%M:%S")).total_seconds()
            if gap < int(cfg["retry_min"] or 20) * 60:
                return
        except Exception:
            pass

    if service.is_running():        # 让路给手动选股
        return

    _state["busy"] = True
    try:
        print("[scheduler] 开始抓取 %s 龙虎榜" % today)
        r = await asyncio.to_thread(run_now, today, False)
        print("[scheduler] 结果:", r)
    except Exception as e:
        print("[scheduler] 失败:", e)
    finally:
        _state["busy"] = False


async def _loop():
    await asyncio.sleep(5)          # 等 uvicorn 起完、库初始化完
    while True:
        try:
            await _tick()
        except Exception:
            traceback.print_exc()
        try:
            _wh_tick()              # 日线仓库采集，同步但要等子进程结束才用时很久
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(_TICK)


def start():
    if _state["task"] and not _state["task"].done():
        return
    _state["task"] = asyncio.create_task(_loop())


async def stop():
    t = _state["task"]
    if t and not t.done():
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass