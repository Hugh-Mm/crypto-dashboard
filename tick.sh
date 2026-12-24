#!/usr/bin/env bash
# 定时任务用：触发 GitHub 更新、等它完成、拉取，再打印汇报要点（report.py）。数据 45 分钟内更新过就不重复触发
set -uo pipefail
cd "$(dirname "$0")"
R=repos/Hugh-Mm/crypto-dashboard/actions/workflows/update.yml
git pull -q --rebase origin main
gen() { python3 -c "import json;print(json.load(open('data/latest.json'))['generated_utc'])"; }
age() { python3 -c "import datetime as d,sys;print(int((d.datetime.now(d.timezone.utc)-d.datetime.strptime(sys.argv[1],'%Y-%m-%d %H:%M').replace(tzinfo=d.timezone.utc)).total_seconds()//60))" "$(gen)"; }
busy() { [ "$(gh api "$R/runs?per_page=5" --jq '[.workflow_runs[]|select(.status!="completed")]|length')" != 0 ]; }   # 已经有更新在排队或运行
if [ "$(age)" -ge 45 ]; then
  busy || gh api -X POST "$R/dispatches" -f ref=main || echo "触发失败"
  for _ in $(seq 32); do sleep 15; git pull -q --rebase origin main; [ "$(age)" -lt 45 ] && break; done
fi
if [ "$(age)" -ge 45 ]; then
  if busy; then echo "还在运行：每天 08:05 那次要约 10 分钟（CoinGecko 限速）。再运行一次 ./tick.sh，它会接着等，不会重复触发"; exit 2; fi
  echo "未更新：GitHub 没跑成，确认没有正在运行的更新后，本地运行 ./update.sh，再运行 python3 report.py"
  gh api "$R/runs?per_page=2" --jq '.workflow_runs[]|[.event,.status,.conclusion,.created_at]|@tsv'
  exit 1
fi
python3 report.py "${1:-}"
