#!/usr/bin/env python3
"""把 data/latest.json 渲染成 site/index.html（数据内嵌，单文件仪表盘）。"""
import json, os

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
os.makedirs(SITE, exist_ok=True)

with open(os.path.join(ROOT, "data", "latest.json")) as f:
    data = json.load(f)

payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

with open(os.path.join(ROOT, "dashboard.html")) as f:
    HTML = f.read()

out = HTML.replace("__DATA__", payload)
with open(os.path.join(SITE, "index.html"), "w") as f:
    f.write(out)
print(os.path.join(SITE, "index.html"), len(out), "bytes")
