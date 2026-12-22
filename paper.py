"""纸上交易：按 9 项总分在核心 10 币上模拟开平仓，不下真实订单。

每次更新依次做：
  1) 用 OKX 永续 5 分钟 K 线补查上次检查以来有没有碰到止损 / 止盈，并按实际结算的费率计资金费
  2) 分数退出：空单总分回到 0 或以上、多单回到 0 或以下时平仓
  3) 新开仓：总分 ≤ −4 开空，≥ +4 开多
三个账户同时跑，只有开仓信号不同，其余规则一样：
  A 评分矩阵：9 项总分，±4 开仓（state/paper.json）
  B 关键组合：均线 + 持仓量 + 资金费率 + 散户多空比，±2 开仓（state/paper_combo.json）
  C 超级评分：15 条共用标准，±5 开仓（state/paper_super.json）
状态文件里有全部成交记录，页面用的数据由 run() 返回。
"""
import datetime as dt, json, math, os

START_EQUITY = 20000.0
MAX_LEV = 5.0            # 全部仓位名义价值 / 权益 的上限（全仓模式）
ENTRY = 4                # |总分| ≥ 4 开仓
EXIT = 0                 # 多单 ≤ 0、空单 ≥ 0 平仓
STOP_ATR = 2.0           # 止损距离 = 2 × 日线 ATR(14)，只用已收盘的日线
TP1_R, TP1_FRAC = 2.0, 0.5   # 盈利到 2R 平一半，止损移到保本
RISK, MAX_HEAT = 0.01, 0.06  # 单笔 / 合计到止损的亏损占权益比例
MIN_RISK = 0.005         # 剩余风险额度不足权益 0.5% 时不再开仓
COOL_H = 24              # 止损后同币同方向的冷却时间
FEE, SLIP = 0.0005, 0.0002   # 每边手续费（OKX 普通用户吃单）与滑点
MIN_ITEMS = 7            # 9 项里拿到的少于 7 项时，这个币不开仓、也不按分数平仓
COMBO = ("ma", "oi", "funding", "ls")   # 关键组合：均线定方向，另外三项看拥挤和持仓
COMBO_ENTRY, COMBO_MIN = 2, 4
# (页面数据的键, 状态文件, 名称, 开仓门槛, 至少要有几项数据)
ACCOUNTS = [("paper", "paper.json", "矩阵账户", ENTRY, MIN_ITEMS), ("paper_combo", "paper_combo.json", "组合账户", COMBO_ENTRY, COMBO_MIN),
            ("paper_super", "paper_super.json", "超级账户", 5, 12)]
BAR = 300_000            # 5 分钟
COST = FEE + SLIP


def iso(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def atr_closed(d1, now_ms, n=14):
    """只用已收盘日线的 ATR，避免刚过 0 点时当天 K 线太短、把波动算小。"""
    k = [b for b in d1 or [] if b["t"] + 86_400_000 <= now_ms]
    if len(k) < n + 1:
        return None
    k = k[-n - 1:]
    return sum(max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(k, k[1:])) / n


def okx_bars(okx, sym, since):
    """since（毫秒）起的 5 分钟 K 线，旧→新；最后一根可能未收盘（done=False）。"""
    inst, rows = f"{sym}-USDT-SWAP", {}
    for r in okx(f"/api/v5/market/candles?instId={inst}&bar=5m&limit=300"):
        rows[int(r[0])] = r
    for _ in range(100):  # 漏跑过几次时往前翻页
        old = min(rows)
        if since is None or old <= since:
            break
        page = okx(f"/api/v5/market/history-candles?instId={inst}&bar=5m&limit=100&after={old}")
        if not page:
            break
        for r in page:
            rows[int(r[0])] = r
    return [{"t": t, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "done": r[8] == "1"}
            for t, r in sorted(rows.items()) if since is None or t >= since or t == max(rows)]


def okx_funding(okx, sym, since):
    """since 之后已经结算的资金费率 [(时间, 费率)]，旧→新。"""
    rows = okx(f"/api/v5/public/funding-rate-history?instId={sym}-USDT-SWAP&limit=400")
    return sorted((int(r["fundingTime"]), float(r.get("realizedRate") or r["fundingRate"]))
                  for r in rows if int(r["fundingTime"]) > since)


def load(path):
    """没有文件才新开账户；文件存在但读不出来就报错，免得悄悄把历史记录清零。"""
    if not os.path.exists(path):
        return None
    with open(path) as f:
        return json.load(f)


def new_state(now):
    return {"started": iso(now), "start_equity": START_EQUITY, "balance": START_EQUITY, "peak": START_EQUITY, "max_dd": 0.0,
            "positions": {}, "closed": [], "stops": {}, "curve": [], "log": [], "seq": 0}


def _log(st, t, sym, act, px, note, pid, pnl=None):
    """pid 是仓位编号，手机提醒靠“账户 + 编号 + 动作”去重（notify.py）。"""
    st["log"].append({"t": iso(t), "sym": sym, "act": act, "price": px, "note": note, "pnl": pnl, "pid": pid})


def _reduce(st, p, qty, px, t, why):
    """平掉 qty；盈亏、手续费计入余额。全部平完时写入成交记录。"""
    qty = min(qty, p["qty"])
    g, c = p["dir"] * (px - p["entry"]) * qty, px * qty * COST
    st["balance"] += g - c
    p["realized"] += g
    p["fees"] += c
    p["qty"] -= qty
    p["exits"].append({"t": iso(t), "price": px, "qty": qty, "why": why})
    if p["qty"] > p["qty0"] * 1e-9:
        return g - c
    net = p["realized"] - p["fees"] - p["funding"]
    st["closed"].append({
        "id": p["id"], "sym": p["sym"], "dir": p["dir"], "opened": p["opened"], "closed": iso(t), "entry": p["entry"],
        "exit": sum(e["price"] * e["qty"] for e in p["exits"]) / sum(e["qty"] for e in p["exits"]),
        "notional": p["entry"] * p["qty0"], "risk": p["risk"], "pnl": net, "r": net / p["risk"], "fees": p["fees"],
        "funding": p["funding"], "tp1": p["tp1_done"], "why": why, "score_in": p["score_in"], "score_out": p.get("score"),
        "days": (t - p["opened_ms"]) / 86_400_000})
    del st["positions"][p["sym"]]
    return net


def _fund(st, p, ft, rate, px):
    """费率为正时多头付、空头收；按结算时还持有的数量计。"""
    pay = p["dir"] * rate * p["qty"] * px
    p["funding"] += pay
    st["balance"] -= pay
    p["fund_to"] = ft


def replay(st, p, bars, funding):
    """逐根检查已收盘的 5 分钟 K 线。同一根里止损和止盈都碰到时按止损算；开盘已越过止损时按开盘价成交。"""
    d, sym = p["dir"], p["sym"]
    fq = [f for f in funding if f[0] > p["fund_to"]]
    for b in bars:
        if not b["done"] or b["t"] < p["checked"]:
            continue
        while fq and fq[0][0] <= b["t"]:
            _fund(st, p, *fq.pop(0), b["o"])
        adv, fav = (b["l"], b["h"]) if d > 0 else (b["h"], b["l"])
        if d * (adv - p["stop"]) <= 0:
            px = b["o"] if d * (b["o"] - p["stop"]) < 0 else p["stop"]
            why = "保本止损" if p["tp1_done"] else "止损"
            net = _reduce(st, p, p["qty"], px, b["t"], why)
            st["stops"][f"{sym}:{d}"] = b["t"] + BAR
            _log(st, b["t"], sym, why, px, f"{'多' if d > 0 else '空'}单全部平仓", p["id"], net)
            return
        if not p["tp1_done"] and d * (fav - p["tp1"]) >= 0:
            net = _reduce(st, p, p["qty0"] * TP1_FRAC, p["tp1"], b["t"], "2R 止盈")
            p["tp1_done"] = True
            p["stop"] = p["entry"] * (1 + d * 2 * COST)
            _log(st, b["t"], sym, "2R 平一半", p["tp1"], "止损移到保本价", p["id"], net)
        p["checked"] = b["t"] + BAR
    for f in fq:   # 刚结算、对应的 K 线还没收盘
        _fund(st, p, *f, bars[-1]["c"])


def heat(st):
    """已有仓位从开仓价到止损还会亏的金额（保本后为 0）。"""
    return sum(max(0.0, p["dir"] * (p["entry"] - p["stop"]) * p["qty"]) for p in st["positions"].values())


def combo(items):
    """关键组合的合计分和有数据的项数。"""
    v = [items[k] for k in COMBO if items.get(k) is not None]
    return sum(v), len(v)


def run(st, coins, now, get_bars, get_funding, entry=ENTRY, min_items=MIN_ITEMS):
    """coins：[{sym, tier, atr, total, n}]。返回 (新状态, 页面数据)。"""
    st = st or new_state(now)
    warn, last, by = [], {}, {c["sym"]: c for c in coins}
    core = [c for c in coins if c["tier"] != "watch"]

    def bars_of(sym, since):
        try:
            b = get_bars(sym, since)
            if not b:
                raise ValueError("没有 K 线")
            if since is not None and b[0]["t"] > since:
                raise ValueError("K 线不连续")
            last[sym] = b[-1]["c"]
            return b
        except Exception as e:
            warn.append(f"{sym} 的 OKX K 线没取到（{type(e).__name__}），本次不处理这个币，下次补查")
            return None

    # 1) 补查止损止盈  2) 分数退出
    for sym, p in list(st["positions"].items()):
        b = bars_of(sym, p["checked"])
        if b is None:
            continue
        try:
            fund = get_funding(sym, p["fund_to"])
        except Exception as e:
            warn.append(f"{sym} 的资金费率没取到（{type(e).__name__}），本次不处理这个币，下次补查")
            continue
        replay(st, p, b, fund)
        if sym not in st["positions"]:
            continue
        p["last"] = last[sym]
        c = by.get(sym)
        why = None
        if c is None:
            why = "移出 15 币名单"
        elif c["n"] >= min_items:
            p["score"] = c["total"]
            if p["dir"] * c["total"] <= EXIT:
                why = "分数退出"
        if why:
            net = _reduce(st, p, p["qty"], last[sym], now, why)
            _log(st, now, sym, why, last[sym], f"净分 {c['total']:+d}" if c else "不再有评分", p["id"], net)

    # 3) 新开仓：总分绝对值大的优先，同分按市值排名
    for c in core:
        if c["sym"] not in last and c["sym"] not in st["positions"]:
            bars_of(c["sym"], None)

    def equity():
        return st["balance"] + sum(p["dir"] * (p["last"] - p["entry"]) * p["qty"] for p in st["positions"].values())

    signals = {}
    for c in sorted(core, key=lambda c: -abs(c["total"])):
        sym, s = c["sym"], c["total"]
        d = 1 if s >= entry else -1 if s <= -entry else 0
        row = signals[sym] = {"sym": sym, "total": s, "dir": d, "state": "", "opened": False}
        if sym in st["positions"]:
            q = st["positions"][sym]
            row["state"] = "持有多单" if q["dir"] > 0 else "持有空单"
            continue
        if not d:
            row["state"] = f"分数未到 ±{entry}"
            continue
        if c["n"] < min_items:
            row["state"] = f"只拿到 {c['n']} 项评分，不开仓"
            continue
        if sym not in last or not c["atr"]:
            row["state"] = "缺少价格或 ATR，不开仓"
            continue
        until = st["stops"].get(f"{sym}:{d}", -math.inf) + COOL_H * 3_600_000
        if now < until:
            row["state"] = f"止损冷却中，到北京时间 {iso(until + 8 * 3_600_000)[5:]}"
            continue
        eq, px = equity(), last[sym]
        dist = STOP_ATR * c["atr"]
        risk = min(RISK * eq, MAX_HEAT * eq - heat(st))
        if risk < MIN_RISK * eq:
            row["state"] = "合计风险已到 6% 上限，不开仓"
            continue
        if dist >= px:
            row["state"] = "波动过大，止损距离超过价格，不开仓"
            continue
        qty = risk / dist
        room = MAX_LEV * eq - sum(p["qty"] * p["last"] for p in st["positions"].values())
        qty = min(qty, max(0.0, room) / (1 + MAX_LEV * COST) / px)   # 扣掉手续费后仍不超过上限
        if qty * px < 10:
            row["state"] = "总杠杆已到 5 倍上限，不开仓"
            continue
        fee = qty * px * COST
        st["balance"] -= fee
        st["seq"] += 1
        st["positions"][sym] = {
            "id": st["seq"], "sym": sym, "dir": d, "opened": iso(now), "opened_ms": now, "entry": px, "qty0": qty, "qty": qty,
            "atr": c["atr"], "stop": px - d * dist, "stop0": px - d * dist, "tp1": px + d * TP1_R * dist, "tp1_done": False,
            "risk": qty * dist, "realized": 0.0, "fees": fee, "funding": 0.0, "exits": [], "score_in": s, "score": s,
            "last": px, "checked": -(-now // BAR) * BAR, "fund_to": now}
        row["state"], row["opened"] = ("本次开多" if d > 0 else "本次开空"), True
        _log(st, now, sym, "开多" if d > 0 else "开空", px, f"净分 {s:+d}，止损 {px - d * dist:.6g}", st["seq"])

    eq = equity()
    st["peak"] = max(st["peak"], eq)
    st["max_dd"] = max(st["max_dd"], 1 - eq / st["peak"])
    st["curve"].append({"t": iso(now), "equity": round(eq, 2), "balance": round(st["balance"], 2)})
    st["updated"] = iso(now)
    return st, view(st, eq, [signals[c["sym"]] for c in core], warn, entry, min_items)


def compare(states):
    """从最晚开始的那个账户的第一次记录起，比较各账户的收益；states：{键: 状态}。"""
    if len(states) < 2 or not all(s and s["curve"] for s in states.values()):
        return None
    ms = lambda t: dt.datetime.strptime(t, "%Y-%m-%d %H:%M").timestamp()
    t0 = max(s["curve"][0]["t"] for s in states.values())
    rows = []
    for key, _, name, *_ in ACCOUNTS:
        s = states.get(key)
        if not s:
            continue
        i = min(range(len(s["curve"])), key=lambda i: abs(ms(s["curve"][i]["t"]) - ms(t0)))   # 同一次更新里各账户只差几秒到几分钟
        c, base, peak, dd = s["curve"][i:], s["curve"][i]["equity"], 0.0, 0.0
        for p in c:
            peak = max(peak, p["equity"])
            dd = max(dd, 1 - p["equity"] / peak)
        cl = [x for x in s["closed"] if x["closed"] > s["curve"][i]["t"]]
        rows.append({"key": key, "name": name, "ret": (c[-1]["equity"] / base - 1) * 100, "dd": dd * 100, "n": len(cl), "wins": sum(x["pnl"] > 0 for x in cl), "open": len(s["positions"]), "k": len(c)})
    return {"since": t0, "runs": min(r.pop("k") for r in rows), "rows": rows}


def view(st, eq, signals, warn, entry=ENTRY, min_items=MIN_ITEMS):
    pos = []
    for p in sorted(st["positions"].values(), key=lambda p: p["opened_ms"]):
        up = p["dir"] * (p["last"] - p["entry"]) * p["qty"]
        net = p["realized"] + up - p["fees"] - p["funding"]
        pos.append({**{k: p[k] for k in ("id", "sym", "dir", "opened", "entry", "last", "stop", "stop0", "tp1", "tp1_done", "risk", "fees",
                                         "funding", "score_in", "score", "atr")},
                    "notional": p["qty"] * p["last"], "margin": p["qty"] * p["last"] / MAX_LEV, "upnl": up, "net": net, "r": net / p["risk"]})
    cl = st["closed"]
    win, los = [c["pnl"] for c in cl if c["pnl"] > 0], [c["pnl"] for c in cl if c["pnl"] <= 0]
    gross = sum(p["notional"] for p in pos)
    side = {}
    for k, d in (("long", 1), ("short", -1)):
        x = [c for c in cl if c["dir"] == d]
        side[k] = {"n": len(x), "wins": sum(c["pnl"] > 0 for c in x), "pnl": sum(c["pnl"] for c in x)}
    return {
        "started": st["started"], "updated": st["updated"], "start_equity": st["start_equity"], "equity": eq, "balance": st["balance"],
        "pnl": eq - st["start_equity"], "pnl_pct": (eq / st["start_equity"] - 1) * 100,
        "realized": sum(c["pnl"] for c in cl), "open_net": sum(p["net"] for p in pos),
        "max_dd": st["max_dd"] * 100, "gross": gross, "lev": gross / eq if eq > 0 else None, "margin": gross / MAX_LEV,
        "heat": heat(st), "heat_pct": heat(st) / eq * 100 if eq > 0 else None,
        "n_closed": len(cl), "wins": len(win), "avg_r": sum(c["r"] for c in cl) / len(cl) if cl else None,
        "pf": sum(win) / -sum(los) if los and sum(los) < 0 else None, "side": side,
        "positions": pos, "closed": sorted(cl, key=lambda c: c["closed"])[::-1][:50],
        "log": sorted(st["log"], key=lambda x: x["t"])[::-1][:20], "curve": st["curve"][-730:], "signals": signals, "warn": warn,
        "rules": {"entry": entry, "min_items": min_items, "exit": EXIT, "stop_atr": STOP_ATR, "tp1_r": TP1_R, "risk": RISK, "max_heat": MAX_HEAT, "max_lev": MAX_LEV,
                  "cool_h": COOL_H, "fee": FEE, "slip": SLIP}}
