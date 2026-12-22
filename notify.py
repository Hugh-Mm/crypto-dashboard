#!/usr/bin/env python3
"""纸上交易提醒：在本仓库的一个 Issue 里 @仓库主人，GitHub 手机应用会弹推送。由 .github/workflows/alert.yml 运行。

两类事件：
  1) state/paper*.json 里新的操作记录（开仓、分数退出，以及更新时补查到的止损 / 2R）
  2) 两次更新之间：用 paper.replay 在副本上补查 5 分钟 K 线，提前发现止损 / 2R；不改账户文件
同一件事的编号相同（账户:仓位编号:动作），写在评论的隐藏注释里，发过的不再发。
"""
import copy, datetime as dt, json, os, re, sys, time, urllib.request

import paper

TITLE = "纸上交易提醒"
BOT = "github-actions[bot]"
RECENT_H = 24            # 只发最近 24 小时内的事件，避免停用一段时间后补发一大批
UA = {"User-Agent": "crypto-indicator-dashboard/1.0", "Accept": "application/json"}


def get(url, headers=None, data=None, method=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers={**UA, **(headers or {})}, method=method)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


# ---------- 行情：OKX 优先，取不到换 Gate ----------
def okx(path):
    d = get("https://www.okx.com" + path)
    if d.get("code") != "0":
        raise RuntimeError(d.get("msg") or "okx")
    return d["data"]


def gate_bars(sym, since):
    now = time.time()
    rows = get(f"https://api.gateio.ws/api/v4/futures/usdt/candlesticks?contract={sym}_USDT&interval=5m&from={int(since / 1000)}&to={int(now)}")
    return [{"t": int(r["t"]) * 1000, "o": float(r["o"]), "h": float(r["h"]), "l": float(r["l"]), "c": float(r["c"]), "done": int(r["t"]) + 300 <= now} for r in rows]


def bars(sym, since):
    try:
        return paper.okx_bars(okx, sym, since), "OKX"
    except Exception as e:
        print(f"{sym} OKX: {type(e).__name__} {e}", file=sys.stderr)
    return gate_bars(sym, since), "Gate"


# ---------- 事件 ----------
def fmt(v):
    return f"{v:,.0f}" if v >= 1000 else f"{v:.2f}" if v >= 1 else f"{v:.4g}"


def line(name, l):
    pnl = "" if l.get("pnl") is None else f"，盈亏 {'+' if l['pnl'] >= 0 else '−'}${abs(l['pnl']):.0f}"
    return f"{name}：{l['sym']} {l['act']}，价格 {fmt(l['price'])}{pnl}" + (f"（{l['note']}）" if l.get("note") else "")


def events(states, get_bars, now_ms):
    """states：[(键, 名称, 状态)]。返回 [(编号, 文字)]，以及用到的行情来源。"""
    out, src, cache = [], set(), {}
    recent = paper.iso(now_ms - RECENT_H * 3_600_000)
    for key, name, st in states:
        logs = [l for l in st["log"] if l.get("pid") and l["t"] >= recent]
        s2 = copy.deepcopy(st)
        for sym, p in list(s2["positions"].items()):
            if sym not in cache:
                since = min(s["positions"][sym]["checked"] for _, _, s in states if sym in s["positions"])
                try:
                    cache[sym], used = get_bars(sym, since)
                    src.add(used)
                except Exception as e:
                    print(f"{sym} 没取到行情：{type(e).__name__} {e}", file=sys.stderr)
                    cache[sym] = None
            if cache[sym]:
                n = len(s2["log"])
                paper.replay(s2, p, cache[sym], [])
                logs += s2["log"][n:]
        out += [(f"{key}:{l['pid']}:{l['act']}", line(name, l)) for l in logs]
    seen, uniq = set(), []
    for k, t in out:
        if k not in seen:
            seen.add(k)
            uniq.append((k, t))
    return uniq, src


def sent_keys(comments):
    """只认机器人自己发的评论，别人的评论不算。"""
    return {k for c in comments if c["user"]["login"] == BOT for m in re.findall(r"<!-- keys (.*?) -->", c["body"] or "") for k in m.split(" ")}


def body(owner, items):
    """推送只显示开头，所以把 @ 和第一件事放在最前面。"""
    return f"@{owner} " + "\n".join(t for _, t in items) + "\n<!-- keys " + " ".join(k for k, _ in items) + " -->"


# ---------- GitHub ----------
def main():
    repo, owner = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_REPOSITORY_OWNER"]
    api, h = f"https://api.github.com/repos/{repo}", {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json"}
    issue = next((i for i in get(f"{api}/issues?state=all&sort=created&direction=asc&per_page=100", h) if i["title"] == TITLE and i["user"]["login"] == BOT), None)
    if not issue:
        issue = get(f"{api}/issues", h, {"title": TITLE, "body": "三个纸上账户的开仓、平仓提醒会发在这里。关掉提醒：在本页取消订阅，或停用 Actions 里的“纸上交易提醒”。内容是模拟盘，不构成投资建议。"}, "POST")
    num, comments, page = issue["number"], [], 1
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)
    while True:
        c = get(f"{api}/issues/{num}/comments?per_page=100&page={page}&since={since.strftime('%Y-%m-%dT%H:%M:%SZ')}", h)
        comments += c
        if len(c) < 100:
            break
        page += 1
    root = os.path.dirname(os.path.abspath(__file__))
    states = [(k, n, s) for k, f, n, *_ in paper.ACCOUNTS if (s := paper.load(os.path.join(root, "state", f)))]
    ev, src = events(states, bars, int(time.time() * 1000))
    if not issue["comments"] and not comments:
        held = sum(len(s["positions"]) for _, _, s in states)
        ev = [("test", f"测试提醒：手机收到这条就说明推送正常。现在盯着 {len(states)} 个账户共 {held} 笔仓位，行情来源：{'、'.join(sorted(src)) or '没取到'}")] + ev
    new = [e for e in ev if e[0] not in sent_keys(comments)]
    if new:
        get(f"{api}/issues/{num}/comments", h, {"body": body(owner, new)}, "POST")
    print(f"issue #{num}，行情 {src or '无持仓或没取到'}，新提醒 {len(new)} 条")


if __name__ == "__main__":
    main()
