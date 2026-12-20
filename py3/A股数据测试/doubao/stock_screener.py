#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A股妖股概率选股工具
====================

数据源（全部公开免费，纯标准库，无需 token）
  · 行情快照  腾讯 qt.gtimg.cn       批量 60 只/次
  · 集合竞价  腾讯 web.ifzq.gtimg.cn 分时首分钟 = 竞价撮合
  · 涨停池    东方财富 push2ex        含连板/封单/首封/炸板/行业
  · 龙虎榜    东方财富 datacenter-web  含买卖额/净额/上榜原因

筛选链路
  1. 最近 3 个交易日出现过涨停          涨停池并集
  2. 流通市值 < 300 亿
  3. 当日涨跌幅 > 5%
  4. 竞价换手率 > 29.25% 分位（可切绝对阈值）
  5. 集合竞价委卖 > 委买（盘后为代理口径）
  6. 0-100 妖股概率评分 + 龙虎榜 + 资金 + 连板

用法
  python stock_screener.py
  python stock_screener.py --date 20261205
  python stock_screener.py --bid-turnover-abs 1.2      # 绝对阈值替代分位
  python stock_screener.py --no-bid-pressure           # 不启用竞价卖压过滤
  python stock_screener.py --max-cap 100 --min-chg 7   # 更严格

输出
  终端表格 + 同目录 CSV（UTF-8-BOM，Excel 直接打开不乱码）
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
UT = "7eea3edcaed734bea9cbfc24409ed989"
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

_LAST = [0.0]
MIN_INTERVAL = 0.15

# 东财分时接口的 IP 级限流冷却（失败一次就静默一段时间，避免整批空转）
_EM_COOLDOWN = [0.0]
EM_COOLDOWN_SEC = 45


# ---------------------------------------------------------------- 网络

def _throttle():
    gap = time.time() - _LAST[0]
    if gap < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - gap)
    _LAST[0] = time.time()


def http_text(url, enc="utf-8", timeout=12, retry=3, headers=None):
    last = None
    hdr = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://gu.qq.com/",
    }
    if headers:
        hdr.update(headers)
    for i in range(retry):
        _throttle()
        try:
            req = urllib.request.Request(url, headers=hdr)
            return urllib.request.urlopen(req, timeout=timeout).read().decode(enc, "ignore")
        except Exception as e:
            last = e
            time.sleep(0.8 * (2 ** i))
    raise last


def http_json(url, enc="utf-8", timeout=12, retry=3, headers=None):
    return json.loads(http_text(url, enc, timeout, retry, headers).lstrip("\ufeff"))


def qcode(code):
    """腾讯代码：sh/sz/bj 前缀

    920xxx 是北交所新号段，必须归 bj；沪市 B 股 900xxx 仍是 sh。
    110/111/113/118 是沪市可转债，不能因为以 1 开头就当深市。
    """
    code = str(code).strip().lower()
    if code.startswith(("sh", "sz", "bj")):
        return code
    if code.startswith(("6", "900", "110", "111", "113", "118")):
        return "sh" + code
    if code.startswith(("4", "8", "920")):
        return "bj" + code
    return "sz" + code


def secid(code):
    """东方财富 secid：沪市 1.，深市/北交所 0.

    沪市 B 股 900xxx 才是 1.，北交所 920xxx 归 0.；
    沪市可转债（110/111/113/118 开头）也在沪市，1 开头不代表深市，
    以前一律按 0. 处理，这类代码的行情/分时全部取不到数据。
    """
    code = str(code).strip()
    if code.startswith(("6", "900", "110", "111", "113", "118")):
        return "1." + code
    return "0." + code


def money_flow(code):
    """主力资金净流入：新浪为主，东财兜底（都失败返回 None 不影响主流程）

    新浪口径：r0=超大单 r1=大单 r2=中单 r3=小单，各含 _in/_out。
    主力净额 = 超大单净 + 大单净；成交额 = r0+r1+r2+r3 四项总额之和。
    """
    qc = qcode(code)
    try:
        d = http_json(
            "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php"
            "/MoneyFlow.ssi_ssfx_flzjtj?daima=%s" % qc,
            enc="gb18030", retry=2, timeout=10,
            headers={"Referer": "https://finance.sina.com.cn/"})
        if d and d.get("r0_in") not in (None, ""):
            r0 = _f(d.get("r0_in")) - _f(d.get("r0_out"))
            r1 = _f(d.get("r1_in")) - _f(d.get("r1_out"))
            r2 = _f(d.get("r2_in")) - _f(d.get("r2_out"))
            r3 = _f(d.get("r3_in")) - _f(d.get("r3_out"))
            total = sum(_f(d.get(k)) for k in ("r0", "r1", "r2", "r3"))
            main = r0 + r1
            return {
                "main_net": main,
                "main_pct": round(main / total * 100, 2) if total else None,
                "super_net": r0,
                "big_net": r1,
                "mid_net": r2,
                "small_net": r3,
                "src": "sina",
            }
    except Exception:
        pass

    try:
        d = http_json("https://push2.eastmoney.com/api/qt/stock/get?secid=%s"
                      "&fields=f62,f184,f66,f72,f78,f84" % secid(code), retry=1, timeout=10)
        data = d.get("data") or {}
        if data.get("f62") is not None:
            return {
                "main_net": data["f62"],
                "main_pct": data.get("f184"),
                "super_net": data.get("f66"),
                "big_net": data.get("f72"),
                "mid_net": data.get("f78"),
                "small_net": data.get("f84"),
                "src": "eastmoney",
            }
    except Exception:
        pass
    return None


def pct_rank(values, p):
    if not values:
        return None
    k = (len(values) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- 行情快照

def quote(codes):
    """腾讯批量行情。返回 {code6: {...}}

    实测字段索引（88 个字段的模板，已逐字段核对）：
      3=现价 4=昨收 5=今开 6=成交量(手) 7=外盘 8=内盘
      9~18=买五档(价,量) 19~28=卖五档(价,量) 30=时间戳
      31=涨跌额 32=涨跌幅% 33=最高 34=最低
      36=成交量(手) 37=成交额(万元) 38=换手率% 39=市盈率TTM
      43=振幅% 44=流通市值(亿) 45=总市值(亿) 46=市净率
      47=涨停价 48=跌停价 49=量比 50=委差 51=均价
    """
    out = {}
    codes = list(codes)
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        url = "http://qt.gtimg.cn/q=" + ",".join(qcode(c) for c in batch)
        try:
            txt = http_text(url, enc="gb18030", retry=3)
        except Exception:
            continue
        for line in txt.split(";"):
            if '"' not in line:
                continue
            f = line.split('"')[1].split("~")
            if len(f) < 52 or not f[3]:
                continue
            code = f[2]
            price = _f(f[3])
            float_cap_yi = _f(f[44])              # 流通市值（亿）
            total_cap_yi = _f(f[45])              # 总市值（亿）
            float_shares = (float_cap_yi * 1e8 / price) if price else 0
            out[code] = {
                "name": f[1], "price": price, "pre_close": _f(f[4]),
                "open": _f(f[5]), "volume": _f(f[6]),
                "out_vol": _f(f[7]), "in_vol": _f(f[8]),
                "chg": _f(f[32]), "high": _f(f[33]), "low": _f(f[34]),
                "amount": _f(f[37]) * 1e4,        # 万元 -> 元
                "turnover": _f(f[38]),
                "amplitude": _f(f[43]),
                "float_cap": float_cap_yi * 1e8,
                "total_cap": total_cap_yi * 1e8,
                "limit_up": _f(f[47]), "limit_down": _f(f[48]),
                "vol_ratio": _f(f[49]),
                "bid_ask_diff": _f(f[50]),
                "avg_price": _f(f[51]),
                "float_shares": float_shares,
            }
    return out


# ---------------------------------------------------------------- 历史行情

QQ_KLINE_HOSTS = [
    "https://ifzq.gtimg.cn/appstock/app/fqkline/get",
    "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get",
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
]


def kline_sina(code, end_day, datalen=60):
    """新浪日线（不复权，价格就是真实价），历史行情的首选源

    实测 20 只连拉 5 秒全通，比腾讯日线抗压得多。
    volume 单位是股。
    """
    qc = qcode(code)
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
           "/CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d"
           % (qc, datalen))
    try:
        d = http_json(url, retry=1, timeout=12,
                      headers={"Referer": "https://finance.sina.com.cn/"})
    except Exception:
        return {}
    if not isinstance(d, list):
        return {}
    out = {}
    for r in d:
        ds = str(r.get("day") or "").replace("-", "")
        if not ds:
            continue
        out[ds] = {
            "open": _f(r.get("open")), "close": _f(r.get("close")),
            "high": _f(r.get("high")), "low": _f(r.get("low")),
            "vol": _f(r.get("volume")), "amount": 0.0,
        }
    return out


def kline_qq(code, end_day, back=40):
    """腾讯前复权日线，备用源（高频请求会固定返回 501）"""
    qc = qcode(code)
    end = datetime.strptime(end_day, "%Y%m%d")
    start = (end - timedelta(days=back)).strftime("%Y-%m-%d")
    end_s = end.strftime("%Y-%m-%d")
    param = "?param=%s,day,%s,%s,%d,qfq" % (qc, start, end_s, back + 20)

    d = None
    for host in QQ_KLINE_HOSTS:
        try:
            d = http_json(host + param, retry=1, timeout=12)
            if d:
                break
        except Exception:
            d = None
            continue
    if not d:
        return {}

    node = (d.get("data") or {}).get(qc) or {}
    rows = node.get("qfqday") or node.get("day") or []
    out = {}
    for r in rows:
        if len(r) < 6:
            continue
        ds = str(r[0]).replace("-", "")
        out[ds] = {
            "open": _f(r[1]), "close": _f(r[2]),
            "high": _f(r[3]), "low": _f(r[4]), "vol": _f(r[5]),
        }
    return out


def _lots_per_lot(code):
    """1 手等于多少个「计价单位」：股票/ETF 是 100 股，可转债是 10 张。

    均价 = 累计成交额 ÷ (累计手数 × 这个数)。转债按 100 算会把均价算成
    真实值的十分之一（实测 123270 算出 15.78，实际 157.8）。
    """
    c = str(code).strip()
    if c.startswith(("11", "12")):   # 沪 110/111/113/118，深 123/127/128
        return 10
    return 100


def minute_em(code, days=1):
    """当日分时（1 分钟），供分时走势图使用。

    东财 trends2，fields2 依次是：时间,开,收,高,低,成交量(手),成交额(元)。
    注意两个坑：
    1. 成交量单位是「手」（100 股），和日线接口的「股」不一样，前端按手展示。
    2. **千万别往 fields2 里加 f58（均价）**，实测带上它东财会直接
       RemoteDisconnected 断连，七字段才正常。均价按累计额÷累计股数自己算。
    days=5 可以回溯到最近 5 个交易日，取最后那一天。
    """
    try:
        days = max(1, min(int(days or 1), 5))
    except (TypeError, ValueError):
        days = 1
    url = ("https://push2his.eastmoney.com/api/qt/stock/trends2/get?secid=%s"
           "&fields1=f1,f2,f3,f4,f5,f6,f7,f8"
           "&fields2=f51,f52,f53,f54,f55,f56,f57&ndays=%d&iscr=0"
           % (secid(code), days))
    d = http_json(url, retry=2, timeout=10,
                  headers={"Referer": "https://quote.eastmoney.com/"})
    data = d.get("data") or {}
    tr = data.get("trends") or []

    bars = []
    cum_vol = 0.0   # 累计成交量（手）
    cum_amt = 0.0   # 累计成交额（元）
    lot = _lots_per_lot(code)   # 转债 1 手 10 张，股票 1 手 100 股
    cur_day = ""
    for row in tr:
        p = str(row).split(",")
        if len(p) < 7:
            continue
        tm = p[0].strip()
        # ndays=5 时跨了好几天，累计量必须按天清零，否则最后一天的均价会算进前几天的成交
        if tm[:10] != cur_day:
            cur_day = tm[:10]
            cum_vol = 0.0
            cum_amt = 0.0
        try:
            ts = int(time.mktime(time.strptime(tm, "%Y-%m-%d %H:%M")) * 1000)
        except ValueError:
            continue
        vol = _f(p[5])       # 该分钟增量，单位手
        amt = _f(p[6])       # 该分钟增量，单位元
        cum_vol += vol
        cum_amt += amt
        bars.append({
            "timestamp": ts,
            "time": tm,
            "open": _f(p[1]),
            "close": _f(p[2]),
            "high": _f(p[3]),
            "low": _f(p[4]),
            "volume": vol,                     # 手
            "turnover": amt,                   # 元
            "avg": (cum_amt / (cum_vol * lot)) if cum_vol else 0.0,  # 当日累计均价
        })

    # 只保留最后一个交易日（ndays=5 时前面几天是别的日期）
    if bars:
        last_day = bars[-1]["time"][:10]
        bars = [b for b in bars if b["time"][:10] == last_day]
    else:
        last_day = ""

    return {
        "name": data.get("name") or "",
        "pre_close": _f(data.get("preClose")) or None,
        "date": last_day,
        "bars": bars,
    }


def minute_qq(code):
    """腾讯分时（备用源）：当日 1 分钟走势。

    东财 trends2 会做 IP 级限流（连续请求后直接断连几十分钟），
    所以必须有备用。腾讯给的是「累计」成交量和成交额，要差分还原每分钟增量；
    均价同样按 累计额 ÷ 累计股数 算。

    深市 15:00–15:30 是盘后固定价格交易，这一段的量很小、价格也不动，
    分时图只画 09:30–15:00，和东财口径保持一致。
    """
    qc = qcode(code)
    d = http_json("https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=%s" % qc,
                  retry=2, timeout=10, headers={"Referer": "https://gu.qq.com/"})
    node = (d.get("data") or {}).get(qc) or {}
    inner = node.get("data") or {}
    rows = inner.get("data") or []
    ds = str(inner.get("date") or "")                    # 20261211
    qt = (node.get("qt") or {}).get(qc) or []            # 标准行情数组
    pre_close = _f(qt[4]) if len(qt) > 4 else 0.0        # qt[4] 是昨收
    name = qt[1] if len(qt) > 1 else ""
    if len(ds) != 8:
        return {"name": name, "pre_close": pre_close or None, "date": "", "bars": []}
    day = "%s-%s-%s" % (ds[:4], ds[4:6], ds[6:8])

    bars = []
    prev_vol = 0.0
    prev_amt = 0.0
    est_cum_amt = 0.0   # 北交所分时没有成交额列，用 价格×增量 累加近似
    lot = _lots_per_lot(code)   # 转债 1 手 10 张，股票 1 手 100 股
    for row in rows:
        p = str(row).split()
        # 沪深分时 4 列：时间 价格 累计量 累计额；北交所（920xxx）只有 3 列，没有成交额
        if len(p) < 3:
            continue
        hm = p[0]
        if hm > "1500":
            continue
        px = _f(p[1])
        cum_vol = _f(p[2])      # 累计，手
        vol = cum_vol if hm == "0930" else cum_vol - prev_vol
        if len(p) >= 4:
            cum_amt = _f(p[3])  # 累计，元
            amt = cum_amt if hm == "0930" else cum_amt - prev_amt
            avg = (cum_amt / (cum_vol * lot)) if cum_vol else 0.0
            prev_amt = cum_amt
        else:
            # 三列格式：用分钟收盘价 × 增量手数 × 每手计价单位 估算分钟成交额，累加得近似均价
            amt = max(vol, 0.0) * lot * px
            est_cum_amt += amt
            avg = (est_cum_amt / (cum_vol * lot)) if cum_vol else 0.0
        prev_vol = cum_vol
        try:
            ts = int(time.mktime(time.strptime(
                "%s %s:%s" % (ds, hm[:2], hm[2:]), "%Y%m%d %H:%M")) * 1000)
        except ValueError:
            continue
        # 腾讯只给每分钟的价格，没有 OHLC，四个价都填同一个（面积图只用收盘价）
        bars.append({
            "timestamp": ts,
            "time": "%s %s:%s" % (day, hm[:2], hm[2:]),
            "open": px, "close": px, "high": px, "low": px,
            "volume": vol,                                          # 手
            "turnover": amt,                                        # 元
            "avg": avg,                                             # 当日累计均价
        })

    if not bars or prev_vol <= 0:
        # 退市/停牌标的腾讯会回一行零成交占位，"09:30 110.8 0 0.00"，
        # 当成有数据画出来就是一条假的直线，这里直接判空。
        return {"name": name, "pre_close": pre_close or None, "date": day, "bars": []}

    return {"name": name, "pre_close": pre_close or None, "date": day, "bars": bars}


def kline_days(code, end_day, back=40):
    """历史日线：新浪（不复权，首选）→ 腾讯（前复权，备用）

    历史日期的行情只能走日线接口：实时快照拿到的永远是「此刻」，
    和涨停池的日期混用就是旧版最坑的错位。
    """
    rows = kline_sina(code, end_day, datalen=back + 20)
    if rows and end_day in rows:
        return rows
    qq = kline_qq(code, end_day, back)
    if qq:
        return qq
    return rows or {}


def kline_batch(codes, end_day, workers=3):
    """并发拉历史日线 + 按日期落盘缓存

    日线一只股票一天只抓一次就够了，缓存住能显著减少接口压力，
    也让「同一天重跑」变成秒级。
    """
    codes = list(codes)
    out = {}
    if not codes:
        return out

    cdir = os.path.join(OUT_DIR, "cache")
    cpath = os.path.join(cdir, "%s_kline.json" % end_day)
    cached = {}
    if os.path.exists(cpath):
        try:
            with open(cpath, encoding="utf-8") as f:
                cached = json.load(f) or {}
        except Exception:
            cached = {}

    todo = [c for c in codes if c not in cached]
    for c in codes:
        if c in cached:
            out[c] = cached[c]

    if todo:
        def one(c):
            try:
                return c, kline_days(c, end_day)
            except Exception:
                return c, {}

        with ThreadPoolExecutor(max_workers=workers) as ex:
            for c, rows in ex.map(one, todo):
                out[c] = rows
                if rows:
                    cached[c] = rows

        try:
            os.makedirs(cdir, exist_ok=True)
            with open(cpath, "w", encoding="utf-8") as f:
                json.dump({k: v for k, v in cached.items() if v}, f)
        except Exception:
            pass
    return out


def quote_hist(codes, end_day, live=None, ref_price=None):
    """历史交易日的行情快照，字段与 quote() 对齐

    live       实时快照，仅用来取流通股本和名称（股本短期不变）
    ref_price  当日真实收盘价（取涨停池的 p 字段），用来校正前复权价格
    """
    codes = list(codes)
    live = live or {}
    ref_price = ref_price or {}
    kl = kline_batch(codes, end_day)

    out = {}
    for code in codes:
        rows = kl.get(code) or {}
        cur = rows.get(end_day)
        if not cur:
            continue

        # 前一交易日收盘 = 昨收
        prev_close = 0.0
        for ds in sorted(rows.keys()):
            if ds < end_day:
                prev_close = rows[ds]["close"]

        close = cur["close"]
        if not close or not prev_close:
            continue

        # 前复权价格与真实价存在累计比例差，用涨停池真实价校正
        factor = 1.0
        ref = ref_price.get(code) or 0
        if ref and close:
            factor = ref / close
        px = close * factor

        lv = live.get(code) or {}
        float_shares = lv.get("float_shares") or 0
        out[code] = {
            "name": lv.get("name") or "",
            "price": px,
            "pre_close": prev_close * factor,
            "open": cur["open"] * factor,
            "volume": cur["vol"],
            "out_vol": 0.0, "in_vol": 0.0,
            "chg": (close / prev_close - 1) * 100,
            "high": cur["high"] * factor,
            "low": cur["low"] * factor,
            "amount": 0.0,
            "turnover": 0.0,
            "amplitude": round((cur["high"] - cur["low"]) / prev_close * 100, 2),
            "float_cap": float_shares * px,
            "total_cap": 0.0,
            "limit_up": 0.0, "limit_down": 0.0,
            "vol_ratio": None,
            "bid_ask_diff": 0.0,
            "avg_price": 0.0,
            "float_shares": float_shares,
            "hist": True,
        }
    return out


def quote_from_zt(zt):
    """日线也拿不到时的兜底：涨停池本身带当日收盘/涨幅/换手/流通市值"""
    price = zt.get("price") or 0
    cap = zt.get("float_cap") or 0
    return {
        "name": zt.get("name") or "",
        "price": price,
        "pre_close": price / (1 + (zt.get("chg") or 0) / 100) if price and zt.get("chg") else 0,
        "open": 0.0,
        "volume": 0.0,
        "out_vol": 0.0, "in_vol": 0.0,
        "chg": zt.get("chg") or 0,
        "high": 0.0, "low": 0.0,
        "amount": 0.0,
        "turnover": zt.get("turnover") or 0,
        "amplitude": 0.0,
        "float_cap": cap,
        "total_cap": 0.0,
        "limit_up": 0.0, "limit_down": 0.0,
        "vol_ratio": None,
        "bid_ask_diff": 0.0,
        "avg_price": 0.0,
        "float_shares": (cap / price) if price else 0,
        "hist": True,
        "fallback": True,
    }


# ---------------------------------------------------------------- 竞价

CACHE_DIR = os.path.join(OUT_DIR, "cache")

# 同一接口的三个等价域名，轮换以规避单域名限流
QQ_MINUTE_HOSTS = [
    "proxy.finance.qq.com/ifzqgtimg",
    "ifzq.gtimg.cn",
    "web.ifzq.gtimg.cn",
]


def _auction_qq(code):
    """腾讯分时首分钟 = 集合竞价成交（该行为累计值）

    腾讯对单域名有频率限制（web.ifzq.gtimg.cn 会返回 501），
    这里轮换三个等价域名，哪个通就用哪个。
    """
    qc = qcode(code)
    last = None
    for host in QQ_MINUTE_HOSTS:
        url = "https://%s/appstock/app/minute/query?code=%s" % (host, qc)
        try:
            d = http_json(url, retry=1, timeout=10)
        except Exception as e:
            last = e
            continue
        node = (d.get("data") or {}).get(qc) or {}
        lines = ((node.get("data") or {}).get("data")) or []
        if not lines:
            last = ValueError("empty")
            continue
        first = lines[0].split()
        last_l = lines[-1].split()
        if len(first) < 4:
            continue
        open_px = _f(first[1])
        auc_amt = _f(first[3])
        day_amt = _f(last_l[3]) if len(last_l) >= 4 else 0.0
        return _pack_auction(open_px, auc_amt, day_amt, first[0])
    if last:
        raise last
    return None


def _auction_em(code):
    """东方财富分时（http）备用源，首根 09:30 同样含竞价量"""
    url = ("http://push2his.eastmoney.com/api/qt/stock/trends2/get?secid=%s"
           "&fields1=f1,f2,f3,f4,f5,f6,f7,f8"
           "&fields2=f51,f52,f53,f54,f55,f56,f57&ndays=1&iscr=0" % secid(code))
    d = http_json(url, retry=1, timeout=10,
                  headers={"Referer": "https://quote.eastmoney.com/"})
    data = d.get("data") or {}
    tr = data.get("trends") or []
    if not tr:
        return None
    first = tr[0].split(",")
    if len(first) < 7:
        return None
    open_px = _f(first[1])
    auc_amt = _f(first[6])
    # 东财分时给的是每分钟增量，全天额要累加（此前误取末根，已修正）
    day_amt = sum(_f(r.split(",")[6]) for r in tr if len(r.split(",")) >= 7)
    return _pack_auction(open_px, auc_amt, day_amt, first[0][-5:].replace(":", ""))


def _pack_auction(open_px, auc_amt, day_amt, t):
    # 单位不统一（腾讯深市为手、科创板为股），一律用「额 ÷ 价」反算股数
    auc_shares = (auc_amt / open_px) if open_px else 0.0
    return {
        "t": t,
        "open": open_px,
        "auction_shares": auc_shares,
        "auction_amt": auc_amt,
        "day_amt": day_amt,
        "auction_share": (auc_amt / day_amt * 100) if day_amt else None,
    }


def _auction_em_hist(code, end_day, open_px=0.0):
    """历史交易日的竞价数据：东财分时 ndays=5 可回溯最近 5 个交易日

    首根 09:30 的成交额就是集合竞价撮合额；历史日期该根的价格字段
    常返回 0，所以用日线的开盘价兜底反算股数。
    这个接口有 IP 级限流（连拉几十次就 RemoteDisconnected），
    所以失败一次就进冷却，别在整批里死磕。
    """
    if time.time() < _EM_COOLDOWN[0]:
        return None
    url = ("https://push2his.eastmoney.com/api/qt/stock/trends2/get?secid=%s"
           "&fields1=f1,f2,f3,f4,f5,f6,f7,f8"
           "&fields2=f51,f52,f53,f54,f55,f56,f57&ndays=5&iscr=0" % secid(code))
    try:
        d = http_json(url, retry=1, timeout=10,
                      headers={"Referer": "https://quote.eastmoney.com/"})
    except Exception:
        _EM_COOLDOWN[0] = time.time() + EM_COOLDOWN_SEC
        return None
    tr = (d.get("data") or {}).get("trends") or []
    if not tr:
        return None
    ds = "%s-%s-%s" % (end_day[:4], end_day[4:6], end_day[6:8])
    rows = [r.split(",") for r in tr if r.startswith(ds)]
    if not rows:
        return None
    first = rows[0]
    if len(first) < 7:
        return None
    auc_amt = _f(first[6])
    day_amt = sum(_f(r[6]) for r in rows if len(r) >= 7)
    px = _f(first[1]) or open_px
    if not px or not auc_amt:
        return None
    r = _pack_auction(px, auc_amt, day_amt, first[0][-5:].replace(":", ""))
    r["src"] = "em_hist"
    return r


def _auction_sina_hist(code, end_day, open_px=0.0):
    """新浪 5 分钟 K 线兜底（东财限流时用）

    首根 09:35 那根覆盖 09:30~09:35，里面含竞价成交，但也含开盘头 5 分钟，
    所以量会比真实竞价量偏大，src 标为 sina_5m 以示区别。
    """
    qc = qcode(code)
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
           "/CN_MarketData.getKLineData?symbol=%s&scale=5&ma=no&datalen=300" % qc)
    try:
        d = http_json(url, retry=1, timeout=12,
                      headers={"Referer": "https://finance.sina.com.cn/"})
    except Exception:
        return None
    if not isinstance(d, list) or not d:
        return None
    ds = "%s-%s-%s" % (end_day[:4], end_day[4:6], end_day[6:8])
    rows = [r for r in d if str(r.get("day") or "").startswith(ds)]
    if not rows:
        return None
    rows.sort(key=lambda r: str(r.get("day")))
    first = rows[0]
    vol = _f(first.get("volume"))                  # 新浪 volume 单位是股
    px = _f(first.get("open")) or open_px
    day_vol = sum(_f(r.get("volume")) for r in rows)
    if not px or not vol:
        return None
    return {
        "t": str(first.get("day"))[11:16].replace(":", ""),
        "open": px,
        "auction_shares": vol,
        "auction_amt": vol * px,
        "day_amt": day_vol * px,
        "auction_share": (vol / day_vol * 100) if day_vol else None,
        "src": "sina_5m",
    }


def auction_hist(code, end_day, open_px=0.0):
    """历史竞价：东财分时（准）→ 新浪 5 分钟（近似），都拿不到返回 None

    超过最近 5 个交易日东财就没有分时可回溯了，只能靠新浪兜底。
    """
    try:
        today = datetime.now()
        target = datetime.strptime(end_day, "%Y%m%d")
        if (today - target).days <= 11:
            r = _auction_em_hist(code, end_day, open_px)
            if r:
                return r
        return _auction_sina_hist(code, end_day, open_px)
    except Exception:
        return None


def auction(code):
    """双源：腾讯 → 东财，任一成功即返回"""
    errs = []
    for fn in (_auction_qq, _auction_em):
        try:
            r = fn(code)
            if r:
                return r
        except Exception as e:
            errs.append("%s:%s" % (fn.__name__, type(e).__name__))
    return None


def load_cache(day):
    p = os.path.join(CACHE_DIR, "%s.json" % day)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
            # 只认有效值，失败留下的 null 不参与命中
            return {k: v for k, v in raw.items() if v}
        except Exception:
            return {}
    return {}


def save_cache(day, data):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        p = os.path.join(CACHE_DIR, "%s.json" % day)
        clean = {k: v for k, v in data.items() if v}
        with open(p, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False)
    except Exception:
        pass


# ---------------------------------------------------------------- 涨停池

def zt_pool(date):
    url = ("https://push2ex.eastmoney.com/getTopicZTPool?ut=%s&dpt=wz.ztzt"
           "&Pageindex=0&pagesize=600&sort=fbt:asc&date=%s" % (UT, date))
    try:
        d = http_json(url, retry=3)
    except Exception:
        return {}
    pool = (d.get("data") or {}).get("pool") or []
    out = {}
    for r in pool:
        out[r["c"]] = {
            # p 是「价格×1000」的整数（如 21.31 元 → 21310），早期误按 ÷100 处理
            "code": r["c"], "name": r["n"], "price": r["p"] / 1000.0,
            "chg": r["zdp"], "float_cap": r.get("ltsz", 0),
            "turnover": r.get("hs", 0), "lbc": r.get("lbc", 1),
            "fbt": r.get("fbt", 0), "lbt": r.get("lbt", 0),
            "fund": r.get("fund", 0), "zbc": r.get("zbc", 0),
            "industry": r.get("hybk", ""),
        }
    return out


def detect_days(end_date=None, need=3, max_back=16):
    """用涨停池探测交易日；未收盘前以「上一个已收盘交易日」为基准"""
    if end_date:
        base = datetime.strptime(end_date, "%Y%m%d")
    else:
        now = datetime.now()
        base = now
        if now.hour < 15 or (now.hour == 15 and now.minute < 5):
            base = now - timedelta(days=1)
    found = []
    d = base
    for _ in range(max_back):
        if d.weekday() < 5:
            ds = d.strftime("%Y%m%d")
            pool = zt_pool(ds)
            if pool:
                found.append((ds, pool))
                if len(found) >= need:
                    break
        d -= timedelta(days=1)
    return found


# ---------------------------------------------------------------- 龙虎榜

def billboard(date):
    ds = "%s-%s-%s" % (date[:4], date[4:6], date[6:8])
    out = {}
    page = 1
    while page <= 6:
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
               "?reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL"
               "&pageNumber=%d&pageSize=500&source=WEB&client=WEB&filter=%s"
               % (page, urllib.parse.quote("(TRADE_DATE='%s')" % ds)))
        try:
            d = http_json(url, retry=3)
        except Exception:
            break
        res = d.get("result") or {}
        rows = res.get("data") or []
        if not rows:
            break
        for r in rows:
            code = r.get("SECURITY_CODE")
            if not code:
                continue
            net = r.get("BILLBOARD_NET_AMT") or 0
            cur = out.get(code)
            if cur is None:
                out[code] = {
                    "net": net,
                    "buy": r.get("BILLBOARD_BUY_AMT") or 0,
                    "sell": r.get("BILLBOARD_SELL_AMT") or 0,
                    "deal": r.get("BILLBOARD_DEAL_AMT") or 0,
                    "reasons": [r.get("EXPLANATION") or ""],
                }
            else:
                cur["net"] += net
                cur["buy"] += r.get("BILLBOARD_BUY_AMT") or 0
                cur["sell"] += r.get("BILLBOARD_SELL_AMT") or 0
                cur["deal"] += r.get("BILLBOARD_DEAL_AMT") or 0
                reason = r.get("EXPLANATION") or ""
                if reason and reason not in cur["reasons"]:
                    cur["reasons"].append(reason)
        if page >= (res.get("pages") or 1):
            break
        page += 1
    return out


# ---------------------------------------------------------------- 游资席位

# 知名游资的常用席位（依据公开市场资料整理，仅供参考）
# 格式：(游资名, 券商关键词, 营业部关键词)
# 匹配规则：营业部全称里同时包含任一券商关键词和任一营业部关键词
# 券商关键词写 "国泰海通,国泰君安" 是因为两家合并后旧名仍在部分数据里出现
DEFAULT_HOT_MONEY = [
    ("章盟主", "国泰海通,国泰君安", "长宁区江苏路,浦东新区海阳西路,宁波广福街"),
    ("章盟主", "中信", "杭州四季路"),
    ("消闲派", "国泰海通,国泰君安", "宜昌沿江大道,宜昌珍珠路"),
    ("炒股养家", "华鑫", "宛平南路"),
    ("方新侠", "中信", "西安朱雀大街"),
    ("作手新一", "国泰海通,国泰君安", "南京太平南路"),
    # 武汉紫阳东路被市场单独当作一位顶级游资，从作手新一里拆出来单独统计
    ("紫阳东路", "国泰海通,国泰君安", "武汉紫阳东路"),
    ("陈小群", "银河", "大连黄河路"),
    ("赵老哥", "银河", "绍兴"),
    ("小鳄鱼", "东方证券", "浦东新区源深路"),
    ("桑田路", "国盛", "宁波桑田路"),
    ("中山东路", "国泰海通,国泰君安", "松江区中山东路"),
    ("上海超短帮", "国泰海通,国泰君安", "静安区新闸路"),
    ("金开大道", "方正", "重庆金开大道"),
    ("思明南路", "东亚前海", "上海分公司"),
    ("深南东路", "国联民生", "宁波分公司"),
    ("北京知春路", "国泰海通,国泰君安", "北京知春路"),
    ("成都龙腾东路", "国泰海通,国泰君安", "成都龙腾东路"),
    ("金田路", "光大", "深圳金田路"),
    ("瑞鹤仙", "兴业", "深圳分公司"),
    ("一瞬流光", "中泰", "湖北分公司"),
    ("量化打板", "开源", "西安西大街"),
]

# 不是游资但占席位大头的通道，聚合时单独拎出来，避免污染「未识别」
CHANNEL_KEYWORDS = [
    ("机构专用", ["机构专用"]),
    ("沪股通", ["沪股通专用"]),
    ("深股通", ["深股通专用"]),
]


def _bb_detail(report, ds):
    """拉一份龙虎榜席位报表的全部记录"""
    out = []
    page = 1
    while page <= 8:
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
               "?reportName=%s&columns=ALL&pageNumber=%d&pageSize=500&source=WEB&client=WEB&filter=%s"
               % (report, page, urllib.parse.quote("(TRADE_DATE='%s')" % ds)))
        try:
            d = http_json(url, retry=3)
        except Exception:
            break
        res = d.get("result") or {}
        rows = res.get("data") or []
        if not rows:
            break
        out += rows
        if page >= (res.get("pages") or 1):
            break
        page += 1
    return out


def _is_daily_board(expl):
    """是否「当日榜」。三日累计榜和严重异常期间榜的金额是跨日累计，混进来会重复计算"""
    e = expl or ""
    return not ("连续三个交易日" in e or "严重异常期间" in e)


def seat_detail(date):
    """当日龙虎榜营业部席位明细（只取当日榜，不含三日累计榜）

    口径说明（实测得出，别随手改）：
    1. 东财把「当日榜」和「连续三日累计榜」混在一个报表里，金额完全不同，
       不筛掉就会把三日累计额当单日额，游资净买额会虚高好几倍。
    2. 同一只股票可能挂多条当日榜（如「日涨幅偏离7%」和「日换手率20%」），
       每条都是同一批席位、前五买入合计相同，选任一条即可，全加会翻倍。
    3. 买入榜只把该席位的买入额填全，卖出额常是 0；卖出榜反之。
       所以按 (股票, 营业部) 合并时两侧各取一次最大值，而不是相加。
    """
    ds = "%s-%s-%s" % (date[:4], date[4:6], date[6:8])
    cdir = os.path.join(OUT_DIR, "cache")
    cpath = os.path.join(cdir, "%s_seat.json" % date)
    if os.path.exists(cpath):
        try:
            with open(cpath, encoding="utf-8") as f:
                cached = json.load(f)
            # 旧版缓存可能带三日榜，字段不全，直接作废
            if isinstance(cached, list) and cached and "board" in (cached[0] or {}):
                return cached
        except Exception:
            pass

    names = {}
    for r in _bb_detail("RPT_BILLBOARD_DAILYDETAILS", ds):
        c = r.get("SECURITY_CODE")
        if c:
            names[c] = r.get("SECURITY_NAME_ABBR") or ""

    daily_buy = [r for r in _bb_detail("RPT_BILLBOARD_DAILYDETAILSBUY", ds)
                 if _is_daily_board(r.get("EXPLANATION"))]
    daily_sell = [r for r in _bb_detail("RPT_BILLBOARD_DAILYDETAILSSELL", ds)
                  if _is_daily_board(r.get("EXPLANATION"))]

    # 一只股票若有多个当日榜，选前五买入合计最大的那条
    per_stock = {}
    for r in daily_buy:
        c = r.get("SECURITY_CODE")
        t = r.get("TRADE_ID")
        per_stock.setdefault(c, {})
        per_stock[c][t] = per_stock[c].get(t, 0.0) + _f(r.get("BUY"))
    chosen = {}
    for c, tv in per_stock.items():
        chosen[c] = max(tv.items(), key=lambda x: x[1])[0] if tv else None

    merged = {}

    def take(r, side):
        c = r.get("SECURITY_CODE")
        dept = r.get("OPERATEDEPT_NAME") or ""
        if not c or not dept or r.get("TRADE_ID") != chosen.get(c):
            return
        if "自然人" in dept or "投资者" in dept:   # 交易所的汇总行，不是营业部
            return
        key = (c, dept)
        m = merged.get(key)
        if m is None:
            m = merged[key] = {
                "code": c,
                "name": names.get(c, ""),
                "dept_code": r.get("OPERATEDEPT_CODE") or "",
                "dept_name": dept,
                "buy": 0.0, "sell": 0.0,
                "board": r.get("EXPLANATION") or "",
                "reason": r.get("EXPLANATION") or "",
                "sides": set(),
            }
        # 两个榜各披露一侧，取最大值合并，绝不能相加
        m["buy"] = max(m["buy"], _f(r.get("BUY")))
        m["sell"] = max(m["sell"], _f(r.get("SELL")))
        m["sides"].add(side)

    for r in daily_buy:
        take(r, "buy")
    for r in daily_sell:
        take(r, "sell")

    out = []
    for m in merged.values():
        m["net"] = round(m["buy"] - m["sell"], 2)
        m["buy"] = round(m["buy"], 2)
        m["sell"] = round(m["sell"], 2)
        m["side"] = "both" if len(m["sides"]) > 1 else list(m["sides"])[0]
        m.pop("sides", None)
        if m["buy"] or m["sell"]:
            out.append(m)

    out.sort(key=lambda x: -(x["buy"] + x["sell"]))
    if out:
        try:
            os.makedirs(cdir, exist_ok=True)
            with open(cpath, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False)
        except Exception:
            pass
    return out


def compile_map(mappings):
    compiled = []
    for m in mappings or []:
        brokers = [x.strip() for x in str(m.get("brokers") or "").split(",") if x.strip()]
        depts = [x.strip() for x in str(m.get("depts") or "").split(",") if x.strip()]
        name = (m.get("name") or "").strip()
        if name and brokers and depts:
            compiled.append((name, brokers, depts))
    return compiled


def seat_match(dept_name, compiled):
    """一家营业部归到哪个游资，返回游资名或 None（一家只归一个）"""
    dn = dept_name or ""
    for who, brokers, depts in compiled:
        if not any(b in dn for b in brokers):
            continue
        if any(d in dn for d in depts):
            return who
    return None


def hot_money_agg(seats, mappings=None):
    """按游资聚合买入卖出

    mappings 为 None 时用内置 DEFAULT_HOT_MONEY；Web 端传入库里的可编辑映射。
    返回按净额绝对值倒序的列表，每个游资带它当天做过的每只股票明细。
    """
    if mappings is None:
        mappings = [{"name": n, "brokers": b, "depts": d} for n, b, d in DEFAULT_HOT_MONEY]
    compiled = compile_map(mappings)

    agg = {}
    for s in seats:
        who = seat_match(s.get("dept_name"), compiled)
        if not who:
            continue
        cur = agg.get(who)
        if cur is None:
            cur = agg[who] = {"name": who, "buy": 0.0, "sell": 0.0, "net": 0.0,
                              "dept_map": {}, "stocks": {}}
        cur["buy"] += s.get("buy") or 0
        cur["sell"] += s.get("sell") or 0
        cur["net"] += s.get("net") or 0
        dn = s.get("dept_name") or ""
        # 同一家营业部东财有两种写法（带不带「上海」），按席位代码归并、留更全的名字
        dcode = s.get("dept_code") or dn
        if len(dn) > len(cur["dept_map"].get(dcode, "")):
            cur["dept_map"][dcode] = dn
        st = cur["stocks"].setdefault(s["code"], {
            "code": s["code"], "name": s.get("name") or "",
            "buy": 0.0, "sell": 0.0, "net": 0.0})
        st["buy"] += s.get("buy") or 0
        st["sell"] += s.get("sell") or 0
        st["net"] += s.get("net") or 0

    out = []
    for who, c in agg.items():
        stocks = sorted(c["stocks"].values(), key=lambda x: -abs(x["net"]))
        for st in stocks:
            st["buy"] = round(st["buy"], 2)
            st["sell"] = round(st["sell"], 2)
            st["net"] = round(st["net"], 2)
        out.append({
            "name": who,
            "buy": round(c["buy"], 2),
            "sell": round(c["sell"], 2),
            "net": round(c["net"], 2),
            "dept_count": len(c["dept_map"]),
            "dept_names": sorted(c["dept_map"].values()),
            "stock_count": len(stocks),
            "stocks": stocks,
        })
    out.sort(key=lambda x: -abs(x["net"]))
    return out


def seat_summary(seats, compiled=None, top=12):
    """席位总览：游资 / 机构通道 / 其余活跃营业部

    游资之外的营业部不丢，按成交额取前 N，方便发现新席位。
    """
    if compiled is None:
        compiled = compile_map([{"name": n, "brokers": b, "depts": d}
                                 for n, b, d in DEFAULT_HOT_MONEY])
    known = set()
    by_dept = {}
    for s in seats:
        dn = s.get("dept_name") or ""
        # 按席位代码归并：同一家营业部东财有「上海长宁区江苏路」和「长宁区江苏路」两种写法
        key = s.get("dept_code") or dn
        cur = by_dept.get(key)
        if cur is None:
            cur = by_dept[key] = {"dept_name": dn, "buy": 0.0, "sell": 0.0,
                                  "net": 0.0, "codes": set()}
        elif len(dn) > len(cur["dept_name"]):
            cur["dept_name"] = dn
        cur["buy"] += s.get("buy") or 0
        cur["sell"] += s.get("sell") or 0
        cur["net"] += s.get("net") or 0
        cur["codes"].add(s.get("code"))
        who = seat_match(dn, compiled)
        if who:
            known.add(key)

    rows = []
    for key, c in by_dept.items():
        dn = c["dept_name"]
        kind = "游资" if key in known else "其他"
        for label, kws in CHANNEL_KEYWORDS:
            if any(k in dn for k in kws):
                kind = label
                break
        rows.append({
            "dept_name": dn,
            "kind": kind,
            "hot_money": seat_match(dn, compiled) or "",
            "buy": round(c["buy"], 2),
            "sell": round(c["sell"], 2),
            "net": round(c["net"], 2),
            "stock_count": len(c["codes"]),
        })
    rows.sort(key=lambda x: -(x["buy"] + x["sell"]))
    return rows[:top]


# ---------------------------------------------------------------- 评分

def score_monster(q, zt, bb, cap, industry_count):
    """妖股概率 0-100，返回 (总分, 明细)

    权重：连板22 封单20 首封10 封板质量8 换手8 市值10 龙虎榜8 题材14
    说明：主动买/外盘占比对涨停股失真（一字板成交全记为内盘），故不采用。
    """
    d = {}

    lbc = zt.get("lbc", 1)
    d["连板"] = 3 if lbc <= 1 else 12 if lbc == 2 else 19 if lbc == 3 else 22

    fc = zt.get("float_cap") or 0
    seal_ratio = (zt.get("fund", 0) / fc * 100) if fc else 0
    if seal_ratio >= 8:
        d["封单"] = 20
    elif seal_ratio >= 5:
        d["封单"] = 17
    elif seal_ratio >= 3:
        d["封单"] = 12
    elif seal_ratio >= 1:
        d["封单"] = 7
    elif seal_ratio > 0:
        d["封单"] = 2
    else:
        d["封单"] = 0

    fbt = zt.get("fbt", 0)
    if not fbt:
        d["首封"] = 0
    elif fbt <= 92530:
        d["首封"] = 10
    elif fbt < 94500:
        d["首封"] = 8
    elif fbt < 103000:
        d["首封"] = 6
    elif fbt < 133000:
        d["首封"] = 3
    else:
        d["首封"] = 1

    d["封板质量"] = {0: 8, 1: 5, 2: 2}.get(zt.get("zbc", 0), 0)

    to = zt.get("turnover", 0) or 0
    if 5 <= to <= 15:
        d["换手"] = 8
    elif 3 <= to < 5 or 15 < to <= 22:
        d["换手"] = 6
    elif 1 <= to < 3 or 22 < to <= 30:
        d["换手"] = 3
    else:
        d["换手"] = 1

    yi = (cap or 0) / 1e8
    if yi <= 0:
        d["市值"] = 0
    elif yi < 30:
        d["市值"] = 10
    elif yi < 50:
        d["市值"] = 9
    elif yi < 100:
        d["市值"] = 7
    elif yi < 200:
        d["市值"] = 4
    else:
        d["市值"] = 2

    if bb is None:
        d["龙虎榜"] = 0
    elif bb["net"] > 0:
        d["龙虎榜"] = 6
    else:
        d["龙虎榜"] = 2

    # 主力资金：无数据时给中性分，避免整体分数塌陷
    mf = q.get("mf")
    if not mf or mf.get("main_pct") is None:
        d["主力"] = 4
    else:
        mp = mf["main_pct"]
        if mp >= 15:
            d["主力"] = 10
        elif mp >= 8:
            d["主力"] = 8
        elif mp >= 3:
            d["主力"] = 6
        elif mp > 0:
            d["主力"] = 4
        else:
            d["主力"] = 1

    if industry_count >= 4:
        d["题材"] = 10
    elif industry_count == 3:
        d["题材"] = 7
    elif industry_count == 2:
        d["题材"] = 4
    else:
        d["题材"] = 1

    return sum(d.values()), d


def tier(total):
    if total >= 78:
        return "极高"
    if total >= 62:
        return "高"
    if total >= 46:
        return "中"
    return "低"


# ---------------------------------------------------------------- 主流程

def run(args):
    print("=" * 122)
    print("A股妖股概率选股工具")
    print("=" * 122)

    print("[1/6] 探测交易日 + 拉取涨停池 ...")
    days = detect_days(args.date, need=3)
    if not days:
        print("      未取到涨停池：检查网络，或该日停市")
        return
    days.reverse()
    win = [d for d, _ in days]
    end_day = win[-1]
    print("      选股日 %s ｜ 三日窗口 %s" % (end_day, " / ".join(win)))

    ztmap, hist = {}, {}
    for d, pool in days:
        for code, v in pool.items():
            hist.setdefault(code, []).append(d)
            if code not in ztmap or v["lbc"] >= ztmap[code]["lbc"]:
                ztmap[code] = dict(v)
                # 记住这条记录属于哪个交易日：窗口内不同天的价格不能混用
                ztmap[code]["zt_date"] = d
    for code, v in ztmap.items():
        v["zt_history"] = hist[code]
        v["zt_in_window"] = len(hist[code])
    print("      三日涨停并集 %d 只" % len(ztmap))
    if not ztmap:
        return

    # 指定了日期就走历史模式：行情必须来自日线，不能混用实时快照
    hist_mode = bool(args.date)

    print("[2/6] 拉取行情（%s）..." % (("历史日线 " + end_day) if hist_mode else "实时快照"))
    if hist_mode:
        live = quote(ztmap.keys())              # 只用来取流通股本与名称
        # 只有「记录就属于选股日」的股票才有可用的真实收盘价做校正；
        # 窗口内其它日子的价格拿来校正会把市值算歪。
        ref = {c: z.get("price") for c, z in ztmap.items()
               if z.get("price") and z.get("zt_date") == end_day}
        quotes = quote_hist(ztmap.keys(), end_day, live=live, ref_price=ref)
        # 日线缺失的用涨停池自带字段兜底（当日涨停股这些字段本身就是真实值）
        for code, z in ztmap.items():
            if code not in quotes:
                quotes[code] = quote_from_zt(z)
        # 股本/市值口径补齐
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
        n_kline = sum(1 for q in quotes.values() if not q.get("fallback"))
        print("      日线 %d 只，涨停池兜底 %d 只，合计 %d / %d"
              % (n_kline, len(quotes) - n_kline, len(quotes), len(ztmap)))
    else:
        quotes = quote(ztmap.keys())
        print("      快照成功 %d / %d" % (len(quotes), len(ztmap)))
    if not quotes:
        print("      行情接口不可用，稍后重试")
        return

    print("[3/6] 筛选：涨幅 > %.1f%% 且 流通市值 < %d 亿" % (args.min_chg, args.max_cap))
    cand = []
    for code, z in ztmap.items():
        q = quotes.get(code)
        if not q:
            continue
        if q["chg"] <= args.min_chg:
            continue
        cap = q["float_cap"] or z.get("float_cap") or 0
        if not cap or cap / 1e8 >= args.max_cap:
            continue
        cand.append({"code": code, "zt": z, "q": q, "cap": cap})
    print("      通过 %d 只" % len(cand))
    if not cand:
        print("      无候选，放宽 --min-chg / --max-cap 后重试")
        return

    print("[4/6] 抓竞价数据（分时首分钟 = 集合竞价）...")
    # 历史与实时必须分缓存：实时缓存里存的是「跑的当天」的分时，
    # 拿它当历史日期的竞价用，等于换个方式继续错位。
    akey = end_day + ("_auction_hist" if hist_mode else "_auction")
    cache = load_cache(akey)
    todo = [c for c in cand if c["code"] not in cache]
    print("      缓存命中 %d，需抓取 %d" % (len(cand) - len(todo), len(todo)))
    for i, c in enumerate(todo, 1):
        if hist_mode:
            cache[c["code"]] = auction_hist(c["code"], end_day, c["q"].get("open") or 0)
        else:
            cache[c["code"]] = auction(c["code"])
        if i % 10 == 0 or i == len(todo):
            print("      进度 %d / %d" % (i, len(todo)))
            sys.stdout.flush()
            save_cache(akey, cache)
        time.sleep(0.35)
    save_cache(akey, cache)
    for c in cand:
        c["a"] = cache.get(c["code"])
    ok = [c for c in cand if c.get("a")]
    print("      竞价数据 %d / %d" % (len(ok), len(cand)))

    # 东财限流通常是短时的，覆盖率不够就等一个冷却周期补抓一轮
    if hist_mode and len(ok) < len(cand) * 0.8:
        miss = [c for c in cand if not c.get("a")]
        print("      覆盖率偏低，等待 %d 秒后补抓 %d 只 ..."
              % (EM_COOLDOWN_SEC + 5, len(miss)))
        time.sleep(EM_COOLDOWN_SEC + 5)
        _EM_COOLDOWN[0] = 0
        for i, c in enumerate(miss, 1):
            r = auction_hist(c["code"], end_day, c["q"].get("open") or 0)
            if r:
                cache[c["code"]] = r
                c["a"] = r
            if i % 10 == 0 or i == len(miss):
                print("      补抓进度 %d / %d" % (i, len(miss)))
                sys.stdout.flush()
                save_cache(akey, cache)
            time.sleep(0.6)
        save_cache(akey, cache)
        ok = [c for c in cand if c.get("a")]
        print("      补抓后竞价数据 %d / %d" % (len(ok), len(cand)))

    # 竞价缺失的降级处理：历史日期超过 5 个交易日就没有分时可回溯了
    degraded = ""
    if not ok:
        if not hist_mode:
            print("      分时接口不可用（腾讯 501 限流时等几分钟再跑，已抓到的会缓存）")
            return
        degraded = "竞价数据不可用"
    elif len(ok) < len(cand) * 0.5:
        degraded = "竞价覆盖率仅 %.0f%%" % (len(ok) * 100.0 / len(cand))
    if degraded:
        print("      %s，跳过竞价换手与委卖筛选" % degraded)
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

    if degraded:
        keep = list(ok)
        print("[5/6] 竞价换手率筛选（%s，跳过）→ %d 只" % (degraded, len(keep)))
    else:
        vals = sorted([c["a"]["auction_turnover"] for c in ok
                       if c["a"]["auction_turnover"] is not None])
        if args.bid_turnover_abs > 0:
            thr = args.bid_turnover_abs
            keep = [c for c in ok if (c["a"]["auction_turnover"] or 0) > thr]
            mode = "绝对阈值 %.4f%%" % thr
        else:
            thr = pct_rank(vals, args.bid_turnover_pct) or 0
            keep = [c for c in ok if (c["a"]["auction_turnover"] or 0) > thr]
            mode = "%.2f%% 分位 = %.4f%%" % (args.bid_turnover_pct, thr)
        print("[5/6] 竞价换手率筛选（%s）→ %d 只" % (mode, len(keep)))

        if args.bid_pressure:
            before = len(keep)
            # 留 0.01 的容差：一字板竞价涨幅与当日涨幅相等，不该算「委卖>委买」，
            # 但两者来源精度不同（一个是 2 位、一个是全精度），直接比会误放行
            keep = [c for c in keep
                    if c["a"].get("open_gain") is not None
                    and c["a"]["open_gain"] < c["q"]["chg"] - 0.01]
            print("      竞价委卖 > 委买（代理口径）→ %d 只（剔除 %d）" % (len(keep), before - len(keep)))

    print("[6/6] 龙虎榜 + 资金流 + 妖股评分 ...")
    bbs = billboard(end_day)
    print("      龙虎榜 %d 只" % len(bbs))

    # 主力资金流：新浪/东财都只有当日快照。历史日期宁可留空走中性分，
    # 也不能把今天的资金流套到历史批次上（那就是错位）。
    if hist_mode:
        print("      资金流跳过（接口只提供当日数据，评分按中性 4 分计）")
        for c in keep:
            c["q"]["mf"] = None
    else:
        mfc = load_cache(end_day + "_mf")
        miss = [c for c in keep if c["code"] not in mfc]
        print("      资金流 缓存 %d，需抓 %d" % (len(keep) - len(miss), len(miss)))
        for i, c in enumerate(miss, 1):
            mfc[c["code"]] = money_flow(c["code"])
            if i % 10 == 0 or i == len(miss):
                save_cache(end_day + "_mf", mfc)
            time.sleep(0.3)
        save_cache(end_day + "_mf", mfc)
        for c in keep:
            c["q"]["mf"] = mfc.get(c["code"])
        got = sum(1 for c in keep if c["q"].get("mf"))
        print("      资金流 %d / %d" % (got, len(keep)))

    ind_cnt = {}
    for z in ztmap.values():
        ind = z.get("industry") or ""
        if ind:
            ind_cnt[ind] = ind_cnt.get(ind, 0) + 1

    for c in keep:
        c["bb"] = bbs.get(c["code"])
        z = c["zt"]
        total, detail = score_monster(c["q"], z, c["bb"], c["cap"],
                                      ind_cnt.get(z.get("industry") or "", 0))
        if z.get("lbc", 1) >= 5:
            total = min(100, total + 4)
        c["score"] = total
        c["detail"] = detail
    keep.sort(key=lambda x: x["score"], reverse=True)

    # ---------------- 输出 ----------------
    print()
    if hist_mode:
        print("数据模式：历史回看 %s ｜ 行情=日线回补 ｜ 竞价=%s ｜ 资金流=%s" % (
            end_day, "缺失(已跳过筛选)" if degraded else "已回溯",
            "不可得(评分按中性)"))
        print()
    print("%-9s %-7s %7s %5s %9s %7s %9s %8s %7s %8s %7s %s" % (
        "名称", "代码", "涨幅", "连板", "流通市值", "换手", "竞价换手",
        "封单(亿)", "主力(亿)", "龙虎榜(亿)", "妖股分", "档位"))
    print("-" * 122)
    for c in keep:
        z, q, a, bb = c["zt"], c["q"], c["a"], c["bb"]
        mf = q.get("mf")
        at = a.get("auction_turnover")
        print("%-9s %-7s %6.2f%% %4d板 %8.1f亿 %6.1f%% %9s %8.2f %7s %8s %7.1f %s" % (
            (z["name"] or q["name"])[:9], c["code"], q["chg"], z.get("lbc", 1),
            c["cap"] / 1e8, z.get("turnover", 0) or 0,
            ("%.3f%%" % at) if at is not None else "-",
            (z.get("fund", 0) or 0) / 1e8,
            "%.2f" % (mf["main_net"] / 1e8) if mf and mf.get("main_net") is not None else "-",
            "%.2f" % (bb["net"] / 1e8) if bb else "-",
            c["score"], tier(c["score"])))
    print("-" * 122)

    out_csv = os.path.join(OUT_DIR, "选股结果_%s.csv" % end_day)
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["名称", "代码", "涨幅%", "连板", "流通市值亿", "总市值亿", "换手%",
                    "竞价换手%", "竞价涨幅%", "竞价额占比%", "封单亿", "封单/流通市值%",
                    "首封时间", "炸板次数", "量比", "委差",
                    "主力净额亿", "主力净占比%", "龙虎榜净额亿",
                    "龙虎榜上榜原因", "行业", "三日涨停次数", "妖股分", "档位"])
        for c in keep:
            z, q, a, bb = c["zt"], c["q"], c["a"], c["bb"]
            fbt = str(z.get("fbt", 0)).zfill(6)
            fc = z.get("float_cap") or 0
            mf = q.get("mf") or {}
            w.writerow([
                z["name"] or q["name"], c["code"], round(q["chg"], 2), z.get("lbc", 1),
                round(c["cap"] / 1e8, 2), round(q["total_cap"] / 1e8, 2),
                round(z.get("turnover", 0) or 0, 2),
                round(a["auction_turnover"], 4) if a.get("auction_turnover") is not None else "",
                round(a["open_gain"], 2) if a.get("open_gain") is not None else "",
                round(a["auction_share"], 2) if a.get("auction_share") is not None else "",
                round((z.get("fund", 0) or 0) / 1e8, 3),
                round((z.get("fund", 0) / fc * 100) if fc else 0, 2),
                fbt[:2] + ":" + fbt[2:4] + ":" + fbt[4:], z.get("zbc", 0),
                q.get("vol_ratio"), int(q.get("bid_ask_diff") or 0),
                round(mf["main_net"] / 1e8, 3) if mf.get("main_net") is not None else "",
                mf.get("main_pct", ""),
                round(bb["net"] / 1e8, 3) if bb else "",
                " | ".join(bb["reasons"]) if bb else "",
                z.get("industry", ""), z.get("zt_in_window", 1),
                c["score"], tier(c["score"]),
            ])
    print("结果已保存：%s" % out_csv)

    if keep:
        print("\n【评分明细 TOP5】")
        for c in keep[:5]:
            print("  %s(%s) %.1f 分 [%s]" % (
                c["zt"]["name"] or c["q"]["name"], c["code"], c["score"], tier(c["score"])))
            print("     " + "  ".join("%s=%d" % (k, v) for k, v in c["detail"].items()))


def main():
    p = argparse.ArgumentParser(description="A股妖股概率选股工具")
    p.add_argument("--date", default="", help="选股日 YYYYMMDD，默认最近已收盘交易日")
    p.add_argument("--min-chg", type=float, default=5.0, help="当日最小涨幅%%，默认 5")
    p.add_argument("--max-cap", type=float, default=300.0, help="流通市值上限(亿)，默认 300")
    p.add_argument("--bid-turnover-pct", type=float, default=29.25,
                   help="竞价换手率分位阈值%%，默认 29.25")
    p.add_argument("--bid-turnover-abs", type=float, default=0.0,
                   help="竞价换手率绝对阈值%%，>0 时覆盖分位模式")
    p.add_argument("--no-bid-pressure", dest="bid_pressure", action="store_false",
                   help="不启用竞价委卖>委买过滤")
    p.set_defaults(bid_pressure=True)
    run(p.parse_args())


if __name__ == "__main__":
    main()