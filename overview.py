"""总览页数据：各板块方向、和上次更新相比的变化、重点关注的币、接下来的事件。

不合成总分：各板块有重叠（例如大户既在评分矩阵里也单独成页），相加会重复计算，所以只数偏多 / 偏空的板块个数。
"""
import datetime as dt
import paper

WORD = {1: "偏多", 0: "中性", -1: "偏空"}
sgn = lambda v: f"+{v}" if v > 0 else f"−{-v}" if v < 0 else "0"
def tally(items):
    """多空条数，例如“空 4、多 1”；都没有时写“无信号”。"""
    b, s = sum(v > 0 for v in items.values() if v is not None), sum(v < 0 for v in items.values() if v is not None)
    return "、".join(f"{n} {k}" for n, k in (("空", s), ("多", b)) if k) or "无信号"


SIDE = lambda v: "多" if v > 0 else "空" if v < 0 else "无"
dir_of = lambda v, th=3: 1 if v >= th else -1 if v <= -th else 0


def usd(v):
    v = abs(v)
    return f"${v / 1e8:.1f} 亿" if v >= 1e8 else f"${v / 1e4:.0f} 万"


def _count(ds):
    """10 个币里一半以上同方向、且多于反方向，才给板块方向。"""
    b, s = sum(d > 0 for d in ds), sum(d < 0 for d in ds)
    return (1 if b * 2 >= len(ds) and b > s else -1 if s * 2 >= len(ds) and s > b else 0), b, len(ds) - b - s, s


def _parts(b, w, s, mid):
    return "，".join(f"{n} 个{t}" for n, t in ((s, "偏空"), (w, mid), (b, "偏多")) if n)


def boards(d):
    core = [c for c in d["coins"] if c["tier"] != "watch"]
    m, out = d["market"], []
    add = lambda k, name, di, text: out.append({"key": k, "name": name, "dir": di, "verdict": WORD[di] if di is not None else "没有数据", "text": text})
    di, *n = _count([dir_of(c["score"]["total"]) for c in core])
    add("matrix", "评分矩阵", di, f"核心 {len(core)} 币 " + _parts(*n, "观望"))
    lv = [c["levels"]["view"]["dir"] for c in core if (c.get("levels") or {}).get("view")]
    if lv:
        di, *n = _count(lv)
        add("levels", "支撑压力", di, f"核心 {len(lv)} 币 " + _parts(*n, "中性"))
    else:
        add("levels", "支撑压力", None, "本次没有算出")
    for k, name, src in (("options", "期权", m.get("options") or {}), ("cftc", "机构持仓", m.get("cftc") or {})):
        x = {c: (src.get(c) or {}).get("score") for c in ("BTC", "ETH")}
        x = {c: v for c, v in x.items() if v and v.get("total") is not None}
        ds = [1 if v["verdict"] == "偏多" else -1 if v["verdict"] == "偏空" else 0 for v in x.values()]
        t = sum(ds)
        add(k, name, (t > 0) - (t < 0) if x else None, "，".join(f"{c} {v['verdict']}（{tally(v['items'])}）" for c, v in x.items()) or "本次没有取到")
    w = m.get("hl_whales") or {}
    sh = []
    for k, name in (("allTime", "累计榜"), ("month", "本月榜")):
        x = w.get(k) or {}
        tot = (x.get("long_total") or 0) + (x.get("short_total") or 0)
        if tot:
            sh.append((name, x["long_total"] / tot, x))
    if sh:
        di = 1 if all(r >= 0.65 for _, r, _ in sh) else -1 if all(r <= 0.35 for _, r, _ in sh) else 0
        add("whales", "链上大户", di, "；".join(f"{n}空头 {usd(x['short_total'])}，多头 {usd(x['long_total'])}" for n, _, x in sh))
    else:
        add("whales", "链上大户", None, "本次没有取到")
    v, f = m.get("macro_view") or {}, (m.get("fed") or {}).get("view") or {}
    if v.get("n"):
        g = [f"{x['name'].split()[0]}{x['verdict']}" for x in (m.get("commodities") or {}).values() if x]
        add("market", "市场与宏观", v["dir"], tally(v["items"]) + (f"，美联储{f['verdict']}" if f.get("n") else "") + ("，" + "，".join(g) if g else ""))
    else:
        add("market", "市场与宏观", None, "本次没有取到")
    return out


def headline(bs):
    n = {k: sum(b["dir"] == k for b in bs) for k in (-1, 0, 1)}
    t = [f"{n[k]} 个{WORD[k]}" for k in (-1, 0, 1) if n[k]] + [f"没有{WORD[k]}" for k in (-1, 1) if not n[k]]
    return {"text": "，".join(t), "bear": n[-1], "flat": n[0], "bull": n[1]}


def changes(prev, d, now_boards):
    """只列有变化的。每条 {tab, dir, title, text}；dir 为变化的方向。"""
    out = []
    add = lambda tab, di, title, text="": out.append({"tab": tab, "dir": di, "title": title, "text": text})
    for e in d.get("events") or []:
        add("rules", 0, "名单调整", e)
    if not prev:
        return out
    try:
        old = {b["key"]: b for b in boards(prev)}
    except Exception:
        old = {}
    for b in now_boards:
        o = old.get(b["key"])
        if o and o["dir"] is not None and b["dir"] is not None and o["dir"] != b["dir"]:
            add(b["key"], b["dir"] - o["dir"], f"{b['name']}板块：{o['verdict']} → {b['verdict']}", b["text"])
    P = {c["sym"]: c for c in prev["coins"]}
    names = {"trend": "趋势", "ma": "均线", "week": "周线", "rsi": "RSI", "cvd": "CVD", "oi": "持仓量", "funding": "费率", "ls": "多空比", "whale": "大户"}
    label = {1: "偏多", 0: "观望", -1: "偏空"}
    for c in d["coins"]:
        p = P.get(c["sym"])
        if c["tier"] == "watch" or not p:
            continue
        a, b = p["score"]["total"], c["score"]["total"]
        if dir_of(a) != dir_of(b) or abs(a - b) >= 2:
            ia, ib = p["score"]["items"], c["score"]["items"]
            diff = [f"{names[k]} {SIDE(ia[k])} → {SIDE(v)}" for k, v in ib.items() if k in ia and ia[k] != v]
            t = f"：{label[dir_of(a)]} → {label[dir_of(b)]}" if dir_of(a) != dir_of(b) else "：多空变化较大"
            add("matrix", (b > a) - (b < a), c["sym"] + t, f"{tally(ia)} → {tally(ib)}" + ("（" + "，".join(diff) + "）" if diff else ""))
        va, vb = (p.get("levels") or {}).get("view"), (c.get("levels") or {}).get("view")
        if vb and vb["items"].get("brk") and (not va or va["items"].get("brk") != vb["items"]["brk"]):
            add("levels", vb["items"]["brk"], c["sym"] + ("突破压力" if vb["items"]["brk"] > 0 else "跌破支撑"), vb["why"]["brk"])
        elif va and vb and va["dir"] != vb["dir"]:
            add("levels", vb["dir"] - va["dir"], f"{c['sym']} 支撑压力：{va['verdict']} → {vb['verdict']}", f"{tally(va['items'])} → {tally(vb['items'])}")
    ma, mb = prev["market"], d["market"]
    fa, fb = ((x.get("fed") or {}) for x in (ma, mb))
    va, vb = fa.get("view") or {}, fb.get("view") or {}
    if va.get("n") and vb.get("n") and va["dir"] != vb["dir"]:
        add("market", vb["dir"] - va["dir"], f"美联储情绪：{va['verdict']} → {vb['verdict']}")
    oa, ob = ((x.get("odds") or {}).get("meetings") or [None] for x in (fa, fb))
    if oa[0] and ob[0] and oa[0]["date"] == ob[0]["date"] and abs(oa[0]["hike"] - ob[0]["hike"]) >= 5:
        add("market", -1 if ob[0]["hike"] > oa[0]["hike"] else 1, "下次会议加息概率变化", f"{oa[0]['hike']:.0f}% → {ob[0]['hike']:.0f}%")
    for k, x in (mb.get("commodities") or {}).items():
        y = (ma.get("commodities") or {}).get(k)
        if x and y and x["dir"] != y["dir"]:
            add("market", x["dir"] - y["dir"], f"{x['name']}：{y['verdict']} → {x['verdict']}")
    for key, _, acct, *_ in paper.ACCOUNTS:
        if key != paper.MAIN:                      # 其他账户只作参考，不列进变化
            continue
        pa, pb = prev.get(key), d.get(key)
        if not pb:
            continue
        # 和上次的记录比，不按时间比：止损记的是 5 分钟 K 线的开始时间，可能早于上次更新
        new = [l for l in pb["log"] if l not in pa["log"]] if pa else [l for l in pb["log"] if l["t"] > prev["generated_utc"]]
        for word in ("开多", "开空", "反弹补满"):          # 开仓、补仓按账户合并成一条，平仓逐笔列
            x = [l for l in new if l["act"] == word]
            if x:
                add("paper", 0, f"{acct}：{word} {len(x)} 笔", "，".join(f"{l['sym']} {l['price']:.5g}" for l in x[::-1]))
        for l in new:
            if l["pnl"] is not None:
                add("paper", (l["pnl"] > 0) - (l["pnl"] < 0), f"{acct}：{l['sym']} {l['act']}", f"价格 {l['price']:.6g}，盈亏 {'+' if l['pnl'] >= 0 else '−'}${abs(l['pnl']):.2f}")
    return out


def focus(d):
    """最多 3 个不同的币：信号最强、信号打架、最靠近关键价位、离开仓门槛差 1 分，按这个顺序选。"""
    core = [c for c in d["coins"] if c["tier"] != "watch"]
    view = lambda c: (c.get("levels") or {}).get("view")
    out, used = [], set()
    def put(c, di, tag, text):
        if c["sym"] not in used and len(out) < 3:
            used.add(c["sym"])
            out.append({"sym": c["sym"], "dir": di, "tag": tag, "text": text, "total": c["score"]["total"]})
    held = {p["sym"] for p in ((d.get(paper.MAIN) or {}).get("positions") or [])}
    # 以超级评分为准（开仓门槛 ±5）；没有超级评分时退回矩阵
    sup = {r["sym"]: r for r in ((d.get("super") or {}).get("rows") or [])}
    name, need = ("超级", 5) if sup else ("矩阵", 4)
    S = lambda c: (sup[c["sym"]]["total"], sup[c["sym"]]["items"]) if c["sym"] in sup else (c["score"]["total"], c["score"]["items"])
    best = max(core, key=lambda c: (abs(S(c)[0]), abs(view(c)["total"]) if view(c) else 0))
    t, v = S(best)[0], view(best)
    if abs(t) >= need - 1:
        same = v and v["dir"] == dir_of(t)
        put(best, dir_of(t), "信号最强", f"{name} {tally(S(best)[1])}" + (f"；支撑压力 {tally(v['items'])}" + ("，方向一致" if same else "，没有同时确认") if v else ""))
    for c in sorted(core, key=lambda c: -abs(c["score"]["total"])):
        v = view(c)
        if v and v["dir"] and v["dir"] == -dir_of(c["score"]["total"]):
            put(c, 0, "信号打架", f"矩阵{WORD[dir_of(c['score']['total'])]}（{tally(c['score']['items'])}），支撑压力{v['verdict']}（{tally(v['items'])}），先等方向明确")
            break
    near = []
    for c in core:
        L = c.get("levels") or {}
        for side, zn, di in (("support", "支撑", 1), ("resistance", "压力", -1)):
            z = (L.get(side) or [None])[0]
            if z and z["label"] != "弱" and L.get("atr1d"):
                g = (L["price"] - z["hi"] if di > 0 else z["lo"] - L["price"]) / L["atr1d"]
                near.append((max(g, 0), -z["strength"], c["sym"], c, z, zn, di))
    for g, _, _, c, z, zn, di in sorted(near, key=lambda x: x[:3]):
        if g <= 0.25 and c["sym"] not in used:
            put(c, di, f"靠近{zn}", f"离{z['label']}{zn}区 {z['lo']:.5g}–{z['hi']:.5g} 只有 {g:.2f} ATR，{'守住看反弹，跌破转弱' if di > 0 else '过不去容易回落，站上转强'}")
            break
    for c in sorted(core, key=lambda c: -abs((view(c) or {"total": 0})["total"])):
        if abs(S(c)[0]) == need - 1 and c["sym"] not in held:
            put(c, dir_of(S(c)[0]), "接近开仓", f"{name} {tally(S(c)[1])}，再差 1 分到开仓门槛 ±{need}" + (f"；支撑压力 {tally(view(c)['items'])}" if view(c) else ""))
    return out


def events(d, now):
    """未来 45 天内能确定时间的事件；time 为 UTC，None 表示只有日期。"""
    out = []
    add = lambda when, title, text, tab, timed=True: out.append({"utc": when.strftime("%Y-%m-%d %H:%M"), "timed": timed, "title": title, "text": text, "tab": tab})
    m = d["market"]
    ex = {}
    for c in ("BTC", "ETH"):
        for x in ((m.get("options") or {}).get(c) or {}).get("calendar") or []:
            if x.get("big") or x.get("monthly"):
                ex.setdefault(x["exp"], []).append((c, x))
    for e in sorted(ex)[:2]:
        add(dt.datetime.fromisoformat(e + "T08:00"), "期权大额到期", "，".join(f"{c} {usd(x['usd'])}（占持仓 {x['share'] * 100:.0f}%，最大痛点 {x['max_pain']:.6g}）" for c, x in ex[e]), "options")
    mon = (now + dt.timedelta(days=7 - now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    add(mon, "周线收盘", "周线突破项更新，同时检查核心名单要不要调整", "matrix")
    o = ((m.get("fed") or {}).get("odds") or {}).get("meetings")
    if o:
        w = dt.datetime.strptime(o[0]["utc"], "%Y-%m-%d %H:%M") + dt.timedelta(minutes=1)
        add(w, "美联储利率决议", f"市场定价：加息 {o[0]['hike']:.0f}%，不变 {o[0]['hold']:.0f}%，降息 {o[0]['cut']:.0f}%", "market")
    t = d.get("tracking") or {}
    if t.get("first_eval_date") and not t.get("evaluated"):
        add(dt.datetime.fromisoformat(t["first_eval_date"] + "T00:00"), "支撑压力命中率首批结果", "第一批区域满 7 天，开始统计守住和被突破的比例", "rules", False)
    lim = now.replace(tzinfo=None)
    return [e for e in sorted(out, key=lambda e: e["utc"]) if lim <= dt.datetime.strptime(e["utc"], "%Y-%m-%d %H:%M") <= lim + dt.timedelta(days=45)][:6]


def build(prev, d, now):
    b = boards(d)
    return {"boards": b, "headline": headline(b), "changes": changes(prev, d, b), "prev_utc": prev["generated_utc"] if prev else None,
            "focus": focus(d), "events": events(d, now)}
