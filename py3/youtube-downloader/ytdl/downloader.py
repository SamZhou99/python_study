"""封装 yt-dlp 的下载逻辑，可被 CLI 调用，也可以作为库引入。

作为库使用示例：

    from ytdl import DownloadOptions, YouTubeDownloader

    dl = YouTubeDownloader(DownloadOptions(quality="1080p"))
    result = dl.download_one("https://www.youtube.com/watch?v=xxxxxxxxxxx")
    print(result.ok, result.files, result.error)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError, parse_bytes

from .config import (
    AUDIO_FORMATS,
    DEFAULT_FILENAME_TEMPLATE,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_SUB_LANGS,
    PLAYLIST_FILENAME_TEMPLATE,
    QUALITY_PRESETS,
    SUPPORTED_BROWSERS,
    VIDEO_CONTAINERS,
    find_ffmpeg,
    find_js_runtime,
)


@dataclass
class DownloadOptions:
    """下载参数（与 CLI 参数一一对应）。"""

    output_dir: Path = DEFAULT_OUTPUT_DIR
    quality: str = "best"
    container: str = "mp4"
    audio_only: bool = False
    audio_format: str = "mp3"
    audio_quality: str = "0"  # 0 = 最佳；mp3 时为 VBR 质量，其它为 kbps
    playlist: bool = False
    playlist_items: str | None = None
    write_subs: bool = False
    auto_subs: bool = False
    embed_subs: bool = False
    sub_langs: list[str] = field(default_factory=lambda: list(DEFAULT_SUB_LANGS))
    embed_thumbnail: bool = False
    embed_metadata: bool = False
    cookies_file: str | None = None
    cookies_from_browser: str | None = None
    proxy: str | None = None
    rate_limit: str | None = None
    concurrent_fragments: int = 4
    archive: str | None = None
    filename_template: str | None = None
    force: bool = False
    quiet: bool = False
    verbose: bool = False

    def validate(self) -> None:
        if self.quality not in QUALITY_PRESETS:
            raise ValueError(f"不支持的画质预设: {self.quality}（可选: {', '.join(QUALITY_PRESETS)}）")
        if self.container not in VIDEO_CONTAINERS:
            raise ValueError(f"不支持的容器格式: {self.container}（可选: {', '.join(VIDEO_CONTAINERS)}）")
        if self.audio_format not in AUDIO_FORMATS:
            raise ValueError(f"不支持的音频格式: {self.audio_format}（可选: {', '.join(AUDIO_FORMATS)}）")
        if self.cookies_from_browser and self.cookies_from_browser not in SUPPORTED_BROWSERS:
            raise ValueError(
                f"不支持的浏览器: {self.cookies_from_browser}（可选: {', '.join(SUPPORTED_BROWSERS)}）"
            )


@dataclass
class DownloadResult:
    """单个链接的下载结果。"""

    url: str
    ok: bool
    title: str | None = None
    files: list[str] = field(default_factory=list)
    error: str | None = None
    canceled: bool = False


class YouTubeDownloader:
    """基于 yt-dlp 的 YouTube 下载器。"""

    def __init__(self, options: DownloadOptions | None = None):
        self.options = options or DownloadOptions()
        self.options.validate()
        self._pp_files: list[str] = []
        self._progress_files: list[str] = []

    # ------------------------------------------------------------------ #
    # yt-dlp 选项
    # ------------------------------------------------------------------ #
    def build_ydl_options(self) -> dict[str, Any]:
        """把 DownloadOptions 转换成 yt-dlp 的 options 字典。"""
        o = self.options
        out_dir = Path(o.output_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        use_playlist = o.playlist or bool(o.playlist_items)
        template = o.filename_template or (
            PLAYLIST_FILENAME_TEMPLATE if use_playlist else DEFAULT_FILENAME_TEMPLATE
        )

        opts: dict[str, Any] = {
            "paths": {
                "home": str(out_dir),
                # 临时分片文件放在 .tmp/ 里，下载合成完成后自动移出
                "temp": str(out_dir / ".tmp"),
            },
            "outtmpl": {"default": template},
            "noplaylist": not use_playlist,
            "ignoreerrors": False,
            "continuedl": True,
            "overwrites": bool(o.force),
            "retries": 5,
            "fragment_retries": 5,
            "socket_timeout": 20,
            "quiet": bool(o.quiet),
            "noprogress": bool(o.quiet),
            "verbose": bool(o.verbose),
            "concurrent_fragments": max(1, int(o.concurrent_fragments)),
            "postprocessors": [],
        }

        # ---- JS 运行时（YouTube 签名 / n 挑战求解必须）----
        # 没有 JS 运行时的话：不带 cookies 时会退化到 visionOS 客户端；
        # 带 cookies 时 web 客户端解不出签名，YouTube 只返回故事板 → “所选画质不可用”。
        runtime = find_js_runtime()
        if runtime:
            runtime_name, runtime_path = runtime
            opts["js_runtimes"] = {runtime_name: {"path": runtime_path}}

        if use_playlist and o.playlist_items:
            opts["playlist_items"] = o.playlist_items

        # ---- ffmpeg（合成音视频 / 提取音频 / 嵌入字幕封面都需要）----
        ffmpeg = find_ffmpeg()
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg

        # ---- 格式选择 ----
        if o.audio_only:
            opts["format"] = "bestaudio/best"
        else:
            opts["format"] = QUALITY_PRESETS[o.quality]
            opts["merge_output_format"] = o.container

        # ---- 后处理器（按执行顺序添加）----
        pps: list[dict[str, Any]] = []

        if o.audio_only:
            pps.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": o.audio_format,
                    "preferredquality": o.audio_quality,
                }
            )

        # ---- 字幕 ----
        if o.write_subs or o.auto_subs or o.embed_subs:
            opts["writesubtitles"] = True
            opts["writeautomaticsub"] = bool(o.auto_subs)
            opts["subtitleslangs"] = list(o.sub_langs)
            opts["subtitlesformat"] = "srt/vtt/best"
        if o.embed_subs:
            pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True})

        # ---- 元数据 ----
        if o.embed_metadata:
            pps.append(
                {
                    "key": "FFmpegMetadata",
                    "add_metadata": True,
                    "add_chapters": True,
                    "add_infojson": "if_exists",
                }
            )

        # ---- 封面 ----
        if o.embed_thumbnail:
            pps.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
            opts["writethumbnail"] = True
            opts["outtmpl"]["pl_thumbnail"] = ""  # 嵌入后不保留单独的封面文件

        opts["postprocessors"] = pps

        # ---- 网络 ----
        if o.proxy:
            opts["proxy"] = o.proxy
        if o.rate_limit:
            limit = parse_bytes(str(o.rate_limit))
            if not limit or limit <= 0:
                raise ValueError(f"无法识别的限速值: {o.rate_limit}（示例: 2M、500K）")
            opts["ratelimit"] = limit

        # ---- 登录态 / cookies ----
        if o.cookies_file:
            cookie_path = Path(o.cookies_file).expanduser()
            if not cookie_path.exists():
                raise FileNotFoundError(f"cookies 文件不存在: {cookie_path}")
            opts["cookiefile"] = str(cookie_path)
        if o.cookies_from_browser:
            # yt-dlp 需要 4 元组: (浏览器, 配置文件, 密钥环, 容器)
            opts["cookiesfrombrowser"] = (o.cookies_from_browser, None, None, None)

        # ---- 下载归档（跳过已下载过的视频）----
        if o.archive:
            archive_path = Path(o.archive).expanduser()
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            opts["download_archive"] = str(archive_path)

        return opts

    # ------------------------------------------------------------------ #
    # 进度回调
    # ------------------------------------------------------------------ #
    def _on_progress(self, d: dict[str, Any]) -> None:
        if d.get("status") == "finished":
            fp = d.get("filename")
            if fp and fp not in self._progress_files:
                self._progress_files.append(fp)

    def _on_postprocess(self, d: dict[str, Any]) -> None:
        if d.get("status") == "finished":
            fp = (d.get("info_dict") or {}).get("filepath")
            if fp and fp not in self._pp_files:
                self._pp_files.append(fp)

    # ------------------------------------------------------------------ #
    # 下载
    # ------------------------------------------------------------------ #
    def download_one(
        self,
        url: str,
        *,
        progress_hooks: list[Callable[[dict[str, Any]], None]] | None = None,
        postprocessor_hooks: list[Callable[[dict[str, Any]], None]] | None = None,
        logger: Any | None = None,
    ) -> DownloadResult:
        """下载单个视频/播放列表链接，失败返回 ok=False 而不抛异常。

        可选参数供 GUI 使用：
        - progress_hooks / postprocessor_hooks：额外的进度回调（在回调里抛
          yt_dlp.utils.DownloadCancelled 可中止下载）
        - logger：yt-dlp 日志接收器（提供 debug/info/warning/error 方法）；
          传入后 yt-dlp 的控制台输出会改走该 logger，不再直接打印
        """
        self._pp_files = []
        self._progress_files = []
        opts = self.build_ydl_options()
        opts["progress_hooks"] = [self._on_progress, *(progress_hooks or [])]
        opts["postprocessor_hooks"] = [self._on_postprocess, *(postprocessor_hooks or [])]
        if logger is not None:
            opts["logger"] = logger

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except DownloadCancelled:
            return DownloadResult(url=url, ok=False, canceled=True, error="已取消下载")
        except DownloadError as exc:
            return DownloadResult(url=url, ok=False, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - 兜底，保证多链接时其它链接继续
            return DownloadResult(url=url, ok=False, error=f"{type(exc).__name__}: {exc}")

        title = info.get("title") if isinstance(info, dict) else None
        files = self._collect_files(info)
        return DownloadResult(url=url, ok=True, title=title, files=files)

    def download(self, urls: list[str]) -> list[DownloadResult]:
        """依次下载多个链接，返回每个链接的结果。"""
        return [self.download_one(url) for url in urls]

    # ------------------------------------------------------------------ #
    # 结果收集
    # ------------------------------------------------------------------ #
    @staticmethod
    def _iter_media(info: dict[str, Any] | None) -> Iterator[dict[str, Any]]:
        """展开播放列表，逐个产出媒体条目。"""
        if not info:
            return
        entries = info.get("entries")
        if entries:
            for entry in entries:
                yield from YouTubeDownloader._iter_media(entry)
        else:
            yield info

    def _collect_files(self, info: dict[str, Any] | None) -> list[str]:
        files: list[str] = []

        def add(path: str | None) -> None:
            if path:
                p = str(Path(path).expanduser())
                if p not in files and Path(p).exists():
                    files.append(p)

        # 后处理器 hook 拿到的是最终产物（音视频合并/转码后的文件）
        source = self._pp_files or self._progress_files
        for fp in source:
            add(fp)

        # 兜底：从返回的 info 中提取 filepath
        if not files:
            for media in self._iter_media(info):
                for rd in media.get("requested_downloads") or []:
                    add(rd.get("filepath"))
                add(media.get("filepath"))
        return files