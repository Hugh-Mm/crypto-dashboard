#!/usr/bin/env bash
# 每日更新：采集 -> 打分 -> 生成网页 -> 提交回仓库
set -euo pipefail
cd "$(dirname "$0")"
git pull -q --rebase origin main || true
python3 collect.py
python3 render.py
# 美股策略网站：失败时保留上次的数据，不影响加密货币面板
(timeout 300 python3 us_collect.py && python3 us_render.py) || echo "美股数据更新失败，保留上次的网页"
git add -A data state site docs
if ! git diff --cached --quiet; then
  git -c user.name="crypto-dashboard bot" -c user.email="noreply@anthropic.com" \
    commit -q -m "Daily update $(date -u +%Y-%m-%d)"
  git push -q origin main
fi
echo "OK $(date -u '+%Y-%m-%d %H:%M') UTC"
