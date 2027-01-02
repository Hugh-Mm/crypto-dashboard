"""数王策略的三个测试账户（2027-01-02 用户要求上线），都是 $20,000，和数王策略同一起跑线。信号、开仓、平仓的规则都不变，只改下多重、和谁搭配：

  数王 1.5 倍（paper_king15）               目标仓位、单个币上限、兜底线都乘 1.5
  数王 90% + 组合加码 10%（paper_mix10）     一个账户分两份钱，各按自己那份的规则下单，互不影响；每 30 天按当时的总额重新分一次
  数王 80% + 组合加码 20%（paper_mix20）     同上，只是分法不同

数王部分照用 trio.step 这次算好的目标，不另外取数；组合加码部分就是 paper.run 配上 paper_c5 的参数。都不推送手机提醒，不影响其他账户。依据见 README“数王的三个测试账户”。
"""
import paper, trio, why

# (页面数据的键, 状态文件, 名称, 数王放大几倍, 组合加码占多少)
ACCOUNTS = [("paper_king15", "paper_king15.json", "数王 1.5 倍", 1.5, 0.0),
            ("paper_mix10", "paper_mix10.json", "数王 90% + 组合加码 10%", 1.0, 0.1),
            ("paper_mix20", "paper_mix20.json", "数王 80% + 组合加码 20%", 1.0, 0.2)]
C5 = "paper_c5"                                # 组合加码：信号、参数都取自这个账户
EVERY = 30                                     # 每几天重新分一次钱
KEEP, SHOW = 50, 30                            # 平仓记录里最近多少笔留详细说明；页面上列几笔
ITEMS = dict(zip(paper.COMBO, ("均线", "持仓量", "资金费率", "散户多空比")))

usd = lambda x: f"${abs(x):,.0f}" if abs(x) >= 1000 else f"${abs(x):,.2f}"
sgn = lambda x: f"{x:+d}".replace("-", "−") if x else "0"


# ---------- 规则 ----------
def king(st, goal, m, now, get_bars, get_funding, look=None, log=print):
    """数王那部分：目标和兜底线都乘 m；单个币的上限已经算在目标里，跟着变。goal：trio.step 算好的 1 倍目标，没算全时为 None。look：写原因用的 (强弱差数据, 多空比, 五仓账户)。"""
    old, goal = why.before(st), None if goal is None else {s: w * m for s, w in goal.items()}
    st, v = trio.run(st, goal, now, get_bars, get_funding, loss=trio.LOSS * m)
    v["goal"] = goal
    v["rules"].update(cap=trio.CAP * m, scale=m)
    if goal is None:
        v["warn"].insert(0, "数王的目标没算全，这次只执行兜底，别的仓位不动")
    if look:
        try:
            why.attach(st, v, *look, now, old, m, KEEP)
        except Exception as e:
            log(f"  [skip] 数王测试账户的开平仓说明: {type(e).__name__}: {str(e)[:120]}")
    v["closed"] = v["closed"][:SHOW]
    return st, v


def split(st, share, now, run):
    """一个账户分两份钱。run：{"king" / "c5": 旧子状态 -> (新子状态, 页面数据)}，两份各按自己的权益下单、各记各的账。
    分完满 EVERY 天后的第一次更新，按当时的总额重新分：只挪余额，不动仓位，下次更新两边就按新的金额下单。"""
    base = paper.START_EQUITY
    st = st or {"started": paper.iso(now), "start_equity": base, "peak": base, "max_dd": 0.0, "curve": [], "cut": now, "moved": 0.0, "cuts": [],
                "king": paper.new_state(now, base * (1 - share)), "c5": paper.new_state(now, base * share)}
    V = {}
    for k in ("king", "c5"):
        st[k], V[k] = run[k](st[k])
        st[k]["curve"] = []                                 # 曲线、回撤只在合起来的层面记
    e = {k: paper._equity(st[k]) for k in V}
    eq = sum(e.values())
    if now // trio.DAY - st["cut"] // trio.DAY >= EVERY and eq > 0:
        x = eq * share - e["c5"]                            # 正数：从数王那份挪给组合加码
        st["c5"]["balance"] += x
        st["king"]["balance"] -= x
        st["moved"] += x
        st["cut"] = now
        st["cuts"].append({"t": paper.iso(now), "king": round(e["king"], 2), "c5": round(e["c5"], 2), "move": round(x, 2)})
        e = {"king": e["king"] - x, "c5": e["c5"] + x}
    st["peak"] = max(st["peak"], eq)
    st["max_dd"] = max(st["max_dd"], 1 - eq / st["peak"])
    st["curve"].append({"t": paper.iso(now), "equity": round(eq, 2), "balance": round(sum(st[k]["balance"] for k in V), 2)})
    st["updated"] = paper.iso(now)
    return st, page(st, share, e, V)


def step(st, m, share, goal, now, get_bars, get_funding, c5, scores=None, look=None, log=print):
    """一次更新。m、share：ACCOUNTS 里那两个数。c5：组合加码的旧状态 -> (新状态, 页面数据)。scores：{币: {"items": 各条评分, "why": 依据}}，只用来写原因。返回 (新状态, 页面数据)。"""
    first = lambda x: king(x, goal, m, now, get_bars, get_funding, look, log)
    if not share:
        return first(st)

    def second(x):
        old = {"notes": {p["id"]: (p.get("notes") or [], p["tp1_done"], p.get("items")) for p in x["positions"].values()}, "closed": len(x["closed"])}
        x, v = c5(x)
        try:
            tell(x, v, old, scores or {})
        except Exception as e:
            log(f"  [skip] 组合加码那份的开平仓说明: {type(e).__name__}: {str(e)[:120]}")
        return x, v
    return split(st, share, now, {"king": first, "c5": second})


# ---------- 页面数据 ----------
def page(st, share, e, V):
    """两份合起来的页面数据，格式同 paper.view；持仓、平仓、操作都带 sleeve（king 数王那份 / c5 组合加码那份）。e：{哪份: 权益}。"""
    eq, base = sum(e.values()), st["start_equity"]
    whole = {**st, "balance": sum(st[k]["balance"] for k in V), "positions": {f"{k}:{s}": p for k in V for s, p in st[k]["positions"].items()},
             "closed": [{**c, "sleeve": k} for k in V for c in st[k]["closed"]], "log": [{**l, "sleeve": k} for k in V for l in st[k]["log"]]}
    K, C = V["king"], V["c5"]
    v = paper.view(whole, eq, C["signals"], K["warn"] + [w for w in C["warn"] if w not in K["warn"]], paper.COMBO_ENTRY, paper.COMBO_MIN)
    v["positions"] = [{**q, "sleeve": "king"} for q in K["positions"]] + [{**q, "sleeve": "c5", "w": q["dir"] * q["notional"] / e["c5"] if e["c5"] > 0 else None, "notes": st["c5"]["positions"][q["sym"]].get("notes") or []} for q in C["positions"]]
    v["closed"] = v["closed"][:SHOW]
    for x in [q for q in v["positions"] + v["closed"] if q["sleeve"] == "king"]:       # 数王的说明里“本金”指的是分给它的那份钱
        x["notes"] = [{**n, "head": n["head"].replace("本金", "这份钱")} for n in x.get("notes") or []]
    v["log"] = [{**l, "note": l["note"].replace("本金", "这份钱")} for l in v["log"]]
    longs = sum(q["notional"] for q in v["positions"] if q["dir"] > 0) / eq if eq > 0 else 0.0
    part = lambda k, a: {"equity": e[k], "start": base * a, "pnl": e[k] - base * a - st["moved"] * (1 if k == "c5" else -1), "n": len(st[k]["closed"])}
    v.update(heat=None, heat_pct=None, longs=longs, shorts=(v["lev"] or 0.0) - longs, share=share, parts={"king": part("king", 1 - share), "c5": part("c5", share)},
             next=paper.iso((st["cut"] // trio.DAY + EVERY) * trio.DAY)[:10], cuts=st["cuts"][-6:], signals=K.get("signals") or [], gap_now=K.get("gap_now"), combo=C["signals"], fresh=K["fresh"])
    v["rules"].update({k: K["rules"][k] for k in ("parts", "top", "cap", "gap", "loss", "ban")}, style="mix", share=share, split=EVERY, risk=C["rules"]["risk"])
    return v


# ---------- 组合加码那份每一笔的原因（数王那份由 why.py 写） ----------
def lines(s, x, was=None):
    """4 条评分各一行依据。x：{"items", "why"}；was：开仓时的评分，给了就写出变化。"""
    it, txt = x.get("items") or {}, x.get("why") or {}
    show = lambda v: "没有数据" if v is None else sgn(v)
    return [f"{n} {f'{show(was.get(k))} → ' if was and was.get(k) != it.get(k) else ''}{show(it.get(k))}：{(txt.get(k) or '这次没有取到').rstrip('。')}。" for k, n in ITEMS.items()]


def tell(st, v, old, scores):
    """给这次开的、平了一半的、平掉的各写一条。old：运行前的 {"notes": {仓位编号: (说明, 平过一半没有, 开仓时的评分)}, "closed": 平仓笔数}。"""
    eq, px = v["equity"], why.price
    note = lambda act, price, head, rows, a=None, b=None: {"t": v["updated"], "act": act, "from": a, "to": b, "price": price, "head": head, "list": rows}
    half = lambda p: note("平一半", p["tp1"], f"赚到了止损距离的 {paper.TP1_R:g} 倍（2R），先平一半锁定利润；剩下的把止损移到保本价，等组合评分回到 0 再平。", [])
    for s, p in st["positions"].items():
        if p["id"] not in old["notes"]:
            x, w = scores.get(s) or {}, p["qty"] * p["entry"] / eq
            p["items"] = {k: (x.get("items") or {}).get(k) for k in ITEMS}
            p["notes"] = [note("开" + why.side(p["dir"]), p["entry"], f"组合评分 {sgn(p['score_in'])}，到了 {'+' if p['dir'] > 0 else '−'}{paper.COMBO_ENTRY} 的开仓线，所以开{why.side(p['dir'])}，金额 {usd(p['qty'] * p['entry'])}。"
                               f"止损放在 {paper.STOP_ATR:g} 倍日线 ATR 外的 {px(p['stop'])}，碰到约亏 {usd(p['risk'])}（这份钱的 {p['risk'] / eq * 100:.1f}%）；{f"到 {px(p['tp1'])} 先平一半" if p['tp1'] > 0 else '这个币波动太大，2R 的价格低于 0，碰不到，不会先平一半'}。", lines(s, x), 0.0, round(w * p["dir"], 4))]
        elif p["tp1_done"] and not old["notes"][p["id"]][1]:
            p.setdefault("notes", []).append(half(p))
    for c in st["closed"][old["closed"]:]:
        s, (notes, done, was) = c["sym"], old["notes"].get(c["id"], ([], False, None))
        x = scores.get(s) or {}
        head = {"止损": "价格碰到止损，全部平掉。", "保本止损": "之前赚到 2R 已经平了一半，剩下的回到保本价，平掉。", "移出 15 币名单": "这个币掉出了 15 币名单，不再有评分，平掉。",
                "分数退出": f"组合评分从开仓时的 {sgn(c['score_in'] or 0)} 变成 {sgn(c['score_out'] or 0)}，这个方向的信号没有了，平掉。"}.get(c["why"], f"{c['why']}，平掉。")
        if c["tp1"] and not done:
            head = "这次更新前先赚到 2R 平了一半。" + head
        c["notes"] = notes + [{**note("平" + why.side(c["dir"]), c["exit"], head + why.result(c).rstrip("。") + (f"，是止损金额的 {abs(c['r']):.2f} 倍。" if c.get("r") is not None else "。"), lines(s, x, was) if c["why"] == "分数退出" else []), "t": c["closed"], "to": 0.0}]
    for c in sorted(st["closed"], key=lambda c: c["closed"])[:-KEEP]:
        c.pop("notes", None)
