"""次日涨跌预测器 —— tkinter 桌面版

数据：data/stock.db 的 daily_bar（前复权日线） + billboard（龙虎榜）
模型：横截面 XGBoost，每 20 个交易日滚动重训，K 线上标出样本外预测的命中情况

用法：
    python predict_gui.py
"""
import os
import queue
import re
import sys
import threading
import traceback

import tkinter as tk
from tkinter import ttk, messagebox

try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from predict import dbdata                      # noqa: E402
from predict.chart import KLineChart            # noqa: E402
from predict.engine import Engine               # noqa: E402

BG = "#0f1216"
PANEL = "#161a20"
PANEL2 = "#1b2028"
LINE = "#232a33"
FG = "#d7dde5"
SUB = "#8b96a5"
ACC = "#4c9aff"
RED = "#e5484d"
GREEN = "#12a37c"
YELLOW = "#d4b106"

F = "Microsoft YaHei UI"


def mk_label(parent, text="", size=9, color=FG, bold=False, bg=BG, **kw):
    return tk.Label(parent, text=text, bg=bg, fg=color,
                    font=(F, size, "bold" if bold else "normal"), **kw)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("次日涨跌预测 · 横截面 XGBoost + 滚动验证")
        self.geometry("1440x900")
        self.minsize(1140, 720)
        self.configure(bg=BG)

        self.engine = Engine()
        self.names = {}
        self.latest = ""
        self.cands = []
        self.cand_items = {}
        self.q = queue.Queue()
        self.training = False
        self.busy = False
        self.ready = False
        self.current = None
        self.rank_df = None
        self.rank_base = ""
        self.rank_busy = False

        self._style()
        self._build()
        self.after(150, self._boot)
        self._poll()

    # ------------------------------------------------------------ 样式
    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", background=BG, foreground=FG, font=(F, 9))
        st.configure("Treeview", background=PANEL2, fieldbackground=PANEL2,
                     foreground=FG, rowheight=25, borderwidth=0, font=(F, 9))
        st.configure("Treeview.Heading", background=PANEL, foreground=SUB,
                     borderwidth=0, font=(F, 8))
        st.map("Treeview", background=[("selected", "#243346")],
               foreground=[("selected", "#ffffff")])
        st.configure("TProgressbar", background=ACC, troughcolor=PANEL2,
                     borderwidth=0, thickness=3)
        st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                     foreground=FG, arrowcolor=SUB)
        st.configure("Vertical.TScrollbar", background=PANEL2, troughcolor=PANEL,
                     borderwidth=0, arrowcolor=SUB)
        st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 4, 0, 0))
        st.configure("TNotebook.Tab", background=PANEL, foreground=SUB,
                     padding=(16, 5), borderwidth=0, font=(F, 9))
        st.map("TNotebook.Tab", background=[("selected", PANEL2)],
               foreground=[("selected", "#ffffff")])

    # ------------------------------------------------------------ 界面
    def _build(self):
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # ---------- 顶栏
        head = tk.Frame(self, bg=BG, height=54)
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        mk_label(head, "次日涨跌预测", 15, "#ffffff", True).pack(side="left")
        mk_label(head, "横截面 XGBoost · 每 20 日滚动重训 · 样本外标记",
                 9, SUB).pack(side="left", padx=(10, 0), pady=(5, 0))

        self.lbl_state = mk_label(head, "模型：未就绪", 9, SUB)
        self.lbl_state.pack(side="right")
        self.btn_refresh = tk.Button(head, text="刷新数据", command=self._reload_data,
                                     bg=PANEL2, fg=FG, bd=0, relief="flat",
                                     activebackground="#2b3440", activeforeground=FG,
                                     font=(F, 9), padx=12, pady=4, cursor="hand2")
        self.btn_refresh.pack(side="right", padx=8)
        self.btn_train = tk.Button(head, text="重新训练模型", command=self._retrain,
                                   bg=ACC, fg="#08111f", bd=0, relief="flat",
                                   activebackground="#6aa9ff", font=(F, 9, "bold"),
                                   padx=12, pady=4, cursor="hand2")
        self.btn_train.pack(side="right", padx=8)

        # ---------- 主体
        body = tk.Frame(self, bg=BG)
        body.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 6))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)

        left = tk.Frame(body, bg=PANEL, width=336)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        left.grid_propagate(False)
        left.pack_propagate(False)
        self._build_left(left)

        right = tk.Frame(body, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        self._build_right(right)

        # ---------- 底栏
        bar = tk.Frame(self, bg=BG, height=22)
        bar.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 4))
        self.lbl_msg = mk_label(bar, "", 8, SUB)
        self.lbl_msg.pack(side="left")
        self.pb = ttk.Progressbar(bar, mode="determinate", length=180, maximum=100)
        self.pb.pack(side="right")

    def _build_left(self, p):
        pad = {"padx": 12}

        mk_label(p, "龙虎榜 · 净买入前五", 10, "#ffffff", True, PANEL).pack(
            anchor="w", pady=(14, 0), **pad)
        self.lbl_bb = mk_label(p, "读取中 ...", 8, SUB, bg=PANEL)
        self.lbl_bb.pack(anchor="w", **pad)

        self.tree_bb = ttk.Treeview(p, columns=("code", "name", "net", "p"),
                                    show="headings", height=6, selectmode="browse")
        for c, t, w, a in (("code", "代码", 62, "w"), ("name", "名称", 88, "w"),
                           ("net", "净额(万)", 74, "e"), ("p", "P(涨)", 58, "e")):
            self.tree_bb.heading(c, text=t, anchor=a)
            self.tree_bb.column(c, width=w, anchor=a, stretch=False)
        self.tree_bb.pack(fill="x", padx=12, pady=(6, 0))
        self.tree_bb.tag_configure("up", foreground=RED)
        self.tree_bb.tag_configure("down", foreground=GREEN)
        self.tree_bb.tag_configure("flat", foreground=FG)
        self.tree_bb.bind("<<TreeviewSelect>>", self._on_pick)

        tk.Frame(p, bg=LINE, height=1).pack(fill="x", pady=12, padx=12)

        mk_label(p, "手动分析", 10, "#ffffff", True, PANEL).pack(anchor="w", **pad)
        box = tk.Frame(p, bg=PANEL)
        box.pack(fill="x", padx=12, pady=(6, 0))
        self.ent_code = tk.Entry(box, bg="#0d1117", fg=FG, insertbackground=FG,
                                 bd=0, relief="flat", font=(F, 10), width=14)
        self.ent_code.pack(side="left", ipady=5, padx=(0, 6))
        self.ent_code.insert(0, "")
        self.ent_code.bind("<Return>", lambda e: self._analyze_entry())
        tk.Button(box, text="分析", command=self._analyze_entry, bg=PANEL2, fg=FG,
                  bd=0, relief="flat", activebackground="#2b3440",
                  activeforeground=FG, font=(F, 9), padx=12, pady=4,
                  cursor="hand2").pack(side="left")
        mk_label(p, "输入 6 位代码，如 600519 / 300750", 8, SUB, bg=PANEL).pack(
            anchor="w", padx=12, pady=(4, 0))

        tk.Frame(p, bg=LINE, height=1).pack(fill="x", pady=12, padx=12)

        mk_label(p, "模型表现（样本外）", 10, "#ffffff", True, PANEL).pack(
            anchor="w", **pad)
        self.lbl_perf = mk_label(p, "等待训练 ...", 8, SUB, bg=PANEL, justify="left")
        self.lbl_perf.pack(anchor="w", padx=12, pady=(4, 0))

        grid = tk.Frame(p, bg=PANEL)
        grid.pack(fill="x", padx=12, pady=(10, 0))
        self.sp = {}
        opts = (("universe", "股票池（只）", 1000, 400, 3000, 100),
                ("eval_days", "评估天数（日）", 250, 100, 500, 20),
                ("th", "涨跌阈值（%）", 0.5, 0.2, 2.0, 0.1),
                ("hi", "置信门槛", 0.06, 0.02, 0.20, 0.01))
        for i, (key, text, dv, lo, hi, inc) in enumerate(opts):
            mk_label(grid, text, 8, SUB, bg=PANEL).grid(row=i, column=0,
                                                        sticky="w", pady=3)
            sp = tk.Spinbox(grid, from_=lo, to=hi, increment=inc, width=7,
                            bg="#0d1117", fg=FG, buttonbackground=PANEL2,
                            insertbackground=FG, bd=0, relief="flat",
                            font=(F, 9), justify="center")
            sp.delete(0, "end")
            sp.insert(0, dv)
            sp.grid(row=i, column=1, sticky="e", padx=(10, 0), pady=3)
            self.sp[key] = sp
        grid.grid_columnconfigure(1, weight=1)

        mk_label(p, "训练日志", 9, SUB, bg=PANEL).pack(anchor="w", padx=12,
                                                    pady=(12, 2))
        self.log = tk.Text(p, height=8, bg="#0d1117", fg=SUB, bd=0, relief="flat",
                           font=(F, 8), wrap="word", insertbackground=FG)
        self.log.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.log.configure(state="disabled")

    def _build_right(self, p):
        p.grid_rowconfigure(0, weight=1)
        p.grid_columnconfigure(0, weight=1)
        nb = ttk.Notebook(p)
        nb.grid(row=0, column=0, sticky="nsew")
        self.nb = nb

        t1 = tk.Frame(nb, bg=BG)
        t1.grid_rowconfigure(2, weight=1)
        t1.grid_columnconfigure(0, weight=1)
        nb.add(t1, text="  个股分析  ")

        # 股票标题
        top = tk.Frame(t1, bg=BG)
        top.grid(row=0, column=0, sticky="ew")
        self.lbl_name = mk_label(top, "—", 16, "#ffffff", True)
        self.lbl_name.pack(side="left")
        self.lbl_code = mk_label(top, "", 10, SUB)
        self.lbl_code.pack(side="left", padx=(8, 0), pady=(4, 0))
        self.lbl_quote = mk_label(top, "", 10, FG)
        self.lbl_quote.pack(side="left", padx=(16, 0), pady=(4, 0))
        self.lbl_pred = mk_label(top, "", 11, SUB, True)
        self.lbl_pred.pack(side="right", pady=(2, 0))

        # 规则提示 + 显示开关
        bar = tk.Frame(t1, bg=BG)
        bar.grid(row=1, column=0, sticky="ew", pady=(2, 4))
        self.lbl_risk = mk_label(bar, "", 8, SUB)
        self.lbl_risk.pack(side="left")
        self.var_hi = tk.BooleanVar(value=False)
        tk.Checkbutton(bar, text="只标高置信", variable=self.var_hi,
                       command=self._toggle_hi, bg=BG, fg=SUB, selectcolor=PANEL2,
                       activebackground=BG, activeforeground=FG,
                       font=(F, 8), bd=0, highlightthickness=0
                       ).pack(side="right")

        # K 线
        self.chart = KLineChart(t1, height=430)
        self.chart.grid(row=2, column=0, sticky="nsew")

        # 明细表
        tbl = tk.Frame(t1, bg=BG)
        tbl.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.lbl_tbl = mk_label(tbl, "最近预测明细", 9, SUB)
        self.lbl_tbl.pack(anchor="w")
        self.tree = ttk.Treeview(tbl, columns=("d", "c", "chg", "p", "pre", "hit"),
                                 show="headings", height=6)
        for c, t, w, a in (("d", "预测日", 92, "w"), ("c", "收盘", 72, "e"),
                           ("chg", "当日涨跌", 84, "e"), ("p", "P(涨)", 64, "e"),
                           ("pre", "预测", 56, "center"), ("hit", "结果", 60, "center")):
            self.tree.heading(c, text=t, anchor=a)
            self.tree.column(c, width=w, anchor=a)
        self.tree.pack(fill="x", pady=(4, 0))
        self.tree.tag_configure("hit", foreground="#e6edf3")
        self.tree.tag_configure("miss", foreground=SUB)

        self.lbl_stats = mk_label(t1, "", 8, SUB)
        self.lbl_stats.grid(row=4, column=0, sticky="w", pady=(4, 2))

        t2 = tk.Frame(nb, bg=BG)
        nb.add(t2, text="  全市场高置信榜  ")
        self._build_rank(t2)
        nb.bind("<<NotebookTabChanged>>", self._on_tab)

    def _build_rank(self, p):
        p.grid_rowconfigure(2, weight=1)
        p.grid_columnconfigure(0, weight=1)

        bar = tk.Frame(p, bg=BG)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(8, 2))
        self.lbl_rank = mk_label(bar, "进页签后自动计算全市场明日概率", 8, SUB)
        self.lbl_rank.pack(side="left")

        self.btn_rank = tk.Button(bar, text="重新计算", command=lambda: self._refresh_rank(True),
                                  bg=ACC, fg="#08111f", bd=0, relief="flat",
                                  activebackground="#6aa9ff", font=(F, 8, "bold"),
                                  padx=10, pady=3, cursor="hand2")
        self.btn_rank.pack(side="right", padx=(8, 0))

        self.var_rank_risk = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="排除风险票", variable=self.var_rank_risk,
                       command=self._apply_rank_filter, bg=BG, fg=SUB,
                       selectcolor=PANEL2, activebackground=BG,
                       activeforeground=FG, font=(F, 8), bd=0,
                       highlightthickness=0).pack(side="right", padx=6)

        mk_label(bar, "|P-50%| ≥", 8, SUB).pack(side="right")
        self.sp_pmin = tk.Spinbox(bar, from_=0.0, to=0.30, increment=0.01, width=5,
                                  bg="#0d1117", fg=FG, buttonbackground=PANEL2,
                                  insertbackground=FG, bd=0, relief="flat",
                                  font=(F, 8), justify="center",
                                  command=self._apply_rank_filter)
        self.sp_pmin.delete(0, "end")
        self.sp_pmin.insert(0, "0.00")
        self.sp_pmin.pack(side="right", padx=(4, 8))
        self.sp_pmin.bind("<Return>", lambda e: self._apply_rank_filter())

        self.cb_dir = ttk.Combobox(bar, values=("看涨", "看跌", "全部"), width=4,
                                   state="readonly", font=(F, 8))
        self.cb_dir.set("看涨")
        self.cb_dir.pack(side="right", padx=4)
        self.cb_dir.bind("<<ComboboxSelected>>", lambda e: self._apply_rank_filter())

        cols = (("no", "#", 40, "center"), ("code", "代码", 64, "w"),
                ("name", "名称", 92, "w"), ("close", "收盘", 70, "e"),
                ("chg", "涨幅", 70, "e"), ("to", "换手%", 62, "e"),
                ("p", "P(涨)", 60, "e"), ("lv", "置信", 56, "center"),
                ("rk", "分位", 52, "center"), ("risk", "风险提示", 280, "w"))
        wrap = tk.Frame(p, bg=BG)
        wrap.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.tree_rank = ttk.Treeview(wrap, columns=[c[0] for c in cols],
                                      show="headings", height=18)
        for key, text, w, a in cols:
            self.tree_rank.heading(key, text=text, anchor=a)
            self.tree_rank.column(key, width=w, anchor=a, stretch=(key == "risk"))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree_rank.yview)
        self.tree_rank.configure(yscrollcommand=sb.set)
        self.tree_rank.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree_rank.tag_configure("up", foreground=RED)
        self.tree_rank.tag_configure("down", foreground=GREEN)
        self.tree_rank.bind("<Double-1>", self._rank_open)
        self.tree_rank.bind("<Return>", self._rank_open)

        self.lbl_rank2 = mk_label(p, "双击某一行 → 回到「个股分析」看 K 线和历史命中", 8, SUB)
        self.lbl_rank2.grid(row=3, column=0, sticky="w", pady=(4, 2))

    # ------------------------------------------------------------ 启动
    def _boot(self):
        try:
            con = dbdata.connect()
            try:
                self.latest = dbdata.latest_trade_date(con)
                self.names = dbdata.name_map(con)
                self.cands = dbdata.billboard_top(con, 5)
            finally:
                con.close()
        except Exception as e:
            self._log("读取数据库失败：%s" % e)
            self.lbl_state.configure(text="数据库不可用", fg=RED)
            return

        self._fill_bb([dict(c, p_up=None) for c in self.cands])
        self.lbl_bb.configure(text="榜单日期 %s · 净买入前五" % (self.cands[0]["date"] if self.cands else ""))
        threading.Thread(target=self._names_worker, daemon=True).start()

        info = Engine.read_meta()
        if not info:
            self._log("首次运行：开始训练模型（大约 2~4 分钟）")
            self._start_train()
            return
        meta = info.get("meta", {})
        if meta.get("base_date") != self.latest:
            self._log("模型基于 %s，数据已更新到 %s，开始重训"
                      % (meta.get("base_date"), self.latest))
            self._start_train()
            return

        self._apply_meta(info)
        self.lbl_state.configure(text="模型：加载中 ...", fg=SUB)
        threading.Thread(target=self._load_worker, daemon=True).start()

    def _load_worker(self):
        try:
            ok = self.engine.load()
            self.q.put(("loaded", ok))
        except Exception as e:
            self.q.put(("error", "加载模型失败：%s" % e))

    def _names_worker(self):
        try:
            n = dbdata.cached_names()
            if not n:
                n = dbdata.fetch_names()
            if n:
                self.q.put(("names", n))
        except Exception:
            pass

    # ------------------------------------------------------------ 训练
    def _start_train(self):
        if self.training:
            return
        params = self._params()
        self.training = True
        self.ready = False
        self.btn_train.configure(state="disabled", text="训练中 ...")
        self.lbl_state.configure(text="模型：训练中", fg=YELLOW)
        self._log("参数：股票池 %d 只，评估 %d 天，阈值 %.1f%%，置信 %.2f"
                  % (params["universe"], params["eval_days"],
                     params["th"] * 100, params["hi"]))

        def work():
            try:
                eng = Engine(**params)
                eng.prepare(progress=lambda m, pct: self.q.put(("prog", m, pct)))
                self.q.put(("trained", eng))
            except Exception:
                self.q.put(("error", "训练失败：\n" + traceback.format_exc(limit=3)))

        threading.Thread(target=work, daemon=True).start()

    def _retrain(self):
        if self.training:
            return
        if not messagebox.askyesno("重新训练",
                                   "将用当前数据重新训练模型（约 2~4 分钟），期间界面可继续浏览。\n继续吗？"):
            return
        self._start_train()

    def _params(self):
        def num(key, dv, cast=float):
            try:
                return cast(self.sp[key].get())
            except Exception:
                return dv
        return dict(universe=num("universe", 1000, int),
                    eval_days=num("eval_days", 250, int),
                    th=num("th", 0.5) / 100.0,
                    hi=num("hi", 0.06))

    def _apply_meta(self, info):
        meta = info.get("meta", {})
        m = info.get("metrics", {})
        auc = m.get("auc")
        acc = m.get("acc")
        hi = m.get("acc_hi")
        cov = m.get("cov_hi")
        self.lbl_perf.configure(
            text=("AUC %.3f   准确率 %.1f%%\n高置信准确率 %.1f%%（覆盖 %.0f%%）\n"
                  "训练 %s · 股票池 %s 只\n后端 %s · 样本 %s 行")
            % (auc or 0, (acc or 0) * 100, (hi or 0) * 100, (cov or 0) * 100,
               meta.get("trained_at", "")[5:16], meta.get("universe", "-"),
               meta.get("backend", "-"), format(meta.get("samples", 0), ",")))
        self.lbl_state.configure(text="模型：已训练至 %s · %s"
                                 % (meta.get("base_date", ""),
                                    meta.get("backend", "")), fg=SUB)

    # ------------------------------------------------------------ 龙虎榜
    def _fill_bb(self, items):
        self.tree_bb.delete(*self.tree_bb.get_children())
        self.cand_items = {}
        for it in items:
            p = it.get("p_up")
            p_txt = "%.0f%%" % (p * 100) if p is not None else "…"
            net = (it.get("net") or 0) / 10000.0
            tag = "flat"
            if p is not None:
                tag = "up" if p >= 0.5 else "down"
            iid = self.tree_bb.insert(
                "", "end",
                values=(it["code"], it.get("name", ""), "%.0f" % net, p_txt),
                tags=(tag,))
            self.cand_items[iid] = it

    def _refresh_cands(self):
        if not self.ready or not self.cands:
            return

        def work():
            try:
                self.q.put(("cands", self.engine.candidates(self.cands)))
            except Exception as e:
                self.q.put(("error", "候选打分失败：%s" % e))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ 全市场榜
    def _on_tab(self, ev=None):
        try:
            idx = self.nb.index(self.nb.select())
        except Exception:
            return
        if idx == 1 and self.ready and self.rank_df is None:
            self._refresh_rank()

    def _refresh_rank(self, force=False):
        if not self.ready:
            self._log("模型还没就绪，等训练/加载完成")
            return
        if self.rank_busy:
            return
        base = self.engine.meta.get("base_date")
        if not force and self.rank_df is not None and self.rank_base == base:
            self._apply_rank_filter()
            return
        self.rank_busy = True
        self.btn_rank.configure(text="计算中 ...", state="disabled")
        self.lbl_rank.configure(text="正在对全市场算概率，约 20 秒 ...", fg=YELLOW)

        def work():
            try:
                df = self.engine.predict_all(
                    force=force,
                    progress=lambda m, pct: self.q.put(("rankprog", m, pct)))
                self.q.put(("rank", df))
            except Exception:
                self.q.put(("error", "榜单计算失败：\n" + traceback.format_exc(limit=3)))

        threading.Thread(target=work, daemon=True).start()

    def _apply_rank_filter(self):
        df = self.rank_df
        if df is None or len(df) == 0:
            return
        direction = self.cb_dir.get()
        try:
            conf = float(self.sp_pmin.get())
        except Exception:
            conf = 0.0
        base = df[df["amount"].fillna(0) > 0].copy()
        if len(base) == 0:
            return
        base["pct"] = base["p_up"].rank(pct=True)

        pool = base
        if self.var_rank_risk.get():
            pool = pool[pool["risk"].fillna("") == ""]
        if len(pool) == 0:
            pool = base

        if direction == "看涨":
            view = pool[pool["p_up"] >= 0.5]
        elif direction == "看跌":
            view = pool[pool["p_up"] < 0.5]
        else:
            view = pool
        if conf > 0:
            view = view[(view["p_up"] - 0.5).abs() >= conf - 1e-9]

        note = ""
        if len(view) == 0:
            asc = direction == "看跌"
            view = pool.sort_values("p_up", ascending=asc).head(30)
            note = "｜过滤后为空，改列相对%s的 30 只" % ("最弱" if asc else "最强")
        else:
            view = view.sort_values("p_up", ascending=(direction == "看跌")).head(300)

        self.tree_rank.delete(*self.tree_rank.get_children())
        for i, (_, r) in enumerate(view.iterrows(), 1):
            p = float(r["p_up"])
            self.tree_rank.insert("", "end", values=(
                i, r["code"], r["name"] or r["code"], "%.2f" % float(r["close"]),
                "%+.2f%%" % (float(r["chg"]) * 100),
                "%.2f" % float(r["turnover"] or 0),
                "%.1f%%" % (p * 100),
                "强" if abs(p - 0.5) >= 0.10 else ("中" if abs(p - 0.5) >= 0.06 else "弱"),
                "%.0f%%" % (float(r["pct"]) * 100),
                r["risk"] or "—"), tags=("up" if p >= 0.5 else "down",))

        n_all = len(base)
        n_up = int((base["p_up"] >= 0.5).sum())
        self.lbl_rank.configure(
            text="基准日 %s · 全市场 %d 只 · 看涨 %d (%.0f%%) · 均值 P=%.1f%% · 当前 %d 行%s%s"
                 % (base["date"].iloc[0], n_all, n_up, n_up / n_all * 100,
                    base["p_up"].mean() * 100, len(view), note,
                    " · 读缓存" if getattr(self, "rank_cached", False) else ""), fg=SUB)

    def _rank_open(self, ev=None):
        sel = self.tree_rank.selection()
        if not sel:
            return
        vals = self.tree_rank.item(sel[0], "values")
        if len(vals) < 2:
            return
        code = vals[1]
        self.nb.select(0)
        self.ent_code.delete(0, "end")
        self.ent_code.insert(0, code)
        self._analyze(code)

    def _on_pick(self, ev):
        sel = self.tree_bb.selection()
        if not sel:
            return
        it = self.cand_items.get(sel[0])
        if it:
            self._analyze(it["code"])

    # ------------------------------------------------------------ 分析
    def _analyze_entry(self):
        raw = self.ent_code.get().strip()
        digits = re.sub(r"\D", "", raw)
        if len(digits) != 6:
            self._log("代码格式不对：%s（要 6 位数字）" % raw)
            return
        self._analyze(digits)

    def _analyze(self, code):
        if not self.ready:
            self._log("模型还没就绪，等训练/加载完成")
            return
        if self.busy:
            self._log("上一个分析还没结束")
            return
        self.busy = True
        self.current = code
        self.lbl_msg.configure(text="分析 %s ..." % code)

        def work():
            try:
                res = self.engine.analyze([code], bars_days=340)
                self.q.put(("analyzed", code, res))
            except Exception:
                self.q.put(("error", "分析失败：\n" + traceback.format_exc(limit=3)))

        threading.Thread(target=work, daemon=True).start()

    def _show(self, code, res):
        self.busy = False
        r = res.get(code)
        if not r or r.get("rows") is None or len(r["rows"]) == 0:
            self._log("库里没有 %s 的日线，换一只试试" % code)
            self.lbl_msg.configure(text="")
            return

        rows = r["rows"].tail(240).reset_index(drop=True)
        bars = []
        for _, x in rows.iterrows():
            pc = float(x["pre_close"]) or float(x["close"])
            bars.append({
                "date": x["trade_date"], "open": float(x["open"]),
                "high": float(x["high"]), "low": float(x["low"]),
                "close": float(x["close"]), "pre_close": pc,
                "volume": float(x["volume"]), "amount": float(x["amount"]),
                "turnover": float(x["turnover"]) if x["turnover"] == x["turnover"] else 0.0,
                "ret1": float(x["close"]) / pc - 1.0,
            })

        # hist: 第 D 天的概率 -> 预测第 D+1 天，落到下一根蜡烛上
        dates = [b["date"] for b in bars]
        next_of = {dates[i]: dates[i + 1] for i in range(len(dates) - 1)}
        preds = {}
        for d, p in r["hist"].items():
            nd = next_of.get(d)
            if nd:
                preds[nd] = p

        p_next = r.get("p_next")
        name = self.names.get(code, code)
        self.lbl_name.configure(text=name)
        self.lbl_code.configure(text=code)
        last = bars[-1]
        chg = (last["close"] / last["pre_close"] - 1) * 100 if last["pre_close"] else 0
        color = RED if chg >= 0 else GREEN
        self.lbl_quote.configure(
            text="%s 收盘 %.2f   %+.2f%%" % (last["date"], last["close"], chg),
            fg=color)

        if p_next is not None:
            up = p_next >= 0.5
            c = RED if up else GREEN
            conf = abs(p_next - 0.5)
            level = "强" if conf >= 0.10 else ("中" if conf >= self.engine.hi else "弱")
            self.lbl_pred.configure(
                text="明日预测  %s  P(涨)=%.1f%%  ·  %s置信"
                     % ("▲ 涨" if up else "▼ 跌", p_next * 100, level), fg=c)
        else:
            self.lbl_pred.configure(text="明日预测：数据不足", fg=SUB)

        # 规则过滤
        flags = self.engine_risk(rows.iloc[-1])
        self.lbl_risk.configure(
            text="规则提示：" + ("；".join(flags) if flags else "无异常（模型之外没有明显雷点）"),
            fg=YELLOW if flags else SUB)

        self.chart.hi = self.engine.hi
        self.chart.only_hi = bool(self.var_hi.get())
        self.chart.set_data(bars, preds, name=name, code=code, next_pred=p_next)

        # 明细表
        self.tree.delete(*self.tree.get_children())
        shown = 0
        for b in reversed(bars):
            p = preds.get(b["date"])
            if p is None:
                continue
            chg = (b["close"] / b["pre_close"] - 1) * 100 if b["pre_close"] else 0
            up = p >= 0.5
            hit = up == (b["close"] > b["pre_close"])
            self.tree.insert("", "end", values=(
                b["date"], "%.2f" % b["close"], "%+.2f%%" % chg,
                "%.0f%%" % (p * 100), "涨" if up else "跌",
                "命中" if hit else "未中"),
                tags=("hit" if hit else "miss",))
            shown += 1
            if shown >= 60:
                break

        # 统计
        marked = [(b, preds[b["date"]]) for b in bars if b["date"] in preds]
        if marked:
            hits = sum(1 for b, p in marked if (p >= 0.5) == (b["close"] > b["pre_close"]))
            hi_n = sum(1 for b, p in marked if abs(p - 0.5) >= self.engine.hi)
            hi_h = sum(1 for b, p in marked
                       if abs(p - 0.5) >= self.engine.hi
                       and (p >= 0.5) == (b["close"] > b["pre_close"]))
            self.lbl_stats.configure(
                text="近 %d 个交易日的样本外标记：命中 %d（%.1f%%）　"
                     "其中高置信 %d 个，命中 %d（%.1f%%）"
                     % (len(marked), hits, hits / len(marked) * 100,
                        hi_n, hi_h, (hi_h / hi_n * 100) if hi_n else 0))
        else:
            self.lbl_stats.configure(text="这只票不在模型的训练股票池内，暂无历史标记")
        self.lbl_msg.configure(text="")

    def engine_risk(self, row):
        from predict.engine import _risk
        return _risk(row, self.engine.market)

    def _toggle_hi(self):
        self.chart.only_hi = bool(self.var_hi.get())
        self.chart.hi = self.engine.hi
        self.chart.redraw()

    # ------------------------------------------------------------ 消息
    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                self._handle(msg)
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "prog":
            self._log("[%3d%%] %s" % (msg[2], msg[1]))
            self.pb.configure(value=msg[2])
        elif kind == "trained":
            self.engine = msg[1]
            self.training = False
            self.ready = True
            self.rank_df = None
            self.btn_train.configure(state="normal", text="重新训练模型")
            info = {"meta": self.engine.meta, "metrics": self.engine.metrics}
            self._apply_meta(info)
            self.pb.configure(value=100)
            self._log("训练完成，用时 %s 秒" % self.engine.meta.get("seconds"))
            self.lbl_msg.configure(text="模型已就绪")
            self._refresh_cands()
            if self.cands and not self.current:
                self._analyze(self.cands[0]["code"])
        elif kind == "loaded":
            if msg[1]:
                self.ready = True
                self.rank_df = None
                self._log("模型已加载（%s）" % self.engine.meta.get("base_date"))
                self.lbl_state.configure(
                    text="模型：已训练至 %s · %s"
                         % (self.engine.meta.get("base_date"),
                            self.engine.meta.get("backend", "")), fg=SUB)
                self._apply_meta({"meta": self.engine.meta,
                                  "metrics": self.engine.metrics})
                self._refresh_cands()
                if self.cands:
                    self._analyze(self.cands[0]["code"])
            else:
                self._log("没有可用模型，开始训练")
                self._start_train()
        elif kind == "cands":
            self._fill_bb(msg[1])
        elif kind == "rankprog":
            self.rank_cached = str(msg[1]).startswith("读缓存")
            self.lbl_rank.configure(text="%s（%d%%）" % (msg[1], msg[2]))
        elif kind == "rank":
            self.rank_busy = False
            self.btn_rank.configure(text="重新计算", state="normal")
            self.rank_df = msg[1]
            self.rank_base = self.engine.meta.get("base_date")
            if self.rank_df is None or len(self.rank_df) == 0:
                self.lbl_rank.configure(text="没有取到数据，先更新日线仓库", fg=RED)
                return
            self.rank_df["risk"] = self.rank_df["risk"].fillna("")
            self._apply_rank_filter()
        elif kind == "names":
            self.names.update(msg[1])
            if self.current and self.names.get(self.current):
                self.lbl_name.configure(text=self.names[self.current])
            for iid, it in self.cand_items.items():
                it["name"] = it.get("name") or self.names.get(it["code"], "")
                vals = list(self.tree_bb.item(iid, "values"))
                if len(vals) == 4 and vals[1] in ("", it["code"]):
                    vals[1] = it["name"]
                    self.tree_bb.item(iid, values=vals)
        elif kind == "analyzed":
            self._show(msg[1], msg[2])
        elif kind == "error":
            self.busy = False
            self.training = False
            self.rank_busy = False
            self.btn_train.configure(state="normal", text="重新训练模型")
            try:
                self.btn_rank.configure(state="normal", text="重新计算")
            except Exception:
                pass
            self._log(msg[1])
            self.lbl_state.configure(text="模型：异常", fg=RED)
            self.lbl_msg.configure(text="出错了，详见日志")

    def _log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        # 只留最近 400 行，避免越跑越卡
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 400:
            self.log.delete("1.0", "%d.0" % (lines - 400))
        self.log.configure(state="disabled")

    def _reload_data(self):
        try:
            con = dbdata.connect()
            try:
                self.latest = dbdata.latest_trade_date(con)
                self.names = dbdata.name_map(con)
                self.cands = dbdata.billboard_top(con, 5)
            finally:
                con.close()
        except Exception as e:
            self._log("刷新失败：%s" % e)
            return
        self._fill_bb([dict(c, p_up=None) for c in self.cands])
        self.lbl_bb.configure(text="榜单日期 %s · 净买入前五"
                              % (self.cands[0]["date"] if self.cands else ""))
        base = self.engine.meta.get("base_date") if self.engine.meta else ""
        if base and base != self.latest:
            self._log("数据已更新到 %s，模型基于 %s，建议重新训练" % (self.latest, base))
            self.lbl_state.configure(text="模型：数据已更新，建议重训", fg=YELLOW)
        else:
            self._log("数据日期 %s，模型已是最新" % self.latest)
        self._refresh_cands()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
