#!/bin/bash
# 双击启动 YouTube 下载器的图形界面（本地 Web 服务 + 自动打开浏览器）

cd "$(dirname "$0")" || exit 1

if [ ! -x ".venv/bin/python" ]; then
  echo "未找到虚拟环境 .venv，请先执行："
  echo "  /usr/local/bin/python3.13 -m venv .venv"
  echo "  .venv/bin/pip install -r requirements.txt"
  read -r -p "按回车退出..."
  exit 1
fi

exec .venv/bin/python gui.py "$@"