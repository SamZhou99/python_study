"""选股编排服务。

复用 stock_screener.py 的抓取与评分函数（同一份数据层，不重复实现），
在这里加上：分步进度回写数据库、结果落库、全局单任务锁。
"""
import json
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import stock_screener as ss  # noqa: E402
from . import db  # noqa: E402

_lock = threading.Lock()
_state = {"scan_id": None, "thread": None}
_bb_lock = threading.Lock()


def is_running():
    with _lock:
        t = _state.get("thread")
        return bool(t and t.is_alive())


def current_scan_id():
    with _lock:
        return _state.get("scan_id")


class _Aborted(Exception):
    """批次已被外部终止（手动停止 / 服务恢复），线程应当退出。"""


def _set(scan_id, **kw):
    # 进度类更新前先确认批次还活着：被终止后线程继续跑完纯属浪费，
    # 而且会把「已手动终止」的 stage 又覆盖成正常进度。
    if "status" not in kw:
        row = db.get_scan(scan_id)
        if row and row.get("status") != "running":
            raise _Aborted()
    db.update_scan(scan_id, **kw)


def recover_zombies():
    """服务重启后把遗留的 running 批次标记为中断。

    选股跑在进程内的线程里，进程一没了，那些批次永远不会再推进；
    不清理的话前端一进来就会轮询一个永远不结束的批次，只能一直转圈。
    """
    n = 0
    for row in db.list_scans(100):
        if row.get("status") == "running":
            db.update_scan(row["id"], status="failed", stage="中断", progress=0,
                           message="服务重启，该批次已中断（已跑到：%s），请重新选股"
                                   % (row.get("stage") or "-"),
                           finished_at=db.now())
            n += 1
    return n


def recalc_hot_money(scan_id=None):
    """改了游资映射后，把已入库的批次重算一遍。

    席位明细是写入时算的 hot_money，映射变了不会自动更新；不重算的话，
    界面上看到的还是旧归属（比如把某席位从 A 游资挪到 B，历史批次仍算在 A 头上）。
    scan_id 为空时重算所有有过席位数据的批次。
    """
    mappings = db.list_hot_money_map()
    compiled = ss.compile_map(mappings)
    targets = [scan_id] if scan_id else [t["id"] for t in db.scans_with_seats()]

    out = []
    for sid in targets:
        seats = db.get_seats_raw(sid)
        if not seats:
            continue
        pairs = []
        for s in seats:
            who = ss.seat_match(s.get("dept_name"), compiled) or ""
            s["hot_money"] = who
            pairs.append((who, s["id"]))
        db.set_seat_hot_money(pairs)
        db.clear_hot_money(sid)
        hm = ss.hot_money_agg(seats, mappings)
        scan = db.get_scan(sid) or {}
        db.save_hot_money(sid, scan.get("trade_date") or "", hm)
        out.append({"scan_id": sid, "trade_date": scan.get("trade_date"),
                    "seats": len(seats), "hot_money": len(hm)})
    return {"ok": True, "count": len(out), "scans": out}


def default_params():
    return {
        "date": "",
        "min_chg": 5.0,
        "max_cap": 300.0,
        "bid_pct": 29.25,
        "bid_abs": 0.0,
        "bid_pressure": True,
    }


def fetch_billboard(trade_date="", force=False):
    """只抓龙虎榜 + 营业部席位 + 游资，不跑行情筛选（给定时任务用）。

    承载批次的选择顺序：
    1. 当天已有完成批次且还没有龙虎榜 → 直接补到那个批次上。用户白天跑过一次
       选股（那时龙虎榜还没发布），收盘后补数，刷新页面就能看到，不用重跑。
    2. 当天已有批次且已有龙虎榜 → 跳过；force=True 时清空重抓。
    3. 当天没有批次 → 新建 data_mode='auto' 的批次，只装龙虎榜。
    """
    d = (trade_date or "").strip() or time.strftime("%Y%m%d")
    if len(d) != 8 or not d.isdigit():
        raise ValueError("日期格式应为 YYYYMMDD")

    with _lock:
        t = _state.get("thread")
        if t and t.is_alive():
            raise RuntimeError("已有选股任务在运行，等它结束再抓龙虎榜")

    if not _bb_lock.acquire(blocking=False):
        raise RuntimeError("龙虎榜任务正在执行")
    try:
        bbs = ss.billboard(d)
        if not bbs:
            return {"ok": False, "date": d, "bb": 0, "seats": 0, "hot": 0,
                    "msg": "%s 龙虎榜尚未发布（通常收盘后 18:00 前后才有）" % d}

        target = db.find_scan_by_date(d)
        if target and (target.get("bb_count") or 0) > 0 and not force:
            return {"ok": True, "date": d, "scan_id": target["id"], "skipped": True,
                    "bb": target["bb_count"] or 0, "seats": 0, "hot": 0,
                    "msg": "批次 #%d 已有龙虎榜 %d 只" % (target["id"], target["bb_count"] or 0)}

        in_codes = set()
        if target:
            sid = target["id"]
            in_codes = db.result_codes(sid)
            db.clear_board(sid)
        else:
            sid = db.create_scan(d, [], {"auto_billboard": True})
            db.update_scan(sid, status="done", stage="仅龙虎榜（自动抓取）",
                           data_mode="auto", progress=100, finished_at=db.now())

        # 席位明细顺带拿到股票简称，省一轮行情请求
        seats_raw = []
        try:
            seats_raw = ss.seat_detail(d)
        except Exception as e:
            print("[fetch_billboard] seat_detail 失败:", e)
        name_map = {}
        for s in seats_raw:
            if s.get("code") and s.get("name"):
                name_map.setdefault(s["code"], s["name"])

        need = [c for c in bbs if c not in name_map]
        for i in range(0, len(need), 20):
            try:
                got = ss.quote(need[i:i + 20]) or {}
            except Exception:
                got = {}
            for c, q in got.items():
                if q.get("name"):
                    name_map[c] = q["name"]
            time.sleep(0.2)

        rows = []
        for code, b in bbs.items():
            rows.append((
                sid, code, name_map.get(code) or code,
                b.get("net") or 0, b.get("buy") or 0, b.get("sell") or 0,
                b.get("deal") or 0,
                " | ".join([r for r in (b.get("reasons") or []) if r]),
                None, 1 if code in in_codes else 0))
        db.save_billboard(sid, rows)

        n_seat = n_hot = 0
        note = None
        try:
            mappings = db.list_hot_money_map()
            compiled = ss.compile_map(mappings)
            for s in seats_raw:
                s["hot_money"] = ss.seat_match(s.get("dept_name"), compiled) or ""
            db.save_seats(sid, d, seats_raw)
            hm = ss.hot_money_agg(seats_raw, mappings)
            db.save_hot_money(sid, d, hm)
            n_seat, n_hot = len(seats_raw), len(hm)
        except Exception as e:
            note = "游资统计失败：%s" % e
            print("[fetch_billboard]", note)

        msg = "龙虎榜 %d 只 · 席位 %d 条 · 游资 %d 位" % (len(rows), n_seat, n_hot)
        # 补数时保留原批次的「入选 N 只」语义，别让 stage 只剩龙虎榜
        stage = msg
        if target and (target.get("final_count") or 0) > 0:
            stage = "完成：入选 %d 只，龙虎榜 %d 只" % (target["final_count"], len(rows))
        kw = {"status": "done", "bb_count": len(rows), "stage": stage,
              "progress": 100, "finished_at": db.now()}
        if note:
            kw["notes"] = note      # 只在游资统计真出错时写，否则保留原来的口径说明
        db.update_scan(sid, **kw)
        return {"ok": True, "date": d, "scan_id": sid, "bb": len(rows),
                "seats": n_seat, "hot": n_hot, "msg": msg}
    finally:
        _bb_lock.release()


def start_scan(params):
    """创建批次并起后台线程，立刻返回 scan_id"""
    with _lock:
        t = _state.get("thread")
        sid_old = _state.get("scan_id")

    if t and t.is_alive():
        row = db.get_scan(sid_old) if sid_old else None
        if row and row.get("status") == "running":
            raise RuntimeError("已有选股任务在运行")
        # 旧批次已被终止（手动停止），线程正在收尾，给它几秒自己退出
        t.join(3)
        if t.is_alive():
            raise RuntimeError("上一个任务正在退出，请等几秒再试")

    p = default_params()
    p.update({k: v for k, v in (params or {}).items() if v is not None})

    # 先探交易日拿准日期，再建记录
    scan_id = db.create_scan(p["date"] or "pending", [], p)
    th = threading.Thread(target=_run, args=(scan_id, p), daemon=True)
    with _lock:
        _state["scan_id"] = scan_id
        _state["thread"] = th
    th.start()
    return scan_id


def _run(scan_id, p):
    try:
        _execute(scan_id, p)
        _set(scan_id, status="done", stage="完成", progress=100,
             finished_at=db.now())
    except _Aborted:
        # 状态已经被终止方写好，这里什么都不做，线程安静退出
        pass
    except Exception as e:
        traceback.print_exc()
        try:
            _set(scan_id, status="failed", stage="失败",
                 message="%s: %s" % (type(e).__name__, e), finished_at=db.now())
        except _Aborted:
            pass
    finally:
        with _lock:
            if _state.get("scan_id") == scan_id:
                _state["scan_id"] = None


def _execute(scan_id, p):
    # ---------------- 1. 交易日 + 涨停池
    _set(scan_id, stage="探测交易日与涨停池", progress=2, total=100)
    days = ss.detect_days(p["date"], need=3)
    if not days:
        raise RuntimeError("未取到涨停池：检查网络，或该日停市")
    days.reverse()
    win = [d for d, _ in days]
    end_day = win[-1]

    ztmap, hist = {}, {}
    for d, pool in days:
        for code, v in pool.items():
            hist.setdefault(code, []).append(d)
            if code not in ztmap or v["lbc"] >= ztmap[code]["lbc"]:
                ztmap[code] = dict(v)
                ztmap[code]["zt_date"] = d    # 这条记录属于哪一天，价格不能跨日混用
    for code, v in ztmap.items():
        v["zt_history"] = hist[code]
        v["zt_in_window"] = len(hist[code])

    hist_mode = bool(p.get("date"))
    _set(scan_id, trade_date=end_day, window_days=",".join(win),
         data_mode="hist" if hist_mode else "live",
         pool_count=len(ztmap), stage="三日涨停并集 %d 只" % len(ztmap), progress=8)
    if not ztmap:
        raise RuntimeError("涨停池为空")

    # ---------------- 2. 行情
    if hist_mode:
        _set(scan_id, stage="回补 %s 日线行情" % end_day, progress=12)
        live = ss.quote(list(ztmap.keys()))       # 只取股本与名称
        ref = {c: z.get("price") for c, z in ztmap.items()
               if z.get("price") and z.get("zt_date") == end_day}
        quotes = ss.quote_hist(ztmap.keys(), end_day, live=live, ref_price=ref)
        for code, z in ztmap.items():
            if code not in quotes:
                quotes[code] = ss.quote_from_zt(z)
        for code, q in quotes.items():
            z = ztmap.get(code) or {}
            if not q.get("float_cap") and z.get("float_cap"):
                q["float_cap"] = z["float_cap"]
                q["float_shares"] = (z["float_cap"] / q["price"]) if q.get("price") else 0
            lv = live.get(code) or {}
            if not q.get("total_cap") and lv.get("total_cap"):
                q["total_cap"] = lv["total_cap"]
            if not q.get("name"):
                q["name"] = z.get("name") or lv.get("name") or ""
        n_kl = sum(1 for q in quotes.values() if not q.get("fallback"))
        _set(scan_id, stage="日线 %d 只，涨停池兜底 %d 只" % (n_kl, len(quotes) - n_kl),
             progress=20)
    else:
        _set(scan_id, stage="拉取行情快照", progress=12)
        quotes = ss.quote(list(ztmap.keys()))
        if not quotes:
            raise RuntimeError("行情接口不可用，稍后重试")
        _set(scan_id, stage="快照 %d 只" % len(quotes), progress=20)

    # ---------------- 3. 涨幅 / 市值
    cand = []
    for code, z in ztmap.items():
        q = quotes.get(code)
        if not q or q["chg"] <= p["min_chg"]:
            continue
        cap = q["float_cap"] or z.get("float_cap") or 0
        if not cap or cap / 1e8 >= p["max_cap"]:
            continue
        cand.append({"code": code, "zt": z, "q": q, "cap": cap})
    _set(scan_id, cand_count=len(cand),
         stage="涨幅 >%.1f%% 且流通市值 <%d亿：%d 只" % (p["min_chg"], p["max_cap"], len(cand)),
         progress=25)
    if not cand:
        raise RuntimeError("无候选，放宽涨幅或市值条件后重试")

    # ---------------- 4. 竞价数据
    # 历史与实时分开缓存：实时缓存里存的是「跑的当天」的分时，混用就是错位
    akey = end_day + ("_auction_hist" if hist_mode else "_auction")
    cache = ss.load_cache(akey)
    todo = [c for c in cand if c["code"] not in cache]
    _set(scan_id, stage="抓竞价数据（缓存命中 %d，待抓 %d）"
         % (len(cand) - len(todo), len(todo)), progress=28, total=len(todo))
    for i, c in enumerate(todo, 1):
        if hist_mode:
            cache[c["code"]] = ss.auction_hist(c["code"], end_day, c["q"].get("open") or 0)
        else:
            cache[c["code"]] = ss.auction(c["code"])
        if i % 5 == 0 or i == len(todo):
            ss.save_cache(akey, cache)
            _set(scan_id,
                 progress=28 + int(42 * i / max(len(todo), 1)),
                 stage="抓竞价数据 %d/%d" % (i, len(todo)))
        time.sleep(0.35 if not hist_mode else 0.5)
    ss.save_cache(akey, cache)
    for c in cand:
        c["a"] = cache.get(c["code"])
    ok = [c for c in cand if c.get("a")]

    # 东财限流通常是短时的，覆盖率不够就等一个冷却周期补抓一轮
    if hist_mode and len(ok) < len(cand) * 0.8:
        miss = [c for c in cand if not c.get("a")]
        _set(scan_id, stage="竞价覆盖率偏低，等待补抓 %d 只" % len(miss), progress=60)
        time.sleep(ss.EM_COOLDOWN_SEC + 5)
        ss._EM_COOLDOWN[0] = 0
        for i, c in enumerate(miss, 1):
            r = ss.auction_hist(c["code"], end_day, c["q"].get("open") or 0)
            if r:
                cache[c["code"]] = r
                c["a"] = r
            if i % 10 == 0 or i == len(miss):
                ss.save_cache(akey, cache)
                _set(scan_id, stage="补抓竞价 %d/%d" % (i, len(miss)), progress=64)
            time.sleep(0.6)
        ss.save_cache(akey, cache)
        ok = [c for c in cand if c.get("a")]

    notes_degrade = ""
    if not ok:
        if not hist_mode:
            raise RuntimeError("分时接口不可用（限流时等几分钟再跑，已抓到的会缓存）")
        notes_degrade = "竞价数据不可用，已跳过竞价换手与委卖筛选"
    elif len(ok) < len(cand) * 0.5:
        notes_degrade = "竞价覆盖率仅 %.0f%%，已跳过竞价筛选" % (len(ok) * 100.0 / len(cand))

    if notes_degrade:
        for c in cand:
            if not c.get("a"):
                c["a"] = {"auction_turnover": None, "open_gain": None}
        ok = list(cand)

    for c in ok:
        a, q = c["a"], c["q"]
        fs = q["float_shares"] or 0
        sh = a.get("auction_shares") or 0
        a["auction_turnover"] = (sh / fs * 100) if (sh and fs) else None
        pre = q["pre_close"] or 0
        a["open_gain"] = ((a["open"] / pre - 1) * 100) if (a.get("open") and pre) else None

    # ---------------- 5. 竞价换手分位 + 委卖代理
    if notes_degrade:
        keep = list(ok)
        mode = "已跳过（%s）" % notes_degrade
    else:
        vals = sorted([c["a"]["auction_turnover"] for c in ok
                       if c["a"]["auction_turnover"] is not None])
        if p["bid_abs"] > 0:
            thr = p["bid_abs"]
            keep = [c for c in ok if (c["a"]["auction_turnover"] or 0) > thr]
            mode = "绝对阈值 %.4f%%" % thr
        else:
            thr = ss.pct_rank(vals, p["bid_pct"]) or 0
            keep = [c for c in ok if (c["a"]["auction_turnover"] or 0) > thr]
            mode = "%.2f%% 分位 = %.4f%%" % (p["bid_pct"], thr)

        if p["bid_pressure"]:
            # 0.01 容差：一字板的竞价涨幅与当日涨幅本就相等，不该算委卖>委买
            keep = [c for c in keep
                    if c["a"].get("open_gain") is not None
                    and c["a"]["open_gain"] < c["q"]["chg"] - 0.01]

    _set(scan_id, stage="竞价换手（%s）：%d 只" % (mode, len(keep)), progress=72)

    # ---------------- 6. 龙虎榜 + 资金流 + 评分
    _set(scan_id, stage="拉取龙虎榜", progress=76)
    bbs = ss.billboard(end_day)

    # 资金流接口只有当日快照，历史日期宁可留空走中性分，也不能拿今天的冒充
    if hist_mode:
        for c in keep:
            c["q"]["mf"] = None
    else:
        mfc = ss.load_cache(end_day + "_mf")
        miss = [c for c in keep if c["code"] not in mfc]
        if miss:
            # 串行 47 只太慢（单只含重试最坏 30s），改成 6 路并发，进度按完成数走
            def _fetch(c):
                try:
                    return c["code"], ss.money_flow(c["code"])
                except Exception:
                    return c["code"], None

            step = 6
            for base in range(0, len(miss), step):
                chunk = miss[base:base + step]
                with ThreadPoolExecutor(max_workers=step) as ex:
                    for code, mf in ex.map(_fetch, chunk):
                        mfc[code] = mf
                got = min(base + step, len(miss))
                ss.save_cache(end_day + "_mf", mfc)
                _set(scan_id, progress=78 + int(14 * got / len(miss)),
                     stage="资金流 %d/%d" % (got, len(miss)))
        ss.save_cache(end_day + "_mf", mfc)
        for c in keep:
            c["q"]["mf"] = mfc.get(c["code"])

    ind_cnt = {}
    for z in ztmap.values():
        ind = z.get("industry") or ""
        if ind:
            ind_cnt[ind] = ind_cnt.get(ind, 0) + 1

    rows = []
    for c in keep:
        z, q, a = c["zt"], c["q"], c["a"]
        bb = bbs.get(c["code"])
        total, detail = ss.score_monster(q, z, bb, c["cap"],
                                         ind_cnt.get(z.get("industry") or "", 0))
        if z.get("lbc", 1) >= 5:
            total = min(100, total + 4)
        mf = q.get("mf") or {}
        fbt = str(z.get("fbt", 0)).zfill(6)
        fc = z.get("float_cap") or 0
        rows.append({
            "code": c["code"],
            "name": z.get("name") or q.get("name"),
            "chg": q["chg"],
            "lbc": z.get("lbc", 1),
            "float_cap": c["cap"],
            "total_cap": q.get("total_cap"),
            "turnover": round(z.get("turnover", 0) or 0, 2),
            "auction_turnover": round(a["auction_turnover"], 4)
            if a.get("auction_turnover") is not None else None,
            "open_gain": round(a["open_gain"], 2) if a.get("open_gain") is not None else None,
            "auction_share": round(a["auction_share"], 2)
            if a.get("auction_share") is not None else None,
            "auction_src": a.get("src") or ("live" if a.get("auction_shares") else None),
            "seal_amt": z.get("fund", 0) or 0,
            "seal_ratio": round((z.get("fund", 0) / fc * 100) if fc else 0, 2),
            "first_seal": "%s:%s:%s" % (fbt[:2], fbt[2:4], fbt[4:]),
            "broken_times": z.get("zbc", 0),
            "vol_ratio": q.get("vol_ratio"),
            "bid_ask_diff": int(q.get("bid_ask_diff") or 0),
            "main_net": mf.get("main_net"),
            "main_pct": mf.get("main_pct"),
            "bb_net": bb["net"] if bb else None,
            "bb_reason": " | ".join(bb["reasons"]) if bb else None,
            "industry": z.get("industry", ""),
            "zt_count": z.get("zt_in_window", 1),
            "score": total,
            "tier": ss.tier(total),
            "detail": json.dumps(detail, ensure_ascii=False),
        })

    rows.sort(key=lambda r: r["score"], reverse=True)
    db.save_results(scan_id, rows)

    # 龙虎榜全量（含未入选的）
    in_codes = {r["code"] for r in rows}
    bb_rows = []
    for code, b in bbs.items():
        bb_rows.append((
            scan_id, code, None, b["net"], b["buy"], b["sell"], b["deal"],
            " | ".join(b["reasons"]), None, 1 if code in in_codes else 0))
    # 补名称与行业（涨停池外的票要从行情里补）
    need = [r[1] for r in bb_rows if not r[2]]
    extra = {}
    for i in range(0, len(need), 20):
        chunk = need[i:i + 20]
        got = {}
        try:
            got = ss.quote(chunk) or {}
        except Exception:
            got = {}
        extra.update(got)
        miss2 = [c for c in chunk if c not in got]
        if miss2:
            time.sleep(1.2)
            try:
                extra.update(ss.quote(miss2) or {})
            except Exception:
                pass
        time.sleep(0.25)
    fix = []
    for r in bb_rows:
        code = r[1]
        z = ztmap.get(code) or {}
        nm = z.get("name") or (quotes.get(code) or {}).get("name") \
            or (extra.get(code) or {}).get("name") or code
        ind = z.get("industry") or (extra.get(code) or {}).get("industry")
        item = list(r)
        item[2] = nm
        item[8] = ind
        fix.append(tuple(item))
    db.save_billboard(scan_id, fix)

    notes = []

    # ---------------- 游资席位统计
    try:
        _set(scan_id, stage="统计游资席位", progress=94)
        seats_raw = ss.seat_detail(end_day)
        mappings = db.list_hot_money_map()
        compiled = ss.compile_map(mappings)
        for s in seats_raw:
            s["hot_money"] = ss.seat_match(s.get("dept_name"), compiled) or ""
        db.save_seats(scan_id, end_day, seats_raw)
        hm = ss.hot_money_agg(seats_raw, mappings)
        db.save_hot_money(scan_id, end_day, hm)
    except Exception as e:
        notes.append("游资席位统计失败：%s" % e)

    if hist_mode:
        notes.append("历史回看 %s：行情用日线回补，竞价回溯分时，资金流不可得（评分按中性 4 分计）" % end_day)
        srcs = {c["a"].get("src") for c in keep if c.get("a")}
        if "sina_5m" in srcs:
            notes.append("部分竞价数据来自新浪 5 分钟 K 线（含开盘前 5 分钟，量偏大），非精确竞价量")
    if notes_degrade:
        notes.append(notes_degrade)

    _set(scan_id, final_count=len(rows), bb_count=len(bbs),
         notes="；".join(notes) if notes else None,
         stage="完成：入选 %d 只，龙虎榜 %d 只" % (len(rows), len(bbs)), progress=100)