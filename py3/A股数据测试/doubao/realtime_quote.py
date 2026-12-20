import sys
import time
import urllib.request

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
       "Referer": "https://gu.qq.com/"}


def _get(url, headers=None, enc="gb18030", timeout=8):
    req = urllib.request.Request(url, headers=headers or _UA)
    return urllib.request.urlopen(req, timeout=timeout).read().decode(enc, "ignore")


def norm(code):
    code = str(code).strip().lower()
    if code.startswith(("sh", "sz", "bj")):
        return code
    if len(code) == 6 and code.isdigit():
        if code[0] in "65":
            return "sh" + code
        if code[0] in "0321":
            return "sz" + code
        if code[0] in "48":
            return "bj" + code
    return code


def fetch(codes):
    text = _get("http://qt.gtimg.cn/q=" + ",".join(norm(c) for c in codes))
    out = []
    for line in text.split(";"):
        if '"' not in line:
            continue
        f = line.split('"')[1].split("~")
        if len(f) < 50 or not f[3]:
            continue
        out.append(f)
    return out


def show(f):
    name, code = f[1], f[2]
    price, pre = float(f[3]), float(f[4])
    chg, chgp = float(f[31]), float(f[32])
    amt = float(f[37]) / 10000.0
    turn = float(f[38])
    vr = float(f[49])
    zt, dt = float(f[47]), float(f[48])
    b1p, b1v = float(f[9]), int(f[10])
    s1p, s1v = float(f[19]), int(f[20])
    weicha = int(f[50])
    avg = float(f[51])
    high, low = float(f[33]), float(f[34])

    print("%s(%s)  %8.3f  %+6.2f%%  额%.2f亿  换手%.2f%%  量比%.2f  高%.2f低%.2f" %
          (name, code, price, chgp, amt, turn, vr, high, low))

    if zt <= 0:
        print("  （指数/无五档品种，无涨停价与盘口）")
        print()
        return

    seal = ""
    if abs(price - zt) < 0.005 and abs(b1p - zt) < 0.005:
        seal = "涨停封单 %d 手 / %.2f 亿" % (b1v, b1v * 100 * b1p / 1e8)
    elif abs(price - dt) < 0.005 and abs(s1p - dt) < 0.005:
        seal = "跌停封单 %d 手 / %.2f 亿" % (s1v, s1v * 100 * s1p / 1e8)

    print("  涨停%.2f 跌停%.2f 均价%.3f 委差%+d" % (zt, dt, avg, weicha))
    print("  买: %7.3f×%5d手  卖: %7.3f×%5d手  %s" % (b1p, b1v, s1p, s1v, seal))
    lv = []
    for i in range(5):
        lv.append("%.2f/%d" % (float(f[9 + i * 2]), int(f[10 + i * 2]))
                  if f[9 + i * 2] else "-")
    print("  买五档 " + "  ".join(lv))
    lv = []
    for i in range(5):
        lv.append("%.2f/%d" % (float(f[19 + i * 2]), int(f[20 + i * 2]))
                  if f[19 + i * 2] else "-")
    print("  卖五档 " + "  ".join(lv))
    print()


def zt_pool(date, size=20):
    url = ("https://push2ex.eastmoney.com/getTopicZTPool?ut=7eea3edcaed734bea9cbfc24409ed989"
           "&dpt=wz.ztzt&Pageindex=0&pagesize=%d&sort=fbt:asc&date=%s" % (size, date))
    import json
    data = json.loads(_get(url, enc="utf-8"))
    d = data.get("data") or {}
    rows = d.get("pool") or []
    print("涨停池 %s 共 %s 只（前 %d）" % (d.get("qdate"), d.get("tc"), len(rows)))
    print("%-8s %-7s %8s %10s %8s %6s %10s %6s" %
          ("名称", "代码", "价格", "封单额(亿)", "封单手(万)", "换手%", "首封", "炸板"))
    for r in rows:
        p = r["p"] / 100.0
        fund = r["fund"] / 1e8
        hands = r["fund"] / p / 100 / 1e4
        fbt = str(r["fbt"]).zfill(6)
        print("%-8s %-7s %8.2f %10.2f %10.1f %6.2f %10s %6d" %
              (r["n"], r["c"], p, fund, hands, r["hs"],
               fbt[:2] + ":" + fbt[2:4] + ":" + fbt[4:], r["zbc"]))
    print()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    codes = args or ["sh600519", "sz000001", "sz300750"]
    today = time.strftime("%Y%m%d")
    zt_pool(today)
    loop = "--loop" in sys.argv
    while True:
        for f in fetch(codes):
            show(f)
        if not loop:
            break
        time.sleep(3)
