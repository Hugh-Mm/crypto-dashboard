"""支撑压力、FVG、CME 缺口、大资金足迹、预期波动范围。

输入都是已经拉好的数据（K 线、OKX 持仓和主动买卖量、期权墙），这里只做计算。
K 线格式：{"t": 毫秒, "o","h","l","c": 价格, "qv": 计价成交额, "v": 基础成交量, "tbq": 主动买入成交额或 None}
"""
import math, datetime as dt
from zoneinfo import ZoneInfo

DAY = 86400000

# 每种来源的权重：越常被市场参考、越客观的权重越高
WEIGHTS = {
    "日线前高": 1.0, "日线前低": 1.0, "4H 高点": 0.6, "4H 低点": 0.6,
    "筹码峰": 1.0, "成交最密集价(POC)": 1.2, "主动买入集中": 0.7, "主动卖出集中": 0.7,
    "多单成本区": 0.7, "空单成本区": 0.7, "高点锚定均价": 0.8, "低点锚定均价": 0.8,
    "MA20": 0.4, "MA60": 0.5, "EMA50": 0.5, "MA200": 0.8,
    "上周高点": 0.6, "上周低点": 0.6, "上月高点": 0.8, "上月低点": 0.8, "本月开盘": 0.4, "本周开盘": 0.3,
    "整数关口": 0.4, "日线 FVG": 0.7, "4H FVG": 0.4, "CME 缺口": 0.6, "看涨期权墙": 0.8, "看跌期权墙": 0.8,
}


def utc(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)


def atr(k, n=14):
    trs = [max(k[i]["h"] - k[i]["l"], abs(k[i]["h"] - k[i - 1]["c"]), abs(k[i]["l"] - k[i - 1]["c"])) for i in range(1, len(k))]
    return sum(trs[-n:]) / n if len(trs) >= n else None


# ---------- 价格结构 ----------
def swings(k, left, right, lookback):
    out = []
    start = max(left, len(k) - lookback)
    for i in range(start, len(k) - right):
        h, l = k[i]["h"], k[i]["l"]
        if all(h >= k[j]["h"] for j in range(i - left, i + right + 1)):
            out.append(("high", h, k[i]["t"]))
        if all(l <= k[j]["l"] for j in range(i - left, i + right + 1)):
            out.append(("low", l, k[i]["t"]))
    return out


def period_levels(d1):
    """上周/上月高低点、本周/本月开盘（UTC）。"""
    if not d1:
        return []
    now = utc(d1[-1]["t"])
    wk_start = (now - dt.timedelta(days=now.weekday())).date()
    pwk_start = wk_start - dt.timedelta(days=7)
    m_start = now.date().replace(day=1)
    pm_start = (m_start - dt.timedelta(days=1)).replace(day=1)
    out = []
    pw = [b for b in d1 if pwk_start <= utc(b["t"]).date() < wk_start]
    pm = [b for b in d1 if pm_start <= utc(b["t"]).date() < m_start]
    cw = [b for b in d1 if utc(b["t"]).date() >= wk_start]
    cm = [b for b in d1 if utc(b["t"]).date() >= m_start]
    if pw:
        out += [("上周高点", max(b["h"] for b in pw)), ("上周低点", min(b["l"] for b in pw))]
    if pm:
        out += [("上月高点", max(b["h"] for b in pm)), ("上月低点", min(b["l"] for b in pm))]
    if cw:
        out.append(("本周开盘", cw[0]["o"]))
    if cm:
        out.append(("本月开盘", cm[0]["o"]))
    return out


def round_levels(p):
    """选一个步长，让现价上下 25% 内大约有 3~6 个整数关口。"""
    k = 10 ** math.floor(math.log10(p))
    unit = None
    for base in (5, 2.5, 2, 1, 0.5, 0.25, 0.2, 0.1):
        u = base * k
        if 0.5 * p / u >= 3:
            unit = u
            break
    unit = unit or k / 10
    lo, hi = p * 0.7, p * 1.3
    out, x = [], math.ceil(lo / unit) * unit
    while x <= hi:
        out.append(round(x, 12))
        x += unit
    return out


def fvgs(k, atr_v, min_mult=0.5):
    """三根 K 线的公允价值缺口，并检查后续是否回补。"""
    out = []
    if not atr_v:
        return out
    for i in range(2, len(k)):
        a, c = k[i - 2], k[i]
        if a["h"] < c["l"] and c["l"] - a["h"] >= min_mult * atr_v:
            kind, bot, top = "bull", a["h"], c["l"]
        elif a["l"] > c["h"] and a["l"] - c["h"] >= min_mult * atr_v:
            kind, bot, top = "bear", c["h"], a["l"]
        else:
            continue
        filled_at, rem_lo, rem_hi = None, bot, top
        for j in range(i + 1, len(k)):
            if kind == "bull":
                if k[j]["l"] <= bot:
                    filled_at = j
                    break
                rem_hi = min(rem_hi, k[j]["l"])
            else:
                if k[j]["h"] >= top:
                    filled_at = j
                    break
                rem_lo = max(rem_lo, k[j]["h"])
        out.append({"kind": kind, "lo": bot, "hi": top, "rem_lo": rem_lo, "rem_hi": rem_hi, "t": c["t"], "i": i,
                    "filled": filled_at is not None, "bars_to_fill": (filled_at - i) if filled_at is not None else None})
    return out


def fvg_stats(gaps, n_bars, horizon):
    """形成至少 horizon 根之前的缺口里，horizon 根以内被完全回补的比例。"""
    old = [g for g in gaps if n_bars - 1 - g["i"] >= horizon]
    if not old:
        return None
    hit = [g for g in old if g["filled"] and g["bars_to_fill"] <= horizon]
    fills = sorted(g["bars_to_fill"] for g in old if g["filled"])
    return {"n": len(old), "filled_rate": len(hit) / len(old), "median_bars": fills[len(fills) // 2] if fills else None}


def cme_gaps(h1, min_pct=0.3):
    """BTC CME 周末缺口（用币安现货在 CME 收盘和开盘时刻的价格近似）。"""
    if not h1:
        return []
    chi = ZoneInfo("America/Chicago")
    by_t = {b["t"]: i for i, b in enumerate(h1)}
    first, last = utc(h1[0]["t"]), utc(h1[-1]["t"])
    out = []
    d = first.astimezone(chi).date()
    while d <= last.astimezone(chi).date():
        if d.weekday() == 4:  # 周五
            close_t = dt.datetime(d.year, d.month, d.day, 16, tzinfo=chi)
            sun = d + dt.timedelta(days=2)
            open_t = dt.datetime(sun.year, sun.month, sun.day, 17, tzinfo=chi)
            ci = by_t.get(int((close_t - dt.timedelta(hours=1)).timestamp() * 1000))
            oi = by_t.get(int(open_t.timestamp() * 1000))
            if ci is not None and oi is not None:
                fc, so = h1[ci]["c"], h1[oi]["o"]
                if abs(so / fc - 1) * 100 >= min_pct:
                    lo, hi = min(fc, so), max(fc, so)
                    filled, rem_lo, rem_hi = False, lo, hi
                    for b in h1[oi:]:
                        if so > fc:  # 向上跳空，回落到周五收盘价即回补
                            if b["l"] <= fc:
                                filled = True
                                break
                            rem_hi = min(rem_hi, b["l"])
                        else:
                            if b["h"] >= fc:
                                filled = True
                                break
                            rem_lo = max(rem_lo, b["h"])
                    out.append({"date": str(d), "fri_close": fc, "sun_open": so, "dir": "up" if so > fc else "down",
                                "filled": filled, "lo": rem_lo, "hi": rem_hi})
        d += dt.timedelta(days=1)
    return out


# ---------- 成交与资金 ----------
def profile(k, bins, use_delta=False):
    lo, hi = min(b["l"] for b in k), max(b["h"] for b in k)
    w = (hi - lo) / bins or 1e-12
    vol, dlt = [0.0] * bins, [0.0] * bins
    for b in k:
        a = min(max(int((b["l"] - lo) / w), 0), bins - 1)
        z = min(max(int((b["h"] - lo) / w), 0), bins - 1)
        n = z - a + 1
        for j in range(a, z + 1):
            vol[j] += b["qv"] / n
            if use_delta and b.get("tbq") is not None:
                dlt[j] += (2 * b["tbq"] - b["qv"]) / n
    return lo, w, vol, dlt


def hvns(k, bins=80, top=6):
    lo, w, vol, _ = profile(k, bins)
    sm = [sum(vol[max(0, j - 1):j + 2]) / len(vol[max(0, j - 1):j + 2]) for j in range(bins)]
    mean = sum(sm) / bins
    poc = max(range(bins), key=lambda j: vol[j])
    peaks = [j for j in range(1, bins - 1) if sm[j] >= sm[j - 1] and sm[j] >= sm[j + 1] and sm[j] >= 1.3 * mean and j != poc]
    peaks = sorted(peaks, key=lambda j: -sm[j])[:top]
    zone = lambda j: (lo + j * w, lo + (j + 1) * w)
    return zone(poc), [zone(j) for j in peaks]


def delta_nodes(k, bins=60):
    if not k or k[-1].get("tbq") is None:
        return None
    lo, w, vol, dlt = profile(k, bins, use_delta=True)
    zone = lambda j: (lo + j * w, lo + (j + 1) * w)
    buy = sorted(range(bins), key=lambda j: -dlt[j])[:2]
    sell = sorted(range(bins), key=lambda j: dlt[j])[:2]
    return {"buy": [{"lo": zone(j)[0], "hi": zone(j)[1], "usd": dlt[j]} for j in buy if dlt[j] > 0],
            "sell": [{"lo": zone(j)[0], "hi": zone(j)[1], "usd": dlt[j]} for j in sell if dlt[j] < 0]}


def oi_buildup(h4, venues, bins=40):
    """持仓增加时按当根 K 线的主动买卖方向判断是多单还是空单在建仓，按价位累计名义金额。
    venues：{交易所: {"oi4h": [(毫秒, K 线结束时的持仓币数)], "side4h": {毫秒: 净主动买入}}}。
    每家先各自判断方向，再把金额加到同一组价位上。"""
    bars = {b["t"]: b for b in h4}
    pts, used, t0, t1 = [], {}, None, None
    # 各家历史长度不同，只用所有交易所都有数据的时间段，避免较早的部分只有一家说话
    starts = [max(min(t for t, _ in v["oi4h"]), min(v["side4h"])) for v in (venues or {}).values() if v.get("oi4h") and v.get("side4h")]
    since = max(starts) if starts else 0
    for name, v in (venues or {}).items():
        oi, side, n = sorted(v.get("oi4h") or []), v.get("side4h") or {}, 0
        for (tp, op), (t, o) in zip(oi, oi[1:]):
            b, sd = bars.get(t), side.get(t)
            if t < since or t - tp != 14400000 or not b or sd is None:  # 只用相邻两根，跳过缺口
                continue
            n += 1
            t0, t1 = min(t0 or t, t), max(t1 or t, t)
            if o > op and sd:
                px = (b["h"] + b["l"] + b["c"]) / 3
                pts.append((px, (o - op) * px, "long" if sd > 0 else "short", name))
        if n:
            used[name] = n
    if len(pts) < 5:
        return None
    lo, hi = min(p[0] for p in pts), max(p[0] for p in pts)
    w = (hi - lo) / bins or 1e-12
    acc = {"long": [0.0] * bins, "short": [0.0] * bins}
    for px, usd, sd, _ in pts:
        acc[sd][min(int((px - lo) / w), bins - 1)] += usd
    out = {}
    for sd in ("long", "short"):
        j = max(range(bins), key=lambda j: acc[sd][j])
        if acc[sd][j] > 0:
            by = {}
            for px, usd, s2, name in pts:
                if s2 == sd and min(int((px - lo) / w), bins - 1) == j:
                    by[name] = by.get(name, 0) + usd
            out[sd] = {"lo": lo + j * w, "hi": lo + (j + 1) * w, "usd": acc[sd][j], "total": sum(acc[sd]), "by": by}
    out["days"], out["src"] = round((t1 - t0) / DAY + 1 / 6, 1), list(used)
    return out


def anchored_vwap(d1, lookback=90):
    k = d1[-lookback:]
    if not k or k[-1].get("v") in (None, 0):
        return {}
    ih = max(range(len(k)), key=lambda i: k[i]["h"])
    il = min(range(len(k)), key=lambda i: k[i]["l"])
    def vw(i):
        v = sum(b["v"] for b in k[i:])
        return sum(b["qv"] for b in k[i:]) / v if v else None
    return {"from_high": vw(ih), "high_date": str(utc(k[ih]["t"]).date()), "from_low": vw(il), "low_date": str(utc(k[il]["t"]).date())}


# ---------- 合并成支撑压力区 ----------
def cluster(cands, atr_v, price):
    cands = [c for c in cands if c["hi"] >= price * 0.7 and c["lo"] <= price * 1.3]
    for c in cands:
        c["mid"] = (c["lo"] + c["hi"]) / 2
    cands.sort(key=lambda c: c["mid"])
    groups = []
    for c in cands:
        g = groups[-1] if groups else None
        if g and c["mid"] - g["center"] <= 0.4 * atr_v and max(g["hi"], c["mid"]) - min(g["lo"], c["mid"]) <= 1.2 * atr_v:
            g["m"].append(c)
            ws = sum(x["w"] for x in g["m"])
            g["center"] = sum(x["mid"] * x["w"] for x in g["m"]) / ws
            g["lo"], g["hi"] = min(g["lo"], c["mid"]), max(g["hi"], c["mid"])
        else:
            groups.append({"m": [c], "center": c["mid"], "lo": c["mid"], "hi": c["mid"]})
    zones = []
    for g in groups:
        best = {}
        for x in g["m"]:
            best[x["src"]] = max(best.get(x["src"], 0), x["w"])
        strength = sum(best.values()) + 0.15 * (len(g["m"]) - len(best))
        lo, hi = g["lo"], g["hi"]
        if hi - lo < 0.25 * atr_v:
            lo, hi = g["center"] - 0.125 * atr_v, g["center"] + 0.125 * atr_v
        zones.append({"lo": lo, "hi": hi, "center": g["center"], "strength": round(strength, 2),
                      "label": "强" if strength >= 2.6 else "中" if strength >= 1.6 else "弱",
                      "sources": sorted(best, key=lambda s: -best[s])})
    return zones


def pick(zones, price, n=2, min_strength=1.2):
    sup = sorted([z for z in zones if z["hi"] < price], key=lambda z: -z["hi"])
    res = sorted([z for z in zones if z["lo"] > price], key=lambda z: z["lo"])
    cur = [z for z in zones if z["lo"] <= price <= z["hi"]]
    def choose(lst):
        good = [z for z in lst if z["strength"] >= min_strength][:n]
        return good if good else lst[:1]
    return {"support": choose(sup), "resistance": choose(res), "current": cur[0] if cur else None}


def expected_range(d1, price, dvol=None, days=7):
    rets = [math.log(d1[i]["c"] / d1[i - 1]["c"]) for i in range(len(d1) - 30, len(d1)) if i > 0]
    out = {}
    if len(rets) >= 20:
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
        s = sd * math.sqrt(days)
        out["realized"] = {"lo": price * math.exp(-s), "hi": price * math.exp(s), "sigma_pct": s * 100}
    if dvol:
        s = dvol / 100 * math.sqrt(days / 365)
        out["implied"] = {"lo": price * math.exp(-s), "hi": price * math.exp(s), "sigma_pct": s * 100}
    return out


def build(d1, h4, h1=None, venues=None, ma=None, walls=None, dvol=None, vol_d1=None, cvd_h4=None):
    """返回一个币的全部支撑压力分析结果。"""
    if not d1 or len(d1) < 60:
        return None
    price = d1[-1]["c"]
    a1, a4 = atr(d1), atr(h4) if h4 else None
    cands = []
    add = lambda src, lo, hi=None: cands.append({"src": src, "lo": lo, "hi": hi if hi is not None else lo, "w": WEIGHTS[src]})

    for kind, px, _ in swings(d1, 3, 3, 180):
        add("日线前高" if kind == "high" else "日线前低", px)
    if h4:
        for kind, px, _ in swings(h4, 4, 4, 300):
            add("4H 高点" if kind == "high" else "4H 低点", px)
    vol_d1, cvd_h4 = vol_d1 or d1, cvd_h4 or h4  # 合并多家成交量；价格结构仍用 d1/h4
    poc, peaks = hvns(vol_d1[-180:])
    add("成交最密集价(POC)", *poc)
    for z in peaks:
        add("筹码峰", *z)
    dn = delta_nodes(cvd_h4[-180:]) if cvd_h4 else None
    if dn:
        for z in dn["buy"]:
            add("主动买入集中", z["lo"], z["hi"])
        for z in dn["sell"]:
            add("主动卖出集中", z["lo"], z["hi"])
    ob = oi_buildup(h4, venues) if h4 and venues else None
    if ob:
        if "long" in ob:
            add("多单成本区", ob["long"]["lo"], ob["long"]["hi"])
        if "short" in ob:
            add("空单成本区", ob["short"]["lo"], ob["short"]["hi"])
    av = anchored_vwap(vol_d1)
    if av.get("from_high"):
        add("高点锚定均价", av["from_high"])
    if av.get("from_low"):
        add("低点锚定均价", av["from_low"])
    for name, v in (ma or {}).items():
        if v:
            add(name, v)
    for name, v in period_levels(d1):
        add(name, v)
    for v in round_levels(price):
        add("整数关口", v)
    g1 = fvgs(d1, a1)
    g4 = fvgs(h4, a4) if h4 else []
    act1 = [g for g in g1 if not g["filled"] and len(d1) - 1 - g["i"] <= 120 and g["rem_hi"] - g["rem_lo"] >= 0.25 * a1]
    act4 = [g for g in g4 if not g["filled"] and (g["rem_hi"] - g["rem_lo"]) >= 0.25 * (a4 or 0)]
    for g in act1:
        add("日线 FVG", g["rem_lo"], g["rem_hi"])
    for g in act4:
        add("4H FVG", g["rem_lo"], g["rem_hi"])
    cg = cme_gaps(h1) if h1 else []
    for g in cg:
        if not g["filled"]:
            add("CME 缺口", g["lo"], g["hi"])
    if walls:
        if walls.get("call_wall"):
            add("看涨期权墙", walls["call_wall"])
        if walls.get("put_wall"):
            add("看跌期权墙", walls["put_wall"])

    zones = cluster(cands, a1, price)
    sel = pick(zones, price)
    fmt_g = lambda g, tf: {"tf": tf, "kind": g["kind"], "lo": g["rem_lo"], "hi": g["rem_hi"], "date": str(utc(g["t"]).date())}
    near = lambda gs: sorted(gs, key=lambda g: abs((g["rem_lo"] + g["rem_hi"]) / 2 - price))[:3]
    return {
        "price": price, "atr1d": a1, "zones_all": len(zones),
        "support": sel["support"], "resistance": sel["resistance"], "current": sel["current"],
        "fvg_active": [fmt_g(g, "日线") for g in near(act1)] + [fmt_g(g, "4H") for g in near(act4)],
        "fvg_stats": {"1d": fvg_stats(g1, len(d1), 14), "4h": fvg_stats(g4, len(h4), 42) if h4 else None},
        "cme": cg[-4:],
        "footprint": {"delta": dn, "oi": ob, "avwap": av},
        "range7": expected_range(d1, price, dvol),
    }


# ---------- 支撑压力方向分（单独显示，不计入评分矩阵，也不影响纸上交易） ----------
SPACE_X, STRONG_X, NEAR_ATR, BREAK_DAYS = 2.0, 1.5, 2.0, 3


def breakout(d1, log, sym, price):
    """最近 BREAK_DAYS 根已收盘日线里，收盘越过前一天记录的中 / 强区域，且现价仍在区域外侧。取最近一次。"""
    today = utc(d1[-1]["t"]).date()
    for b in reversed(d1[-1 - BREAK_DAYS:-1]):          # 最后一根是进行中的今天
        day = utc(b["t"]).date()
        zones = [z for z in (log.get(str(day - dt.timedelta(days=1))) or {}).get(sym, []) if z["label"] != "弱"]
        for z in zones:
            if z["side"] == "resistance" and b["c"] > z["hi"] and price > z["hi"]:
                return 1, z, day, (today - day).days
            if z["side"] == "support" and b["c"] < z["lo"] and price < z["lo"]:
                return -1, z, day, (today - day).days
    return 0, None, None, None


def fill_log(log, sym, d1, h4):
    """突破要看前几天的区域。刚开始记录、或币刚进名单时缺的那几天，用截止到当天 0 点（UTC）的 K 线补算，做法和历史回测一致。
    只返回补全后的副本，不写回 levels_log.json，免得混进命中率统计。"""
    out, day_ms = dict(log or {}), 86_400_000
    if not d1 or not h4:
        return out
    now = d1[-1]["t"]                                         # 最后一根是进行中的今天
    for n in range(2, BREAK_DAYS + 2):
        t = now - n * day_ms                                  # 收盘日 b 用 b 前一天的区域
        day = str(utc(t).date())
        if (out.get(day) or {}).get(sym):
            continue
        dd, hh = [b for b in d1 if b["t"] < t], [b for b in h4 if b["t"] + 4 * 3_600_000 <= t]
        if len(dd) < 80 or len(hh) < 60:
            continue
        c = [b["c"] for b in dd]
        p, sma = c[-1], lambda k: sum(c[-k:]) / k
        e = sum(c[:50]) / 50
        for v in c[50:]:
            e += (v - e) * 2 / 51
        ma = {"MA20": sma(20), "MA60": sma(60), "EMA50": e, **({"MA200": sma(200)} if len(c) >= 200 else {})}
        stub = {**dd[-1], "t": t, "o": p, "h": p, "l": p, "c": p, "qv": p * 1e-6, "v": 1e-6, "tbq": p * 5e-7}
        x = build(dd[-299:] + [stub], hh[-300:], ma=ma)
        if x:
            out[day] = {**(out.get(day) or {}), sym: [{"side": k, "lo": z["lo"], "hi": z["hi"], "label": z["label"]} for k in ("support", "resistance") for z in x[k]]}
    return out


def view(L, d1, log, sym):
    """5 项方向判断，合计 ≥ +2 偏多，≤ −2 偏空。"""
    p, a, s, why = L["price"], L["atr1d"], {}, {}
    g = lambda v: f"{v:.5g}" if v < 10000 else f"{v:.0f}"
    S, R = L["support"], L["resistance"]
    if a and (S or R):
        ds = max(0.0, p - S[0]["hi"]) / a if S else math.inf      # 距离以日线 ATR 为单位；没有区域视为很远
        dr = max(0.0, R[0]["lo"] - p) / a if R else math.inf
        s["space"] = 1 if dr >= SPACE_X * max(ds, 0.05) else -1 if ds >= SPACE_X * max(dr, 0.05) else 0
        far = lambda v, n: f"{n} {v:.2f} ATR" if v < math.inf else f"没有{n}区"
        why["space"] = f"离{far(ds, '支撑')}，离{far(dr, '压力')}" + {1: "，离支撑更近、上方空间更大", -1: "，离压力更近、下方空间更大", 0: "，两边差不多"}[s["space"]]
        ss = sum(z["strength"] for z in S if (p - z["hi"]) / a <= NEAR_ATR)
        rs = sum(z["strength"] for z in R if (z["lo"] - p) / a <= NEAR_ATR)
        s["power"] = 0 if not ss and not rs else 1 if ss >= STRONG_X * rs else -1 if rs >= STRONG_X * ss else 0
        why["power"] = f"2 ATR 内支撑强度 {ss:.1f}，压力强度 {rs:.1f}"
    if d1 and len(d1) > BREAK_DAYS:
        d, z, day, ago = breakout(d1, log, sym, p)
        s["brk"] = d
        why["brk"] = (f"{day} 日线收盘{'站上' if d > 0 else '跌破'}{z['label']}{'压力' if d > 0 else '支撑'}区 {g(z['lo'])}–{g(z['hi'])}，现价仍在{'上方' if d > 0 else '下方'}"
                      if d else f"近 {BREAK_DAYS} 天没有日线收盘突破或跌破中、强区域" + (f"（区域从 {min(log)} 开始记录）" if log and len(log) <= BREAK_DAYS else ""))
    ob = (L.get("footprint") or {}).get("oi") or {}
    lo, sh = ob.get("long"), ob.get("short")
    if lo or sh:
        up, dn = bool(sh and p > sh["hi"]), bool(lo and p < lo["lo"])
        s["cost"] = up - dn
        z = lambda x: f"{g(x['lo'])}–{g(x['hi'])}"
        t = ([f"空单成本区 {z(sh)}" + ("，空头被套" if up else "，空头盈利" if p < sh["lo"] else "，现价在区内")] if sh else []) + \
            ([f"多单成本区 {z(lo)}" + ("，多头被套" if dn else "，多头盈利" if p > lo["hi"] else "，现价在区内")] if lo else [])
        why["cost"] = "；".join(t)
    av = (L.get("footprint") or {}).get("avwap") or {}
    h, l = av.get("from_high"), av.get("from_low")
    if h and l:
        s["avwap"] = 1 if p > max(h, l) else -1 if p < min(h, l) else 0
        why["avwap"] = f"高点锚定均价 {g(h)}，低点锚定均价 {g(l)}，现价" + {1: "高于两条", -1: "低于两条", 0: "在两条之间"}[s["avwap"]]
    if not s:
        return None
    t = sum(s.values())
    return {"items": s, "why": why, "total": t, "n": len(s), "dir": 1 if t >= 2 else -1 if t <= -2 else 0,
            "verdict": "偏多" if t >= 2 else "偏空" if t <= -2 else "中性"}
