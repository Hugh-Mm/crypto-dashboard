#!/usr/bin/env python3
"""纸上交易提醒：在本仓库的一个 Issue 里 @仓库主人，GitHub 手机应用会弹推送。由 .github/workflows/alert.yml 运行。

几类事件：
  1) state/paper*.json 里新的操作记录（开仓、分数退出，以及更新时补查到的止损 / 2R）
  2) 两次更新之间：用 paper.replay 在副本上补查 5 分钟 K 线，提前发现止损 / 2R；不改账户文件
  3) 我的持仓：仓库主人用网页按钮提交的 Issue“同步我的持仓”，最新一条就是当前持仓；提醒止损、2R、保本、分数退出
  4) 每日单子：三合一账户这次更新有单才发一条，没单不发（2027-01-02 用户要求）
同一件事的编号相同（账户:仓位编号:动作），写在评论的隐藏注释里，发过的不再发。
"""
import copy, datetime as dt, json, math, os, re, sys, time, urllib.request

import paper

TITLE = "纸上交易提醒"
SYNC = "同步我的持仓"
PAPER = False            # 要不要推送五仓策略的纸上开仓、平仓；2026-12-31 用户要求关掉，改成 True 就恢复
TRIO = True              # 要不要推送“每日单子”；有单才发，改成 False 就关掉
TRIO_H = 6               # 出单超过几小时就不再发：下一张快出来了，照旧单子下反而更差
PAGE = "https://hugh-mm.github.io/crypto-dashboard/"
STALE_H = 10             # 正常每 8 小时更新一次，留 2 小时给推迟和重试
BOT = "github-actions[bot]"
RECENT_H = 24            # 只发最近 24 小时内的事件，避免停用一段时间后补发一大批
UA = {"User-Agent": "crypto-indicator-dashboard/1.0", "Accept": "application/json"}


def get(url, headers=None, data=None, method=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers={**UA, **(headers or {})}, method=method)
    for wait in (5, 15, 30, None):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:      # 对方临时故障时重试；只重试读取，避免重复发评论
            if data is not None or e.code < 500 or wait is None:
                raise
            time.sleep(wait)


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
    pnl = "" if l.get("pnl") is None else f"，盈亏 {'+' if l['pnl'] >= 0 else '−'}{usd(l['pnl'])}"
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


# ---------- 我的持仓 ----------
def usd(v):
    return f"${abs(v):.0f}" if abs(v) >= 100 else f"${abs(v):.2f}"


def half_of(qty, step):
    if not step:
        return qty / 2
    return min(qty, max(step, round(math.floor(qty / 2 / step + 1e-7) * step, 10)))


def parse_mine(text):
    """Issue 正文里的 JSON 数组；任何一笔格式不对就整份不用，免得按错误的数字提醒。返回 None 表示读不出来。"""
    m = re.search(r"```\w*\s*(\[.*?\])\s*```", text or "", re.S)
    try:
        rows = json.loads(m[1])
        out = []
        for p in rows[:30]:
            ok = re.fullmatch(r"[\w-]{4,40}", p["id"]) and re.fullmatch(r"[A-Z0-9]{1,15}", p["sym"]) and p["dir"] in (1, -1)
            v = [float(p[k]) for k in ("entry", "qty", "stop", "tp1", "be", "checked")]
            if not ok or not all(map(math.isfinite, v)) or v[0] <= 0 or v[1] <= 0:
                return None
            step = p.get("step")
            out.append({"id": p["id"], "sym": p["sym"], "dir": p["dir"], "half": bool(p.get("half")), "step": float(step) if isinstance(step, (int, float)) and 0 < step < 1e9 else None, **dict(zip(("entry", "qty", "stop", "tp1", "be", "checked"), v))})
        return out
    except Exception:
        return None


def stale_events(gen, now_ms):
    """数据超过 STALE_H 小时没更新就提醒一次；同一份旧数据只提醒一次。"""
    age = (now_ms / 1000 - dt.datetime.strptime(gen, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc).timestamp()) / 3600
    return [(f"stale:{gen.replace(' ', 'T')}", f"数据已经 {age:.0f} 小时没有更新，自动更新可能停了。评分、开仓信号和分数退出都是旧的，先不要按它开新仓；止损以交易所挂单为准")] if age > STALE_H else []


def trio_events(P, now_ms):
    """每日单子：P 是 latest.json 里的 paper_trio。这次有单才提醒，同一次更新只发一条；推送只显示开头，所以触发兜底的排最前面。"""
    if not TRIO or not P or not P.get("orders"):
        return []
    age = now_ms / 3_600_000 - dt.datetime.strptime(P["updated"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc).timestamp() / 3600
    if age > TRIO_H:
        return []
    one = lambda o: f"{o['act']} {o['sym']}" + ("（触发兜底，全部平掉）" if o.get("lost") else f" 到本金的 {abs(o['to']) * 100:.1f}%" if o["to"] else " 全部")
    L = sorted(P["orders"], key=lambda o: not o.get("lost"))
    return [(f"trio:{P['updated'].replace(' ', 'T')}", f"每日单子 {len(L)} 笔：{'、'.join(map(one, L))}。金额和数量看 {PAGE}#trio")]


def super_totals(d):
    """超级评分；有数据的条数不够超级账户的要求时不判断。"""
    least = next(a[4] for a in paper.ACCOUNTS if a[0] == "paper_super")
    return {x["sym"]: x["total"] for x in (d.get("super") or {}).get("rows", []) if x["n"] >= least}


def mine_events(items, sent, totals, get_bars, now_ms):
    """items：parse_mine 的结果；sent：{编号: 发出时间毫秒}；totals：{币: 超级评分}，和网页计算器用同一个分。只往回看 24 小时，每 10 分钟查一次足够衔接。"""
    out, cache = [], {}
    for p in items:
        key = lambda act: f"mine:{p['id']}:{act}"
        if key("止损") in sent or key("保本止损") in sent:
            continue
        d, half = p["dir"], p["half"]
        name, start = f"我的持仓：{p['sym']} {'多单' if d > 0 else '空单'}", max(p["checked"], now_ms - RECENT_H * 3_600_000)
        if key("2R") in sent:
            half, start = True, max(start, sent[key("2R")])
        first = half_of(p["qty"], p["step"])            # 到 2R 先平的数量，按币安的数量单位取整
        qty = p["qty"] - first if half else p["qty"]
        if p["sym"] not in cache:
            try:
                cache[p["sym"]] = get_bars(p["sym"], int(now_ms - RECENT_H * 3_600_000))[0]
            except Exception as e:
                print(f"{p['sym']} 没取到行情：{type(e).__name__} {e}", file=sys.stderr)
                cache[p["sym"]] = []
        closed = False
        for b in cache[p["sym"]]:
            if b["t"] < start or not b["done"]:
                continue
            stop = p["be"] if half else p["stop"]
            adv, fav = (b["l"], b["h"]) if d > 0 else (b["h"], b["l"])
            if d * (adv - stop) <= 0:                      # 同一根里两边都碰到按止损算，和纸上交易一致
                act, pnl = "保本止损" if half else "止损", d * (stop - p["entry"]) * qty
                out.append((key(act), f"{name}碰到{act}价 {fmt(stop)}" + ("，剩下的一半按规则保本平仓" if half else f"，按规则全部平仓，约{'亏' if pnl < 0 else '赚'} {usd(pnl)}")))
                closed = True
                break
            if not half and d * (fav - p["tp1"]) >= 0:
                qty = first
                out.append((key("2R"), f"{name}到 2R 止盈价 {fmt(p['tp1'])}，按规则平一半（{qty:.6g} {p['sym']}，约赚 {usd(abs(p['tp1'] - p['entry']) * qty)}），止损移到 {fmt(p['be'])}"))
                half, qty = True, p["qty"] - first
        t = totals.get(p["sym"])
        if not closed and t is not None and d * t <= paper.EXIT:
            out.append((key("分数退出"), f"{name}的超级分已到 {t:+d}，满足分数退出条件，按规则全部平仓"))
    return [e for e in out if e[0] not in sent]


def sent_times(comments):
    """{编号: 发出时间毫秒}，只认机器人的评论。"""
    ms = lambda c: int(dt.datetime.fromisoformat(c["created_at"].replace("Z", "+00:00")).timestamp() * 1000)
    return {k: ms(c) for c in comments for k in sent_keys([c])}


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
    # 只认仓库主人提交的；最新一条是当前持仓
    syncs = [i for i in get(f"{api}/issues?state=all&creator={owner}&per_page=50", h) if i["title"] == SYNC and i["user"]["login"] == owner]
    mine = parse_mine(syncs[0]["body"]) if syncs else []
    if not issue:
        issue = get(f"{api}/issues", h, {"title": TITLE, "body": "纸上账户的开仓、平仓提醒会发在这里。关掉提醒：在本页取消订阅，或停用 Actions 里的“纸上交易提醒”。内容是模拟盘，不构成投资建议。"}, "POST")
    num, comments, page = issue["number"], [], 1
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=60 if mine else 3)   # 持仓可能拿很久，要记得以前发过什么
    while True:
        c = get(f"{api}/issues/{num}/comments?per_page=100&page={page}&since={since.strftime('%Y-%m-%dT%H:%M:%SZ')}", h)
        comments += c
        if len(c) < 100:
            break
        page += 1
    root = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(root, "data", "latest.json")) as f:
        latest = json.load(f)
    states = [(k, n, s) for k, f, n, *_ in paper.ACCOUNTS if PAPER and k == paper.MAIN and (s := paper.load(os.path.join(root, "state", f)))]
    ev, src = events(states, bars, int(time.time() * 1000))
    if not issue["comments"] and not comments:
        held = sum(len(s["positions"]) for _, _, s in states)
        ev = [("test", f"测试提醒：手机收到这条就说明推送正常。现在盯着 {len(states)} 个账户共 {held} 笔仓位，行情来源：{'、'.join(sorted(src)) or '没取到'}")] + ev
    sent = sent_times(comments)
    if syncs and f"sync:{syncs[0]['number']}" not in sent:
        what = "、".join(f"{p['sym']} {'多' if p['dir'] > 0 else '空'}" for p in mine or [])
        ev.insert(0, (f"sync:{syncs[0]['number']}", "同步失败：持仓内容读不出来，请在网页上重新点一次同步" if mine is None else f"已同步你的 {len(mine)} 笔持仓：{what}，开始提醒" if mine else "已停止提醒你的持仓"))
    if mine:
        totals = super_totals(latest)
        ev += mine_events(mine, sent, totals, bars, int(time.time() * 1000))
    ev = trio_events(latest.get("paper_trio"), int(time.time() * 1000)) + ev + stale_events(latest["generated_utc"], int(time.time() * 1000))
    new = [e for e in ev if e[0] not in sent]
    if new:
        get(f"{api}/issues/{num}/comments", h, {"body": body(owner, new)}, "POST")
    for i in syncs:                                        # 处理完就关掉，页面保持干净；关闭后仍能读取
        if i["state"] == "open":
            get(f"{api}/issues/{i['number']}", h, {"state": "closed"}, "PATCH")
    print(f"issue #{num}，行情 {src or '无持仓或没取到'}，新提醒 {len(new)} 条")


if __name__ == "__main__":
    main()
