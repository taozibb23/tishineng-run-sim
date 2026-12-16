#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if ! python3 -c "import httpx, loguru, sqlalchemy, aiosqlite, Crypto, rsa, geopy, PIL" >/dev/null 2>&1; then
  echo "缺少 Python 依赖，先运行："
  echo "  python3 -m pip install -r TiShiNengRunning/requirements.txt"
  exit 1
fi

exec python3 TiShiNengRunning/main.py
