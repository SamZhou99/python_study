"""YouTube 视频下载工具（基于 yt-dlp）。"""

__version__ = "1.0.0"

from .downloader import DownloadOptions, DownloadResult, YouTubeDownloader

__all__ = ["__version__", "DownloadOptions", "DownloadResult", "YouTubeDownloader"]