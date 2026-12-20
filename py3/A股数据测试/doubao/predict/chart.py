"""tkinter Canvas 版 K 线图：蜡烛 + 成交量 + 均线 + 次日涨跌预测标记。

标记规则（和引擎的语义保持一致）：
    在第 D 天收盘算出概率 -> 预测第 D+1 天的涨跌 -> 箭头画在 D+1 那根蜡烛上
    实心箭头 = 猜对，空心箭头 = 猜错；右侧多一格虚线是「明天」的预测。
"""
import tkinter as tk

import numpy as np

BG = "#0f1216"
GRID = "#1b222b"
AXIS = "#5c6674"
TEXT = "#8b96a5"
UP = "#e5484d"
DOWN = "#12a37c"
MA5 = "#d4b106"
MA10 = "#4c9aff"
MA20 = "#b18cff"
FG = "#d7dde5"

FONT = ("Microsoft YaHei UI", 8)
FONT_S = ("Microsoft YaHei UI", 7)


class KLineChart(tk.Canvas):
    def __init__(self, master, **kw):
        kw.setdefault("bg", BG)
        kw.setdefault("highlightthickness", 0)
        super().__init__(master, **kw)
        self.bars = []
        self.preds = {}
        self.name = ""
        self.code = ""
        self.next_pred = None
        self.next_label = "下一交易日"
        self.view_n = 120
        self.offset = 0
        self.only_hi = False
        self.hi = 0.06
        self._drag = None
        self._geom = None

        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda e: self.delete("hover"))

    # ------------------------------------------------------------ 数据
    def set_data(self, bars, preds, name="", code="", next_pred=None,
                 next_label="下一交易日"):
        self.bars = bars or []
        self.preds = preds or {}
        self.name = name
        self.code = code
        self.next_pred = next_pred
        self.next_label = next_label
        self.offset = 0
        if self.bars:
            self.view_n = min(self.view_n, max(40, len(self.bars)))
        self.redraw()

    def set_view(self, n):
        self.view_n = int(n)
        self.offset = 0
        self.redraw()

    # ------------------------------------------------------------ 绘图
    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60 or h < 120 or not self.bars:
            if w > 60:
                self.create_text(w / 2, h / 2, text="选择一只股票开始分析",
                                 fill=AXIS, font=("Microsoft YaHei UI", 11))
            return

        pad_l, pad_r, pad_t, pad_b = 8, 58, 46, 22
        vol_h = max(46, int(h * 0.18))
        price_top = pad_t
        price_bot = h - pad_b - vol_h - 10
        vol_top = price_bot + 10
        vol_bot = h - pad_b
        plot_w = w - pad_l - pad_r

        n_all = len(self.bars)
        view_n = min(self.view_n, n_all)
        self.offset = max(0, min(self.offset, n_all - view_n))
        end = n_all - self.offset
        start = max(0, end - view_n)
        view = self.bars[start:end]
        has_next = self.next_pred is not None and self.offset == 0
        slots = len(view) + (1 if has_next else 0)
        step = plot_w / max(1, slots)
        x0 = pad_l

        def xi(i):
            return x0 + (i + 0.5) * step

        # 价格区间
        hi = max(b["high"] for b in view)
        lo = min(b["low"] for b in view)
        mas = {n: _ma(self.bars, n) for n in (5, 10, 20)}
        for n, arr in mas.items():
            seg = arr[start:end]
            seg = [v for v in seg if v is not None]
            if seg:
                hi = max(hi, max(seg))
                lo = min(lo, min(seg))
        span = max(hi - lo, hi * 0.01)
        hi += span * 0.06
        lo -= span * 0.06

        def yp(v):
            return price_bot - (v - lo) / (hi - lo) * (price_bot - price_top)

        # 网格 + 右侧价格
        for k in range(5):
            v = lo + (hi - lo) * k / 4
            y = yp(v)
            self.create_line(pad_l, y, w - pad_r, y, fill=GRID)
            self.create_text(w - pad_r + 6, y, text="%.2f" % v, fill=AXIS,
                             font=FONT_S, anchor="w")

        # 日期
        lbl_step = max(1, len(view) // 6)
        for i in range(0, len(view), lbl_step):
            self.create_text(xi(i), h - pad_b + 8, text=view[i]["date"][5:],
                             fill=AXIS, font=FONT_S)

        # 均线
        for n, color in ((5, MA5), (10, MA10), (20, MA20)):
            arr = mas[n]
            pts = []
            for i, b in enumerate(view):
                v = arr[start + i]
                if v is not None:
                    pts += [xi(i), yp(v)]
            if len(pts) >= 4:
                self.create_line(*pts, fill=color, width=1)

        # 蜡烛
        bw = max(1.0, min(9.0, step * 0.62))
        for i, b in enumerate(view):
            up = b["close"] >= b["open"]
            color = UP if up else DOWN
            x = xi(i)
            self.create_line(x, yp(b["high"]), x, yp(b["low"]), fill=color)
            y1, y2 = yp(b["open"]), yp(b["close"])
            top, bot = min(y1, y2), max(y1, y2)
            if bot - top < 1:
                bot = top + 1
            if up:
                self.create_rectangle(x - bw / 2, top, x + bw / 2, bot,
                                      fill=color, outline=color)
            else:
                self.create_rectangle(x - bw / 2, top, x + bw / 2, bot,
                                      fill=color, outline=color)

        # 成交量
        vmax = max([b["volume"] for b in view] + [1])
        self.create_line(pad_l, vol_bot, w - pad_r, vol_bot, fill=GRID)
        for i, b in enumerate(view):
            up = b["close"] >= b["open"]
            color = UP if up else DOWN
            vh = (b["volume"] / vmax) * (vol_bot - vol_top)
            x = xi(i)
            self.create_rectangle(x - bw / 2, vol_bot - vh, x + bw / 2, vol_bot,
                                  fill=color, outline="")

        # 预测标记
        hits = total = 0
        for i, b in enumerate(view):
            p = self.preds.get(b["date"])
            if p is None:
                continue
            if self.only_hi and abs(p - 0.5) < self.hi:
                continue
            up_pred = p >= 0.5
            act_up = b["close"] > b["pre_close"]
            hit = up_pred == act_up
            total += 1
            hits += 1 if hit else 0
            conf = abs(p - 0.5)
            size = 4.5 + min(4.0, conf * 60)
            x = xi(i)
            if up_pred:
                y = yp(b["high"]) - 10 - size
                pts = (x, y - size, x - size * 0.85, y + size * 0.7,
                       x + size * 0.85, y + size * 0.7)
            else:
                y = yp(b["low"]) + 10 + size
                pts = (x, y + size, x - size * 0.85, y - size * 0.7,
                       x + size * 0.85, y - size * 0.7)
            if hit:
                self.create_polygon(pts, fill=UP if up_pred else DOWN, outline="")
            else:
                self.create_polygon(pts, fill="", outline=AXIS, width=1)

        # 明日预测
        if has_next:
            x = xi(len(view))
            last = view[-1]
            self.create_line(x - step / 2, price_top, x - step / 2, vol_bot,
                             fill="#2b3542", dash=(2, 3))
            p = self.next_pred
            up_pred = p >= 0.5
            conf = abs(p - 0.5)
            color = UP if up_pred else DOWN
            size = 5 + min(5, conf * 70)
            y = (price_top + price_bot) / 2
            pts = ((x, y - size) if up_pred else (x, y + size),
                   (x - size * 0.85, y + size * 0.7) if up_pred else (x - size * 0.85, y - size * 0.7),
                   (x + size * 0.85, y + size * 0.7) if up_pred else (x + size * 0.85, y - size * 0.7))
            self.create_polygon(*pts, fill=color, outline="")

        # 图例 / 统计
        self.create_text(pad_l + 2, 12,
                         text="▲ 预测涨   ▼ 预测跌    实心=命中 空心=未命中",
                         fill=AXIS, font=FONT_S, anchor="w")
        if total:
            self.create_text(w - pad_r - 2, 12,
                             text="标记 %d · 命中 %d (%.0f%%)" % (total, hits, hits / total * 100),
                             fill=TEXT, font=FONT_S, anchor="e")
        for j, (n, color) in enumerate(((5, MA5), (10, MA10), (20, MA20))):
            lx = pad_l + 2 + j * 62
            self.create_line(lx, 30, lx + 20, 30, fill=color)
            self.create_text(lx + 24, 30, text="MA%d" % n, fill=color,
                             font=FONT_S, anchor="w")

        self._geom = dict(view=view, start=start, xi=xi, yp=yp, step=step,
                          pad_l=pad_l, pad_r=pad_r, w=w, h=h, has_next=has_next,
                          price_top=price_top, price_bot=price_bot)

    # ------------------------------------------------------------ 交互
    def _on_wheel(self, ev):
        if not self.bars:
            return
        if ev.delta > 0:
            self.view_n = max(40, int(self.view_n * 0.85))
        else:
            self.view_n = min(min(260, len(self.bars)), int(self.view_n * 1.18))
        self.offset = min(self.offset, max(0, len(self.bars) - self.view_n))
        self.redraw()

    def _on_press(self, ev):
        self._drag = (ev.x, self.offset)

    def _on_drag(self, ev):
        if not self._drag or not self._geom:
            return
        step = self._geom["step"]
        moved = int((ev.x - self._drag[0]) / max(step, 1))
        self.offset = max(0, min(self._drag[1] + moved,
                                max(0, len(self.bars) - min(self.view_n, len(self.bars)))))
        self.redraw()

    def _on_release(self, ev):
        self._drag = None

    def _on_motion(self, ev):
        if not self._geom:
            return
        g = self._geom
        view = g["view"]
        idx = int((ev.x - g["pad_l"]) / g["step"])
        if idx < 0 or idx >= len(view):
            self.delete("hover")
            return
        b = view[idx]
        x = g["xi"](idx)
        self.delete("hover")
        self.create_line(x, g["price_top"], x, g["price_bot"],
                         fill="#39424e", dash=(2, 2), tags="hover")
        self.create_line(g["pad_l"], ev.y, g["w"] - g["pad_r"], ev.y,
                         fill="#39424e", dash=(2, 2), tags="hover")

        p = self.preds.get(b["date"])
        chg = (b["close"] / b["pre_close"] - 1) * 100 if b["pre_close"] else 0
        lines = [b["date"],
                 "开 %.2f  高 %.2f" % (b["open"], b["high"]),
                 "低 %.2f  收 %.2f" % (b["low"], b["close"]),
                 "涨幅 %+.2f%%  换手 %.2f%%" % (chg, b.get("turnover") or 0)]
        if p is not None:
            lines.append("预测 P(涨)=%.0f%%" % (p * 100))
        text = "\n".join(lines)
        tw, th = 150, 14 * len(lines) + 10
        tx = ev.x + 14 if ev.x < g["w"] - 190 else ev.x - tw - 14
        ty = max(6, min(ev.y - th / 2, g["h"] - th - 6))
        self.create_rectangle(tx, ty, tx + tw, ty + th, fill="#1b222b",
                              outline="#2b3542", tags="hover")
        self.create_text(tx + 8, ty + 5, text=text, fill=FG, anchor="nw",
                         font=FONT_S, tags="hover")


def _ma(bars, n):
    """简单移动平均，前 n-1 个为 None（够画线就行）"""
    out = [None] * len(bars)
    s = 0.0
    for i, b in enumerate(bars):
        s += b["close"]
        if i >= n:
            s -= bars[i - n]["close"]
        if i >= n - 1:
            out[i] = s / n
    return out
