#!/usr/bin/env python3
"""YouTube 下载器 · Tkinter 原生桌面窗口。

启动：
    .venv/bin/python desktop.py

与 Web GUI（gui.py）、命令行（main.py）共用 ytdl/service.py 的任务队列与下载核心。
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ytdl import __version__, service  # noqa: E402
from ytdl.config import DEFAULT_OUTPUT_DIR, DEFAULT_SUB_LANGS  # noqa: E402

# 颜色
C_GREEN = "#1f9d55"
C_RED = "#d93025"
C_AMBER = "#b7791f"
C_GRAY = "#8e8e93"
C_BLUE = "#0a84ff"

# 状态 -> (图标, 颜色, 文案)
STATUS_META: dict[str, tuple[str, str, str]] = {
    "queued": ("◌", C_GRAY, "排队中"),
    "running": ("↓", C_BLUE, "下载中"),
    "done": ("✓", C_GREEN, "已完成"),
    "error": ("✕", C_RED, "失败"),
    "canceled": ("⊘", C_GRAY, "已取消"),
}

# 下拉框选项（值 -> 显示文本）
QUALITY_OPTIONS = [
    ("best", "最佳画质（自动）"),
    ("2160p", "2160p · 4K"),
    ("1440p", "1440p · 2K"),
    ("1080p", "1080p · 全高清"),
    ("720p", "720p · 高清"),
    ("480p", "480p"),
    ("360p", "360p"),
]
CONTAINER_OPTIONS = [
    ("mp4", "mp4（兼容性最好）"),
    ("mkv", "mkv"),
    ("webm", "webm"),
]
AUDIO_FORMAT_OPTIONS = [
    ("mp3", "mp3"),
    ("m4a", "m4a（无损提取）"),
    ("wav", "wav"),
    ("flac", "flac"),
    ("opus", "opus"),
]
AUDIO_QUALITY_OPTIONS = [
    ("0", "最佳（推荐）"),
    ("320", "320 kbps"),
    ("256", "256 kbps"),
    ("192", "192 kbps"),
    ("128", "128 kbps"),
    ("96", "96 kbps"),
]
BROWSER_OPTIONS = [
    ("", "不使用"),
    ("chrome", "Chrome"),
    ("safari", "Safari"),
    ("firefox", "Firefox"),
    ("edge", "Edge"),
    ("brave", "Brave"),
    ("chromium", "Chromium"),
    ("opera", "Opera"),
    ("vivaldi", "Vivaldi"),
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "mode": "video",
    "quality": "best",
    "container": "mp4",
    "audio_format": "mp3",
    "audio_quality": "0",
    "sub_langs": ",".join(DEFAULT_SUB_LANGS),
    "write_subs": False,
    "auto_subs": False,
    "embed_subs": False,
    "embed_thumbnail": False,
    "embed_metadata": False,
    "proxy": "",
    "cookies_browser": "",
    "cookies_file": "",
    "output_dir": "",
    "rate_limit": "",
    "fragments": "4",
    "filename_template": "",
    "playlist_items": "",
    "playlist": False,
    "archive": False,
    "force": False,
    "open_after": False,
}


# ---------------------------------------------------------------------- #
# 工具函数
# ---------------------------------------------------------------------- #
def fmt_bytes(n: float | int | None) -> str:
    if n is None:
        return "—"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def fmt_duration(sec: float | int | None) -> str:
    if sec is None:
        return "—"
    total = int(sec)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def settings_path() -> Path:
    override = os.environ.get("YTDL_SETTINGS_FILE")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "YouTube Downloader"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "YouTube Downloader"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "youtube-downloader"
    return base / "settings.json"


def _luminance(widget: tk.Misc, color: str) -> float:
    r, g, b = widget.winfo_rgb(color)
    return (r * 0.299 + g * 0.587 + b * 0.114) / 65535.0


# ---------------------------------------------------------------------- #
# 主窗口
# ---------------------------------------------------------------------- #
class DownloaderApp:
    POLL_MS = 150

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.manager = service.TaskManager()
        self._bg_queue: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._cards: dict[str, dict[str, Any]] = {}
        self._order_sig: tuple[str, ...] = ()
        self._log_windows: dict[str, dict[str, Any]] = {}
        self._open_after_dirs: dict[str, str] = {}
        self._busy_info = False
        self._after_id: str | None = None
        self._closing = False
        self._height_before_advanced: int | None = None
        self._base_canvas_height = 220

        self._setup_window()
        self._setup_fonts()
        self._setup_vars()
        self._load_settings()
        self._build_ui()
        self._apply_mode()
        self._apply_advanced()
        self._update_env_labels()
        self._start_network_check()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Command-Return>", lambda _e: self._start_download())
        self.root.bind("<Control-Return>", lambda _e: self._start_download())
        self._after_id = self.root.after(self.POLL_MS, self._poll)

    # ------------------------------------------------------------------ #
    # 初始化
    # ------------------------------------------------------------------ #
    def _setup_window(self) -> None:
        self.root.title("YouTube 下载器")
        width, height = 1080, 900
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(width, max(900, screen_w - 80))
        height = min(height, max(680, screen_h - 120))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 3)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(920, 680)

    def _setup_fonts(self) -> None:
        base = tkfont.nametofont("TkDefaultFont")
        self.font_base = base
        base_family = base.actual("family")
        base_size = base.actual("size")
        try:
            families = set(tkfont.families(self.root))
        except tk.TclError:
            families = set()
        cjk_family = next(
            (
                f
                for f in ("PingFang SC", "Hiragino Sans GB", "Heiti SC", "Microsoft YaHei UI", "Microsoft YaHei")
                if f in families
            ),
            base_family,
        )
        mono_family = next(
            (f for f in ("Menlo", "Monaco", "SF Mono", "Consolas", "Cascadia Mono") if f in families),
            "Courier",
        )

        self.font_title = tkfont.Font(family=cjk_family, size=22, weight="bold")
        self.font_sub = tkfont.Font(family=cjk_family, size=12)
        self.font_bold = tkfont.Font(family=base_family, size=base_size, weight="bold")
        self.font_small = tkfont.Font(family=base_family, size=max(10, base_size - 2))
        self.font_icon = tkfont.Font(family=cjk_family, size=16, weight="bold")
        self.font_log = tkfont.Font(family=mono_family, size=11)

        # 原生系统外观（浅色/深色）下适配自绘控件的字段配色
        try:
            sys_bg = self.root.cget("background")
            dark = _luminance(self.root, sys_bg) < 0.5
        except tk.TclError:
            dark = False
        if dark:
            self.field_bg, self.field_fg, self.field_border = "#2c2c2e", "#f2f2f7", "#48484a"
            self.log_bg, self.log_fg = "#1c1c1e", "#e5e5ea"
        else:
            self.field_bg, self.field_fg, self.field_border = "#ffffff", "#1c1c1e", "#c7c7cc"
            self.log_bg, self.log_fg = "#fbfbfd", "#1c1c1e"

    def _setup_vars(self) -> None:
        self.mode_var = tk.StringVar(value="video")
        self.sub_langs_var = tk.StringVar()
        self.write_subs_var = tk.BooleanVar()
        self.auto_subs_var = tk.BooleanVar()
        self.embed_subs_var = tk.BooleanVar()
        self.embed_thumbnail_var = tk.BooleanVar()
        self.embed_metadata_var = tk.BooleanVar()

        self.proxy_var = tk.StringVar()
        self.cookies_file_var = tk.StringVar()
        self.output_dir_var = tk.StringVar()
        self.rate_limit_var = tk.StringVar()
        self.fragments_var = tk.StringVar(value="4")
        self.filename_template_var = tk.StringVar()
        self.playlist_items_var = tk.StringVar()
        self.playlist_var = tk.BooleanVar()
        self.archive_var = tk.BooleanVar()
        self.force_var = tk.BooleanVar()
        self.open_after_var = tk.BooleanVar()
        self.show_advanced_var = tk.BooleanVar(value=False)

        self.combos: dict[str, ttk.Combobox] = {}

    def _make_combo(self, parent: tk.Misc, options: list[tuple[str, str]], value: str, width: int = 20) -> ttk.Combobox:
        display = dict(options).get(value, options[0][1])
        var = tk.StringVar(value=display)
        combo = ttk.Combobox(
            parent,
            textvariable=var,
            values=[d for _, d in options],
            state="readonly",
            width=width,
            font=self.font_base,
        )
        combo._opt_pairs = options  # type: ignore[attr-defined]
        combo._opt_var = var  # type: ignore[attr-defined]
        return combo

    def _combo_get(self, name: str) -> str:
        combo = self.combos[name]
        display = combo._opt_var.get()  # type: ignore[attr-defined]
        for value, text in combo._opt_pairs:  # type: ignore[attr-defined]
            if text == display:
                return value
        return combo._opt_pairs[0][0]  # type: ignore[attr-defined]

    def _combo_set(self, name: str, value: str) -> None:
        combo = self.combos[name]
        options = combo._opt_pairs  # type: ignore[attr-defined]
        display = dict(options).get(value)
        if display is not None:
            combo._opt_var.set(display)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ #
    # 设置读写
    # ------------------------------------------------------------------ #
    def _collect_settings(self) -> dict[str, Any]:
        return {
            "mode": self.mode_var.get(),
            "quality": self._combo_get("quality"),
            "container": self._combo_get("container"),
            "audio_format": self._combo_get("audio_format"),
            "audio_quality": self._combo_get("audio_quality"),
            "sub_langs": self.sub_langs_var.get().strip(),
            "write_subs": bool(self.write_subs_var.get()),
            "auto_subs": bool(self.auto_subs_var.get()),
            "embed_subs": bool(self.embed_subs_var.get()),
            "embed_thumbnail": bool(self.embed_thumbnail_var.get()),
            "embed_metadata": bool(self.embed_metadata_var.get()),
            "proxy": self.proxy_var.get().strip(),
            "cookies_browser": self._combo_get("cookies_browser"),
            "cookies_file": self.cookies_file_var.get().strip(),
            "output_dir": self.output_dir_var.get().strip(),
            "rate_limit": self.rate_limit_var.get().strip(),
            "fragments": self.fragments_var.get().strip() or "4",
            "filename_template": self.filename_template_var.get().strip(),
            "playlist_items": self.playlist_items_var.get().strip(),
            "playlist": bool(self.playlist_var.get()),
            "archive": bool(self.archive_var.get()),
            "force": bool(self.force_var.get()),
            "open_after": bool(self.open_after_var.get()),
        }

    def _payload(self) -> dict[str, Any]:
        s = self._collect_settings()
        return {
            "quality": s["quality"],
            "container": s["container"],
            "audio_only": s["mode"] == "audio",
            "audio_format": s["audio_format"],
            "audio_quality": s["audio_quality"],
            "sub_langs": s["sub_langs"],
            "write_subs": s["write_subs"],
            "auto_subs": s["auto_subs"],
            "embed_subs": s["embed_subs"],
            "embed_thumbnail": s["embed_thumbnail"],
            "embed_metadata": s["embed_metadata"],
            "proxy": s["proxy"] or None,
            "cookies_from_browser": s["cookies_browser"] or None,
            "cookies_file": s["cookies_file"] or None,
            "output_dir": s["output_dir"],
            "rate_limit": s["rate_limit"] or None,
            "concurrent_fragments": s["fragments"],
            "filename_template": s["filename_template"] or None,
            "playlist_items": s["playlist_items"] or None,
            "playlist": s["playlist"],
            "archive": s["archive"],
            "force": s["force"],
        }

    def _load_settings(self) -> None:
        data = dict(DEFAULT_SETTINGS)
        try:
            raw = json.loads(settings_path().read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in data:
                    if key in raw:
                        data[key] = raw[key]
        except (OSError, ValueError):
            pass

        if data["mode"] not in ("video", "audio"):
            data["mode"] = "video"
        self.mode_var.set(data["mode"])
        self._pending_settings = data

    def _apply_saved_settings(self) -> None:
        data = getattr(self, "_pending_settings", {})
        if not data:
            return
        self._combo_set("quality", str(data.get("quality", "best")))
        self._combo_set("container", str(data.get("container", "mp4")))
        self._combo_set("audio_format", str(data.get("audio_format", "mp3")))
        self._combo_set("audio_quality", str(data.get("audio_quality", "0")))
        self._combo_set("cookies_browser", str(data.get("cookies_browser", "")))
        self.sub_langs_var.set(str(data.get("sub_langs", "")))
        self.write_subs_var.set(bool(data.get("write_subs")))
        self.auto_subs_var.set(bool(data.get("auto_subs")))
        self.embed_subs_var.set(bool(data.get("embed_subs")))
        self.embed_thumbnail_var.set(bool(data.get("embed_thumbnail")))
        self.embed_metadata_var.set(bool(data.get("embed_metadata")))
        self.proxy_var.set(str(data.get("proxy", "")))
        self.cookies_file_var.set(str(data.get("cookies_file", "")))
        self.output_dir_var.set(str(data.get("output_dir", "")))
        self.rate_limit_var.set(str(data.get("rate_limit", "")))
        self.fragments_var.set(str(data.get("fragments", "4")))
        self.filename_template_var.set(str(data.get("filename_template", "")))
        self.playlist_items_var.set(str(data.get("playlist_items", "")))
        self.playlist_var.set(bool(data.get("playlist")))
        self.archive_var.set(bool(data.get("archive")))
        self.force_var.set(bool(data.get("force")))
        self.open_after_var.set(bool(data.get("open_after")))

    def _save_settings(self) -> None:
        try:
            path = settings_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self._collect_settings(), ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # 界面搭建
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        self.outer = ttk.Frame(self.root, padding=(18, 14, 18, 10))
        self.outer.pack(fill="both", expand=True)
        self.outer.columnconfigure(0, weight=1)
        self.outer.rowconfigure(4, weight=1)

        self._build_header(self.outer, row=0)
        self._build_url_section(self.outer, row=1)
        self._build_settings_section(self.outer, row=2)
        self._build_advanced_section(self.outer, row=3)
        self._build_queue_section(self.outer, row=4)
        self._build_footer(self.outer, row=5)

        self._apply_saved_settings()

    # ---- 顶部标题与环境状态 ---- #
    def _build_header(self, parent: ttk.Frame, row: int) -> None:
        header = ttk.Frame(parent)
        header.grid(row=row, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)

        left = ttk.Frame(header)
        left.grid(row=0, column=0, sticky="w")
        ttk.Label(left, text="YouTube 下载器", font=self.font_title).pack(anchor="w")
        ttk.Label(left, text="粘贴链接 · 选择画质 · 一键保存到本地", font=self.font_sub, foreground=C_GRAY).pack(
            anchor="w", pady=(2, 0)
        )

        right = ttk.Frame(header)
        right.grid(row=0, column=1, sticky="e")
        self.ytdlp_label = ttk.Label(right, text="yt-dlp …", font=self.font_small, foreground=C_GRAY)
        self.ytdlp_label.pack(side="left", padx=(0, 14))
        self.ffmpeg_label = ttk.Label(right, text="● ffmpeg 检测中…", font=self.font_small, foreground=C_GRAY)
        self.ffmpeg_label.pack(side="left", padx=(0, 14))
        self.net_label = ttk.Label(right, text="● 检测网络中…", font=self.font_small, foreground=C_GRAY)
        self.net_label.pack(side="left", padx=(0, 8))
        self.check_btn = ttk.Button(right, text="重新检测", command=self._start_network_check, width=8)
        self.check_btn.pack(side="left")

    def _update_env_labels(self) -> None:
        env = service.environment_status()
        self._env = env
        self.ytdlp_label.configure(text=f"yt-dlp {env['yt_dlp_version']}")
        if env.get("ffmpeg_path"):
            self.ffmpeg_label.configure(text="● ffmpeg 就绪", foreground=C_GREEN)
        else:
            self.ffmpeg_label.configure(text="● 未找到 ffmpeg", foreground=C_RED)
        self._refresh_footer(env)

    def _refresh_footer(self, env: dict[str, Any] | None = None) -> None:
        env = env or getattr(self, "_env", {})
        text = f"基于 yt-dlp {env.get('yt_dlp_version', '')} · v{__version__} · Python {env.get('python_version', '')}"
        default_dir = env.get("default_output_dir", str(DEFAULT_OUTPUT_DIR))
        if self.output_dir_var.get().strip():
            default_dir = str(Path(self.output_dir_var.get().strip()).expanduser())
        self.footer_left.configure(text=f"默认保存到 {default_dir}")
        self.footer_right.configure(text=text)

    # ---- 链接输入 ---- #
    def _build_url_section(self, parent: ttk.Frame, row: int) -> None:
        frame = ttk.LabelFrame(parent, text=" 视频链接 ", padding=(12, 6, 12, 10))
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        frame.columnconfigure(0, weight=1)

        self.url_text = tk.Text(
            frame,
            height=4,
            wrap="word",
            font=self.font_base,
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.field_border,
            highlightcolor=C_BLUE,
            bg=self.field_bg,
            fg=self.field_fg,
            insertbackground=self.field_fg,
            padx=8,
            pady=6,
        )
        self.url_text.grid(row=0, column=0, sticky="ew")
        self.url_text.insert(
            "1.0", "粘贴 YouTube 视频或播放列表链接，每行一个，例如：\nhttps://www.youtube.com/watch?v=xxxxxxxxxxx"
        )
        self._placeholder_active = True
        self.url_text.bind("<FocusIn>", self._clear_placeholder)
        self.url_text.bind("<KeyPress>", self._clear_placeholder)

        actions = ttk.Frame(frame)
        actions.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        actions.columnconfigure(1, weight=1)

        btns_left = ttk.Frame(actions)
        btns_left.grid(row=0, column=0, sticky="w")
        ttk.Button(btns_left, text="粘贴", width=7, command=self._paste_clipboard).pack(side="left")
        ttk.Button(btns_left, text="清空", width=7, command=self._clear_urls).pack(side="left", padx=(6, 0))

        ttk.Label(actions, text="支持视频、播放列表、多个链接 · ⌘↩ 快速开始", font=self.font_small, foreground=C_GRAY).grid(
            row=0, column=1, sticky="w", padx=(12, 0)
        )

        btns_right = ttk.Frame(actions)
        btns_right.grid(row=0, column=2, sticky="e")
        self.info_btn = ttk.Button(btns_right, text="查询信息", command=self._start_info_check)
        self.info_btn.pack(side="left", padx=(0, 8))
        self.start_btn = ttk.Button(btns_right, text="开始下载", command=self._start_download)
        self.start_btn.pack(side="left")

    def _clear_placeholder(self, _event: Any = None) -> None:
        if self._placeholder_active:
            self._placeholder_active = False
            self.url_text.delete("1.0", "end")

    def _get_urls(self) -> list[str]:
        if self._placeholder_active:
            return []
        raw = self.url_text.get("1.0", "end")
        return service.normalize_urls(raw.splitlines())

    def _set_url_text(self, text: str) -> None:
        self._placeholder_active = False
        self.url_text.delete("1.0", "end")
        self.url_text.insert("1.0", text)

    def _paste_clipboard(self) -> None:
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            messagebox.showinfo("粘贴", "剪贴板里没有文本内容。", parent=self.root)
            return
        clip = clip.strip()
        if not clip:
            return
        self._clear_placeholder()
        current = self.url_text.get("1.0", "end-1c").strip()
        if current:
            self.url_text.insert("end", "\n" + clip)
        else:
            self.url_text.insert("1.0", clip)
        self.url_text.focus_set()

    def _clear_urls(self) -> None:
        self._placeholder_active = False
        self.url_text.delete("1.0", "end")
        self.url_text.focus_set()

    # ---- 下载设置 ---- #
    def _build_settings_section(self, parent: ttk.Frame, row: int) -> None:
        frame = ttk.LabelFrame(parent, text=" 下载设置 ", padding=(12, 8, 12, 10))
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        frame.columnconfigure(0, weight=1)

        # 第一行：下载类型
        mode_row = ttk.Frame(frame)
        mode_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(mode_row, text="下载类型", font=self.font_bold).pack(side="left")
        ttk.Radiobutton(mode_row, text="视频", value="video", variable=self.mode_var, command=self._apply_mode).pack(
            side="left", padx=(14, 0)
        )
        ttk.Radiobutton(mode_row, text="仅音频", value="audio", variable=self.mode_var, command=self._apply_mode).pack(
            side="left", padx=(12, 0)
        )

        # 第二行：模式相关选项（视频 / 音频两组共用同一格）
        opts = ttk.Frame(frame)
        opts.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        opts.columnconfigure(0, weight=1)

        self.video_frame = ttk.Frame(opts)
        self.video_frame.grid(row=0, column=0, sticky="w")
        ttk.Label(self.video_frame, text="画质").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.combos["quality"] = self._make_combo(self.video_frame, QUALITY_OPTIONS, "best", width=22)
        self.combos["quality"].grid(row=0, column=1, sticky="w", padx=(0, 20))
        ttk.Label(self.video_frame, text="容器格式").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.combos["container"] = self._make_combo(self.video_frame, CONTAINER_OPTIONS, "mp4", width=22)
        self.combos["container"].grid(row=0, column=3, sticky="w")

        self.audio_frame = ttk.Frame(opts)
        self.audio_frame.grid(row=0, column=0, sticky="w")
        ttk.Label(self.audio_frame, text="音频格式").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.combos["audio_format"] = self._make_combo(self.audio_frame, AUDIO_FORMAT_OPTIONS, "mp3", width=20)
        self.combos["audio_format"].grid(row=0, column=1, sticky="w", padx=(0, 20))
        ttk.Label(self.audio_frame, text="音频质量").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.combos["audio_quality"] = self._make_combo(self.audio_frame, AUDIO_QUALITY_OPTIONS, "0", width=18)
        self.combos["audio_quality"].grid(row=0, column=3, sticky="w")

        # 第三行：字幕语言
        sub_row = ttk.Frame(frame)
        sub_row.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(sub_row, text="字幕语言").pack(side="left", padx=(0, 6))
        ttk.Entry(sub_row, textvariable=self.sub_langs_var, width=34, font=self.font_base).pack(side="left")
        ttk.Label(sub_row, text="逗号分隔，留空使用默认：zh-Hans,zh-Hant,zh,en", font=self.font_small, foreground=C_GRAY).pack(
            side="left", padx=(10, 0)
        )

        # 第四行：附加选项
        checks = ttk.Frame(frame)
        checks.grid(row=3, column=0, sticky="ew", pady=(0, 4))
        for text, var in (
            ("下载字幕", self.write_subs_var),
            ("含自动字幕", self.auto_subs_var),
            ("字幕嵌入视频", self.embed_subs_var),
            ("嵌入封面", self.embed_thumbnail_var),
            ("写入元数据", self.embed_metadata_var),
        ):
            ttk.Checkbutton(checks, text=text, variable=var).pack(side="left", padx=(0, 14))

        # 第五行：高级设置开关
        ttk.Checkbutton(
            frame,
            text="显示高级设置（代理、Cookies、保存目录、限速、播放列表…）",
            variable=self.show_advanced_var,
            command=self._apply_advanced,
        ).grid(row=4, column=0, sticky="w", pady=(6, 0))

    def _apply_mode(self) -> None:
        if self.mode_var.get() == "audio":
            self.video_frame.grid_remove()
            self.audio_frame.grid()
        else:
            self.audio_frame.grid_remove()
            self.video_frame.grid()

    # ---- 高级设置 ---- #
    def _build_advanced_section(self, parent: ttk.Frame, row: int) -> None:
        frame = ttk.LabelFrame(parent, text=" 高级设置 ", padding=(12, 8, 12, 10))
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 10))
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=1)
        self.advanced_frame = frame

        def add_label(text: str, r: int, column: int, **kw: Any) -> None:
            default_padx = (16, 10) if column == 2 else (0, 10)
            ttk.Label(frame, text=text).grid(
                row=r,
                column=column,
                sticky=kw.pop("sticky", "w"),
                padx=kw.pop("padx", default_padx),
                pady=kw.pop("pady", 4),
            )

        # 代理
        add_label("代理地址", 0, 0, sticky="nw", pady=(8, 4))
        ttk.Entry(frame, textvariable=self.proxy_var, font=self.font_base).grid(
            row=0, column=1, columnspan=3, sticky="ew", pady=(4, 0)
        )
        ttk.Label(
            frame,
            text="如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080，留空则使用系统环境变量",
            font=self.font_small,
            foreground=C_GRAY,
        ).grid(row=1, column=1, columnspan=3, sticky="w", pady=(0, 6))

        # Cookies 来源 / 文件
        add_label("Cookies 来源", 2, 0)
        self.combos["cookies_browser"] = self._make_combo(frame, BROWSER_OPTIONS, "", width=20)
        self.combos["cookies_browser"].grid(row=2, column=1, sticky="w", pady=4)
        add_label("Cookies 文件", 2, 2)
        cookie_row = ttk.Frame(frame)
        cookie_row.grid(row=2, column=3, sticky="ew", pady=4)
        cookie_row.columnconfigure(0, weight=1)
        ttk.Entry(cookie_row, textvariable=self.cookies_file_var, font=self.font_base).grid(row=0, column=0, sticky="ew")
        ttk.Button(cookie_row, text="浏览…", width=7, command=self._choose_cookies_file).grid(row=0, column=1, padx=(6, 0))

        # 保存目录
        add_label("保存目录", 3, 0)
        dir_row = ttk.Frame(frame)
        dir_row.grid(row=3, column=1, columnspan=3, sticky="ew", pady=4)
        dir_row.columnconfigure(0, weight=1)
        ttk.Entry(dir_row, textvariable=self.output_dir_var, font=self.font_base).grid(row=0, column=0, sticky="ew")
        ttk.Button(dir_row, text="选择…", width=7, command=self._choose_output_dir).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(dir_row, text="打开", width=6, command=self._open_output_folder).grid(row=0, column=2, padx=(6, 0))

        # 限速 / 分片并发
        add_label("限速", 4, 0)
        rate_row = ttk.Frame(frame)
        rate_row.grid(row=4, column=1, sticky="ew", pady=4)
        rate_row.columnconfigure(0, weight=1)
        ttk.Entry(rate_row, textvariable=self.rate_limit_var, font=self.font_base).grid(row=0, column=0, sticky="ew")
        ttk.Label(rate_row, text="如 2M、500K", font=self.font_small, foreground=C_GRAY).grid(row=0, column=1, padx=(6, 0))
        add_label("分片并发数", 4, 2)
        frag_row = ttk.Frame(frame)
        frag_row.grid(row=4, column=3, sticky="w", pady=4)
        if hasattr(ttk, "Spinbox"):
            self.fragments_spin = ttk.Spinbox(frag_row, from_=1, to=16, width=6, textvariable=self.fragments_var, font=self.font_base)
        else:
            self.fragments_spin = ttk.Entry(frag_row, width=6, textvariable=self.fragments_var, font=self.font_base)
        self.fragments_spin.pack(side="left")
        ttk.Label(frag_row, text="1–16", font=self.font_small, foreground=C_GRAY).pack(side="left", padx=(6, 0))

        # 文件名模板
        add_label("文件名模板", 5, 0, sticky="nw", pady=(8, 0))
        ttk.Entry(frame, textvariable=self.filename_template_var, font=self.font_base).grid(
            row=5, column=1, columnspan=3, sticky="ew", pady=(4, 0)
        )
        ttk.Label(frame, text="留空使用默认：标题 [ID].扩展名", font=self.font_small, foreground=C_GRAY).grid(
            row=6, column=1, columnspan=3, sticky="w", pady=(0, 6)
        )

        # 播放列表范围
        add_label("播放列表范围", 7, 0)
        pl_row = ttk.Frame(frame)
        pl_row.grid(row=7, column=1, columnspan=3, sticky="ew", pady=4)
        pl_row.columnconfigure(0, weight=1)
        ttk.Entry(pl_row, textvariable=self.playlist_items_var, font=self.font_base).grid(row=0, column=0, sticky="ew")
        ttk.Label(pl_row, text="如 1-5 或 1,3,7-10，留空下载全部", font=self.font_small, foreground=C_GRAY).grid(row=0, column=1, padx=(6, 0))

        # 复选项
        adv_checks = ttk.Frame(frame)
        adv_checks.grid(row=8, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        for text, var in (
            ("下载整个播放列表", self.playlist_var),
            ("跳过已下载（归档记录）", self.archive_var),
            ("覆盖已存在文件", self.force_var),
            ("完成后打开下载文件夹", self.open_after_var),
        ):
            ttk.Checkbutton(adv_checks, text=text, variable=var).pack(side="left", padx=(0, 14))

    def _apply_advanced(self) -> None:
        show = bool(self.show_advanced_var.get())
        if show:
            if self._height_before_advanced is None:
                self._height_before_advanced = self._geometry_size()[1]
            self.advanced_frame.grid()
        else:
            self.advanced_frame.grid_remove()
        self.root.update_idletasks()
        self._fit_window_height()

    def _geometry_size(self) -> tuple[int, int]:
        """当前窗口的宽高（不依赖窗口是否已映射）。"""
        try:
            geo = self.root.geometry()
            size_part = geo.split("+")[0]
            w, h = size_part.split("x")
            return int(w), int(h)
        except (ValueError, IndexError):
            return self.root.winfo_width(), self.root.winfo_height()

    def _fit_window_height(self) -> None:
        """展开/收起高级设置时自动调整窗口高度；屏幕放不下时压缩队列画布。"""
        self.root.update_idletasks()
        max_h = max(640, self.root.winfo_screenheight() - 100)
        needed = self.root.winfo_reqheight()
        overflow = needed - max_h
        new_canvas_h = max(90, self._base_canvas_height - max(0, overflow))
        if int(float(self.canvas.cget("height"))) != new_canvas_h:
            self.canvas.configure(height=new_canvas_h)
            self.root.update_idletasks()
            needed = self.root.winfo_reqheight()

        geo = self.root.geometry()
        try:
            size_part, x_part, y_part = geo.split("+")[:3]
            cur_w, cur_h = map(int, size_part.split("x"))
            x, y = int(x_part), int(y_part)
        except ValueError:
            cur_w, cur_h = self._geometry_size()
            x = max(0, (self.root.winfo_screenwidth() - cur_w) // 2)
            y = 80

        if self.show_advanced_var.get():
            target = min(needed, max_h)
            if cur_h < target:
                new_y = min(y, max(30, self.root.winfo_screenheight() - target - 40))
                self.root.geometry(f"{cur_w}x{target}+{x}+{new_y}")
        elif self._height_before_advanced is not None:
            target = min(self._height_before_advanced, max_h)
            self.root.geometry(f"{cur_w}x{target}+{x}+{y}")
            self._height_before_advanced = None

    def _choose_output_dir(self) -> None:
        initial = self.output_dir_var.get().strip() or str(DEFAULT_OUTPUT_DIR)
        initial = str(Path(initial).expanduser())
        if not Path(initial).exists():
            initial = str(Path(initial).parent)
        chosen = filedialog.askdirectory(parent=self.root, title="选择保存目录", initialdir=initial, mustexist=False)
        if chosen:
            self.output_dir_var.set(chosen)
            self._refresh_footer()

    def _choose_cookies_file(self) -> None:
        initial = self.cookies_file_var.get().strip()
        initial_dir = str(Path(initial).expanduser().parent) if initial else str(Path.home())
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="选择 cookies.txt",
            initialdir=initial_dir,
            filetypes=[("cookies 文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if chosen:
            self.cookies_file_var.set(chosen)

    def _open_output_folder(self) -> None:
        try:
            service.open_folder(self.output_dir_var.get().strip() or None)
        except (ValueError, RuntimeError) as exc:
            messagebox.showwarning("无法打开目录", str(exc), parent=self.root)

    # ---- 下载队列 ---- #
    def _build_queue_section(self, parent: ttk.Frame, row: int) -> None:
        frame = ttk.LabelFrame(parent, text=" 下载队列 ", padding=(10, 6, 10, 10))
        frame.grid(row=row, column=0, sticky="nsew", pady=(0, 8))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        head = ttk.Frame(frame)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        head.columnconfigure(0, weight=1)
        self.counts_label = ttk.Label(head, text="暂无任务", font=self.font_small, foreground=C_GRAY)
        self.counts_label.grid(row=0, column=0, sticky="w")
        ttk.Button(head, text="清除已完成", command=self._on_clear_finished).grid(row=0, column=1, sticky="e")

        body = ttk.Frame(frame)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        try:
            canvas_bg = self.root.cget("background")
            self.root.winfo_rgb(canvas_bg)
        except tk.TclError:
            canvas_bg = None
        self.canvas = tk.Canvas(body, highlightthickness=0, borderwidth=0, height=self._base_canvas_height, bg=canvas_bg)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.cards_frame = ttk.Frame(self.canvas)
        self._canvas_window = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")
        self.cards_frame.bind("<Configure>", self._on_cards_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        # 鼠标位于队列区域时才响应滚轮
        self.canvas.bind("<Enter>", lambda _e: self._bind_wheel(True))
        self.canvas.bind("<Leave>", lambda _e: self._bind_wheel(False))
        self._wheel_bound = False

    def _on_cards_configure(self, _event: Any = None) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: Any) -> None:
        self.canvas.itemconfigure(self._canvas_window, width=event.width)

    def _bind_wheel(self, enable: bool) -> None:
        if enable and not self._wheel_bound:
            self.root.bind_all("<MouseWheel>", self._on_mousewheel)
            self.root.bind_all("<Button-4>", self._on_mousewheel)
            self.root.bind_all("<Button-5>", self._on_mousewheel)
            self._wheel_bound = True
        elif not enable and self._wheel_bound:
            self.root.unbind_all("<MouseWheel>")
            self.root.unbind_all("<Button-4>")
            self.root.unbind_all("<Button-5>")
            self._wheel_bound = False

    def _on_mousewheel(self, event: Any) -> None:
        if getattr(event, "num", None) == 4:
            delta = -1
        elif getattr(event, "num", None) == 5:
            delta = 1
        else:
            delta = -1 if event.delta > 0 else 1
        self.canvas.yview_scroll(delta, "units")

    # ---- 底部状态栏 ---- #
    def _build_footer(self, parent: ttk.Frame, row: int) -> None:
        footer = ttk.Frame(parent)
        footer.grid(row=row, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        self.footer_left = ttk.Label(footer, text="", font=self.font_small, foreground=C_GRAY)
        self.footer_left.grid(row=0, column=0, sticky="w")
        self.footer_right = ttk.Label(footer, text="", font=self.font_small, foreground=C_GRAY)
        self.footer_right.grid(row=0, column=1, sticky="e")

    # ------------------------------------------------------------------ #
    # 网络检测 / 信息查询（后台线程 -> 主线程轮询）
    # ------------------------------------------------------------------ #
    def _start_network_check(self) -> None:
        self.check_btn.configure(state="disabled")
        self.net_label.configure(text="● 检测网络中…", foreground=C_GRAY)
        proxy = self.proxy_var.get().strip() or None

        def work() -> None:
            try:
                result = service.check_access(proxy)
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "message": f"检测失败: {exc}", "detail": str(exc)}
            self._bg_queue.put(("check", result))

        threading.Thread(target=work, name="ytdl-net-check", daemon=True).start()

    def _on_network_result(self, result: dict[str, Any]) -> None:
        self.check_btn.configure(state="normal")
        if result.get("ok"):
            self.net_label.configure(text=f"● 可访问 YouTube（{result.get('elapsed', 0):.1f}s）", foreground=C_GREEN)
            self.footer_left.configure(text="网络正常，可以访问 YouTube")
        else:
            self.net_label.configure(text="● 无法访问 YouTube", foreground=C_RED)
            msg = result.get("message") or "无法访问 YouTube"
            self.footer_left.configure(text=f"无法访问 YouTube：{msg}")

    def _start_info_check(self) -> None:
        if self._busy_info:
            return
        urls = self._get_urls()
        if not urls:
            messagebox.showinfo("查询信息", "请先在上方粘贴一个视频或播放列表链接。", parent=self.root)
            return
        url = urls[0]
        self._busy_info = True
        self.info_btn.configure(state="disabled", text="查询中…")
        proxy = self.proxy_var.get().strip() or None
        cookies_file = self.cookies_file_var.get().strip() or None
        cookies_browser = self._combo_get("cookies_browser") or None

        def work() -> None:
            try:
                info = service.fetch_info(
                    url,
                    proxy=proxy,
                    cookies_file=cookies_file,
                    cookies_from_browser=cookies_browser,
                )
                self._bg_queue.put(("info", info, None))
            except Exception as exc:  # noqa: BLE001
                self._bg_queue.put(("info", None, str(exc)))

        threading.Thread(target=work, name="ytdl-info", daemon=True).start()

    def _on_info_result(self, info: dict[str, Any] | None, error: str | None) -> None:
        self._busy_info = False
        self.info_btn.configure(state="normal", text="查询信息")
        if error or not info:
            messagebox.showerror("查询失败", error or "未获取到视频信息", parent=self.root)
            return
        self._show_info_dialog(info)

    def _show_info_dialog(self, info: dict[str, Any]) -> None:
        top = tk.Toplevel(self.root)
        top.title("视频信息")
        top.transient(self.root)
        top.geometry("660x480")
        frame = ttk.Frame(top, padding=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        rows: list[tuple[str, str]] = []
        if info.get("kind") == "playlist":
            rows.append(("类型", "播放列表"))
            rows.append(("标题", str(info.get("title") or "-")))
            rows.append(("上传者", str(info.get("uploader") or "—")))
            rows.append(("条目数", str(info.get("count") or len(info.get("entries") or []))))
        else:
            rows.append(("类型", "视频"))
            rows.append(("标题", str(info.get("title") or "-")))
            rows.append(("上传者", str(info.get("uploader") or "—")))
            rows.append(("时长", fmt_duration(info.get("duration"))))
            raw_date = str(info.get("upload_date") or "")
            if len(raw_date) == 8 and raw_date.isdigit():
                rows.append(("上传日期", f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"))
            views = info.get("view_count")
            if isinstance(views, int):
                rows.append(("播放量", f"{views:,}"))
            heights = info.get("heights") or []
            rows.append(("可用清晰度", "、".join(f"{h}p" for h in heights) if heights else "—"))
            subs = info.get("subtitles") or []
            rows.append(("人工字幕", "、".join(subs) if subs else "无"))
            rows.append(("自动字幕", f"{info.get('auto_sub_count', 0)} 种语言"))

        r = 0
        for key, value in rows:
            ttk.Label(frame, text=key, foreground=C_GRAY).grid(row=r, column=0, sticky="nw", padx=(0, 14), pady=3)
            ttk.Label(frame, text=value, wraplength=500, justify="left").grid(row=r, column=1, sticky="w", pady=3)
            r += 1

        if info.get("kind") == "playlist":
            ttk.Label(frame, text="播放列表条目（最多显示前 30 个）", foreground=C_GRAY).grid(
                row=r, column=0, columnspan=2, sticky="w", pady=(8, 4)
            )
            r += 1
            box = ttk.Frame(frame)
            box.grid(row=r, column=0, columnspan=2, sticky="nsew")
            frame.rowconfigure(r, weight=1)
            box.columnconfigure(0, weight=1)
            box.rowconfigure(0, weight=1)
            text = tk.Text(
                box,
                height=10,
                wrap="word",
                font=self.font_base,
                relief="flat",
                highlightthickness=1,
                highlightbackground=self.field_border,
                bg=self.field_bg,
                fg=self.field_fg,
                padx=8,
                pady=6,
            )
            text.grid(row=0, column=0, sticky="nsew")
            sb = ttk.Scrollbar(box, orient="vertical", command=text.yview)
            sb.grid(row=0, column=1, sticky="ns")
            text.configure(yscrollcommand=sb.set, state="normal")
            for entry in info.get("entries") or []:
                dur = entry.get("duration")
                dur_text = f"  [{fmt_duration(dur)}]" if dur else ""
                text.insert("end", f"{entry.get('index', '')}. {entry.get('title', '-')}{dur_text}\n")
            text.configure(state="disabled")
            r += 1

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=r, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btn_row, text="关闭", width=10, command=top.destroy).pack()

        top.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - top.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - top.winfo_height()) // 3
        top.geometry(f"+{max(0, x)}+{max(0, y)}")
        top.grab_set()

    # ------------------------------------------------------------------ #
    # 任务操作
    # ------------------------------------------------------------------ #
    def _start_download(self) -> None:
        urls = self._get_urls()
        if not urls:
            messagebox.showinfo("开始下载", "请先粘贴 YouTube 链接（每行一个）。", parent=self.root)
            return
        payload = self._payload()
        try:
            tasks = self.manager.create(urls, payload)
        except ValueError as exc:
            messagebox.showerror("参数有误", str(exc), parent=self.root)
            return
        self._save_settings()
        if payload.get("open_after"):
            out_dir = payload.get("output_dir") or str(DEFAULT_OUTPUT_DIR)
            for t in tasks:
                self._open_after_dirs[t.id] = out_dir
        self._clear_urls()
        self.footer_left.configure(text=f"已添加 {len(tasks)} 个下载任务")
        self._sync_queue()

    def _find_snapshot(self, task_id: str) -> dict[str, Any] | None:
        return self.manager.get(task_id)

    def _on_cancel(self, task_id: str) -> None:
        try:
            self.manager.cancel(task_id)
        except KeyError:
            pass
        self._sync_queue()

    def _on_retry(self, task_id: str) -> None:
        try:
            self.manager.retry(task_id)
        except (KeyError, RuntimeError) as exc:
            messagebox.showwarning("重试", str(exc), parent=self.root)
        self._sync_queue()

    def _on_remove(self, task_id: str) -> None:
        try:
            self.manager.remove(task_id)
        except KeyError:
            pass
        self._open_after_dirs.pop(task_id, None)
        self._close_log_window(task_id)
        self._sync_queue()

    def _on_clear_finished(self) -> None:
        removed = self.manager.clear_finished()
        for tid in list(self._log_windows):
            snap = self._find_snapshot(tid)
            if snap is None:
                self._close_log_window(tid)
        self._sync_queue()
        if removed:
            self.footer_left.configure(text=f"已清除 {removed} 个已结束的任务")

    def _on_reveal(self, path: str) -> None:
        try:
            service.reveal_path(path)
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            messagebox.showwarning("无法打开", str(exc), parent=self.root)

    # ---- 日志窗口 ---- #
    def _on_open_logs(self, task_id: str) -> None:
        existing = self._log_windows.get(task_id)
        if existing is not None:
            try:
                if existing["top"].winfo_exists():
                    existing["top"].lift()
                    existing["top"].focus_set()
                    return
            except tk.TclError:
                pass
            self._log_windows.pop(task_id, None)
        snap = self._find_snapshot(task_id)
        if snap is None:
            return
        top = tk.Toplevel(self.root)
        top.title(f"下载日志 · {snap.get('title') or snap.get('url')}")
        top.geometry("800x440")
        top.transient(self.root)
        frame = ttk.Frame(top, padding=10)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        text = tk.Text(
            frame,
            wrap="word",
            font=self.font_log,
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.field_border,
            bg=self.log_bg,
            fg=self.log_fg,
            padx=8,
            pady=6,
            state="disabled",
        )
        text.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        sb.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=sb.set)
        self._log_windows[task_id] = {"top": top, "text": text, "logs": None}
        self._render_logs(task_id, snap.get("logs") or [])

    def _render_logs(self, task_id: str, logs: list[str]) -> None:
        win = self._log_windows.get(task_id)
        if win is None:
            return
        if win["logs"] == logs:
            return
        win["logs"] = list(logs)
        text = win["text"]
        text.configure(state="normal")
        text.delete("1.0", "end")
        text.insert("1.0", "\n".join(logs) if logs else "（暂无日志）")
        text.see("end")
        text.configure(state="disabled")

    def _close_log_window(self, task_id: str) -> None:
        win = self._log_windows.pop(task_id, None)
        if win is not None:
            try:
                win["top"].destroy()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ #
    # 轮询与卡片渲染
    # ------------------------------------------------------------------ #
    def _poll(self) -> None:
        if self._closing:
            return
        try:
            while True:
                kind, *args = self._bg_queue.get_nowait()
                if kind == "check":
                    self._on_network_result(args[0])
                elif kind == "info":
                    self._on_info_result(args[0], args[1])
        except queue.Empty:
            pass
        self._sync_queue()
        self._after_id = self.root.after(self.POLL_MS, self._poll)

    def _sync_queue(self) -> None:
        snaps = self.manager.list_tasks()
        sig = tuple(t["id"] for t in snaps)
        if sig != self._order_sig:
            self._rebuild_cards(snaps)
            self._order_sig = sig
        for snap in snaps:
            card = self._cards.get(snap["id"])
            if card is not None:
                self._update_card(card, snap)
            self._update_log_window(snap)

        # 完成后自动打开下载文件夹
        for task_id in list(self._open_after_dirs):
            snap = next((t for t in snaps if t["id"] == task_id), None)
            if snap is None:
                self._open_after_dirs.pop(task_id, None)
                continue
            if snap["status"] in ("done", "error", "canceled"):
                out_dir = self._open_after_dirs.pop(task_id)
                if snap["status"] == "done":
                    try:
                        service.open_folder(out_dir)
                    except (ValueError, RuntimeError):
                        pass

        self._update_counts(snaps)

    def _update_log_window(self, snap: dict[str, Any]) -> None:
        tid = snap["id"]
        if tid not in self._log_windows:
            return
        win = self._log_windows[tid]
        try:
            if not win["top"].winfo_exists():
                self._log_windows.pop(tid, None)
                return
        except tk.TclError:
            self._log_windows.pop(tid, None)
            return
        self._render_logs(tid, snap.get("logs") or [])

    def _update_counts(self, snaps: list[dict[str, Any]]) -> None:
        if not snaps:
            self.counts_label.configure(text="暂无任务")
            return
        counts = {"queued": 0, "running": 0, "done": 0, "error": 0, "canceled": 0}
        for t in snaps:
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        parts: list[str] = []
        for key, label in (("running", "下载中"), ("queued", "排队"), ("done", "已完成"), ("error", "失败"), ("canceled", "已取消")):
            if counts.get(key):
                parts.append(f"{label} {counts[key]}")
        self.counts_label.configure(text=f"共 {len(snaps)} 个任务 · " + " · ".join(parts))

    def _rebuild_cards(self, snaps: list[dict[str, Any]]) -> None:
        for card in self._cards.values():
            card["frame"].destroy()
        self._cards.clear()
        for child in self.cards_frame.winfo_children():
            child.destroy()

        if not snaps:
            empty = ttk.Frame(self.cards_frame)
            empty.pack(fill="both", expand=True, pady=46)
            ttk.Label(empty, text="↓", font=self.font_title, foreground=C_GRAY).pack()
            ttk.Label(empty, text="还没有下载任务", font=self.font_bold, foreground=C_GRAY).pack(pady=(6, 2))
            ttk.Label(empty, text="粘贴链接并点击「开始下载」，任务会显示在这里", font=self.font_small, foreground=C_GRAY).pack()
            self.cards_frame.update_idletasks()
            return

        for snap in snaps:
            self._cards[snap["id"]] = self._create_card(snap)
        self.cards_frame.update_idletasks()
        self.canvas.yview_moveto(0)

    def _create_card(self, snap: dict[str, Any]) -> dict[str, Any]:
        task_id = snap["id"]
        lf = ttk.LabelFrame(self.cards_frame, text="", padding=(12, 8, 12, 10))
        lf.pack(fill="x", expand=True, padx=2, pady=(0, 8))

        header = ttk.Frame(lf)
        header.pack(fill="x")

        icon = ttk.Label(header, text="◌", font=self.font_icon, foreground=C_GRAY, width=2, anchor="center")
        icon.pack(side="left", padx=(0, 6))
        title = ttk.Label(header, text=snap.get("title") or snap["url"], font=self.font_bold, anchor="w")
        title.pack(side="left", fill="x", expand=True)
        summary = ttk.Label(header, text="", font=self.font_small, foreground=C_GRAY)
        summary.pack(side="left", padx=(8, 8))

        remove_btn = ttk.Button(header, text="移除", width=6, command=lambda: self._on_remove(task_id))
        action_btn = ttk.Button(header, text="取消", width=6, command=lambda: self._on_cancel(task_id))
        logs_btn = ttk.Button(header, text="日志", width=6, command=lambda: self._on_open_logs(task_id))
        reveal_btn = ttk.Button(header, text="在访达中显示", width=12)

        # 进度条
        bar_row = ttk.Frame(lf)
        bar_row.pack(fill="x", pady=(8, 2))
        bar = ttk.Progressbar(bar_row, mode="determinate", maximum=100, value=0)
        bar.pack(side="left", fill="x", expand=True)
        pct = ttk.Label(bar_row, text="", width=6, anchor="e", font=self.font_small)
        pct.pack(side="left", padx=(8, 0))

        # 阶段 + 元信息
        info_row = ttk.Frame(lf)
        info_row.pack(fill="x")
        info_row.columnconfigure(0, weight=1)
        stage = ttk.Label(info_row, text="", font=self.font_small, anchor="w")
        stage.grid(row=0, column=0, sticky="w")
        meta = ttk.Label(info_row, text="", font=self.font_small, foreground=C_GRAY, anchor="e")
        meta.grid(row=0, column=1, sticky="e")

        error_label = ttk.Label(lf, text="", foreground=C_RED, wraplength=880, justify="left")
        files_label = ttk.Label(lf, text="", font=self.font_small, foreground=C_GRAY, wraplength=880, justify="left")

        card: dict[str, Any] = {
            "frame": lf,
            "icon": icon,
            "title": title,
            "summary": summary,
            "bar": bar,
            "bar_pct": pct,
            "stage": stage,
            "meta": meta,
            "error": error_label,
            "files": files_label,
            "remove_btn": remove_btn,
            "action_btn": action_btn,
            "logs_btn": logs_btn,
            "reveal_btn": reveal_btn,
            "anim": False,
            "buttons_sig": None,
            "error_shown": False,
            "files_shown": False,
            "reveal_sig": None,
        }

        def on_reveal() -> None:
            files = card.get("_files") or []
            if files:
                self._on_reveal(files[0])
            else:
                self._open_output_folder()

        reveal_btn.configure(command=on_reveal)

        def on_resize(event: Any) -> None:
            wrap = max(240, event.width - 50)
            error_label.configure(wraplength=wrap)
            files_label.configure(wraplength=wrap)

        lf.bind("<Configure>", on_resize)
        return card

    def _set_buttons(self, card: dict[str, Any], task_id: str, status: str) -> None:
        """按状态调整卡片右上角按钮。"""
        sig = (status, bool(card.get("_files")))
        if card["buttons_sig"] == sig:
            return
        card["buttons_sig"] = sig
        action_btn: ttk.Button = card["action_btn"]
        if status == "running":
            action_btn.configure(text="取消", command=lambda: self._on_cancel(task_id))
        else:
            action_btn.configure(text="重试", command=lambda: self._on_retry(task_id))

        # 先全部隐藏，再按从右到左的顺序重新 pack：移除 | 取消/重试 | 日志 | 在访达中显示
        for key in ("remove_btn", "action_btn", "logs_btn", "reveal_btn"):
            card[key].pack_forget()
        card["remove_btn"].pack(side="right")
        if status in ("running", "queued"):
            card["action_btn"].pack(side="right", padx=(0, 6))
        elif status in ("error", "canceled"):
            card["action_btn"].pack(side="right", padx=(0, 6))
        if status in ("running", "done", "error", "canceled"):
            card["logs_btn"].pack(side="right", padx=(0, 6))
        if status == "done" and card.get("_files"):
            card["reveal_btn"].pack(side="right", padx=(0, 6))

    def _update_card(self, card: dict[str, Any], snap: dict[str, Any]) -> None:
        task_id = snap["id"]
        status = snap["status"]
        icon_text, color, label = STATUS_META.get(status, ("◌", C_GRAY, ""))
        card["icon"].configure(text=icon_text, foreground=color)
        title_text = snap.get("title") or snap["url"]
        title_text = title_text if len(title_text) <= 90 else title_text[:88] + "…"
        card["title"].configure(text=title_text)
        card["summary"].configure(text=snap.get("summary") or "")

        progress = float(snap.get("progress") or 0.0)
        bar: ttk.Progressbar = card["bar"]
        if status == "running" and progress <= 0:
            if not card["anim"]:
                bar.configure(mode="indeterminate")
                bar.start(12)
                card["anim"] = True
        else:
            if card["anim"]:
                bar.stop()
                bar.configure(mode="determinate")
                card["anim"] = False
            if status == "queued":
                bar["value"] = 0
            elif status == "done":
                bar["value"] = 100
            else:
                bar["value"] = progress

        if status == "done":
            pct_text = "100%"
        elif status == "queued":
            pct_text = ""
        else:
            pct_text = f"{progress:.0f}%" if progress > 0 else ""
        card["bar_pct"].configure(text=pct_text)

        # 阶段与元信息
        stage_text = snap.get("stage") or label
        card["stage"].configure(text=stage_text)
        meta_parts: list[str] = []
        dl = snap.get("downloaded_bytes")
        total = snap.get("total_bytes")
        if status == "running":
            if dl is not None and total:
                meta_parts.append(f"{fmt_bytes(dl)} / {fmt_bytes(total)}")
            elif dl is not None:
                meta_parts.append(fmt_bytes(dl))
            speed = snap.get("speed")
            if speed:
                meta_parts.append(f"{fmt_bytes(speed)}/s")
            eta = snap.get("eta")
            if isinstance(eta, int) and eta >= 0:
                meta_parts.append(f"剩余 {fmt_duration(eta)}")
        elif status == "queued":
            meta_parts.append("等待开始")
        elif snap.get("started_at") and snap.get("finished_at"):
            meta_parts.append(f"用时 {fmt_duration(snap['finished_at'] - snap['started_at'])}")
        card["meta"].configure(text=" · ".join(meta_parts))

        # 错误信息
        err = snap.get("error")
        if err:
            card["error"].configure(text=err)
            if not card["error_shown"]:
                card["error"].pack(fill="x", pady=(6, 0))
                card["error_shown"] = True
        elif card["error_shown"]:
            card["error"].pack_forget()
            card["error_shown"] = False

        # 文件列表
        files = snap.get("files") or []
        card["_files"] = files
        if status == "done" and files:
            joined = "\n".join(files) if len(files) > 1 else files[0]
            if card["reveal_sig"] != joined:
                card["files"].configure(text=f"已保存：{joined}")
                card["reveal_sig"] = joined
            if not card["files_shown"]:
                card["files"].pack(fill="x", pady=(6, 0))
                card["files_shown"] = True
        elif card["files_shown"]:
            card["files"].pack_forget()
            card["files_shown"] = False

        self._set_buttons(card, task_id, status)

    # ------------------------------------------------------------------ #
    # 退出
    # ------------------------------------------------------------------ #
    def _on_close(self) -> None:
        counts = self.manager.counts()
        active = counts.get("running", 0) + counts.get("queued", 0)
        if active:
            if not messagebox.askokcancel(
                "退出",
                f"还有 {active} 个任务正在进行或排队中，退出会中断下载。\n确定要退出吗？",
                parent=self.root,
            ):
                return
        self._closing = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self._save_settings()
        for tid in list(self._log_windows):
            self._close_log_window(tid)
        self.root.destroy()


def main(argv: list[str] | None = None) -> int:
    del argv
    if sys.platform == "win32":
        # 高分屏下避免窗口发虚
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    root = tk.Tk()
    DownloaderApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())