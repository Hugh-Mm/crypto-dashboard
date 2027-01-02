"""纸上交易：按 9 项总分在核心 10 币上模拟开平仓，不下真实订单。

每次更新依次做：
  1) 用 OKX 永续 5 分钟 K 线补查上次检查以来有没有碰到止损 / 止盈，并按实际结算的费率计资金费
  2) 分数退出：空单总分回到 0 或以上、多单回到 0 或以下时平仓
  3) 新开仓：总分 ≤ −4 开空，≥ +4 开多
前三个账户只有开仓信号不同，其余规则一样；第四个用和 A 相同的信号，换成大户的打法：
  A 评分矩阵：9 项总分，±4 开仓（state/paper.json）
  B 关键组合：均线 + 持仓量 + 资金费率 + 散户多空比，±2 开仓（state/paper_combo.json）
  C 超级评分：12 条共用标准，±5 开仓（state/paper_super.json）
  D 鲸鱼策略：信号同 A；目标 3 倍杠杆，BTC、ETH 各占 1/3，先开一半、反弹 1 ATR 补满；不设止损、不提前止盈，
    只按分数退出，权益不够维持保证金就全部爆仓（state/paper_whale.json，run_whale）
  E 十天止亏：信号和规则同 A，另加：满 10 天还在亏就平（state/paper_10d.json）
  （F 限时止盈 2026-12-24 停用：三段历史里两段更差，见 README；最后的状态留在 state/archive/2026-12-24/paper_714.json，不再更新）
  G 强弱分工：信号和规则同 A，但只做多市值排名前 5、只做空后 5，每笔风险 1.5%（state/paper_sw.json）
  H 五仓策略：信号和退出同 C，但最多 5 仓、每笔风险 1.5%、按市值先后开、只开和 BTC 趋势同方向的，和网页仓位计算器的规则一样（state/paper_five.json）
  I 组合加码：信号同 B，每笔风险 5%，不设合计风险上限、不限仓数；只做实验，看高风险能不能撑住（state/paper_c5.json）
  五仓 3%、五仓 5%（测试区 2）：和 H 完全相同，只把每笔风险提到 3%、5%，合计风险上限同比例提高（state/paper_five3.json、paper_five5.json）
  合并账户（测试区 2）：H 和 J 在同一个账户里都按全额做；新对冲（测试区 2）：同 J，只把强弱换成超级评分（hedge.py）
  J 对冲策略：做多最强 3 个、做空最弱 3 个，每周一调仓；规则和代码在 hedge.py（state/paper_hedge.json）
所有账户起始资金一样，2026-12-24 一起清零重新开始（restart.py）。
状态文件里有全部成交记录，页面用的数据由 run() 返回。
"""
import datetime as dt, json, math, os

START_EQUITY = 20000.0
MAX_LEV = 5.0            # 全部仓位名义价值 / 权益 的上限（全仓模式）
ENTRY = 4                # |总分| ≥ 4 开仓
EXIT = 0                 # 多单 ≤ 0、空单 ≥ 0 平仓
STOP_ATR = 2.0           # 止损距离 = 2 × 日线 ATR(14)，只用已收盘的日线
TP1_R, TP1_FRAC = 2.0, 0.5   # 盈利到 2R 平一半，止损移到保本
RISK, MAX_HEAT = 0.01, 0.08  # 单笔 / 合计到止损的亏损占权益比例
COOL_H = 24              # 止损后同币同方向的冷却时间
FEE, SLIP = 0.0005, 0.0002   # 每边手续费（OKX 普通用户吃单）与滑点
MIN_ITEMS = 7            # 9 项里拿到的少于 7 项时，这个币不开仓、也不按分数平仓
COMBO = ("ma", "oi", "funding", "ls")   # 关键组合：均线定方向，另外三项看拥挤和持仓
COMBO_ENTRY, COMBO_MIN = 2, 4
# (页面数据的键, 状态文件, 名称, 开仓门槛, 至少要有几项数据)
ACCOUNTS = [("paper", "paper.json", "矩阵账户", ENTRY, MIN_ITEMS), ("paper_combo", "paper_combo.json", "组合账户", COMBO_ENTRY, COMBO_MIN),
            ("paper_super", "paper_super.json", "超级账户", 5, 10), ("paper_whale", "paper_whale.json", "鲸鱼策略", ENTRY, MIN_ITEMS),
            ("paper_10d", "paper_10d.json", "十天止亏", ENTRY, MIN_ITEMS),
            ("paper_sw", "paper_sw.json", "强弱分工", ENTRY, MIN_ITEMS), ("paper_five", "paper_five.json", "五仓策略", 5, 10),
            ("paper_c5", "paper_c5.json", "组合加码", COMBO_ENTRY, COMBO_MIN), ("paper_hedge", "paper_hedge.json", "对冲策略", 0, 0),
            ("paper_five3", "paper_five3.json", "五仓 3%", 5, 10), ("paper_five5", "paper_five5.json", "五仓 5%", 5, 10),
            ("paper_both", "paper_both.json", "合并账户", 5, 10), ("paper_hedge2", "paper_hedge2.json", "新对冲", 0, 0)]
HEDGE, HEDGE2, BOTH = "paper_hedge", "paper_hedge2", "paper_both"     # 由 hedge.py 处理
MAIN = "paper_five"       # 只以它为准：手机推送和总览只报它，其他账户当参考
# 规则冻结：期间只修错，不改 MAIN 的开仓、退出、仓位规则和超级评分的条目；test_freeze.py 会核对
# 规则从 2026-12-22 17:36 起冻结；since 是记录的起点：2026-12-24 04:09 所有账户清零重来，笔数从这时数起
FREEZE = {"since": "2026-12-24 04:09", "until": "2027-06-22", "goal": 200}
SIGNAL = {"paper_whale": "paper", "paper_10d": "paper", "paper_sw": "paper", "paper_five": "paper_super", "paper_five3": "paper_super", "paper_five5": "paper_super", "paper_c5": "paper_combo"}   # 信号和哪个账户相同
# 到期规则，只对还没到 2R 的仓位：(满几天, 只平亏损的, 平掉现有仓位的比例, 原因)。到期全平后，等信号消失过一次才再开同方向
LIMITS = {"paper_10d": ((10, True, 1.0, "满 10 天还亏"),)}
WHALE = "paper_whale"
W_LEV, W_MAJOR = 3.0, {"BTC": 1 / 3, "ETH": 1 / 3}   # 目标总杠杆；其余核心币平分剩下的 1/3
W_FIRST, W_ADD_ATR = 0.5, 1.0                         # 先开一半；从开仓后最有利的价格回撤 1 ATR 时补满
W_MMR = 0.01                                          # 权益低于仓位名义价值的 1% 时爆仓
BAR = 300_000            # 5 分钟
COST = FEE + SLIP


OPTS = {**{k: {"limits": v} for k, v in LIMITS.items()}, "paper_sw": {"side": True, "risk": 0.015}, "paper_five": {"max_pos": 5, "risk": 0.015, "with_btc": True},
        "paper_c5": {"risk": 0.05, "max_heat": 9.0}}   # 传给 run() 的额外参数
ZONE2 = {"paper_five3": 0.03, "paper_five5": 0.05}      # 测试区 2：五仓策略只改每笔风险；合计上限同比例提高，不然开不满 5 仓
OPTS.update({k: {**OPTS[MAIN], "risk": r, "max_heat": round(MAX_HEAT * r / OPTS[MAIN]["risk"], 2)} for k, r in ZONE2.items()})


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
    """since（毫秒）起的 5 分钟 K 线，旧→新；最后一根可能未收盘（done=False）。

    中间缺了几根时分两种：历史接口在同一次返回里给出缺口前后两根，说明交易所真没有（停机、维护），可以当作没有成交；给不出来就是接口没返回全。
    第一根不晚于 since，表示从 since 到最新都核对过（正好缺 since 那根时，第一根是缺口前的最后一根）；晚于 since 就是没取全，不能用来查止损。"""
    inst, rows = f"{sym}-USDT-SWAP", {}
    for r in okx(f"/api/v5/market/candles?instId={inst}&bar=5m&limit=300"):
        rows[int(r[0])] = r
    t, pages = max(rows), 0
    while since is not None and t > since:           # 从最新一根往前接，接到 since 为止
        if t - BAR in rows:
            t -= BAR
            continue
        page = {}
        if pages < 100:                              # 漏跑过几次、或者前一根缺了：往前翻一页，从手上这根开始
            page = {int(r[0]): r for r in okx(f"/api/v5/market/history-candles?instId={inst}&bar=5m&limit=100&after={t + 1}")}
        if len(page) < 2 or max(page) != t:          # 和手上这根接不上，或者更早的没有了
            break
        rows, t, pages = {**page, **rows}, sorted(page)[-2], pages + 1
    return [{"t": x, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "done": r[8] == "1"}
            for x, r in sorted(rows.items()) if since is None or x >= t]


def gaps(sym, bars, since):
    """since 之后交易所缺的 K 线，写成页面上的提示。bars 是核对过的 okx_bars 结果。"""
    bj = lambda ms: iso(ms + 8 * 3_600_000)[5:]
    miss = [] if since is None else [(max(a["t"] + BAR, since), b["t"]) for a, b in zip(bars, bars[1:])]
    return [f"{sym} 北京时间 {bj(a)} 到 {bj(b)} 交易所没有 K 线（可能是停机、维护），当作没有成交，其余照常检查" for a, b in miss if a < b]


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


def new_state(now, start=START_EQUITY):
    return {"started": iso(now), "start_equity": start, "balance": start, "peak": start, "max_dd": 0.0,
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
        "notional": p["entry"] * p["qty0"], "risk": p["risk"], "pnl": net, "r": net / p["risk"] if p["risk"] else None,
        "pct": net / p["eq0"] * 100 if p.get("eq0") else None, "fees": p["fees"],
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
    if p.get("style") == "whale":
        for b in bars:
            _whale_bar(st, p, b, fq)
        return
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
            if p.get("cut"):                     # 到期规则已经平过一半，剩下的到 2R 全平
                net = _reduce(st, p, p["qty"], p["tp1"], b["t"], "2R 止盈")
                _log(st, b["t"], sym, "2R 全平", p["tp1"], "之前到期已平一半，剩下的全部止盈", p["id"], net)
                return
            net = _reduce(st, p, p["qty0"] * TP1_FRAC, p["tp1"], b["t"], "2R 止盈")
            p["tp1_done"] = True
            p["stop"] = p["entry"] * (1 + d * 2 * COST)
            _log(st, b["t"], sym, "2R 平一半", p["tp1"], "止损移到保本价", p["id"], net)
        p["checked"] = b["t"] + BAR
    for f in fq:   # 刚结算、对应的 K 线还没收盘
        _fund(st, p, *f, bars[-1]["c"])


def _gross(st):
    return sum(p["qty"] * p["last"] for p in st["positions"].values())


def _equity(st, px=None):
    """按最新价算权益；px：{币: 价格} 用来代替最新价。"""
    return st["balance"] + sum(p["dir"] * ((px or {}).get(s, p["last"]) - p["entry"]) * p["qty"] for s, p in st["positions"].items())


def _whale_bar(st, p, b, fq):
    """鲸鱼仓位走一根已收盘的 5 分钟 K 线：结资金费，分数仍支持时从最有利价回撤 1 ATR 补满另一半。"""
    if not b["done"] or b["t"] < p["checked"]:
        return
    while fq and fq[0][0] <= b["t"]:
        _fund(st, p, *fq.pop(0), b["o"])
    d, (adv, fav) = p["dir"], ((b["l"], b["h"]) if p["dir"] > 0 else (b["h"], b["l"]))
    lim = p["best"] - d * W_ADD_ATR * p["atr"]
    if not p["full"] and d * p["score"] > 0 and d * (adv - lim) <= 0:
        px = b["o"] if d * (b["o"] - lim) < 0 else lim
        room = max(0.0, MAX_LEV * _equity(st) - _gross(st)) / (1 + MAX_LEV * COST)
        q = min(p["qty0"] * (1 - W_FIRST) / W_FIRST, room / px)
        p["full"] = True
        if q * px >= 10:
            fee = q * px * COST
            st["balance"] -= fee
            p["fees"] += fee
            p["entry"] = (p["entry"] * p["qty"] + px * q) / (p["qty"] + q)
            p["qty"] += q
            p["qty0"] = p["qty"]
            _log(st, b["t"], p["sym"], "反弹补满", px, f"均价变为 {p['entry']:.6g}", p["id"])
    p["best"] = max(p["best"], fav) if d > 0 else min(p["best"], fav)
    p["last"], p["checked"] = b["c"], b["t"] + BAR


def heat(st):
    """已有仓位从开仓价到止损还会亏的金额（保本后为 0）。"""
    return sum(max(0.0, p["dir"] * (p["entry"] - p["stop"]) * p["qty"]) for p in st["positions"].values() if p.get("stop"))


def combo(items):
    """关键组合的合计分和有数据的项数。"""
    v = [items[k] for k in COMBO if items.get(k) is not None]
    return sum(v), len(v)


def time_limits(st, p, limits, now):
    """到期规则。全部平掉时返回 True。"""
    for i, (days, losing, frac, why) in enumerate(limits):
        if p["tp1_done"] or i in p.get("lim", []) or now - p["opened_ms"] < days * 86_400_000:
            continue
        px = p["last"]
        net = p["realized"] - p["fees"] - p["funding"] + (p["dir"] * (px - p["entry"]) - px * COST) * p["qty"]   # 现在平掉的净盈亏
        if losing and net >= 0:
            continue
        p.setdefault("lim", []).append(i)
        got = _reduce(st, p, p["qty"] * frac, px, now, why)
        _log(st, now, p["sym"], why, px, "全部平仓" if frac == 1 else "剩下的到 2R 全平，满 14 天没到也全平", p["id"], got)
        if frac == 1:
            st.setdefault("wait", {})[p["sym"]] = p["dir"]
            return True
        p["cut"] = True
    return False


def run(st, coins, now, get_bars, get_funding, entry=ENTRY, min_items=MIN_ITEMS, limits=(), side=False, risk=RISK, max_pos=None, start=START_EQUITY, with_btc=False, max_heat=MAX_HEAT):
    """coins：[{sym, tier, atr, total, n, rank}]。side：只做多排名前一半、只做空后一半。risk：每笔风险。max_pos：最多几仓，设了就按市值排名先后开。start：新开账户时的起始资金。with_btc：只开和 BTC 趋势（coins 里的 trend，价格对 EMA50）同方向的仓。max_heat：合计风险上限。返回 (新状态, 页面数据)。"""
    each = risk
    st = st or new_state(now, start)
    warn, last, by = [], {}, {c["sym"]: c for c in coins}
    core = [c for c in coins if c["tier"] != "watch"]

    def bars_of(sym, since):
        try:
            b = get_bars(sym, since)
            if not b:
                raise ValueError("没有 K 线")
            if since is not None and b[0]["t"] > since:
                raise ValueError("K 线不连续")
            warn.extend(gaps(sym, b, since))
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
        elif limits:
            time_limits(st, p, limits, now)

    # 3) 新开仓：总分绝对值大的优先，同分按市值排名
    for c in core:
        if c["sym"] not in last and c["sym"] not in st["positions"]:
            bars_of(c["sym"], None)

    def equity():
        return st["balance"] + sum(p["dir"] * (p["last"] - p["entry"]) * p["qty"] for p in st["positions"].values())

    signals = {}
    place = {c["sym"]: i for i, c in enumerate(sorted(core, key=lambda c: c.get("rank") or 999))} if side else {}
    half = len(core) // 2
    btc = by.get("BTC", {}).get("trend")
    for c in sorted(core, key=lambda c: (c.get("rank") or 999) if max_pos else -abs(c["total"])):
        sym, s = c["sym"], c["total"]
        d = 1 if s >= entry else -1 if s <= -entry else 0
        row = signals[sym] = {"sym": sym, "total": s, "dir": d, "state": "", "opened": False}
        if c["n"] >= min_items and d != st.get("wait", {}).get(sym, d):
            del st["wait"][sym]                  # 信号消失过了，可以重新开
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
        if side and (place[sym] >= half if d > 0 else place[sym] < len(core) - half):
            row["state"] = f"排名第 {place[sym] + 1}，" + (f"只做空后 {half} 名" if d < 0 else f"只做多前 {half} 名")
            continue
        if with_btc and btc != d:
            row["state"] = f"BTC 趋势{ {1: '向上', -1: '向下', 0: '不明'}.get(btc, '没有数据')}，不{'开多' if d > 0 else '开空'}"
            continue
        if sym not in last or not c["atr"]:
            row["state"] = "缺少价格或 ATR，不开仓"
            continue
        if st.get("wait", {}).get(sym) == d:
            row["state"] = "到期平过仓，等信号消失一次再开"
            continue
        until = st["stops"].get(f"{sym}:{d}", -math.inf) + COOL_H * 3_600_000
        if now < until:
            row["state"] = f"止损冷却中，到北京时间 {iso(until + 8 * 3_600_000)[5:]}"
            continue
        if max_pos and len(st["positions"]) >= max_pos:
            row["state"] = f"已满 {max_pos} 仓，不开仓"
            continue
        eq, px = equity(), last[sym]
        dist = STOP_ATR * c["atr"]
        risk = min(each * eq, max_heat * eq - heat(st))
        if risk < each / 2 * eq:                 # 剩余额度不够半笔就不开
            row["state"] = f"合计风险已到 {max_heat:.0%} 上限，不开仓"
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
    v = view(st, eq, [signals[c["sym"]] for c in core], warn, entry, min_items)
    v["rules"].update(risk=each, side=half if side else None, max_pos=max_pos, with_btc=with_btc, max_heat=max_heat)
    if limits:
        v["rules"]["limits"] = [{"days": x[0], "losing": x[1], "frac": x[2]} for x in limits]
        for q in v["positions"]:                 # 下一个到期时间
            p = st["positions"][q["sym"]]
            nx = next(((d, lo, f) for i, (d, lo, f, _) in enumerate(limits) if i not in p.get("lim", []) and (now - p["opened_ms"] < d * 86_400_000 or lo)), None)
            q.update(cut=bool(p.get("cut")), due=None if p["tp1_done"] or not nx else {"at": iso(p["opened_ms"] + nx[0] * 86_400_000), "losing": nx[1], "frac": nx[2]})
    return st, v


def run_whale(st, coins, now, get_bars, get_funding, entry=ENTRY, min_items=MIN_ITEMS):
    """鲸鱼策略。参数和返回值同 run()。"""
    st = st or new_state(now)
    warn, last, by = [], {}, {c["sym"]: c for c in coins}
    core = [c for c in coins if c["tier"] != "watch"]
    others = max(1, sum(c["sym"] not in W_MAJOR for c in core))
    weight = lambda s: W_MAJOR.get(s, (1 - sum(W_MAJOR.values())) / others)

    def bars_of(sym, since):
        try:
            b = get_bars(sym, since)
            if not b or (since is not None and b[0]["t"] > since):
                raise ValueError("K 线缺失或不连续")
            warn.extend(gaps(sym, b, since))
            last[sym] = b[-1]["c"]
            return b
        except Exception as e:
            warn.append(f"{sym} 的 OKX K 线没取到（{type(e).__name__}），本次不处理这个币，下次补查")

    # 1) 所有仓位按时间一起走：全仓模式下爆仓看的是整个账户
    got = {}
    for sym, p in st["positions"].items():
        b = bars_of(sym, p["checked"])
        if b:
            try:
                fq = [f for f in get_funding(sym, p["fund_to"]) if f[0] > p["fund_to"]]
                got[sym] = ({x["t"]: x for x in b if x["done"] and x["t"] >= p["checked"]}, fq, b)
            except Exception as e:
                last.pop(sym, None)
                warn.append(f"{sym} 的资金费率没取到（{type(e).__name__}），本次不处理这个币，下次补查")
    for t in sorted({t for g in got.values() for t in g[0]}):
        row = {s: g[0][t] for s, g in got.items() if t in g[0]}
        worst = {s: b["l"] if st["positions"][s]["dir"] > 0 else b["h"] for s, b in row.items()}   # 按各币同时到最不利价算，偏保守
        if _equity(st, worst) <= W_MMR * sum(p["qty"] * worst.get(s, p["last"]) for s, p in st["positions"].items()):
            for s, p in list(st["positions"].items()):
                px = worst.get(s, p["last"])
                net = _reduce(st, p, p["qty"], px, t, "爆仓")
                _log(st, t, s, "爆仓", px, "账户权益不够维持保证金，全部强平", p["id"], net)
            st["dead"] = iso(t)
            break
        for s, b in row.items():
            _whale_bar(st, st["positions"][s], b, got[s][1])
    for sym, p in list(st["positions"].items()):
        if sym not in got:
            continue
        for f in got[sym][1]:                    # 刚结算、对应的 K 线还没收盘
            _fund(st, p, *f, last[sym])
        p["last"] = last[sym]
        # 2) 分数退出
        c, why = by.get(sym), None
        if c is None:
            why = "移出 15 币名单"
        elif c["n"] >= min_items:
            p["score"] = c["total"]
            if p["dir"] * c["total"] <= EXIT:
                why = "分数退出"
        if why:
            net = _reduce(st, p, p["qty"], last[sym], now, why)
            _log(st, now, sym, why, last[sym], f"净分 {c['total']:+d}" if c else "不再有评分", p["id"], net)

    # 3) 新开仓：先开目标仓位的一半
    for c in core:
        if c["sym"] not in last and c["sym"] not in st["positions"]:
            bars_of(c["sym"], None)
    signals = {}
    for c in sorted(core, key=lambda c: -abs(c["total"])):
        sym, s = c["sym"], c["total"]
        d = 1 if s >= entry else -1 if s <= -entry else 0
        row = signals[sym] = {"sym": sym, "total": s, "dir": d, "state": "", "opened": False}
        p = st["positions"].get(sym)
        if p:
            row["state"] = f"持有{'多' if p['dir'] > 0 else '空'}单，" + ("已补满" if p["full"] else "等反弹补另一半" if p["dir"] < 0 else "等回落补另一半")
            continue
        if st.get("dead"):
            row["state"] = "账户已爆仓，不再开仓"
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
        eq, px = _equity(st), last[sym]
        qty = min(eq * W_LEV * weight(sym) * W_FIRST, max(0.0, MAX_LEV * eq - _gross(st)) / (1 + MAX_LEV * COST)) / px
        if qty * px < 10:
            row["state"] = "总杠杆已到 5 倍上限，不开仓"
            continue
        fee = qty * px * COST
        st["balance"] -= fee
        st["seq"] += 1
        st["positions"][sym] = {
            "id": st["seq"], "sym": sym, "style": "whale", "dir": d, "opened": iso(now), "opened_ms": now, "entry": px, "qty0": qty, "qty": qty,
            "atr": c["atr"], "best": px, "full": False, "eq0": eq, "risk": None, "tp1_done": False, "realized": 0.0, "fees": fee, "funding": 0.0,
            "exits": [], "score_in": s, "score": s, "last": px, "checked": -(-now // BAR) * BAR, "fund_to": now}
        row["state"], row["opened"] = ("本次开多" if d > 0 else "本次开空") + "，先开一半", True
        _log(st, now, sym, "开多" if d > 0 else "开空", px, f"净分 {s:+d}，先开目标仓位的一半", st["seq"])

    eq = _equity(st)
    st["peak"] = max(st["peak"], eq)
    st["max_dd"] = max(st["max_dd"], 1 - eq / st["peak"])
    st["curve"].append({"t": iso(now), "equity": round(eq, 2), "balance": round(st["balance"], 2)})
    st["updated"] = iso(now)
    v = view(st, eq, [signals[c["sym"]] for c in core], warn, entry, min_items)
    g = _gross(st)
    v.update(heat=None, heat_pct=None, dead=st.get("dead"), liq_move=(eq - W_MMR * g) / g * 100 if g else None)
    v["rules"].update(style="whale", lev=W_LEV, major=sum(W_MAJOR.values()), first=W_FIRST, add_atr=W_ADD_ATR, mmr=W_MMR)
    return st, v


def compare(states):
    """同一起点比较各账户的收益；states：{键: 状态}。起点是 MAIN 开始的时间（没有 MAIN 时用最晚开始的），之后才加入的账户从自己的第一次记录算起，标出 since。"""
    if len(states) < 2 or not all(s and s["curve"] for s in states.values()):
        return None
    ms = lambda t: dt.datetime.strptime(t, "%Y-%m-%d %H:%M").timestamp()
    t0 = states[MAIN]["curve"][0]["t"] if MAIN in states else max(s["curve"][0]["t"] for s in states.values())
    rows, runs = [], []
    for key, _, name, *_ in ACCOUNTS:
        s = states.get(key)
        if not s:
            continue
        late = ms(s["curve"][0]["t"]) - ms(t0) > 1800                # 同一次更新里各账户只差几秒到几分钟
        i = 0 if late else min(range(len(s["curve"])), key=lambda i: abs(ms(s["curve"][i]["t"]) - ms(t0)))
        c, base, peak, dd = s["curve"][i:], s["curve"][i]["equity"], 0.0, 0.0
        for p in c:
            peak = max(peak, p["equity"])
            dd = max(dd, 1 - p["equity"] / peak)
        cl = [x for x in s["closed"] if x["closed"] > s["curve"][i]["t"]]
        if not late:
            runs.append(len(c))
        rows.append({"key": key, "name": name, "ret": (c[-1]["equity"] / base - 1) * 100, "dd": dd * 100, "n": len(cl), "wins": sum(x["pnl"] > 0 for x in cl), "open": len(s["positions"]),
                     **({"since": s["curve"][0]["t"]} if late else {})})
    return {"since": t0, "runs": min(runs), "rows": rows}


def frozen_closed(st):
    """规则冻结后开、已经平掉的全部单子，只留网页对照要用的字段。w 是止损距离占开仓价的比例。"""
    return [{**{k: c[k] for k in ("sym", "dir", "opened", "closed", "entry", "r", "why")}, "w": c["risk"] / c["notional"] if c.get("risk") and c["notional"] else None}
            for c in st["closed"] if c["opened"] >= FREEZE["since"]]


def view(st, eq, signals, warn, entry=ENTRY, min_items=MIN_ITEMS):
    pos = []
    for p in sorted(st["positions"].values(), key=lambda p: p["opened_ms"]):
        up = p["dir"] * (p["last"] - p["entry"]) * p["qty"]
        net = p["realized"] + up - p["fees"] - p["funding"]
        pos.append({**{k: p.get(k) for k in ("id", "sym", "dir", "opened", "entry", "last", "stop", "stop0", "tp1", "tp1_done", "risk", "fees",
                                         "funding", "score_in", "score", "atr")},
                    "notional": p["qty"] * p["last"], "margin": p["qty"] * p["last"] / MAX_LEV, "upnl": up, "net": net, "r": net / p["risk"] if p["risk"] else None,
                    **({"full": p["full"], "pct": net / p["eq0"] * 100, "add_px": None if p["full"] else p["best"] - p["dir"] * W_ADD_ATR * p["atr"]} if p.get("style") == "whale" else {})})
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
        "n_closed": len(cl), "n_frozen": sum(c["opened"] >= FREEZE["since"] for c in cl), "wins": len(win), "avg_r": sum(c["r"] for c in cl) / len(cl) if cl and all(c["r"] is not None for c in cl) else None,
        "pf": sum(win) / -sum(los) if los and sum(los) < 0 else None, "side": side,
        "positions": pos, "closed": sorted(cl, key=lambda c: c["closed"])[::-1][:50],
        "log": sorted(st["log"], key=lambda x: x["t"])[::-1][:20], "curve": st["curve"][-730:], "signals": signals, "warn": warn,
        "rules": {"entry": entry, "min_items": min_items, "exit": EXIT, "stop_atr": STOP_ATR, "tp1_r": TP1_R, "risk": RISK, "max_heat": MAX_HEAT, "max_lev": MAX_LEV,
                  "cool_h": COOL_H, "fee": FEE, "slip": SLIP}}
