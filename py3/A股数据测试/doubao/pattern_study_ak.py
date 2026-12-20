"""上涨前 K 线形态统计（akshare 版）——带换手率、成交额、复权

和 pattern_study.py 的区别：
  1. 数据走 akshare 新浪源，自带成交量、成交额、流通股本、换手率，且支持前复权
  2. 多了换手率相关特征（裸新浪接口拿不到，baostock 又太慢）
  3. 8 线程并发，全市场 5400 只约 6 分钟

依赖：pip install akshare pandas
用法：python pattern_study_ak.py [股票数] [起始日期]
      例：python pattern_study_ak.py 300 20240101
"""
import sys, time, warnings, json, urllib.request
from concurrent.futures import ThreadPoolExecutor

warnings.filterwarnings("ignore")

try:
    import akshare as ak
except ImportError:
    print("缺依赖，先装：pip install akshare pandas")
    sys.exit(1)

FWD = 5
UP_TH = 8.0
MIN_BARS = 120
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")


def pick(*names):
    """akshare 1.20.46 之后大面积改过接口名，这里按优先级找还活着的那一个"""
    for n in names:
        fn = getattr(ak, n, None)
        if callable(fn):
            return n, fn
    return None, None


def symbols(n):
    """沪深 A 股代码列表。

    不用 akshare 的列表接口（它跟着改名，而且东财源会限流），
    直接用新浪行情中心分页，稳定且不受影响。
    """
    out, page = [], 1
    while len(out) < n and page <= 60:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php"
               "/Market_Center.getHQNodeData?page=%d&num=100&sort=symbol&asc=1&node=hs_a"
               "&symbol=&_s_r_a=page" % page)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                       "Referer": "https://finance.sina.com.cn"})
            arr = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore"))
        except Exception:
            break
        if not arr:
            break
        for it in arr:
            c = str(it.get("code") or "")
            if len(c) == 6 and c[0] in "6030":
                out.append(c)
        page += 1
        time.sleep(0.12)
    return out[:n]


_HS, _HS_FN = None, None


def hist(code, start):
    global _HS, _HS_FN
    if _HS_FN is None:
        _HS, _HS_FN = pick("stock_zh_a_hist_sina", "stock_zh_a_daily",
                           "stock_zh_a_hist_163")
        if _HS_FN is None:
            raise RuntimeError("找不到可用的新浪日线接口，akshare 版本可能又改了名")
        print("  用接口 %s（akshare %s）" % (_HS, ak.__version__))
    sym = ("sh" if code[0] in "69" else "sz") + code
    try:
        df = _HS_FN(symbol=sym, start_date=start, end_date="20261211", adjust="qfq")
    except Exception:
        return code, None
    if df is None or len(df) < MIN_BARS:
        return code, None
    return code, df


def build(df, code, rows):
    """逐行算特征 + 双标签，全部只用到当日及之前的数据"""
    c = df["close"].astype(float).values
    o = df["open"].astype(float).values
    h = df["high"].astype(float).values
    l = df["low"].astype(float).values
    v = df["volume"].astype(float).values
    amt = df["amount"].astype(float).values if "amount" in df.columns else v * c
    to = (df["turnover"].astype(float).values * 100) if "turnover" in df.columns else v * 0
    fs = (df["outstanding_share"].astype(float).values
          if "outstanding_share" in df.columns else v * 0)
    d = [str(x)[:10] for x in df["date"].tolist()]
    n = len(c)

    for i in range(25, n - FWD):
        pre = c[i - 1]
        if pre <= 0:
            continue
        chg = (c[i] / pre - 1) * 100
        if abs(chg) > 20.5:          # 复权异常或数据错位，丢掉
            continue
        rng = h[i] - l[i]
        if rng <= 0:
            continue

        v5 = v[i - 5:i].mean() if i >= 5 else 0
        to5 = to[i - 5:i].mean() if i >= 5 else 0
        a20 = amt[i - 20:i].mean() if i >= 20 else 0
        lo20 = l[i - 19:i + 1].min()
        hi20 = h[i - 19:i + 1].max()

        consec = 0
        for k in range(i, max(i - 10, -1), -1):
            if c[k] > o[k]:
                consec += 1
            else:
                break

        base = c[i]
        fwd_max = (max(h[i + 1:i + 1 + FWD]) / base - 1) * 100
        buy, sell = o[i + 1], c[i + FWD]
        if buy <= 0:
            continue
        ret5 = (sell / buy - 1) * 100

        rows.append({
            "code": code, "day": d[i],
            "chg": chg,
            "consec_up": consec,
            "chg5": (c[i] / c[i - 5] - 1) * 100 if i >= 5 else 0,
            "vol_ratio": (v[i] / v5) if v5 > 0 else 0,
            "amt_ratio": (amt[i] / a20) if a20 > 0 else 0,
            "to": to[i],                                   # 当日换手率%
            "to_ratio": (to[i] / to5) if to5 > 0 else 0,   # 换手率 / 5日均换手
            "float_mv_yi": (c[i] * fs[i] / 1e8) if fs[i] > 0 else 0,   # 流通市值(亿)
            "pos20": ((c[i] - lo20) / (hi20 - lo20)) if hi20 > lo20 else 0.5,
            "close_pos": (c[i] - l[i]) / rng,
            "fwd_max": fwd_max,
            "up": 1 if fwd_max >= UP_TH else 0,
            "ret5": ret5,
        })


def buckets(rows, key, edges):
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sub = [r for r in rows if lo <= r[key] < hi]
        if len(sub) < 300:
            out.append((lo, hi, len(sub), None, None, None))
            continue
        out.append((lo, hi, len(sub),
                    sum(r["up"] for r in sub) / len(sub) * 100,
                    sum(r["ret5"] for r in sub) / len(sub),
                    sum(1 for r in sub if r["ret5"] > 0) / len(sub) * 100))
    return out


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    start = sys.argv[2] if len(sys.argv) > 2 else "20240101"

    t0 = time.time()
    print("取股票列表 ...")
    codes = symbols(n)
    print("  %d 只，开始拉日线（8 线程，前复权）..." % len(codes))

    rows = []
    done = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for code, df in ex.map(lambda c: hist(c, start), codes):
            done += 1
            if df is not None:
                build(df, code, rows)
            if done % 100 == 0:
                print("  %d/%d  %d 条样本  %.0fs" % (done, len(codes), len(rows), time.time() - t0))

    if not rows:
        print("没有样本")
        return

    base_a = sum(r["up"] for r in rows) / len(rows) * 100
    base_ret = sum(r["ret5"] for r in rows) / len(rows)
    base_win = sum(1 for r in rows if r["ret5"] > 0) / len(rows) * 100
    days = sorted({r["day"] for r in rows})
    print("\n样本 %d 条  %d 只  %s ~ %s  （%.0fs）"
          % (len(rows), len(codes), days[0], days[-1], time.time() - t0))
    print("基准A 5日内冲%.0f%%概率 %.2f%%   |   基准B T+1买T+%d卖 平均 %+.2f%% 胜率 %.2f%%"
          % (UP_TH, base_a, FWD, base_ret, base_win))

    cut = days[int(len(days) * 0.7)]
    tr = [r for r in rows if r["day"] < cut]
    te = {r["day"] for r in rows if r["day"] >= cut}

    specs = [
        ("换手率%", "to", [0, 1, 2, 3, 5, 8, 12, 20, 999]),
        ("换手率/5日均", "to_ratio", [0, 0.5, 0.8, 1.2, 2, 3, 99]),
        ("成交额/20日均", "amt_ratio", [0, 0.5, 0.8, 1.2, 2, 3, 99]),
        ("流通市值(亿)", "float_mv_yi", [0, 30, 50, 100, 200, 300, 1000, 99999]),
        ("当日涨跌幅%", "chg", [-20, -5, -2, 0, 2, 5, 9.9, 100]),
        ("5日累计涨幅%", "chg5", [-99, -10, -5, 0, 5, 10, 20, 999]),
        ("量比", "vol_ratio", [0, 0.6, 0.9, 1.2, 1.8, 3, 99]),
        ("20日区间位置", "pos20", [0, 0.2, 0.4, 0.6, 0.8, 1.01]),
        ("收盘在振幅位置", "close_pos", [0, 0.2, 0.4, 0.6, 0.8, 1.01]),
    ]

    print("\n" + "=" * 100)
    print("%-14s %-14s %7s %9s %10s %8s %10s"
          % ("特征", "区间", "样本", "A冲高率%", "B平均收益%", "B胜率%", "B后段收益%"))
    print("-" * 100)
    for name, key, edges in specs:
        for (lo, hi, cnt, ra, rb, rw) in buckets(tr, key, edges):
            if ra is None:
                continue
            sub_te = [r["ret5"] for r in rows if r["day"] in te and lo <= r[key] < hi]
            rb_te = (sum(sub_te) / len(sub_te)) if sub_te else float("nan")
            print("%-14s %-14s %7d %9.2f %+10.2f %8.2f %+10.2f"
                  % (name, "%g~%g" % (lo, hi), cnt, ra, rb, rw, rb_te))


if __name__ == "__main__":
    main()