#!/usr/bin/env bash
# 北南片片区隔离场景在线冒烟：坏账隔离 / 回填退回与保留 / 换档重划。
# 用法：先启动服务（docker compose up --build 或 python3 run.py），再执行
#   scripts/smoke_regions.sh [BASE_URL]
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE_URL="${1:-${BASE_URL:-http://127.0.0.1:8000}}"

echo "== 健康检查 =="
curl -fsS "${BASE_URL}/api/health" && echo

echo "== 北南片：坏账隔离 + 回填 + 换档（$(python3 --version 2>&1) 仅用标准库） =="
python3 "${DIR}/scripts/smoke_regions.py" "${BASE_URL}"
