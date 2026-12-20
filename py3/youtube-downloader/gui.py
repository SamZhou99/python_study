#!/usr/bin/env python3
"""YouTube 下载器 · 图形界面启动入口。

启动本地 Web 服务并自动打开浏览器：
    .venv/bin/python gui.py                    # 默认 http://127.0.0.1:8765
    .venv/bin/python gui.py --port 9000        # 指定端口
    .venv/bin/python gui.py --no-browser       # 只启动服务，不打开浏览器

页面的静态资源在 ytdl/web_ui/，后端接口在 ytdl/web.py。
"""

from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

DEFAULT_PORT = 8765


def _port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def _pick_port(host: str, preferred: int) -> int:
    if _port_available(host, preferred):
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="YouTube 下载器图形界面（本地 Web 服务 + 浏览器）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"服务端口，默认 {DEFAULT_PORT}")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1（仅本机可访问）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)

    import uvicorn

    from ytdl.web import app

    port = _pick_port(args.host, args.port)
    url = f"http://{args.host}:{port}/"

    print("=" * 56)
    print("  YouTube 下载器 · 图形界面")
    print(f"  界面地址 : {url}")
    print("  关闭方式 : 在本窗口按 Ctrl + C，或直接关闭终端窗口")
    print("=" * 56, flush=True)

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        uvicorn.run(app, host=args.host, port=port, log_level="warning", access_log=False)
    except KeyboardInterrupt:
        print("\n已退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())