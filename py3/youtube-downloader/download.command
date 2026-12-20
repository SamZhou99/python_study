#!/bin/bash
# 双击运行的交互式下载入口（macOS 终端）。
# 也可以带参数使用：./download.command -q 1080p "https://www.youtube.com/watch?v=xxxx"

cd "$(dirname "$0")" || exit 1

PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "未找到虚拟环境 .venv，请先执行："
  echo "  /usr/local/bin/python3.13 -m venv .venv"
  echo "  .venv/bin/pip install -r requirements.txt"
  read -r -p "按回车退出..."
  exit 1
fi

# 有参数时直接透传给 main.py
if [ $# -gt 0 ]; then
  "$PY" main.py "$@"
  exit $?
fi

echo "=========================================="
echo "        YouTube 视频下载 (yt-dlp)"
echo "=========================================="
read -r -p "粘贴 YouTube 链接（多个用空格分隔）: " URLS
if [ -z "$URLS" ]; then
  echo "未输入链接，退出。"
  exit 0
fi

read -r -p "画质 [best/2160p/1440p/1080p/720p/480p/360p]（回车默认 best）: " Q
read -r -p "只要音频？输入 mp3/m4a/wav/flac，不要则直接回车: " A
read -r -p "只要字幕？输入 y 下载默认字幕，不要则直接回车: " S
read -r -p "代理地址（如 http://127.0.0.1:7890，不用则回车）: " P

ARGS=()
[ -n "$Q" ] && ARGS+=(-q "$Q")
[ -n "$A" ] && ARGS+=(-x --audio-format "$A")
[ "$S" = "y" ] && ARGS+=(--subs)
[ -n "$P" ] && ARGS+=(--proxy "$P")

read -r -a URL_ARR <<< "$URLS"
"$PY" main.py "${ARGS[@]}" "${URL_ARR[@]}"
echo
read -r -p "下载结束，按回车关闭窗口..."