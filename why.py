"""数王策略（trio.py）每一笔单子的原因：当时三个来源各看到了什么、加起来多少、排第几，所以开、加、减还是平。

只解释，不参与下单：trio.step 照规则调好仓位之后，这里才用同样的输入重算一遍、写成文字。出错时只是这次没有说明，账户不受影响。
说明存在仓位的 notes 里（开仓、每次加减各一条），平仓时再加一条，跟着进平仓记录；页面“纸上交易 → 数王策略”直接显示。
"""
import datetime as dt, math

import hedge, paper, trio

NAMES = dict(zip(trio.PARTS, ("趋势", "逆散户", "强弱差")))
KEEP = 200                                     # 平仓记录里的详细说明只留最近多少笔，更早的只留短原因，免得文件越来越大
SMALL = 0.002                                  # 变化不到本金 0.2% 的不提

side = lambda x: "多" if x > 0 else "空"
pc = lambda x: f"{abs(x) * 100:.1f}%"
sg = lambda x: "0" if abs(x) < 0.0005 else f"{x * 100:+.1f}%".replace("-", "−")
pp = lambda x, n=1: f"{x:+.{n}f}%".replace("-", "−")
ms = lambda t: int(dt.datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
bj = lambda t: paper.iso((ms(t) if isinstance(t, str) else t) + 8 * 3_600_000)[5:]          # 北京时间，月-日 时:分


def price(x):
    return f"{x:,.0f}" if x >= 1000 else f"{x:.2f}" if x >= 1 else f"{x:.{3 - math.floor(math.log10(x))}f}"


# ---------- 依据 ----------
def facts(okx, syms, day):
    """强弱差的依据：{币: 近几天涨跌、强弱和资金费率的名次、几种名单里进了最强或最弱的 3 个}。day：第几天，只用那天 0 点以前收盘的，和 trio.daily 一样。"""
    c, f = {}, {}
    for s in syms:
        try:
            b = {int(r[0]) // trio.DAY: float(r[4]) for r in okx(f"/api/v5/market/candles?instId={s}-USDT-SWAP&bar=1Dutc&limit=100") if r[8] == "1"}
            rates = [(int(r["fundingTime"]), float(r.get("realizedRate") or r["fundingRate"])) for r in okx(f"/api/v5/public/funding-rate-history?instId={s}-USDT-SWAP&limit=400")]
        except Exception:                      # trio.daily 也会跳过取不到的币
            continue
        x = [b[k] for k in sorted(b) if k < day]
        if len(x) > max(hedge.LOOKS):
            c[s], f[s] = x, sum(r for t, r in rates if (day - hedge.FUND_DAYS) * trio.DAY + 60_000 < t <= day * trio.DAY + 60_000)
    rows = hedge.book(c, f) or []
    at = {k: {r["sym"]: i + 1 for i, r in enumerate(sorted(rows, key=lambda r: -r[k]))} for k in ("strength", "funding")}
    hit = {}
    for n in trio.LISTS:
        for r in hedge.book({s: c[s] for s in syms[:n] if s in c}, f) or []:
            if r["side"]:
                hit.setdefault(r["sym"], [0, 0])[r["side"] < 0] += 1
    return {s: {"n": len(rows), "z": at["strength"][s], "f": at["funding"][s], "fund": round(f[s] * 100, 4), "r": [round((c[s][-1] / c[s][-1 - k] - 1) * 100, 1) for k in hedge.LOOKS],
                "hit": hit.get(s, [0, 0])} for s in at["strength"]}


def trend_line(s, five, now):
    p = ((five or {}).get("positions") or {}).get(s)
    if p:
        new = now - ms(p["opened"]) < 1_800_000
        t = f"五仓策略这次刚开了{side(p['dir'])}单" if new else f"五仓策略 {bj(p['opened'])} 开的{side(p['dir'])}单还拿着"
        if p.get("score") is not None:
            t += f"，它的超级分现在是 {p['score']:+d}".replace("-", "−") + "（到 ±5 开，回到 0 平）"
        return t + f"；占五仓账户的 {pc(trio.trend_weights(five).get(s, 0))}，这里按 {trio.PARTS['trend']} 倍跟"
    c = max((c for c in (five or {}).get("closed") or [] if c["sym"] == s), key=lambda c: c["closed"], default=None)
    if c and now - ms(c["closed"]) < 3 * trio.DAY:
        return f"五仓策略 {bj(c['closed'])} 已经把{side(c['dir'])}单平掉（{c['why']}），现在没有仓位"
    return "五仓策略没有这个币的仓位"


def crowd_line(s, x, ls, order, now):
    top, hi, got = max(trio.CROWD), now // trio.H4 - 1, []
    if s not in order[:top]:
        return f"成交额{f'排第 {order.index(s) + 1}' if s in order else f'不在前 {len(order)} 名'}，只看前 {top} 名的散户多空比"
    for venue, old in trio.STALE.items():
        b = (ls.get(venue) or {}).get(s)
        if b and hi - (b["i"] + len(b["v"]) - 1) <= old and trio.crowd(b["v"]) is not None:
            z = [trio.pctile(v) for w in trio.WINDOWS for v in [[y for y in b["v"][-w * 6:] if y is not None]] if len(v) >= w * 3]
            got.append((venue, sum(z) / len(z), b["v"][-1]))
    if not got:
        return "这次没有取到散户多空比"
    z, d = [z for _, z, _ in got], side(x)
    if max(z) >= 60 and min(z) <= 40:
        end = "几家相反，抵掉一部分，合起来" + (f"略偏向做{d}" if abs(x) >= SMALL else "没有方向")
    elif abs(x) < SMALL:
        end = "不高不低，没有明显方向"
    else:
        m = sum(z) / len(z) - 50
        end = f"散户{'明显' if abs(m) >= 25 else '略' if abs(m) < 10 else ''}偏{'多' if m > 0 else '空'}，反着做{d}"
    return f"散户多空比在自己过去 {min(trio.WINDOWS)}～{max(trio.WINDOWS)} 天里的位置（100 为最偏多）：" + "、".join(f"{k} {z:.0f}（现在 {v:.2f}）" for k, z, v in got) + "；" + end


def spread_line(s, x, data):
    days = list((data.get("books") or {}).values())[-trio.DAYS:]
    up, dn = (sum(d * b.get(s, 0) > 1e-9 for b in days) for d in (1, -1))
    n, F = len(days), ((data.get("facts") or {}).get("v") or {}).get(s)
    d, L = 1 if x > 0 else -1, len(trio.LISTS)
    if not up and not dn:
        t = f"最近 {n} 天没有排进最强或最弱的 3 个"
    elif up and dn:
        t = f"最近 {n} 天有 {up} 天排进最强的 3 个、{dn} 天排进最弱的 3 个，互相抵掉一部分"
    else:
        t = f"最近 {n} 天有 {up or dn} 天排进{'最强' if up else '最弱'}的 3 个" + ("" if not F else f"（今天 {L} 种名单里有 {F['hit'][d < 0]} 种）" if F["hit"][d < 0] else "（今天没排进，靠的是前几天的平均）")
    if F:
        r, m = dict(zip(hedge.LOOKS, F["r"])), F["n"]
        z, f = (F["z"], m + 1 - F["f"]) if d > 0 else (m + 1 - F["z"], F["f"])              # 朝这个方向数，第几强 / 弱、第几低 / 高
        t += f"。近 7 天 {pp(r[7])}、30 天 {pp(r[30])}、60 天 {pp(r[60])}，按波动折算后在 {m} 个币里第 {z} {'强' if d > 0 else '弱'}；近 7 天资金费率合计 {pp(F['fund'], 3)}，第 {f} {'低' if d > 0 else '高'}"
        if up or dn:
            a, b = ((m + 1) / 2 - z), ((m + 1) / 2 - f)                                     # 两样各自有多支持这个方向
            k = ("走势比别的币强", "资金费率低、做多的人不挤") if d > 0 else ("走势比别的币弱", "资金费率高、做多的人太挤")
            t += "。主要因为" + (k[0] if a > 2 * max(b, 0) else k[1] if b > 2 * max(a, 0) else "，".join(k)) if max(a, b) > 0 else "。今天已经不支持这个方向，靠的是前几天的平均"
    return t


class Look:
    """这次更新的全貌：每个币三部分各多少、合计、名次。用的函数和输入同 trio.step。"""

    def __init__(self, st, v, data, ls, five, now, m=1.0):
        self.data, self.ls, self.five, self.now, self.order, self.m = data, ls, five, now, data.get("syms") or [], m
        self.ok = v.get("goal") is not None
        sig = trio.signals(ls, self.order[:max(trio.CROWD)], now)[0]
        self.parts = {"trend": trio.trend_weights(five), "crowd": trio.crowd_weights(sig, data.get("vol") or {}, self.order), "spread": trio.mean(list((data.get("books") or {}).values())[-trio.DAYS:])} if self.ok else {}
        self.w = trio.blend(self.parts)
        self.by = sorted((s for s in self.w if abs(self.w[s]) > 1e-9), key=lambda s: -abs(self.w[s]))
        have = sum(abs(self.w[s]) for s in self.by[:trio.TOP])
        self.k = min(sum(map(abs, self.w.values())) / have, trio.STRETCH) if have else 1.0
        self.edge = abs(self.w[self.by[trio.TOP - 1]]) if len(self.by) >= trio.TOP else 0.0       # 第 10 名有多大
        self.until = {k: t + trio.BAN * trio.DAY for k, t in st["stops"].items() if now - t < trio.BAN * trio.DAY}      # 兜底后禁开的：{"币:方向": 到什么时候}
        self.goal = {s: g for s, g in (v.get("goal") or {}).items() if f"{s}:{1 if g > 0 else -1}" not in self.until}
        self.gap = trio.GAP * sum(map(abs, self.goal.values())) / len(self.goal) if self.goal else 0.0

    def snap(self, s):
        return {"sum": round(self.w.get(s, 0.0), 4), "rank": self.by.index(s) + 1 if s in self.by else None, "goal": round(self.goal.get(s, 0.0), 4),
                "parts": [round(m * self.parts.get(k, {}).get(s, 0.0), 4) for k, m in trio.PARTS.items()]}

    def lines(self, s, old=None):
        """三个来源各一行；old：以前的样子，给了就写出前后变化。"""
        if not self.ok:
            return []
        x = self.snap(s)["parts"]
        text = (trend_line(s, self.five, self.now), crowd_line(s, x[1], self.ls, self.order, self.now), spread_line(s, x[2], self.data))
        return [f"{n} {f'{sg(o)} → ' if old and sg(o) != sg(a) else ''}{sg(a)}：{t}。" for n, a, o, t in zip(NAMES.values(), x, old["parts"] if old else x, text)]


# ---------- 文字 ----------
def moved(old, new, d):
    """三部分里朝 d 方向变得最多的一两个。"""
    z = [x for x in sorted((((b - a) * d, n, a, b) for n, a, b in zip(NAMES.values(), old["parts"], new["parts"])), reverse=True) if x[0] > SMALL]
    return "、".join(f"{n} {sg(a)} → {sg(b)}" for _, n, a, b in z[:1] + [x for x in z[1:2] if x[0] > z[0][0] / 2])


def say_open(C, s, b):
    x = C.snap(s)
    big, t = x["sum"] * C.k, f"三部分合计 {sg(x['sum'])}，在 {len(C.by)} 个有信号的币里排第 {x['rank']}"
    if C.k > 1.005:
        t += f"。只做最大的 {trio.TOP} 个，后面那些的份额分给它们，放大 {C.k:.2f} 倍是 {sg(big)}"
    if abs(big) > trio.CAP + 1e-9:
        t += f"，超过单个币 {trio.CAP * 100:.0f}% 的上限" + (f"，只算 {trio.CAP * 100:.0f}%" if C.m != 1 else "")
    if C.m != 1:
        t += f"。这个账户再乘 {C.m:g} 倍"
    brief = f"合计 {sg(x['sum'])}（" + "、".join(f"{n} {sg(y)}" for n, y in zip(NAMES.values(), x["parts"])) + f"），排第 {x['rank']}"
    return t + f"，所以开{side(b)}到本金的 {pc(b)}。", brief


def say_resize(C, s, a, b, old):
    """加仓、减仓。old：上次动这个仓位时的样子。"""
    x, more = C.snap(s), abs(b) > abs(a)
    d = (1 if b > 0 else -1) * (1 if more else -1)
    gap = f"和实际的 {pc(a)} 差 {pc(b - a)}，超过这次要动的门槛 {pc(C.gap)}"
    if not old:
        return f"现在的目标是 {pc(b)}，{gap}。", f"目标 {pc(b)}"
    if abs(b - old["goal"]) < abs(b - a) / 2:              # 目标没怎么变，是价格或本金变了
        return f"目标变化不大（{pc(old['goal'])} → {pc(b)}），是涨跌让实际占比{'掉到' if more else '涨到'}了 {pc(a)}，{gap}，所以调回目标。", "涨跌让占比偏离目标，调回来"
    z = moved(old, x, d)
    why = f"主要是{z}" if z else "这个币自己的信号变化不大，是别的币变了，分到的份额跟着变"
    return f"信号变{'强' if more else '弱'}，目标从 {pc(old['goal'])} {'升' if more else '降'}到 {pc(b)}，{gap}。{why}。", f"信号变{'强' if more else '弱'}：{z}" if z else "份额跟着别的币变了"


def say_close(C, s, a, old, b=0.0):
    """平仓、反手。old：开仓时的样子。返回 (短原因, 详细, 更短的)。"""
    x, d = C.snap(s), 1 if a > 0 else -1
    was = f"开仓时三部分合计 {sg(old['sum'])}，" if old else ""
    rank = f"排第 {x['rank']}" if x["rank"] else "已经没有信号"
    z = moved(old, x, -d) if old else ""
    if x["sum"] * d < 0 and abs(x["sum"]) >= 0.0005:
        ban = C.until.get(f"{s}:{-d}")
        tail = f"，{rank}，够格做{side(b)}，所以先平掉再反手" if b else f"；但做{side(-d)}要等到 {bj(ban)}（兜底平过），所以只平不反手" if ban and x["rank"] and x["rank"] <= trio.TOP else f"，但{rank}，没进前 {trio.TOP}，所以只平不反手"
        label, t = "信号反过来", f"信号反过来了：{was}现在 {sg(x['sum'])}{tail}。"
    elif old and abs(x["sum"]) >= abs(old["sum"]) / 2:
        label, t = f"被挤出前 {trio.TOP}", f"被更强的币挤出了前 {trio.TOP}：{was}现在还有 {sg(x['sum'])}，但{rank}，第 {trio.TOP} 名是 {pc(C.edge)}。"
    else:
        label, t = "信号变弱", f"信号变弱了：{was}现在只有 {sg(x['sum'])}，{rank}，不在前 {trio.TOP}。"
    return label, t + (f"主要是{z}。" if z else ""), f"{label}：合计 {sg(old['sum']) + ' → ' if old else ''}{sg(x['sum'])}" + (f"，排第 {x['rank']}" if x["rank"] else "")


def result(c):
    return (f"拿了 {c['days']:.1f} 天，均价 {price(c['entry'])} → {price(c['exit'])}（价格 {pp((c['exit'] / c['entry'] - 1) * 100)}），"
            f"扣掉手续费和资金费后{'赚' if c['pnl'] > 0 else '亏'} ${abs(c['pnl']):,.2f}" + (f"，是开仓时本金的 {abs(c['pct']):.2f}%。" if c.get("pct") is not None else "。"))


# ---------- 写进账户 ----------
def before(st):
    """更新前的样子，attach 用它认出这次新做了什么：{"notes": {仓位编号: (说明, 依据)}, "closed": 平仓笔数, "log": 操作条数}。"""
    return {"notes": {p["id"]: (p.get("notes") or [], p.get("why")) for p in st["positions"].values()}, "closed": len(st["closed"]), "log": len(st["log"])} if st else {"notes": {}, "closed": 0, "log": 0}


def attach(st, v, data, ls, five, now, old, m=1.0, keep=None):
    """给这次的每一笔写上原因。old：before(更新前的状态)。m：仓位放大几倍（mix.py 的测试账户）。keep：平仓记录里最近多少笔留详细说明，不给就是 KEEP。"""
    C, brief = Look(st, v, data, ls, five, now, m), {}
    orders = {o["sym"]: o for o in v["orders"]}
    note = lambda o, act, head, lines, to=None: {"t": v["updated"], "act": act, "from": round(o["from"], 4), "to": round(o["to"] if to is None else to, 4), "price": o["price"], "head": head, "list": lines}
    for c in st["closed"][old["closed"]:]:                 # 这次平掉的
        s, (notes, w) = c["sym"], old["notes"].get(c["id"], ([], None))
        o, first, d = orders.get(s), (w or {}).get("open"), c["dir"]
        if c["why"] == "下架" or not o:
            n = {"t": c["closed"], "act": "平" + side(d), "from": None, "to": 0.0, "price": c["exit"], "head": f"连续 {trio.GONE} 天没有行情，当作下架，按最后的价格平掉。", "list": []}
        elif o.get("lost"):
            n = note(o, "平" + side(d), f"触发兜底：从开仓算起累计亏了现有本金的 {pc(o['lost'])}（含减掉的部分、手续费和资金费），超过 {trio.LOSS * m * 100:g}% 的线，不管信号直接平掉。{bj(now + trio.BAN * trio.DAY)} 以前不再做{side(d)}。", C.lines(s, first), 0.0)
            brief[s] = ""                                  # 操作记录里已经写明是兜底
        else:
            label, head, brief[s] = say_close(C, s, o["from"], first, o["to"])
            c["why"] = label + ("，反手" if o["to"] else "")
            n = note(o, "平" + side(d), head, C.lines(s, first), 0.0)
        n["head"] += result(c)
        c["notes"] = notes + [n]
    for s, o in orders.items():
        p, a, b = st["positions"].get(s), o["from"], o["to"]
        if p and b:
            x = C.snap(s)
            if a * b > 0:
                ref = (p.get("why") or {}).get("last")
                head, brief[s] = say_resize(C, s, a, b, ref)
                got = next((l["pnl"] for l in st["log"][old["log"]:] if l["sym"] == s), None)
                if got is not None:
                    head += f"减掉的部分{'赚' if got > 0 else '亏'} ${abs(got):,.2f}。"
                p.setdefault("notes", []).append(note(o, o["act"], head, C.lines(s, ref)))
                p["why"] = {"open": (p.get("why") or {}).get("open") or x, "last": x}
            else:
                head, t = say_open(C, s, b)
                brief[s] = brief.get(s) or t
                p["notes"], p["why"] = [note(o, ("反手" if a else "") + "开" + side(b), head, C.lines(s), b)], {"open": x, "last": x}
                p["notes"][0]["from"] = 0.0
        o["why"] = brief.get(s) or ""
    for l in st["log"][old["log"]:]:
        if brief.get(l["sym"]):
            l["note"] += "。" + brief[l["sym"]]
    for q in v["positions"]:
        p = st["positions"][q["sym"]]
        q.update(notes=p.get("notes") or [], sum_in=((p.get("why") or {}).get("open") or {}).get("sum"), sum=C.snap(q["sym"])["sum"] if C.ok else None, lost=-q["net"] / v["equity"])
    for c in sorted(st["closed"], key=lambda c: c["closed"])[:-(keep or KEEP)]:
        c.pop("notes", None)
    v["signals"], v["gap_now"] = table(C, v, orders), C.gap


def table(C, v, orders):
    """“本次信号”：合计最大的 20 个币，加上手里拿着的。"""
    have, out = {q["sym"]: q["w"] for q in v["positions"]}, []
    for s in [s for i, s in enumerate(C.by) if i < 20 or s in have]:
        x, o = C.snap(s), orders.get(s)
        ban = C.until.get(f"{s}:{1 if x['sum'] > 0 else -1}")
        if o:
            t = f"这次{o['act']}" + (f"到 {pc(o['to'])}" if o["to"] else "，" + ("触发兜底" if o.get("lost") else "清掉"))
        elif ban:
            t = f"兜底平过，{bj(ban)} 以前不做{side(x['sum'])}"
        elif s in have:
            t = f"拿着 {pc(have[s])}，目标 {pc(x['goal'])}，差得不多，不动" if x["goal"] else "这次没取到行情，没动"
        elif x["goal"]:
            t = f"目标 {pc(x['goal'])}，不到要动的门槛 {pc(C.gap)}，先不开"
        else:
            t = f"排第 {x['rank']}，只做前 {trio.TOP}"
        out.append({"sym": s, **dict(zip(trio.PARTS, x["parts"])), "sum": x["sum"], "rank": x["rank"], "goal": x["goal"], "now": round(have.get(s, 0.0), 4), "state": t})
    return out


def step(st, five, data, ls, okx, syms, now, get_bars, get_funding, log=print):
    """trio.step 加说明。交易部分完全照旧，参数和返回也一样。"""
    old, seen = before(st), {}

    def get(path):                                         # 日线和资金费率留一份给 facts 用，不多发请求
        if path not in seen:
            r = okx(path)
            if "bar=1Dutc" not in path and "funding-rate-history" not in path:
                return r
            seen[path] = r
        return seen[path]
    st, v, data = trio.step(st, five, data, ls, get, syms, now, get_bars, get_funding, log)
    try:
        day = data.get("day")
        if day and (data.get("facts") or {}).get("day") != day:
            data["facts"] = {"day": day, "v": facts(get, data["syms"], ms(day + " 00:00") // trio.DAY)}
        attach(st, v, data, ls, five, now, old)
    except Exception as e:
        log(f"  [skip] {trio.NAME} 的开平仓说明: {type(e).__name__}: {str(e)[:120]}")
    return st, v, data
