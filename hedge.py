"""对冲策略：做多最强的 3 个币、做空最弱的 3 个币，两边金额相同，不赌大盘涨跌。纸上账户 state/paper_hedge.json。

和五仓策略几乎不相关（历史日收益相关 0～0.2），用来检验“两套一起做能不能减小回撤”；规则来源见 README“对冲策略”。
每周一（UTC）第一次更新时调仓，两次调仓之间不动、不设止损：
  1) 名单：每月第一次调仓时，按最近 90 天日成交额的中位数取前 15 个币（至少 75 天有数据）
  2) 打分：强弱 = 近 7、14、30、60 天涨跌 ÷（30 天日波动 × √天数）的平均；拥挤 = 近 7 天资金费率合计，越低越好。
     两项各自在名单里排名，换算成 −1～1 后相加
  3) 做多合计最高的 3 个、做空最低的 3 个；多空各占权益的一半，每边按波动反比分配
已经持有、方向没变的币，仓位偏离目标超过 25% 才调整大小。

测试区 2 里还有两个账户用到这里：
  新对冲（paper_hedge2）：把“强弱”换成超级评分里回测过的 10 条的合计分，其他完全一样
  合并账户（paper_both，run_both）：五仓策略和对冲策略在同一个账户里都按全额做，都用合并后的权益算仓位
"""
import datetime as dt, math

import paper

N, MIN_DAYS, SIDE = 15, 75, 3               # 名单个数、90 天里至少几天有数据、每边几个币
LOOKS, VOL_DAYS, FUND_DAYS = (7, 14, 30, 60), 30, 7
GROSS = 1.0                                 # 多空合计金额 / 权益
RESIZE = 0.25


def week(now_ms):
    """ISO 周，周一 0 点（UTC）换周。"""
    y, w, _ = dt.datetime.fromtimestamp(now_ms / 1000, dt.timezone.utc).isocalendar()
    return f"{y}-W{w:02d}"


def universe(vols):
    """vols：{币: 最近 90 天每天的成交额}。返回按中位数从大到小的前 N 个。"""
    med = {s: sorted(v[-90:])[len(v[-90:]) // 2] for s, v in vols.items() if len(v[-90:]) >= MIN_DAYS}
    return sorted(med, key=lambda s: -med[s])[:N]


def strength(c):
    """c：已收盘的日线收盘价，旧→新。返回 (强弱分, 30 天日波动)；天数不够时为 None。"""
    if len(c) < VOL_DAYS + 1:
        return None, None
    r = [math.log(b / a) for a, b in zip(c[-VOL_DAYS - 1:], c[-VOL_DAYS:])]
    m = sum(r) / len(r)
    v = math.sqrt(max(sum((x - m) ** 2 for x in r) / len(r), 1e-9))
    z = [math.log(c[-1] / c[-1 - n]) / v / n ** 0.5 for n in LOOKS if len(c) > n]
    return sum(z) / len(z), v


def _rank(x):
    """{币: 数值} -> {币: −1～1}，最大的为 1；数值相同的取平均名次（很多币的费率都停在 0.01%）。"""
    v = sorted(x.values())
    at = {y: (v.index(y) + len(v) - 1 - v[::-1].index(y)) / 2 for y in set(v)}
    return {s: 2 * at[y] / (len(v) - 1) - 1 for s, y in x.items()} if len(v) > 1 else {s: 0.0 for s in x}


def book(closes, funding, first=None):
    """closes：{币: 日线收盘价}；funding：{币: 近 7 天资金费率合计}；first：{币: 分数}，给了就用它代替强弱。返回按合计分从高到低的 [{sym, strength, funding, score, vol, side}]。"""
    S = {s: strength(c) for s, c in closes.items()}
    if first is not None:
        S = {s: (first.get(s), v) for s, (z, v) in S.items() if z is not None}
        closes = {s: closes[s] for s in S}
    ok = [s for s in closes if S[s][0] is not None and funding.get(s) is not None]
    if len(ok) < 2 * SIDE:
        return None
    a, b = _rank({s: S[s][0] for s in ok}), _rank({s: -funding[s] for s in ok})
    rows = sorted(({"sym": s, "strength": S[s][0], "funding": funding[s], "score": a[s] + b[s], "vol": S[s][1], "side": 0} for s in ok), key=lambda r: (-r["score"], -r["strength"]))
    for r in rows[:SIDE]:
        r["side"] = 1
    for r in rows[-SIDE:]:
        r["side"] = -1
    return rows


def targets(rows):
    """{币: (方向, 占权益的比例)}。"""
    out = {}
    for d in (1, -1):
        leg = [r for r in rows if r["side"] == d]
        w = sum(1 / r["vol"] for r in leg)
        out.update({r["sym"]: (d, GROSS / 2 / r["vol"] / w) for r in leg})
    return out


def enough(got, names):
    """新对冲：名单里最多 3 个币没打出分才调仓；缺得更多多半是数据临时没取到，先不动、下次再试。"""
    return len(got) >= len(names) - 3


def due(st, now):
    return not st or st.get("week") != week(now)


def run(st, rows, now, get_bars, get_funding, start=paper.START_EQUITY, label="强弱"):
    """rows：本周的 book() 结果，不用调仓或没取到数据时为 None。label：第一项排名的名字。返回 (新状态, 页面数据)，格式同 paper.run。"""
    st = st or paper.new_state(now, start)
    warn, last = [], {}

    def bars(sym, since):
        try:
            b = get_bars(sym, since)
            last[sym] = b[-1]["c"]
            return b
        except Exception as e:
            warn.append(f"{sym} 的 OKX K 线没取到（{type(e).__name__}），本次不处理这个币，下次补查")

    # 1) 按现价算权益，结资金费
    for sym, p in st["positions"].items():
        b = bars(sym, p["checked"])
        if not b:
            continue
        px = {x["t"]: x["o"] for x in b}
        try:
            for t, rate in get_funding(sym, p["fund_to"]):
                paper._fund(st, p, t, rate, px.get(t - t % paper.BAR, last[sym]))
        except Exception as e:
            warn.append(f"{sym} 的资金费率没取到（{type(e).__name__}），下次补查")
        p["last"], p["checked"] = last[sym], max([p["checked"]] + [x["t"] + paper.BAR for x in b if x["done"]])

    # 2) 每周调仓
    if due(st, now) and not rows:
        warn.append("这周的调仓数据没取到，仓位先不动，下次更新再试")
    if due(st, now) and rows:
        want = targets(rows)
        for sym in want:
            if sym not in last:
                bars(sym, None)
        if any(s not in last for s in want):        # 少开一个币就不对称了，整个调仓留到下次
            warn.append("要调入的币没取到价格，这周的调仓留到下次更新")
            rows = None
    if due(st, now) and rows:
        old = dict(st["positions"])
        for sym, p in old.items():                  # 先平掉调出的和换方向的
            if sym in last and want.get(sym, (0,))[0] != p["dir"]:
                net = paper._reduce(st, p, p["qty"], last[sym], now, "调出")
                paper._log(st, now, sym, "调出", last[sym], "不在最强或最弱的 3 个里了", p["id"], net)
        eq = paper._equity(st)
        for sym, (d, w) in want.items():
            if sym not in last or (sym in st["positions"] and st["positions"][sym]["dir"] != d):
                continue
            px, p, goal = last[sym], st["positions"].get(sym), w * eq
            if p:
                diff = goal - p["qty"] * px
                if abs(diff) <= RESIZE * goal:
                    continue
                q = abs(diff) / px
                if diff < 0:
                    paper._log(st, now, sym, "减仓", px, f"占权益调回 {w * 100:.0f}%", p["id"], paper._reduce(st, p, q, px, now, "减仓"))
                    continue
                fee = q * px * paper.COST
                st["balance"] -= fee
                p["fees"] += fee
                p["entry"] = (p["entry"] * p["qty"] + px * q) / (p["qty"] + q)
                p["qty"] += q
                p["qty0"] += q
                paper._log(st, now, sym, "加仓", px, f"占权益调到 {w * 100:.0f}%", p["id"])
                continue
            q, st["seq"] = goal / px, st["seq"] + 1
            fee = goal * paper.COST
            st["balance"] -= fee
            r = next(x for x in rows if x["sym"] == sym)
            st["positions"][sym] = {"id": st["seq"], "sym": sym, "style": "hedge", "dir": d, "opened": paper.iso(now), "opened_ms": now, "entry": px, "qty0": q, "qty": q,
                                    "eq0": eq, "risk": None, "tp1_done": False, "realized": 0.0, "fees": fee, "funding": 0.0, "exits": [], "score_in": round(r["score"], 2),
                                    "last": px, "checked": -(-now // paper.BAR) * paper.BAR, "fund_to": now}
            paper._log(st, now, sym, "开多" if d > 0 else "开空", px, f"合计分 {r['score']:+.2f}，占权益 {w * 100:.0f}%", st["seq"])
        st["week"], st["book"], st["book_at"] = week(now), rows, paper.iso(now)

    eq = paper._equity(st)
    st["peak"] = max(st["peak"], eq)
    st["max_dd"] = max(st["max_dd"], 1 - eq / st["peak"])
    st["curve"].append({"t": paper.iso(now), "equity": round(eq, 2), "balance": round(st["balance"], 2)})
    st["updated"] = paper.iso(now)
    B = st.get("book") or []
    a, b = (sorted(B, key=lambda r: k(r)) for k in (lambda r: -r["strength"], lambda r: r["funding"]))
    sig = [{"sym": r["sym"], "total": round(r["score"], 2), "dir": r["side"], "opened": False,
            "state": f"{label}第 {a.index(r) + 1}，费率第 {b.index(r) + 1} 低" + {1: "，做多", -1: "，做空", 0: ""}[r["side"]]} for r in B]
    v = paper.view(st, eq, sig, warn)
    for q in v["positions"]:
        p = st["positions"][q["sym"]]
        q["pct"] = q["net"] / p["eq0"] * 100
    longs = sum(q["notional"] for q in v["positions"] if q["dir"] > 0)
    v.update(heat=None, heat_pct=None, longs=longs, shorts=v["gross"] - longs, book_at=st.get("book_at"))
    v["rules"].update(style="hedge", label=label, n=N, side_n=SIDE, gross=GROSS, resize=RESIZE)
    return st, v


def run_both(st, now, five, hed):
    """合并账户。five、hed：旧子状态 -> (新子状态, 页面数据)。
    两套都按合并后的权益定仓位：运行前把另一套的盈亏临时加进余额，跑完再减掉；各自的成交、资金费分开记。"""
    base = paper.START_EQUITY
    st = st or paper.new_state(now, base)
    sub = {k: st.get(k) or paper.new_state(now, base) for k in ("five", "hedge")}
    pnl = lambda s: paper._equity(s) - base
    V = {}
    for k, other, go in (("hedge", "five", hed), ("five", "hedge", five)):
        x = pnl(sub[other])
        sub[k]["balance"] += x
        sub[k], V[k] = go(sub[k])
        sub[k]["balance"] -= x
        sub[k]["curve"] = []                                 # 曲线、回撤只在合并后的层面记
    tag = lambda k, p: {**p, "sleeve": k, "id": p["id"] if k == "five" else f"h{p['id']}"}
    st.update(sub, positions={f"{k}:{s}": tag(k, p) for k in sub for s, p in sub[k]["positions"].items()}, closed=[tag(k, c) for k in sub for c in sub[k]["closed"]],
              log=[{**l, "note": ("五仓：" if k == "five" else "对冲：") + l["note"], "sleeve": k} for k in sub for l in sub[k]["log"]], balance=base + sum(sub[k]["balance"] - base for k in sub))
    eq = base + pnl(sub["five"]) + pnl(sub["hedge"])
    st["peak"] = max(st["peak"], eq)
    st["max_dd"] = max(st["max_dd"], 1 - eq / st["peak"])
    st["curve"].append({"t": paper.iso(now), "equity": round(eq, 2), "balance": round(st["balance"], 2)})
    st["updated"] = paper.iso(now)
    v = paper.view(st, eq, V["five"]["signals"], V["hedge"]["warn"] + [w for w in V["five"]["warn"] if w not in V["hedge"]["warn"]], 5, 10)
    P = {p["id"]: p for p in st["positions"].values()}
    for q in v["positions"]:
        p = P[q["id"]]
        q.update(sleeve=p["sleeve"], pct=q["net"] / p["eq0"] * 100 if p.get("eq0") else None)
    longs = sum(q["notional"] for q in v["positions"] if q["dir"] > 0)
    v.update(heat=None, heat_pct=None, longs=longs, shorts=v["gross"] - longs, book_at=sub["hedge"].get("book_at"), parts={k: pnl(sub[k]) for k in sub})
    v["rules"].update(style="both", n=N, side_n=SIDE)
    return st, v


def race(**states):
    """从最晚开始的那个账户的起点算起，比较收益和最大回撤（%）；缺哪个就不比哪个。"""
    S = {k: s["curve"] for k, s in states.items() if s and s["curve"]}
    if len(S) < 2:
        return None
    ms = lambda t: dt.datetime.strptime(t, "%Y-%m-%d %H:%M").timestamp()
    late = max(S, key=lambda k: ms(S[k][0]["t"]))
    pts = []
    for h in S[late]:                               # 同一次更新里各账户只差几秒到几分钟
        q = {k: min(c, key=lambda x: abs(ms(x["t"]) - ms(h["t"]))) for k, c in S.items()}
        if all(abs(ms(x["t"]) - ms(h["t"])) <= 1800 for x in q.values()):
            pts.append({k: x["equity"] for k, x in q.items()})
    if not pts:
        return None
    out = {"since": S[late][0]["t"], "runs": len(pts)}
    V = {k: [p[k] / pts[0][k] for p in pts] for k in S}
    if "five" in V and "hedge" in V:
        V["half"] = [(a + b) / 2 for a, b in zip(V["five"], V["hedge"])]      # 各放一半，中途不调钱
    for k, v in V.items():
        peak = dd = 0.0
        for x in v:
            peak = max(peak, x)
            dd = max(dd, 1 - x / peak)
        out[k] = {"ret": (v[-1] - 1) * 100, "dd": dd * 100}
    return out


# ---------- 取数 ----------
def fetch(okx, syms, cached, now):
    """syms：可以选的币（已剔除稳定币、黄金等），按 OKX 24 小时成交额从大到小。cached：{"month", "syms"}。
    返回 (收盘价, 近 7 天费率合计, 名单缓存)；名单每月重选一次。"""
    month = dt.datetime.fromtimestamp(now / 1000, dt.timezone.utc).strftime("%Y-%m")
    new = (cached or {}).get("month") != month
    pick, closes, vols = syms[:40] if new else cached["syms"], {}, {}
    for s in pick:
        rows = [r for r in okx(f"/api/v5/market/candles?instId={s}-USDT-SWAP&bar=1Dutc&limit=100")[::-1] if r[8] == "1"]
        closes[s], vols[s] = [float(r[4]) for r in rows], [float(r[7]) for r in rows]
    if new:
        cached = {"month": month, "syms": universe(vols)}
    lo = now - FUND_DAYS * 86_400_000
    fund = {s: sum(float(r.get("realizedRate") or r["fundingRate"]) for r in okx(f"/api/v5/public/funding-rate-history?instId={s}-USDT-SWAP&limit=200") if int(r["fundingTime"]) > lo) for s in cached["syms"]}
    return {s: closes[s] for s in cached["syms"]}, fund, cached
