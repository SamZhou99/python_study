"""命令行入口：下载视频、查询视频信息、检查环境。"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import platform
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

import yt_dlp

from . import __version__
from .config import (
    AUDIO_FORMATS,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_SUB_LANGS,
    QUALITY_PRESETS,
    SUPPORTED_BROWSERS,
    VIDEO_CONTAINERS,
    find_ffmpeg,
)
from .downloader import DownloadOptions, YouTubeDownloader

# --archive 不带参数时使用的占位符，表示 downloads/archive.txt
DEFAULT_ARCHIVE_SENTINEL = "__default__"

# 环境检查用的稳定测试视频（youtube-dl 官方测试视频）
_TEST_VIDEO_URL = "https://www.youtube.com/watch?v=BaW_jenozKc"

# 常见报错 -> 中文提示。每条：(必须全部命中的关键词元组, 提示文案)
_ERROR_HINTS: list[tuple[tuple[str, ...], str]] = [
    (
        ("not a bot",),
        "YouTube 要求登录验证（机器人检测）。请先在「高级设置 → Cookies 来源」选择你已登录 YouTube 的浏览器（如 chrome），"
        "并确认已安装 Deno/Node 等 JS 运行时（yt-dlp 求解 YouTube 挑战需要）；也可以更换代理节点后重试。",
    ),
    (
        ("confirm your age",),
        "年龄限制视频：需要已登录账号的 cookies（--cookies-from-browser 或 --cookies）。",
    ),
    (
        ("private video",),
        "私享视频：需要有权访问该视频的账号 cookies（--cookies-from-browser 或 --cookies）。",
    ),
    (
        ("members-only",),
        "会员专属视频：需要已开通频道会员的账号 cookies。",
    ),
    (
        ("not available in your country",),
        "地区限制：该视频在你当前的网络地区不可用，请更换代理节点。",
    ),
    (
        ("geo restrict",),
        "地区限制：该视频在你当前的网络地区不可用，请更换代理节点。",
    ),
    (
        ("requested format is not available",),
        "所选画质不可用：可能是该视频没有所选清晰度，或登录 Cookies 使 YouTube 未返回可播放格式。"
        "建议改用「最佳画质」并取消 Cookies 后重试；可用 --info / 查询信息 查看可用画质。",
    ),
    (
        ("no video formats found",),
        "YouTube 没有返回可播放格式：可能是登录 Cookies 失效或触发了人机验证。"
        "建议取消 Cookies 后重试，或在代理软件中更换节点。",
    ),
    (
        ("could not copy chrome cookie database",),
        "读取 Chrome cookies 失败：Chrome 正在运行、锁定了 cookies 数据库。请先完全退出 Chrome（包括后台进程）再试，"
        "或用浏览器插件导出 cookies.txt，在「Cookies 文件」里选择该文件。",
    ),
    (
        ("failed to decrypt",),
        "读取浏览器 cookies 解密失败：请确认浏览器与当前 Windows 登录用户一致，或改用导出的 cookies.txt。",
    ),
    (
        ("unsupported url",),
        "不支持的链接：请确认是 YouTube 视频或播放列表地址。",
    ),
    (
        ("is not a valid url",),
        "链接格式不正确。",
    ),
    (
        ("video unavailable",),
        "视频不可用：可能已删除、设为私享或受地区限制。",
    ),
    (
        ("http error 429",),
        "请求过于频繁（HTTP 429）：稍后再试，或配合 cookies 使用。",
    ),
    (
        ("http error 404",),
        "资源不存在（HTTP 404）：链接可能已失效，或视频已被删除。",
    ),
    (
        ("http error 403",),
        "服务器拒绝访问（HTTP 403）：先更新 yt-dlp（.venv/bin/pip install -U yt-dlp），或配合 cookies 使用。",
    ),
    (
        ("ffmpeg",),
        "ffmpeg 不可用或后处理失败：确认 ffmpeg 能正常执行，或设置环境变量 FFMPEG_PATH 指向 ffmpeg。",
    ),
    (
        ("timed out",),
        "网络连接超时：当前网络可能无法直连 YouTube，请配置代理后重试（如 --proxy http://127.0.0.1:7890）。",
    ),
    (
        ("failed to resolve",),
        "域名解析失败：当前网络可能无法直连 YouTube，请配置代理后重试（如 --proxy http://127.0.0.1:7890）。",
    ),
    (
        ("unable to download webpage",),
        "无法访问 YouTube 页面：当前网络可能无法直连，请配置代理后重试（如 --proxy http://127.0.0.1:7890）。",
    ),
    (
        ("connection",),
        "网络连接失败：当前网络可能无法直连 YouTube，请配置代理后重试（如 --proxy http://127.0.0.1:7890）。",
    ),
    (
        ("proxy",),
        "代理连接失败：请检查代理地址和端口是否正确、代理软件是否已启动。",
    ),
]


# ---------------------------------------------------------------------- #
# 通用小工具
# ---------------------------------------------------------------------- #
def _short(text: str, limit: int = 240) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def friendly_error(raw: str) -> str:
    """把 yt-dlp 的英文报错转成可操作的中文提示，并附上原始错误。"""
    lowered = (raw or "").lower()
    hint = ""
    for keywords, message in _ERROR_HINTS:
        if all(k in lowered for k in keywords):
            hint = message
            break
    if not hint:
        hint = "下载失败，请查看下面的原始错误信息。"
    return f"{hint}\n    原始错误: {_short(raw)}"


def _disp_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: Any, width: int) -> str:
    s = str(text)
    return s + " " * max(0, width - _disp_width(s))


def _clip(text: Any, width: int) -> str:
    s = str(text)
    out = ""
    used = 0
    for ch in s:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > width:
            return out + "…" if used + w <= width + 1 else out
        out += ch
        used += w
    return out


def _row(cells: list[Any], widths: list[int]) -> str:
    return "  ".join(_pad(c, w) for c, w in zip(cells, widths)).rstrip()


def format_duration(seconds: Any) -> str:
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return "-"
    if total <= 0:
        return "-"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def human_size(num: Any) -> str:
    try:
        n = float(num)
    except (TypeError, ValueError):
        return "-"
    if n <= 0:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "-"


def _format_date(upload_date: Any) -> str:
    s = str(upload_date or "")
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s or "-"


def _env_proxy() -> str | None:
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        val = os.environ.get(key)
        if val:
            return f"{val}（来自环境变量 {key}）"
    return None


def _network_opts(args: argparse.Namespace) -> dict[str, Any]:
    opts: dict[str, Any] = {}
    if args.proxy:
        opts["proxy"] = args.proxy
    if args.cookies:
        cookie_path = Path(args.cookies).expanduser()
        if not cookie_path.exists():
            raise FileNotFoundError(f"cookies 文件不存在: {cookie_path}")
        opts["cookiefile"] = str(cookie_path)
    if args.cookies_from_browser:
        opts["cookiesfrombrowser"] = (args.cookies_from_browser, None, None, None)
    return opts


# ---------------------------------------------------------------------- #
# 参数解析
# ---------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ytdl",
        description="YouTube 视频下载工具（基于 yt-dlp）：支持选择画质、仅下载音频、字幕、播放列表、代理与 cookies。",
        epilog=(
            "示例：\n"
            "  python main.py https://www.youtube.com/watch?v=xxxxxxxxxxx\n"
            "  python main.py -q 1080p URL1 URL2\n"
            "  python main.py -x --audio-format mp3 URL\n"
            "  python main.py --proxy http://127.0.0.1:7890 URL\n"
            "  python main.py --info URL\n"
            "  python main.py --check\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("urls", nargs="*", metavar="URL", help="YouTube 视频或播放列表链接，可一次给多个")
    parser.add_argument("--check", action="store_true", help="检查运行环境（yt-dlp、ffmpeg、YouTube 连通性）")
    parser.add_argument("--info", action="store_true", help="只查询视频信息与可用画质，不下载")
    parser.add_argument("--version", action="store_true", help="显示版本号并退出")

    # ---- 画质与格式 ----
    g = parser.add_argument_group("画质与格式")
    g.add_argument(
        "-q", "--quality", choices=list(QUALITY_PRESETS), default="best", metavar="QUALITY",
        help=f"视频画质，默认 best。可选: {', '.join(QUALITY_PRESETS)}",
    )
    g.add_argument(
        "--container", choices=list(VIDEO_CONTAINERS), default="mp4", metavar="EXT",
        help=f"合成后的容器格式，默认 mp4。可选: {', '.join(VIDEO_CONTAINERS)}",
    )
    g.add_argument("-x", "--audio-only", action="store_true", help="只下载音频并提取为音频文件")
    g.add_argument(
        "--audio-format", choices=list(AUDIO_FORMATS), default="mp3", metavar="FMT",
        help=f"音频格式（配合 -x），默认 mp3。可选: {', '.join(AUDIO_FORMATS)}",
    )
    g.add_argument(
        "--audio-quality", choices=["0", "320", "256", "192", "128", "96"], default="0", metavar="KBPS",
        help="音频质量，默认 0（最佳；mp3 下为 VBR，其它格式为码率 kbps）",
    )

    # ---- 字幕与附加信息 ----
    g = parser.add_argument_group("字幕与附加信息")
    g.add_argument("--subs", action="store_true", help="下载人工字幕（srt）")
    g.add_argument("--auto-subs", action="store_true", help="同时下载 YouTube 自动生成的字幕")
    g.add_argument(
        "--sub-langs", default=",".join(DEFAULT_SUB_LANGS), metavar="LANGS",
        help=f"字幕语言，逗号分隔，默认 {','.join(DEFAULT_SUB_LANGS)}",
    )
    g.add_argument("--embed-subs", action="store_true", help="把字幕嵌入视频文件（默认字幕语言）")
    g.add_argument("--embed-thumbnail", action="store_true", help="把封面图嵌入文件")
    g.add_argument("--embed-metadata", action="store_true", help="写入标题、作者、章节等元数据")

    # ---- 播放列表 ----
    g = parser.add_argument_group("播放列表")
    g.add_argument("--playlist", action="store_true", help="下载整个播放列表（默认只下载单个视频）")
    g.add_argument(
        "--items", metavar="RANGES",
        help='播放列表范围，如 "1-5" 或 "1,3,7-10"（自动启用播放列表模式）',
    )

    # ---- 网络 ----
    g = parser.add_argument_group("网络与登录")
    g.add_argument("--proxy", metavar="URL", help="代理地址，如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080")
    g.add_argument("--cookies", metavar="FILE", help="cookies.txt 文件路径（登录/年龄限制/人机验证时使用）")
    g.add_argument(
        "--cookies-from-browser", choices=list(SUPPORTED_BROWSERS), metavar="BROWSER",
        help=f"直接从浏览器读取 cookies，可选: {', '.join(SUPPORTED_BROWSERS)}",
    )
    g.add_argument("--rate-limit", metavar="RATE", help="限速，如 2M、500K（默认不限速）")
    g.add_argument(
        "--concurrent-fragments", type=int, default=4, metavar="N",
        help="分片并发下载数，默认 4（网络差时可改小，如 1）",
    )

    # ---- 输出与其他 ----
    g = parser.add_argument_group("输出与其他")
    g.add_argument("-o", "--output-dir", metavar="DIR", help="保存目录（默认：项目目录下的 downloads/）")
    g.add_argument("--filename", metavar="TEMPLATE", help="自定义文件名模板（yt-dlp outtmpl 语法）")
    g.add_argument("--force", action="store_true", help="已存在同名文件时强制重新下载覆盖")
    g.add_argument(
        "--archive", nargs="?", const=DEFAULT_ARCHIVE_SENTINEL, metavar="FILE",
        help="下载归档：记录已下载的视频，重复运行自动跳过（省略 FILE 时用 downloads/archive.txt）",
    )
    g.add_argument("--batch-file", metavar="FILE", help="从文本文件读取链接，每行一个，# 开头的行会被忽略")
    g.add_argument("-v", "--verbose", action="store_true", help="输出 yt-dlp 调试日志")
    return parser


# ---------------------------------------------------------------------- #
# --check 环境检查
# ---------------------------------------------------------------------- #
def run_check(args: argparse.Namespace) -> int:
    print("== 运行环境检查 ==")
    ok = True
    print(f"Python  : {platform.python_version()} ({sys.executable})")
    print(f"yt-dlp  : {yt_dlp.version.__version__}")

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        try:
            proc = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=15)
            first_line = (proc.stdout or "").splitlines()[0] if proc.stdout else "（无法获取版本）"
            print(f"ffmpeg  : {ffmpeg}")
            print(f"          {first_line}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"ffmpeg  : {ffmpeg} 无法执行 -> {exc}")
    else:
        ok = False
        print("ffmpeg  : 未找到（合成高清视频、提取音频、嵌入字幕都需要它）")
        print("          安装：Windows 用 winget install ffmpeg，macOS 用 brew install ffmpeg，或设置环境变量 FFMPEG_PATH=/path/to/ffmpeg")

    out_dir = Path(args.output_dir).expanduser() if args.output_dir else DEFAULT_OUTPUT_DIR
    print(f"输出目录: {out_dir}")
    proxy = args.proxy or _env_proxy()
    print(f"代理    : {proxy or '未设置'}")

    print("\n网络测试: 正在访问 YouTube ...")
    # 直接请求 YouTube 首页判断连通性（不再依赖某个特定测试视频，避免视频下架导致误报）
    from yt_dlp.networking import Request

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 10,
        "retries": 0,
        "extractor_retries": 0,
    }
    if proxy:
        ydl_opts["proxy"] = proxy
    try:
        # 临时压掉 yt-dlp 的输出，统一由下面的中文提示输出
        sink = io.StringIO()
        started = time.time()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                req = Request(
                    "https://www.youtube.com/",
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"},
                )
                with ydl.urlopen(req) as resp:
                    status = getattr(resp, "status", 200)
                    resp.read(65536)
        if status and int(status) >= 400:
            raise RuntimeError(f"HTTP {status}")
        print(f"✓ 可以访问 YouTube（{time.time() - started:.1f}s）")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(f"✗ 无法访问 YouTube：{_short(str(exc), 200)}")
        print("  中国大陆网络通常需要代理，例如：--proxy http://127.0.0.1:7890")
        print("  Windows PowerShell 可先执行 $env:HTTPS_PROXY='http://127.0.0.1:7890' 再运行")

    print("\n结论: " + ("环境正常，可以开始下载。" if ok else "存在需要处理的问题，请参考上面的提示。"))
    return 0 if ok else 1


# ---------------------------------------------------------------------- #
# --info 查询视频信息
# ---------------------------------------------------------------------- #
def _print_video_info(info: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"标题    : {info.get('title') or '-'}")
    print(f"频道    : {info.get('uploader') or info.get('channel') or '-'}")
    print(f"时长    : {format_duration(info.get('duration'))}")
    print(f"发布时间: {_format_date(info.get('upload_date'))}")
    views = info.get("view_count")
    print(f"观看次数: {f'{views:,}' if isinstance(views, int) else '-'}")
    print(f"链接    : {info.get('webpage_url') or '-'}")

    formats: list[dict[str, Any]] = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
    video_formats = [f for f in formats if f.get("vcodec") not in (None, "none")]
    audio_formats = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]

    heights = sorted(
        {int(f["height"]) for f in video_formats if isinstance(f.get("height"), (int, float))},
        reverse=True,
    )
    print(f"字幕    : {', '.join(info.get('subtitles', {}).keys()) or '无人工字幕'}")
    auto_subs = info.get("automatic_captions") or {}
    print(f"自动字幕: {f'可用（{len(auto_subs)} 种语言）' if auto_subs else '无'}")
    print(f"可用画质: {', '.join(f'{h}p' for h in heights) or '-'}")

    if video_formats:
        print("\n视频格式（按清晰度排序，最多显示 30 条）：")
        widths = [5, 12, 5, 6, 16, 13, 10, 22]
        print(_row(["ID", "分辨率", "帧率", "容器", "视频编码", "音频编码", "大小", "备注"], widths))
        print("-" * 94)
        video_formats.sort(
            key=lambda f: (
                f.get("height") or 0,
                f.get("fps") or 0,
                1 if f.get("ext") == "mp4" else 0,
                f.get("tbr") or 0,
            ),
            reverse=True,
        )
        for f in video_formats[:30]:
            width, height = f.get("width"), f.get("height")
            res = f"{width}x{height}" if width and height else (f.get("resolution") or "-")
            size = f.get("filesize") or f.get("filesize_approx")
            acodec = f.get("acodec")
            print(
                _row(
                    [
                        f.get("format_id") or "-",
                        res,
                        f.get("fps") or "-",
                        f.get("ext") or "-",
                        _clip(f.get("vcodec") or "-", 16),
                        _clip("-" if acodec in (None, "none") else acodec, 13),
                        human_size(size),
                        _clip(f.get("format_note") or "", 22),
                    ],
                    widths,
                )
            )
        if len(video_formats) > 30:
            print(f"… 其余 {len(video_formats) - 30} 条已省略")

    if audio_formats:
        print("\n纯音频格式（按码率排序，最多显示 8 条）：")
        widths = [5, 6, 16, 9, 10, 20]
        print(_row(["ID", "容器", "音频编码", "码率", "大小", "备注"], widths))
        print("-" * 76)
        audio_formats.sort(key=lambda f: f.get("abr") or f.get("tbr") or 0, reverse=True)
        for f in audio_formats[:8]:
            abr = f.get("abr") or f.get("tbr")
            size = f.get("filesize") or f.get("filesize_approx")
            print(
                _row(
                    [
                        f.get("format_id") or "-",
                        f.get("ext") or "-",
                        _clip(f.get("acodec") or "-", 16),
                        f"{abr:.0f} kbps" if isinstance(abr, (int, float)) else "-",
                        human_size(size),
                        _clip(f.get("format_note") or "", 20),
                    ],
                    widths,
                )
            )
    print("=" * 72)


def _print_playlist_info(info: dict[str, Any]) -> None:
    entries = [e for e in (info.get("entries") or []) if e]
    print("=" * 72)
    print(f"播放列表: {info.get('title') or '-'}")
    print(f"频道    : {info.get('uploader') or info.get('channel') or '-'}")
    print(f"条目数量: {info.get('playlist_count') or len(entries)}")
    print("-" * 72)
    widths = [5, 56, 9, 14]
    print(_row(["序号", "标题", "时长", "视频ID"], widths))
    for i, entry in enumerate(entries[:100], 1):
        print(
            _row(
                [
                    i,
                    _clip(entry.get("title") or "-", 56),
                    format_duration(entry.get("duration")),
                    entry.get("id") or "-",
                ],
                widths,
            )
        )
    if len(entries) > 100:
        print(f"… 其余 {len(entries) - 100} 条已省略")
    print("=" * 72)


def run_info(args: argparse.Namespace, urls: list[str]) -> int:
    use_playlist = args.playlist or bool(args.items)
    failed = 0
    for url in urls:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
            "retries": 2,
            "noplaylist": not use_playlist,
            "extract_flat": "in_playlist" if use_playlist else False,
        }
        try:
            opts.update(_network_opts(args))
        except FileNotFoundError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"✗ 获取视频信息失败: {friendly_error(str(exc))}")
            continue
        if not isinstance(info, dict):
            failed += 1
            print("✗ 获取视频信息失败：未返回有效数据")
            continue
        if info.get("entries") is not None:
            _print_playlist_info(info)
        else:
            _print_video_info(info)
    return 1 if failed else 0


# ---------------------------------------------------------------------- #
# 下载
# ---------------------------------------------------------------------- #
def _build_options(args: argparse.Namespace) -> DownloadOptions:
    out_dir = Path(args.output_dir).expanduser() if args.output_dir else DEFAULT_OUTPUT_DIR
    archive = args.archive
    if archive == DEFAULT_ARCHIVE_SENTINEL:
        archive = str(out_dir / "archive.txt")
    sub_langs = [s.strip() for s in str(args.sub_langs).split(",") if s.strip()]
    return DownloadOptions(
        output_dir=out_dir,
        quality=args.quality,
        container=args.container,
        audio_only=args.audio_only,
        audio_format=args.audio_format,
        audio_quality=args.audio_quality,
        playlist=args.playlist,
        playlist_items=args.items,
        write_subs=args.subs,
        auto_subs=args.auto_subs,
        embed_subs=args.embed_subs,
        sub_langs=sub_langs or list(DEFAULT_SUB_LANGS),
        embed_thumbnail=args.embed_thumbnail,
        embed_metadata=args.embed_metadata,
        cookies_file=args.cookies,
        cookies_from_browser=args.cookies_from_browser,
        proxy=args.proxy,
        rate_limit=args.rate_limit,
        concurrent_fragments=args.concurrent_fragments,
        archive=archive,
        filename_template=args.filename,
        force=args.force,
        verbose=args.verbose,
    )


def run_download(args: argparse.Namespace, urls: list[str]) -> int:
    try:
        options = _build_options(args)
        downloader = YouTubeDownloader(options)  # 这里会校验参数并创建输出目录
    except (ValueError, FileNotFoundError) as exc:
        print(f"✗ 参数错误: {exc}", file=sys.stderr)
        return 2

    out_dir = Path(options.output_dir).expanduser().resolve()
    print("=" * 60)
    print("YouTube 视频下载")
    print(f"保存目录 : {out_dir}")
    if options.audio_only:
        print(f"下载模式 : 仅音频 -> {options.audio_format}（质量 {options.audio_quality}）")
    else:
        print(f"下载模式 : 视频  画质={options.quality}  容器={options.container}")
    print(f"代理     : {options.proxy or '未指定（使用系统环境变量，如有）'}")
    print(f"链接数量 : {len(urls)}")
    if not find_ffmpeg():
        print("⚠ 未检测到 ffmpeg：高清视频合成、音频提取、嵌入字幕/封面可能不可用")
        print("  可执行: brew install ffmpeg，或设置 FFMPEG_PATH 环境变量")
    print("=" * 60)

    ok_count = 0
    failed: list[tuple[str, str]] = []

    for i, url in enumerate(urls, 1):
        print(f"\n[{i}/{len(urls)}] {url}")
        print("-" * 60)
        try:
            result = downloader.download_one(url)
        except KeyboardInterrupt:
            print("\n已取消。")
            return 130

        if result.ok:
            ok_count += 1
            print(f"\n✓ 下载完成: {result.title or ''}".rstrip())
            if result.files:
                for fp in result.files:
                    print(f"  → {fp}")
            else:
                print(f"  → 文件已保存到: {out_dir}")
        else:
            failed.append((url, result.error or ""))
            print("\n✗ 下载失败")
            print(f"    {friendly_error(result.error or '')}")

    print("\n" + "=" * 60)
    print(f"结束：成功 {ok_count} 个，失败 {len(failed)} 个")
    if failed:
        print("失败的链接：")
        for url, _ in failed:
            print(f"  - {url}")
    print("=" * 60)
    return 1 if failed else 0


# ---------------------------------------------------------------------- #
# main
# ---------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        print(f"ytdl {__version__}  (yt-dlp {yt_dlp.version.__version__})")
        return 0

    if args.check:
        return run_check(args)

    urls: list[str] = list(args.urls or [])

    # 批量链接文件
    if args.batch_file:
        batch_path = Path(args.batch_file).expanduser()
        if not batch_path.exists():
            print(f"✗ 批量文件不存在: {batch_path}", file=sys.stderr)
            return 2
        for line in batch_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)

    if not urls:
        parser.print_help()
        print("\n✗ 请至少提供一个 YouTube 链接（或用 --batch-file 指定链接文件）", file=sys.stderr)
        return 2

    if args.info:
        return run_info(args, urls)
    return run_download(args, urls)


if __name__ == "__main__":
    raise SystemExit(main())