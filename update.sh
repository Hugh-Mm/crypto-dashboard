#!/usr/bin/env bash
# 每日更新：采集 -> 打分 -> 生成网页 -> 提交回仓库
set -euo pipefail
cd "$(dirname "$0")"
git pull -q --rebase origin main || true
python3 collect.py
python3 render.py
git add -A data state site docs
if ! git diff --cached --quiet; then
  git -c user.name="crypto-dashboard bot" -c user.email="noreply@anthropic.com" \
    commit -q -m "Daily update $(date -u +%Y-%m-%d)"
  git pull -q --rebase origin main   # 采集要几分钟，期间可能有别的提交
  git push -q origin main
fi
echo "OK $(date -u '+%Y-%m-%d %H:%M') UTC"
