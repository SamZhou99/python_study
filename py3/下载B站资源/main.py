# -*- coding: utf-8 -*-
"""
B 站资源下载器（tkinter GUI）
运行：python main.py
"""

import os
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import bilibili as bili

APP_TITLE = "B 站资源下载器"


def fmt_duration(sec: int) -> str:
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(APP_TITLE)
        root.geometry("780x700")
        root.minsize(720, 640)

        self.info: bili.VideoInfo | None = None
        self.video_streams: list[bili.Stream] = []
        self.audio_streams: list[bili.Stream] = []
        self.parts: list[bili.Part] = []
        self.worker: threading.Thread | None = None
        self.cancel = False
        self.q: queue.Queue = queue.Queue()

        self._build_ui()
        self.root.after(120, self._poll_queue)

    # ---------- 界面 ----------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 6}

        # 1. 链接
        top = ttk.LabelFrame(self.root, text="视频链接")
        top.pack(fill="x", **pad)
        self.entry_url = ttk.Entry(top)
        self.entry_url.pack(side="left", fill="x", expand=True, padx=8, pady=8)
        self.entry_url.insert(0, "https://www.bilibili.com/video/BV1M8aE67E8Q/")
        self.btn_paste = ttk.Button(top, text="粘贴", command=self.on_paste)
        self.btn_paste.pack(side="left", padx=(0, 8))
        self.btn_parse = ttk.Button(top, text="解析视频", command=self.on_parse)
        self.btn_parse.pack(side="left", padx=8)

        # 2. 信息
        info_frame = ttk.LabelFrame(self.root, text="视频信息")
        info_frame.pack(fill="x", **pad)
        self.lbl_title = ttk.Label(info_frame, text="未解析", wraplength=700,
                                   foreground="#333")
        self.lbl_title.pack(anchor="w", padx=8, pady=(6, 0))
        self.lbl_meta = ttk.Label(info_frame, text="")
        self.lbl_meta.pack(anchor="w", padx=8, pady=(0, 6))

        # 分 P
        row_part = ttk.Frame(info_frame)
        row_part.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Label(row_part, text="分 P：").pack(side="left")
        self.combo_part = ttk.Combobox(row_part, state="readonly", width=60)
        self.combo_part.pack(side="left", fill="x", expand=True)
        self.combo_part.bind("<<ComboboxSelected>>", self.on_part_change)

        # 3. 下载选项
        opt = ttk.LabelFrame(self.root, text="下载选项")
        opt.pack(fill="x", **pad)

        # 保存目录
        row_dir = ttk.Frame(opt)
        row_dir.pack(fill="x", padx=8, pady=6)
        ttk.Label(row_dir, text="保存目录：").pack(side="left")
        self.entry_dir = ttk.Entry(row_dir)
        self.entry_dir.pack(side="left", fill="x", expand=True, padx=6)
        self.entry_dir.insert(0, os.path.join(os.path.expanduser("~"), "Desktop"))
        ttk.Button(row_dir, text="浏览…", command=self.on_browse_dir).pack(side="left")

        # 模式
        row_mode = ttk.Frame(opt)
        row_mode.pack(fill="x", padx=8, pady=4)
        self.var_mode = tk.StringVar(value="audio")
        ttk.Radiobutton(row_mode, text="仅下载音频", variable=self.var_mode,
                        value="audio", command=self._toggle_mode).pack(side="left", padx=(0, 20))
        ttk.Radiobutton(row_mode, text="下载视频（合并音视频 MP4）", variable=self.var_mode,
                        value="video", command=self._toggle_mode).pack(side="left")

        # 清晰度 / 音频质量 / 音频格式
        row_q = ttk.Frame(opt)
        row_q.pack(fill="x", padx=8, pady=4)
        ttk.Label(row_q, text="视频清晰度：").grid(row=0, column=0, sticky="w")
        self.combo_video = ttk.Combobox(row_q, state="readonly", width=34)
        self.combo_video.grid(row=0, column=1, padx=(0, 16))
        ttk.Label(row_q, text="音频质量：").grid(row=0, column=2, sticky="w")
        self.combo_audio = ttk.Combobox(row_q, state="readonly", width=26)
        self.combo_audio.grid(row=0, column=3)

        row_af = ttk.Frame(opt)
        row_af.pack(fill="x", padx=8, pady=4)
        ttk.Label(row_af, text="音频格式：").pack(side="left")
        self.combo_afmt = ttk.Combobox(row_af, state="readonly", width=10,
                                       values=["m4a", "mp3"])
        self.combo_afmt.set("mp3")
        self.combo_afmt.pack(side="left", padx=(0, 20))
        ttk.Label(row_af, text="Cookie（可选，登录后可下高清；填 SESSDATA 等）：",
                  foreground="#666").pack(side="left")
        self.entry_cookie = ttk.Entry(row_af)
        self.entry_cookie.pack(side="left", fill="x", expand=True, padx=6)

        # 4. 进度
        prog = ttk.LabelFrame(self.root, text="下载进度")
        prog.pack(fill="x", **pad)
        self.bar = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.bar.pack(fill="x", padx=8, pady=(8, 2))
        self.lbl_pct = ttk.Label(prog, text="0%")
        self.lbl_pct.pack(anchor="w", padx=8, pady=(0, 6))

        # 5. 日志
        log_frame = ttk.LabelFrame(self.root, text="日志")
        log_frame.pack(fill="both", expand=True, **pad)
        self.txt_log = tk.Text(log_frame, height=10, wrap="word", state="disabled",
                               background="#1e1e1e", foreground="#d4d4d4",
                               insertbackground="#d4d4d4")
        scroll = ttk.Scrollbar(log_frame, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        self.txt_log.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=6)
        scroll.pack(side="right", fill="y", pady=6)

        # 6. 底部按钮
        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", **pad)
        self.btn_start = ttk.Button(bottom, text="开始下载", command=self.on_start)
        self.btn_start.pack(side="left", padx=8)
        self.btn_cancel = ttk.Button(bottom, text="取消", command=self.on_cancel,
                                     state="disabled")
        self.btn_cancel.pack(side="left", padx=8)
        ttk.Button(bottom, text="打开保存目录", command=self.on_open_dir).pack(side="right", padx=8)

        self._toggle_mode()

    # ---------- 事件 ----------
    def _toggle_mode(self):
        is_audio = self.var_mode.get() == "audio"
        self.combo_video.configure(state="disabled" if is_audio else "readonly")
        self.combo_afmt.configure(state="readonly" if is_audio else "disabled")

    def on_paste(self):
        """读取系统剪贴板文本并填入链接框"""
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            messagebox.showinfo("提示", "剪贴板为空或不是文本内容")
            return
        if not text:
            messagebox.showinfo("提示", "剪贴板为空")
            return
        self.entry_url.delete(0, "end")
        self.entry_url.insert(0, text)
        self.log(f"已粘贴剪贴板内容：{text}")

    def on_browse_dir(self):
        d = filedialog.askdirectory(initialdir=self.entry_dir.get() or os.path.expanduser("~"))
        if d:
            self.entry_dir.delete(0, "end")
            self.entry_dir.insert(0, d)

    def log(self, msg: str):
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", msg + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def set_busy(self, busy: bool):
        self.btn_parse.configure(state="disabled" if busy else "normal")
        self.btn_start.configure(state="disabled" if busy else "normal")
        self.btn_cancel.configure(state="normal" if busy else "disabled")

    def on_parse(self):
        url = self.entry_url.get().strip()
        if not url:
            messagebox.showwarning("提示", "请先输入 B 站视频链接")
            return
        self.log("正在解析视频…")
        self.set_busy(True)
        self.cancel = False

        def work():
            try:
                info = bili.fetch_video_info(url, self.entry_cookie.get().strip())
                self.q.put(("info", info))
            except bili.BilibiliError as e:
                self.q.put(("error", str(e)))
            except Exception as e:
                self.q.put(("error", f"未知错误: {e}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def on_part_change(self, _evt=None):
        if not self.info or not self.parts:
            return
        idx = self.combo_part.current()
        if idx < 0:
            return
        part = self.parts[idx]
        self.log(f"切换分 P：{part.title}，重新获取流地址…")
        self.set_busy(True)

        def work():
            try:
                bili.refresh_playurl(self.info, part.cid, self.entry_cookie.get().strip())
                self.q.put(("streams", None))
            except bili.BilibiliError as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def on_start(self):
        if not self.info:
            messagebox.showwarning("提示", "请先解析视频")
            return
        out_dir = self.entry_dir.get().strip()
        if not out_dir or not os.path.isdir(out_dir):
            messagebox.showwarning("提示", "保存目录不存在，请重新选择")
            return

        mode = self.var_mode.get()
        video = None
        if mode == "video":
            vi = self.combo_video.current()
            if vi < 0 or vi >= len(self.video_streams):
                messagebox.showwarning("提示", "请选择视频清晰度")
                return
            video = self.video_streams[vi]
        ai = self.combo_audio.current()
        if ai < 0 or ai >= len(self.audio_streams):
            messagebox.showwarning("提示", "请选择音频质量")
            return
        audio = self.audio_streams[ai]

        part_idx = self.combo_part.current()
        part = self.parts[part_idx] if part_idx >= 0 else self.info.parts[0]
        audio_fmt = self.combo_afmt.get() or "mp3"
        cookie = self.entry_cookie.get().strip()

        self.bar["value"] = 0
        self.lbl_pct.configure(text="0%")
        self.set_busy(True)
        self.cancel = False

        def work():
            try:
                path = bili.download_media(
                    self.info, part, mode, video, audio, out_dir, audio_fmt, cookie,
                    done_cb=lambda done, total: self.q.put(("progress", done, total)),
                    log_cb=lambda m: self.q.put(("log", m)),
                    cancel_check=lambda: self.cancel,
                    transcode_cb=lambda done, total: self.q.put(("transcode", done, total)),
                )
                self.q.put(("done", path))
            except bili.BilibiliError as e:
                self.q.put(("error", str(e)))
            except Exception as e:
                self.q.put(("error", f"未知错误: {e}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def on_cancel(self):
        self.cancel = True
        self.log("正在取消…")

    def on_open_dir(self):
        d = self.entry_dir.get().strip()
        if os.path.isdir(d):
            os.startfile(d)  # noqa
        else:
            messagebox.showwarning("提示", "目录不存在")

    # ---------- 队列轮询 ----------
    def _poll_queue(self):
        try:
            while True:
                evt = self.q.get_nowait()
                kind = evt[0]
                if kind == "info":
                    self._fill_info(evt[1])
                elif kind == "streams":
                    self._fill_streams()
                elif kind == "log":
                    self.log(evt[1])
                elif kind == "progress":
                    self._update_progress(evt[1], evt[2])
                elif kind == "transcode":
                    self._update_transcode(evt[1], evt[2])
                elif kind == "done":
                    self.set_busy(False)
                    self.bar["value"] = 100
                    self.lbl_pct.configure(text="100%")
                    self.log("全部完成 ✅")
                    messagebox.showinfo(APP_TITLE, f"下载完成：\n{evt[1]}")
                elif kind == "error":
                    self.set_busy(False)
                    self.log("❌ " + evt[1])
                    messagebox.showerror("出错了", evt[1])
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _fill_info(self, info: bili.VideoInfo):
        self.info = info
        self.parts = info.parts
        self.lbl_title.configure(text=info.title)
        self.lbl_meta.configure(
            text=f"UP主：{info.owner}    时长：{fmt_duration(info.duration)}    "
                 f"BV：{info.bvid}    分P：{len(info.parts)}"
        )
        self.combo_part["values"] = [
            f"{p.title}（{fmt_duration(p.duration)}）" for p in info.parts
        ]
        self.combo_part.current(0)
        self._fill_streams()
        self.set_busy(False)
        self.log(f"解析成功：{info.title}")

    def _fill_streams(self):
        if not self.info:
            return
        self.video_streams = self.info.videos
        self.audio_streams = self.info.audios

        self.combo_video["values"] = [bili.quality_label(s) for s in self.video_streams]
        if self.video_streams:
            self.combo_video.current(0)
        self.combo_audio["values"] = [bili.audio_label(s) for s in self.audio_streams]
        if self.audio_streams:
            self.combo_audio.current(0)
        self._toggle_mode()
        self.set_busy(False)
        self.log(f"可用视频档：{len(self.video_streams)}，音频档：{len(self.audio_streams)}")

    def _update_transcode(self, done: float, total: int):
        """转码阶段进度：按已处理时长 / 总时长显示"""
        if total > 0:
            pct = min(100, done / total * 100)
            self.bar["value"] = pct
            self.lbl_pct.configure(
                text=f"转码中 {fmt_duration(int(done))} / {fmt_duration(total)}  ({pct:.1f}%)")
        else:
            self.lbl_pct.configure(text="转码中…")

    def _update_progress(self, done: int, total: int):
        if total > 0:
            pct = min(100, done / total * 100)
            self.bar["value"] = pct
            self.lbl_pct.configure(text=f"{pct:.1f}%  {done / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB")
        else:
            self.bar["value"] = 0
            self.lbl_pct.configure(text=f"{done / 1024 / 1024:.1f} MB")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
