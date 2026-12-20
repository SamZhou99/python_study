"""共享服务层：任务队列、参数校验、环境探测、网络检测、视频信息解析。

Web GUI（ytdl/web.py）和 Tkinter 桌面窗口（desktop.py）都调用这里，
保证两套界面行为一致。
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import platform
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadCancelled, parse_bytes

from . import __version__
from .cli import friendly_error
from .config import DEFAULT_OUTPUT_DIR, DEFAULT_SUB_LANGS, find_ffmpeg, find_js_runtime
from .downloader import DownloadOptions, YouTubeDownloader

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# 网络检测使用的浏览器 UA（访问 YouTube 首页即可判断是否连通，不依赖某个具体视频是否可看）
_CHECK_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# 后处理器 pp_key（小写子串） -> 中文阶段名
_PP_LABELS: tuple[tuple[str, str], ...] = (
    ("extractaudio", "提取音频"),
    ("merger", "合并音视频"),
    ("embedsubtitle", "嵌入字幕"),
    ("embedthumbnail", "嵌入封面"),
    ("metadata", "写入元数据"),
    ("modifychapters", "处理章节"),
    ("movefiles", "整理文件"),
    ("remux", "转封装"),
    ("videoconvert", "转换视频"),
    ("subtitlesconvertor", "转换字幕"),
    ("thumbnailsconvertor", "转换封面"),
    ("fixup", "修复文件"),
)


_NO_FORMAT_MARKERS = ("requested format is not available", "no video formats found")
# 读取浏览器 cookies 失败的报错（常见于 Windows 上 Chrome 仍在运行锁定数据库）
_COOKIE_READ_MARKERS = (
    "could not copy chrome cookie database",
    "failed to decrypt",
    "failed to extract cookies",
    "could not find chrome cookies",
)


def _is_no_format_error(text: str | None) -> bool:
    lowered = (text or "").lower()
    return any(m in lowered for m in _NO_FORMAT_MARKERS)


def _is_cookie_read_error(text: str | None) -> bool:
    lowered = (text or "").lower()
    return any(m in lowered for m in _COOKIE_READ_MARKERS)


def _pp_label(pp: str) -> str:
    low = pp.lower()
    for key, label in _PP_LABELS:
        if key in low:
            return label
    return f"处理中（{pp}）" if pp else "处理中"


def normalize_url(url: str) -> str:
    """去掉首尾空白；对没有协议头的 youtube 链接自动补全 https://。"""
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url) and re.match(
        r"^(www\.)?(m\.|music\.)?(youtube\.com|youtu\.be)/", url, re.IGNORECASE
    ):
        return "https://" + url
    return url


def normalize_urls(raw_urls: list[str]) -> list[str]:
    """批量规范化并过滤空行、# 注释行。"""
    urls: list[str] = []
    for raw in raw_urls:
        line = (raw or "").strip()
        if not line or line.startswith("#"):
            continue
        url = normalize_url(line)
        if url:
            urls.append(url)
    return urls


# ---------------------------------------------------------------------- #
# 任务模型
# ---------------------------------------------------------------------- #
@dataclass
class TaskRecord:
    id: str
    url: str
    options: DownloadOptions
    payload: dict[str, Any]
    summary: str
    status: str = "queued"  # queued | running | done | error | canceled
    stage: str = "排队中"
    detail: str = ""
    title: str | None = None
    progress: float = 0.0
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None
    files: list[str] = field(default_factory=list)
    error: str | None = None
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=300))
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    saw_video_stream: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def update(self, **fields: Any) -> None:
        with self.lock:
            for key, value in fields.items():
                setattr(self, key, value)

    def append_log(self, line: str) -> None:
        if line:
            with self.lock:
                self.logs.append(line)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "id": self.id,
                "url": self.url,
                "status": self.status,
                "stage": self.stage,
                "detail": self.detail,
                "title": self.title,
                "summary": self.summary,
                "progress": round(self.progress, 1),
                "downloaded_bytes": self.downloaded_bytes,
                "total_bytes": self.total_bytes,
                "speed": self.speed,
                "eta": self.eta,
                "files": list(self.files),
                "error": self.error,
                "logs": list(self.logs)[-60:],
                "created_at": self.created_at,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "options": {
                    "audio_only": self.payload.get("audio_only"),
                    "playlist": self.payload.get("playlist") or self.payload.get("playlist_items"),
                },
            }


class _TaskLogger:
    """把 yt-dlp 的日志收进任务记录，避免刷到服务端终端。"""

    def __init__(self, task: TaskRecord):
        self._task = task

    def _write(self, msg: Any) -> None:
        text = _ANSI_RE.sub("", str(msg))
        for line in text.splitlines():
            line = line.strip()
            if line:
                self._task.append_log(line)

    def debug(self, msg: Any) -> None:
        if str(msg).startswith("[debug] "):
            return
        self._write(msg)

    def info(self, msg: Any) -> None:
        self._write(msg)

    def warning(self, msg: Any) -> None:
        self._write(msg)

    def error(self, msg: Any) -> None:
        self._write(msg)


def build_download_options(data: dict[str, Any]) -> DownloadOptions:
    """把界面表单选项转成 DownloadOptions，并做参数校验。"""
    out_dir_raw = str(data.get("output_dir") or "").strip()
    out_dir = Path(out_dir_raw).expanduser() if out_dir_raw else DEFAULT_OUTPUT_DIR
    if not out_dir.is_absolute():
        raise ValueError("保存目录必须是绝对路径（如 ~/Downloads/YouTube）")

    langs = [s.strip() for s in str(data.get("sub_langs") or "").split(",") if s.strip()]
    raw_fragments = data.get("concurrent_fragments")
    if raw_fragments in (None, ""):
        fragments = 4
    else:
        try:
            fragments = int(raw_fragments)
        except (TypeError, ValueError) as exc:
            raise ValueError("分片并发数必须是整数") from exc

    options = DownloadOptions(
        output_dir=out_dir,
        quality=str(data.get("quality") or "best"),
        container=str(data.get("container") or "mp4"),
        audio_only=bool(data.get("audio_only")),
        audio_format=str(data.get("audio_format") or "mp3"),
        audio_quality=str(data.get("audio_quality") or "0"),
        playlist=bool(data.get("playlist")),
        playlist_items=(str(data.get("playlist_items") or "").strip() or None),
        write_subs=bool(data.get("write_subs")),
        auto_subs=bool(data.get("auto_subs")),
        embed_subs=bool(data.get("embed_subs")),
        sub_langs=langs or list(DEFAULT_SUB_LANGS),
        embed_thumbnail=bool(data.get("embed_thumbnail")),
        embed_metadata=bool(data.get("embed_metadata")),
        cookies_file=(str(data.get("cookies_file") or "").strip() or None),
        cookies_from_browser=(str(data.get("cookies_from_browser") or "").strip() or None),
        proxy=(str(data.get("proxy") or "").strip() or None),
        rate_limit=(str(data.get("rate_limit") or "").strip() or None),
        concurrent_fragments=max(1, min(fragments, 16)),
        archive=(str(out_dir / "archive.txt") if data.get("archive") else None),
        filename_template=(str(data.get("filename_template") or "").strip() or None),
        force=bool(data.get("force")),
        quiet=True,  # 输出走 logger，不在终端打印
        verbose=False,
    )
    options.validate()

    if options.cookies_file and not Path(options.cookies_file).expanduser().exists():
        raise ValueError(f"cookies 文件不存在: {options.cookies_file}")
    if options.rate_limit:
        limit = parse_bytes(str(options.rate_limit))
        if not limit or limit <= 0:
            raise ValueError(f"无法识别的限速值: {options.rate_limit}（示例: 2M、500K）")
    return options


def summary_of(payload: dict[str, Any]) -> str:
    if payload.get("audio_only"):
        return f"音频 · {str(payload.get('audio_format') or 'mp3').upper()}"
    parts = [str(payload.get("quality") or "best"), str(payload.get("container") or "mp4").upper()]
    if payload.get("write_subs") or payload.get("auto_subs") or payload.get("embed_subs"):
        parts.append("字幕")
    if payload.get("playlist") or payload.get("playlist_items"):
        parts.append("播放列表")
    return " · ".join(parts)


# ---------------------------------------------------------------------- #
# 任务管理器（单 worker 顺序执行）
# ---------------------------------------------------------------------- #
class TaskManager:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskRecord] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._worker = threading.Thread(target=self._worker_loop, name="ytdl-worker", daemon=True)
        self._worker.start()

    # ---- 对外操作 ----
    def create(self, urls: list[str], payload: dict[str, Any]) -> list[TaskRecord]:
        options = build_download_options(payload)
        summary = summary_of(payload)
        created: list[TaskRecord] = []
        with self._lock:
            for url in urls:
                task = TaskRecord(
                    id=uuid.uuid4().hex[:10],
                    url=url,
                    options=options,
                    payload=dict(payload),
                    summary=summary,
                )
                self._tasks[task.id] = task
                self._order.append(task.id)
                self._queue.put(task.id)
                created.append(task)
        return created

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            tasks = [self._tasks[tid] for tid in reversed(self._order) if tid in self._tasks]
        return [t.snapshot() for t in tasks]

    def get(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
        return task.snapshot() if task else None

    def counts(self) -> dict[str, int]:
        with self._lock:
            tasks = [self._tasks[tid] for tid in self._order if tid in self._tasks]
        result = {"queued": 0, "running": 0, "done": 0, "error": 0, "canceled": 0}
        for task in tasks:
            status = task.status
            result[status] = result.get(status, 0) + 1
        return result

    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self._get(task_id)
        task.cancel_event.set()
        with task.lock:
            if task.status == "queued":
                task.status = "canceled"
                task.stage = "已取消"
                task.finished_at = time.time()
        return task.snapshot()

    def retry(self, task_id: str) -> dict[str, Any]:
        task = self._get(task_id)
        with task.lock:
            if task.status in ("queued", "running"):
                raise RuntimeError("任务正在进行中，无需重试")
            task.status = "queued"
            task.stage = "排队中"
            task.title = None
            task.progress = 0.0
            task.downloaded_bytes = None
            task.total_bytes = None
            task.speed = None
            task.eta = None
            task.files = []
            task.error = None
            task.logs.clear()
            task.started_at = None
            task.finished_at = None
            task.saw_video_stream = False
            task.cancel_event = threading.Event()
        self._queue.put(task_id)
        return task.snapshot()

    def remove(self, task_id: str) -> None:
        task = self._get(task_id)
        task.cancel_event.set()
        with self._lock:
            self._tasks.pop(task_id, None)
            if task_id in self._order:
                self._order.remove(task_id)

    def clear_finished(self) -> int:
        with self._lock:
            ids = [
                tid
                for tid in self._order
                if (t := self._tasks.get(tid)) is not None and t.status in ("done", "error", "canceled")
            ]
            for tid in ids:
                self._tasks.pop(tid, None)
                self._order.remove(tid)
            return len(ids)

    def _get(self, task_id: str) -> TaskRecord:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        return task

    # ---- worker ----
    def _worker_loop(self) -> None:
        while True:
            task_id = self._queue.get()
            if task_id is None:
                break
            with self._lock:
                task = self._tasks.get(task_id)
            if task is None or task.cancel_event.is_set() or task.status != "queued":
                continue
            try:
                self._run_task(task)
            except Exception as exc:  # noqa: BLE001 - 兜底，保证 worker 不退出
                task.update(
                    status="error",
                    stage="失败",
                    error=f"内部错误: {type(exc).__name__}: {exc}",
                    finished_at=time.time(),
                )

    def _run_task(self, task: TaskRecord) -> None:
        task.update(
            status="running",
            stage="解析中",
            started_at=time.time(),
            finished_at=None,
            progress=0.0,
            error=None,
            speed=None,
            eta=None,
            downloaded_bytes=None,
            total_bytes=None,
        )
        audio_mode = bool(task.payload.get("audio_only"))
        logger = _TaskLogger(task)

        def on_progress(d: dict[str, Any]) -> None:
            if task.cancel_event.is_set():
                raise DownloadCancelled("用户取消下载")
            info = d.get("info_dict") or {}
            status = d.get("status")
            title = info.get("title")

            prefix = ""
            idx, count = info.get("playlist_index"), info.get("playlist_count")
            if isinstance(idx, int) and isinstance(count, int) and count > 1:
                prefix = f"第 {idx}/{count} 个 · "

            if status == "downloading":
                downloaded = d.get("downloaded_bytes")
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total is None and d.get("fragment_count"):
                    total = d.get("fragment_count")
                    downloaded = d.get("fragment_index", downloaded)
                pct = None
                if downloaded is not None and total:
                    pct = min(100.0, max(0.0, downloaded / total * 100.0))

                vcodec = info.get("vcodec")
                acodec = info.get("acodec")
                video_only = vcodec not in (None, "none") and acodec in (None, "none")
                audio_stream = vcodec in (None, "none") and acodec not in (None, "none")

                if audio_mode:
                    stage = prefix + "下载音频中"
                    overall = pct
                elif video_only:
                    task.saw_video_stream = True
                    stage = prefix + "下载视频流（1/2）"
                    overall = None if pct is None else pct * 0.9
                elif audio_stream and task.saw_video_stream:
                    stage = prefix + "下载音频流（2/2）"
                    overall = None if pct is None else 90.0 + pct * 0.1
                else:
                    stage = prefix + "下载中"
                    overall = pct

                fields: dict[str, Any] = {
                    "stage": stage,
                    "downloaded_bytes": int(downloaded) if isinstance(downloaded, (int, float)) else None,
                    "total_bytes": int(total) if isinstance(total, (int, float)) else None,
                    "speed": d.get("speed") if isinstance(d.get("speed"), (int, float)) else None,
                    "eta": int(d["eta"]) if isinstance(d.get("eta"), (int, float)) else None,
                }
                if overall is not None:
                    fields["progress"] = overall
                if title:
                    fields["title"] = title
                task.update(**fields)

            elif status == "finished":
                fields = {"stage": prefix + "下载完成，准备处理", "speed": None, "eta": None}
                if title:
                    fields["title"] = title
                if task.saw_video_stream and not audio_mode and task.progress < 90:
                    fields["progress"] = 90.0
                task.update(**fields)

            elif status == "error":
                task.update(stage="下载出错")

        def on_postprocess(d: dict[str, Any]) -> None:
            status = d.get("status")
            if status == "started":
                label = _pp_label(str(d.get("postprocessor") or ""))
                info = d.get("info_dict") or {}
                fields: dict[str, Any] = {"stage": label, "speed": None, "eta": None}
                if info.get("title") and not task.title:
                    fields["title"] = info["title"]
                task.update(**fields)

        def run_attempt(options: DownloadOptions):
            downloader = YouTubeDownloader(options)
            return downloader.download_one(
                task.url,
                progress_hooks=[on_progress],
                postprocessor_hooks=[on_postprocess],
                logger=logger,
            )

        try:
            result = run_attempt(task.options)
        except Exception as exc:  # noqa: BLE001 - 参数/IO 等非 yt-dlp 异常
            task.update(
                status="error",
                stage="失败",
                error=friendly_error(f"{type(exc).__name__}: {exc}"),
                finished_at=time.time(),
                speed=None,
                eta=None,
            )
            return

        # 1) 带 cookies 时 YouTube 有时只返回故事板/封面（没有可播放音视频格式），
        #    报「Requested format is not available / No video formats found」；
        # 2) 浏览器 cookies 读取失败（如 Windows 上 Chrome 正在运行锁定数据库）。
        # 这两种情况都自动去掉 cookies 再试一次。
        no_formats = _is_no_format_error(result.error)
        cookie_read_failed = _is_cookie_read_error(result.error)
        has_cookies = bool(task.options.cookies_from_browser or task.options.cookies_file)
        if not result.ok and not result.canceled and (no_formats or cookie_read_failed) and has_cookies:
            if cookie_read_failed:
                logger.info("[提示] 读取浏览器 Cookies 失败（Chrome 可能正在运行），自动改用不带 Cookies 重试…")
            else:
                logger.info("[提示] 使用 Cookies 时 YouTube 未返回可播放格式，自动改用不带 Cookies 重试…")
            task.update(
                stage="解析中",
                progress=0.0,
                speed=None,
                eta=None,
                downloaded_bytes=None,
                total_bytes=None,
                saw_video_stream=False,
                error=None,
            )
            fallback_options = dataclasses.replace(task.options, cookies_from_browser=None, cookies_file=None)
            try:
                result = run_attempt(fallback_options)
            except Exception as exc:  # noqa: BLE001
                task.update(
                    status="error",
                    stage="失败",
                    error=friendly_error(f"{type(exc).__name__}: {exc}"),
                    finished_at=time.time(),
                    speed=None,
                    eta=None,
                )
                return

        finished_at = time.time()
        if result.canceled or (task.cancel_event.is_set() and not result.ok):
            task.update(status="canceled", stage="已取消", finished_at=finished_at, speed=None, eta=None, error=None)
        elif result.ok:
            task.update(
                status="done",
                stage="已完成",
                progress=100.0,
                finished_at=finished_at,
                title=result.title or task.title,
                files=list(result.files),
                speed=None,
                eta=None,
                error=None,
            )
        else:
            task.update(
                status="error",
                stage="失败",
                finished_at=finished_at,
                speed=None,
                eta=None,
                error=friendly_error(result.error or "未知错误"),
            )


# ---------------------------------------------------------------------- #
# 环境 / 网络 / 信息查询 / 文件定位
# ---------------------------------------------------------------------- #
def environment_status() -> dict[str, Any]:
    """yt-dlp / ffmpeg / Python 版本与默认目录。"""
    ffmpeg = find_ffmpeg()
    ffmpeg_version = None
    if ffmpeg:
        try:
            out = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=10).stdout
            ffmpeg_version = out.splitlines()[0] if out else None
        except Exception:  # noqa: BLE001
            ffmpeg_version = None
    env_proxy = {
        key: os.environ[key]
        for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
        if os.environ.get(key)
    }
    js_runtime = find_js_runtime()
    return {
        "app_version": __version__,
        "yt_dlp_version": yt_dlp.version.__version__,
        "python_version": platform.python_version(),
        "ffmpeg_path": ffmpeg,
        "ffmpeg_version": ffmpeg_version,
        "js_runtime_name": js_runtime[0] if js_runtime else None,
        "js_runtime_path": js_runtime[1] if js_runtime else None,
        "default_output_dir": str(DEFAULT_OUTPUT_DIR),
        "env_proxy": env_proxy,
    }


def check_access(proxy: str | None = None) -> dict[str, Any]:
    """测试能否访问 YouTube（可带代理），返回 {ok, elapsed, title, message, detail}。

    直接请求 https://www.youtube.com/ 首页判断连通性（走 yt-dlp 的网络栈，
    支持 http/https/socks 代理），不会因为测试视频本身下架/区域限制而误报。
    """
    from yt_dlp.networking import Request

    proxy_value = (proxy or "").strip() or None
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 8,
        "retries": 0,
        "extractor_retries": 0,
    }
    if proxy_value:
        opts["proxy"] = proxy_value
    started = time.time()
    try:
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            with yt_dlp.YoutubeDL(opts) as ydl:
                with ydl.urlopen(Request("https://www.youtube.com/", headers={"User-Agent": _CHECK_UA})) as resp:
                    status = getattr(resp, "status", 200)
                    resp.read(65536)
        elapsed = time.time() - started
        if status and int(status) >= 400:
            raise RuntimeError(f"HTTP {status}")
        return {
            "ok": True,
            "elapsed": round(elapsed, 2),
            "title": "",
            "message": f"可以访问 YouTube（{elapsed:.1f}s）",
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = time.time() - started
        raw = _ANSI_RE.sub("", str(exc))
        return {
            "ok": False,
            "elapsed": round(elapsed, 2),
            "message": friendly_error(raw).splitlines()[0],
            "detail": raw[:500],
        }


def fetch_info(
    url: str,
    *,
    proxy: str | None = None,
    cookies_file: str | None = None,
    cookies_from_browser: str | None = None,
) -> dict[str, Any]:
    """解析视频或播放列表信息（不下载）。参数有误或解析失败时抛出 ValueError（中文消息）。"""
    clean_url = normalize_url(url)
    if not clean_url:
        raise ValueError("请提供链接")
    is_playlist_url = ("/playlist" in clean_url) or ("list=" in clean_url and "watch?v=" not in clean_url)
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 1,
        "noplaylist": not is_playlist_url,
        "extract_flat": "in_playlist" if is_playlist_url else False,
    }
    if proxy and proxy.strip():
        opts["proxy"] = proxy.strip()
    runtime = find_js_runtime()
    if runtime:
        runtime_name, runtime_path = runtime
        opts["js_runtimes"] = {runtime_name: {"path": runtime_path}}
    if cookies_file and cookies_file.strip():
        cookie_path = Path(cookies_file.strip()).expanduser()
        if not cookie_path.exists():
            raise ValueError(f"cookies 文件不存在: {cookie_path}")
        opts["cookiefile"] = str(cookie_path)
    if cookies_from_browser and cookies_from_browser.strip():
        opts["cookiesfrombrowser"] = (cookies_from_browser.strip(), None, None, None)

    def has_cookies(options: dict[str, Any]) -> bool:
        return bool(options.get("cookiefile") or options.get("cookiesfrombrowser"))

    def no_playable_formats(info: Any) -> bool:
        """视频条目是否存在可播放的音视频格式（排除只有故事板/封面图的情况）。"""
        if not isinstance(info, dict) or info.get("entries") is not None:
            return False
        formats = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
        return not any(
            f.get("vcodec") not in (None, "none") or f.get("acodec") not in (None, "none")
            for f in formats
        )

    def extract(options: dict[str, Any]) -> Any:
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            with yt_dlp.YoutubeDL(options) as ydl:
                return ydl.extract_info(clean_url, download=False)

    def strip_cookies(options: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in options.items() if k not in ("cookiefile", "cookiesfrombrowser")}

    try:
        info = extract(opts)
    except Exception as exc:  # noqa: BLE001
        raw = _ANSI_RE.sub("", str(exc))
        if has_cookies(opts) and _is_no_format_error(raw):
            # 带 cookies 时 YouTube 可能只返回故事板导致"无可用格式"：去掉 cookies 重试
            try:
                info = extract(strip_cookies(opts))
            except Exception:  # noqa: BLE001
                raise ValueError(friendly_error(raw)) from exc
        else:
            raise ValueError(friendly_error(raw)) from exc

    # 带 cookies 时如果只拿到故事板/没有可播放格式，去掉 cookies 再解析一次
    if has_cookies(opts) and no_playable_formats(info):
        retry_opts = strip_cookies(opts)
        try:
            retry_info = extract(retry_opts)
        except Exception:  # noqa: BLE001
            retry_info = None
        if retry_info is not None and not no_playable_formats(retry_info):
            info = retry_info

    if not isinstance(info, dict):
        raise ValueError("未获取到视频信息")

    if info.get("entries") is not None:
        entries = []
        for i, entry in enumerate(info.get("entries") or [], 1):
            if not entry:
                continue
            if i > 30:
                break
            entries.append(
                {
                    "index": i,
                    "title": entry.get("title") or "-",
                    "duration": entry.get("duration"),
                    "id": entry.get("id") or "",
                }
            )
        return {
            "ok": True,
            "kind": "playlist",
            "title": info.get("title") or "-",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "count": info.get("playlist_count") or len(entries),
            "entries": entries,
        }

    formats = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
    heights = sorted(
        {
            int(f["height"])
            for f in formats
            if f.get("vcodec") not in (None, "none") and isinstance(f.get("height"), (int, float))
        },
        reverse=True,
    )
    subs = sorted((info.get("subtitles") or {}).keys())
    auto_subs = info.get("automatic_captions") or {}
    return {
        "ok": True,
        "kind": "video",
        "title": info.get("title") or "-",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "upload_date": info.get("upload_date") or "",
        "view_count": info.get("view_count"),
        "webpage_url": info.get("webpage_url") or clean_url,
        "heights": heights,
        "subtitles": subs[:12],
        "auto_sub_count": len(auto_subs),
    }


def reveal_path(raw_path: str) -> None:
    """在文件管理器中显示文件（目录则直接打开）。支持 macOS / Windows / Linux。"""
    if not raw_path:
        raise ValueError("缺少路径")
    target = Path(raw_path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"路径不存在: {target}")
    try:
        if sys.platform == "win32":
            if target.is_dir():
                os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["explorer", f"/select,{target}"])
        elif sys.platform == "darwin":
            if target.is_dir():
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target if target.is_dir() else target.parent)])
    except OSError as exc:
        raise RuntimeError(f"无法打开文件管理器: {exc}") from exc


def open_folder(raw_path: str | None = None) -> Path:
    """打开下载目录（不存在时自动创建），返回实际目录。"""
    raw = (raw_path or "").strip()
    target = Path(raw).expanduser() if raw else DEFAULT_OUTPUT_DIR
    if not target.is_absolute():
        raise ValueError("目录必须是绝对路径")
    try:
        target.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except OSError as exc:
        raise RuntimeError(f"无法打开目录: {exc}") from exc
    return target