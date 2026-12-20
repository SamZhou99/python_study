#!/usr/bin/env python3
"""YouTube 视频下载工具入口。

用法：
    python main.py <URL> [选项]
    python main.py --help
    python main.py --check
"""

import sys
from pathlib import Path

# 确保无论从哪个目录执行，都能找到 ytdl 包
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ytdl.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())