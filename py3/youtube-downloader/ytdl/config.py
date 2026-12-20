"""项目配置：画质预设、音频格式、默认模板与 ffmpeg 探测。"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# 项目根目录（youtube-downloader/）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 默认下载目录：项目下的 downloads/（可用 -o 覆盖）
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "downloads"

# 默认文件名模板（yt-dlp outtmpl 语法）
# %(title).120B：标题最多保留 120 字节，避免文件名超长
DEFAULT_FILENAME_TEMPLATE = "%(title).120B [%(id)s].%(ext)s"
PLAYLIST_FILENAME_TEMPLATE = "%(playlist_index)02d - %(title).100B [%(id)s].%(ext)s"


def _video_format(max_height: int | None) -> str:
    """生成 yt-dlp 的 format 选择表达式。

    优先选 mp4 视频 + m4a 音频（兼容性最好，QuickTime 可直接播放），
    没有对应组合时再回退到任意编码。
    """
    if max_height is None:
        return "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b"
    return (
        f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]"
        f"/bv*[height<={max_height}]+ba"
        f"/b[height<={max_height}]"
        f"/b"
    )


# 画质预设 -> format 表达式
QUALITY_PRESETS: dict[str, str] = {
    "best": _video_format(None),
    "2160p": _video_format(2160),
    "1440p": _video_format(1440),
    "1080p": _video_format(1080),
    "720p": _video_format(720),
    "480p": _video_format(480),
    "360p": _video_format(360),
}

# 仅音频时支持的输出格式
AUDIO_FORMATS = ("mp3", "m4a", "wav", "flac", "opus")

# 视频容器格式
VIDEO_CONTAINERS = ("mp4", "mkv", "webm")

# 默认字幕语言（按优先级）
DEFAULT_SUB_LANGS = ("zh-Hans", "zh-Hant", "zh", "en")

# 支持从浏览器读取 cookies 的浏览器
SUPPORTED_BROWSERS = (
    "chrome",
    "safari",
    "firefox",
    "edge",
    "brave",
    "chromium",
    "opera",
    "vivaldi",
)

# ffmpeg 兜底查找路径（本机已有的 ffmpeg，可按需增删）
EXTRA_FFMPEG_CANDIDATES = (
    # macOS
    Path.home() / "Desktop" / "www" / "ffmpeg" / "ffmpeg",
    Path("/opt/homebrew/bin/ffmpeg"),
    Path("/usr/local/bin/ffmpeg"),
    # Windows
    Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
    Path(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"),
    Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
)


def find_ffmpeg() -> str | None:
    """按优先级查找 ffmpeg：环境变量 FFMPEG_PATH > PATH > 兜底路径。"""
    env_path = os.environ.get("FFMPEG_PATH")
    if env_path:
        p = Path(env_path).expanduser()
        if p.exists():
            return str(p)
    which = shutil.which("ffmpeg")
    if which:
        return which
    for candidate in EXTRA_FFMPEG_CANDIDATES:
        if candidate.exists():
            return str(candidate)
    return None


# yt-dlp 求解 YouTube 的签名/n 挑战所需 JS 运行时（按优先级）
JS_RUNTIMES = ("deno", "node", "bun", "qjs")

# JS 运行时兜底查找位置（GUI 双击启动时 PATH 可能很短，必须显式找）
_EXTRA_JS_DIRS = (
    # macOS / Linux
    Path("/opt/homebrew/bin"),
    Path("/usr/local/bin"),
    Path.home() / ".deno" / "bin",
    Path.home() / ".volta" / "bin",
    Path.home() / ".bun" / "bin",
    # Windows
    Path(r"C:\Program Files\nodejs"),
    Path(r"C:\Program Files (x86)\nodejs"),
    Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "nodejs",
    Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Microsoft" / "WinGet" / "Links",
    Path(os.environ.get("APPDATA", str(Path.home()))) / "npm",
    Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".deno" / "bin",
)


def _is_bundled_runtime(path: str) -> bool:
    """排除其它软件内置的临时运行时（例如宿主的 sandbox_runtime），优先用系统安装的。"""
    low = path.replace("\\", "/").lower()
    return "sandbox_runtime" in low or "/doubao/" in low


def _runtime_candidates(folder: Path, runtime: str) -> list[Path]:
    if os.name == "nt":
        return [folder / f"{runtime}.exe", folder / runtime]
    return [folder / runtime]


def _iter_path_dirs():
    for raw in os.environ.get("PATH", "").split(os.pathsep):
        item = raw.strip().strip('"')
        if item:
            yield Path(item)


def find_js_runtime() -> tuple[str, str] | None:
    """查找可用的 JS 运行时，返回 (运行时名, 可执行文件路径)；找不到返回 None。

    优先级：环境变量 YTDL_JS_RUNTIME（可写 "deno:/path/to/deno" 或直接写路径）
    > PATH 中的 deno/node/bun/qjs（排除内置临时运行时）> 常见安装目录 / nvm 目录。
    """
    env_value = (os.environ.get("YTDL_JS_RUNTIME") or "").strip()
    if env_value:
        name, path = (env_value.split(":", 1) if ":" in env_value and not os.path.isabs(env_value) else ("", env_value))
        p = Path(path).expanduser()
        if p.is_file():
            inferred = name.strip().lower() or p.stem.lower()
            for rt in JS_RUNTIMES:
                if rt in inferred:
                    return rt, str(p)
    for rt in JS_RUNTIMES:
        which = shutil.which(rt)
        if which and not _is_bundled_runtime(which):
            return rt, which
    # PATH 里第一个同名程序可能是内置临时运行时，继续扫 PATH 里的其它目录
    for rt in JS_RUNTIMES:
        for folder in _iter_path_dirs():
            for candidate in _runtime_candidates(folder, rt):
                if candidate.is_file() and not _is_bundled_runtime(str(candidate)):
                    return rt, str(candidate)
    for rt in JS_RUNTIMES:
        for folder in _EXTRA_JS_DIRS:
            for candidate in _runtime_candidates(folder, rt):
                if candidate.is_file():
                    return rt, str(candidate)
    # 最后兜底：PATH 里的内置运行时（至少能用）
    for rt in JS_RUNTIMES:
        which = shutil.which(rt)
        if which:
            return rt, which
    # nvm 安装的 node（macOS/Linux）：~/.nvm/versions/node/<version>/bin/node
    nvm_root = Path.home() / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        for bin_dir in sorted(nvm_root.glob("*/bin"), reverse=True):
            for candidate in _runtime_candidates(bin_dir, "node"):
                if candidate.is_file():
                    return "node", str(candidate)
    return None