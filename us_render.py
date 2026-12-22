#!/usr/bin/env python3
"""data/us_latest.json + data/us_research.json + us_dashboard.html -> docs/us/index.html（单文件网页）。"""
import json, os

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "docs", "us", "index.html")


def js(name):
    with open(os.path.join(ROOT, "data", name)) as f:
        return json.dumps(json.load(f), ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


if __name__ == "__main__":
    with open(os.path.join(ROOT, "us_dashboard.html")) as f:
        html = f.read()
    for k, n in (("__DATA__", "us_latest.json"), ("__RESEARCH__", "us_research.json")):
        assert html.count(k) == 1
        html = html.replace(k, js(n))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        f.write(html)
    print(OUT, len(html.encode()), "bytes")
