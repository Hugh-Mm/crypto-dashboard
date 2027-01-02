#!/usr/bin/env python3
"""把 data/latest.json 渲染成 site/index.html（数据内嵌，单文件仪表盘）。"""
import json, os
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
os.makedirs(SITE, exist_ok=True)

with open(os.path.join(ROOT, "data", "latest.json")) as f:
    data = json.load(f)
bars = os.path.join(ROOT, "data", "bars.json")
if os.path.exists(bars):
    with open(bars) as f:
        data["bars"] = json.load(f)

# 币种 LOGO：只嵌入页面里出现的币（logos.json 取自开源的 web3icons，MIT；没有的币页面显示首字母）
with open(os.path.join(ROOT, "logos.json")) as f:
    LOGOS = json.load(f)
data["logos"] = sorted(({c["sym"] for c in data["coins"]} | {r["sym"] for r in data["ranking"][:20]} | {x["sym"] for x in (data.get("paper_hedge") or {}).get("signals", [])} | set((data.get("paper_trio") or {}).get("parts", {}))) & set(LOGOS))
css = "".join(f'.c-{s}{{background-image:url("data:image/svg+xml,{quote(LOGOS[s], safe=" =:/,;()")}")}}\n' for s in data["logos"])

payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

with open(os.path.join(ROOT, "dashboard.html")) as f:
    HTML = f.read()

out = HTML.replace("/*LOGOS*/", css).replace("__DATA__", payload)
with open(os.path.join(SITE, "index.html"), "w") as f:
    f.write(out)
# GitHub Pages 从 docs/ 发布
DOCS = os.path.join(ROOT, "docs")
os.makedirs(DOCS, exist_ok=True)
with open(os.path.join(DOCS, "index.html"), "w") as f:
    f.write(out)
open(os.path.join(DOCS, ".nojekyll"), "w").close()
print(os.path.join(SITE, "index.html"), len(out), "bytes")
