"""上涨前 K 线形态统计（可行性验证 + 方法论示范）

用途：回答「某些 K 线形态出现后，后面上涨的概率是不是真的更高」。
做法是最朴素也最不容易骗人的那一套：把全样本的基准上涨率算出来，
再看每个形态分桶的上涨率有没有明显偏离基准，并且分时间段验证稳定性。

数据源用新浪日线（快，149ms/只），不用 baostock：
baostock 单只 3 年要 5.7 秒、且不支持并发（4 进程反而 0.9x 更慢），
全市场 5400 只跑一次要 8.6 小时，不适合做形态统计这种要大样本的活。

用法：
    python pattern_study.py             # 默认 400 只、近 2 年
    python pattern_study.py 800 700     # 800 只、每只 700 根

输出：
    - 控制台表格
    - 同目录 pattern_report.csv（逐样本明细，方便自己再分析）
"""
import csv
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")
OUT_DIR = os.path.dirname(os.path.abspath(__file__))

FWD = 5          # 往后看几天
UP_TH = 8.0      # 未来 FWD 日内最大涨幅达到多少算「上涨事件」


def _get(url, ref="https://finance.sina.com.cn", timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": ref})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")


def stock_list(limit=400):
    """沪深 A 股代码列表（新浪行情中心，按代码升序翻页）"""
    out = []
    page = 1
    while len(out) < limit and page <= 60:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php"
               "/Market_Center.getHQNodeData?page=%d&num=100&sort=symbol&asc=1&node=hs_a"
               "&symbol=&_s_r_a=page" % page)
        try:
            arr = json.loads(_get(url))
        except Exception:
            break
        if not arr:
            break
        for it in arr:
            code = str(it.get("code") or "")
            # 只要沪深主板/创业板/科创板，跳过 B 股和退市
            if len(code) == 6 and code[0] in "6030":
                out.append(code)
        page += 1
        time.sleep(0.15)
    return out[:limit]


def daily(code, n=500):
    """新浪日线（不复权），返回按时间升序的 OHLCV 列表"""
    if code.startswith(("6", "9")):
        sym = "sh" + code
    elif code.startswith(("4", "8")):
        sym = "bj" + code
    else:
        sym = "sz" + code
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
           "/CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, n))
    try:
        arr = json.loads(_get(url))
    except Exception:
        return None
    if not isinstance(arr, list) or len(arr) < 60:
        return None
    bars = []
    for r in arr:
        try:
            bars.append({
                "day": r["day"][:10],
                "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "volume": float(r["volume"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return bars if len(bars) >= 60 else None


def features(bars, i):
    """第 i 根收盘后能算出来的特征（绝不用 i 之后的数据）"""
    b = bars[i]
    p = bars[i - 1]
    pre = p["close"]
    if pre <= 0:
        return None
    # 除权日会造出超出涨跌停的假涨跌幅，直接丢弃这一根
    chg = (b["close"] / pre - 1) * 100
    if abs(chg) > 20.5:
        return None

    rng = b["high"] - b["low"]
    consec = 0
    for k in range(i, max(i - 10, -1), -1):
        if bars[k]["close"] > bars[k]["open"]:
            consec += 1
        else:
            break

    v5 = sum(x["volume"] for x in bars[i - 5:i]) / 5 if i >= 5 else 0
    c5 = (b["close"] / bars[i - 5]["close"] - 1) * 100 if i >= 5 else 0

    lo20 = min(x["low"] for x in bars[i - 19:i + 1]) if i >= 19 else b["low"]
    hi20 = max(x["high"] for x in bars[i - 19:i + 1]) if i >= 19 else b["high"]

    return {
        "day": b["day"],
        "chg": chg,                                                    # 当日涨跌幅
        "consec_up": consec,                                           # 连续收阳天数
        "chg5": c5,                                                    # 近 5 日累计涨幅
        "vol_ratio": (b["volume"] / v5) if v5 > 0 else 0.0,            # 量比
        "close_pos": ((b["close"] - b["low"]) / rng) if rng > 0 else 0.5,   # 收盘在当日振幅位置
        "pos20": ((b["close"] - lo20) / (hi20 - lo20)) if hi20 > lo20 else 0.5,  # 20 日区间位置
        "upper_shadow": ((b["high"] - max(b["open"], b["close"])) / rng) if rng > 0 else 0.0,
        "amp": (rng / pre * 100) if pre > 0 else 0.0,                  # 振幅
    }


def label(bars, i):
    """标签 A：未来 FWD 日内最大涨幅（%）。

    注意这个标签有路径偏差——只要中间碰到过就算成功，
    先跌 15% 再涨 8% 同样记 1，会系统性高估高波动股票。
    所以只把它当对照，真正的判断看 label_ret。
    """
    if i + FWD >= len(bars):
        return None
    base = bars[i]["close"]
    if base <= 0:
        return None
    hi = max(x["high"] for x in bars[i + 1:i + 1 + FWD])
    return (hi / base - 1) * 100


def label_ret(bars, i):
    """标签 B：T+1 开盘买入、T+FWD 收盘卖出的真实收益率（%）。

    T 日收盘后做出判断，次日开盘执行，没有用到任何未来信息，
    也不看中间路径，亏了就是亏了。这才是「这个形态能不能赚钱」的答案。
    """
    if i + FWD >= len(bars):
        return None
    buy = bars[i + 1]["open"]
    sell = bars[i + FWD]["close"]
    if buy <= 0:
        return None
    return (sell / buy - 1) * 100


def bucket_stats(rows, key, edges, label="up"):
    """按 key 分桶，算每桶的事件率和样本数"""
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sub = [r for r in rows if lo <= r[key] < hi]
        if len(sub) < 200:
            out.append((lo, hi, len(sub), None, None))
            continue
        rate = sum(1 for r in sub if r[label]) / len(sub) * 100
        avg = sum(r["ret5"] for r in sub) / len(sub)
        out.append((lo, hi, len(sub), rate, avg))
    return out


def main():
    n_stock = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    n_bar = int(sys.argv[2]) if len(sys.argv) > 2 else 500

    print("拉取股票列表 ...")
    codes = stock_list(n_stock)
    print("  得到 %d 只（沪深 A 股，按代码顺序，非随机）" % len(codes))
    if not codes:
        print("列表为空，检查网络")
        return

    print("拉取日线（%d 只 × %d 根）..." % (len(codes), n_bar))
    t0 = time.time()
    data = {}

    def one(c):
        try:
            return c, daily(c, n_bar)
        except Exception:
            return c, None

    with ThreadPoolExecutor(max_workers=6) as ex:
        for k, (c, bars) in enumerate(ex.map(one, codes), 1):
            if bars:
                data[c] = bars
            if k % 100 == 0:
                print("  %d/%d  %.0fs" % (k, len(codes), time.time() - t0))
    print("  有效 %d 只，耗时 %.0fs" % (len(data), time.time() - t0))

    # 逐样本打标
    rows = []
    for c, bars in data.items():
        for i in range(25, len(bars) - FWD):
            f = features(bars, i)
            if not f:
                continue
            y = label(bars, i)
            if y is None:
                continue
            f["code"] = c
            f["fwd_max"] = y
            f["up"] = 1 if y >= UP_TH else 0
            r5 = label_ret(bars, i)
            if r5 is None:
                continue
            f["ret5"] = r5
            rows.append(f)

    if not rows:
        print("没有样本")
        return

    base = sum(r["up"] for r in rows) / len(rows) * 100
    base_ret = sum(r["ret5"] for r in rows) / len(rows)
    base_win = sum(1 for r in rows if r["ret5"] > 0) / len(rows) * 100
    days = sorted({r["day"] for r in rows})
    print("\n样本 %d 条，覆盖 %d 只股票、%s ~ %s"
          % (len(rows), len(data), days[0], days[-1]))
    print("基准A 上涨率（未来%d日内最大涨幅≥%.0f%%）：%.2f%%" % (FWD, UP_TH, base))
    print("基准B 收益（T+1开盘买、T+%d收盘卖）：平均 %+.2f%%，胜率 %.2f%%"
          % (FWD, base_ret, base_win))

    # 时间外验证：前 70% 时间找规律，后 30% 检验
    cut = days[int(len(days) * 0.7)]
    tr = [r for r in rows if r["day"] < cut]
    te = [r for r in rows if r["day"] >= cut]
    print("切分：前段 %d 条（到 %s），后段 %d 条" % (len(tr), cut, len(te)))

    specs = [
        ("当日涨跌幅%", "chg", [-20, -5, -2, 0, 2, 5, 9.9, 100]),
        ("连续收阳", "consec_up", [0, 1, 2, 3, 4, 5, 99]),
        ("5日累计涨幅%", "chg5", [-99, -10, -5, 0, 5, 10, 20, 999]),
        ("量比", "vol_ratio", [0, 0.6, 0.9, 1.2, 1.8, 3, 99]),
        ("收盘在振幅位置", "close_pos", [0, 0.2, 0.4, 0.6, 0.8, 1.01]),
        ("20日区间位置", "pos20", [0, 0.2, 0.4, 0.6, 0.8, 1.01]),
        ("上影线占比", "upper_shadow", [0, 0.1, 0.2, 0.35, 0.6, 1.01]),
        ("振幅%", "amp", [0, 2, 4, 6, 9, 99]),
    ]

    print("\n" + "=" * 104)
    print("%-13s %-13s %7s %9s %9s %10s %8s %s"
          % ("特征", "区间", "样本", "A上涨率%", "A偏离", "B平均收益%", "B胜率%", "B后段收益%"))
    print("=" * 104)

    for name, key, edges in specs:
        tb = bucket_stats(tr, key, edges)
        tb_te = bucket_stats(te, key, edges)
        for (lo, hi, cnt, rate, avg), (_, _, _, _, avg_te) in zip(tb, tb_te):
            if rate is None:
                continue
            print("%-13s %-13s %7d %9.2f %+9.2f %+10.2f %8.2f %+12.2f"
                  % (name, "%g~%g" % (lo, hi), cnt, rate, rate - base, avg,
                     sum(1 for r in tr if lo <= r[key] < hi and r["ret5"] > 0)
                     / cnt * 100,
                     avg_te if avg_te is not None else float("nan")))

    # 明细落盘
    path = os.path.join(OUT_DIR, "pattern_report.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("\n明细已写入 %s（%d 行）" % (path, len(rows)))


if __name__ == "__main__":
    main()