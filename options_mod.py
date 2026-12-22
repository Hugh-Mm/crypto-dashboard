"""BTC / ETH 期权分析（Deribit 公开接口）。

输出：Put/Call（持仓和 24h 交易量）、25-delta 偏度、期限结构、看涨/看跌期权墙、到期日历（含最大痛点）、
异常交易量（含持仓变化判断新建仓还是平仓）、DVOL，以及每日历史记录用于看趋势。
"""
import json, math, os, time, datetime as dt, urllib.request

DERIBIT = "https://www.deribit.com/api/v2/public"


def _get(path):
    req = urllib.request.Request(DERIBIT + path, headers={"User-Agent": "crypto-indicator-dashboard/1.0"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())["result"]
        except Exception:
            if i == 2:
                raise
            time.sleep(3 * (i + 1))


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


def max_pain(rows):
    strikes = {}
    for r in rows:
        s = strikes.setdefault(r["k"], {"C": 0, "P": 0})
        s[r["typ"]] += r["oi"]
    if not strikes:
        return None
    return min(strikes, key=lambda x: sum(v["C"] * max(0, x - k) + v["P"] * max(0, k - x) for k, v in strikes.items()))


def analyze(cur, state_dir):
    now = dt.datetime.now(dt.timezone.utc)
    today = str(now.date())
    spot = _get(f"/get_index_price?index_name={cur.lower()}_usd")["index_price"]
    book = _get(f"/get_book_summary_by_currency?currency={cur}&kind=option")
    rows = []
    for b in book:
        p = b["instrument_name"].split("-")
        if len(p) != 4:
            continue
        exp = dt.datetime.strptime(p[1], "%d%b%y").replace(hour=8, tzinfo=dt.timezone.utc)
        T = (exp - now).total_seconds() / (365 * 86400)
        if T <= 0:
            continue
        rows.append({"name": b["instrument_name"], "exp": exp, "exp_s": str(exp.date()), "days": T * 365, "T": T,
                     "k": float(p[2]), "typ": p[3], "oi": float(b.get("open_interest") or 0),
                     "vol": float(b.get("volume") or 0), "iv": b.get("mark_iv"), "F": b.get("underlying_price") or spot})
    for r in rows:  # 远期 delta（忽略贴现）
        if r["iv"] and r["T"] > 0:
            s = r["iv"] / 100
            d1 = (math.log(r["F"] / r["k"]) + 0.5 * s * s * r["T"]) / (s * math.sqrt(r["T"]))
            r["delta"] = _ncdf(d1) if r["typ"] == "C" else _ncdf(d1) - 1
        else:
            r["delta"] = None

    calls = [r for r in rows if r["typ"] == "C"]
    puts = [r for r in rows if r["typ"] == "P"]
    out = {"spot": spot, "date": today}
    out["pc_oi"] = sum(r["oi"] for r in puts) / (sum(r["oi"] for r in calls) or 1)
    out["pc_vol"] = sum(r["vol"] for r in puts) / (sum(r["vol"] for r in calls) or 1)
    out["oi_total_usd"] = sum(r["oi"] for r in rows) * spot
    out["vol_24h_usd"] = sum(r["vol"] for r in rows) * spot

    exps = sorted({(r["exp_s"], round(r["days"], 1)) for r in rows}, key=lambda e: e[1])

    # 期限结构：每个到期日的平值隐含波动率
    term = []
    for e, days in exps:
        if days > 200:
            continue
        er = [r for r in rows if r["exp_s"] == e and r["iv"]]
        if not er:
            continue
        F = er[0]["F"]
        kk = min({r["k"] for r in er}, key=lambda k: abs(k - F))
        ivs = [r["iv"] for r in er if r["k"] == kk]
        term.append({"exp": e, "days": days, "atm_iv": sum(ivs) / len(ivs)})
    out["term"] = term

    def near(target):
        c = [t for t in term if t["days"] >= 2]
        return min(c, key=lambda t: abs(t["days"] - target)) if c else None

    t7, t30, t90 = near(7), near(30), near(90)
    out["atm_iv"] = {"7d": t7, "30d": t30, "90d": t90}
    out["term_inverted"] = bool(t7 and t30 and t7["atm_iv"] > t30["atm_iv"] + 1)

    # 25-delta 偏度 = 看跌隐含波动率 − 看涨隐含波动率（正值说明下跌保护更贵）
    def skew(t):
        if not t:
            return None
        er = [r for r in rows if r["exp_s"] == t["exp"] and r["delta"] is not None and r["iv"]]
        c = [r for r in er if r["typ"] == "C"]
        p = [r for r in er if r["typ"] == "P"]
        if not c or not p:
            return None
        cc = min(c, key=lambda r: abs(r["delta"] - 0.25))
        pp = min(p, key=lambda r: abs(r["delta"] + 0.25))
        return {"exp": t["exp"], "days": t["days"], "skew": pp["iv"] - cc["iv"], "put_k": pp["k"], "put_iv": pp["iv"],
                "call_k": cc["k"], "call_iv": cc["iv"]}
    out["skew"] = {"7d": skew(t7), "30d": skew(t30)}

    # 期权墙：60 天内到期的合约，按行权价合计持仓
    by_k = {}
    for r in rows:
        if r["days"] <= 60:
            s = by_k.setdefault(r["k"], {"C": 0.0, "P": 0.0, "Cv": 0.0, "Pv": 0.0})
            s[r["typ"]] += r["oi"]
            s[r["typ"] + "v"] += r["vol"]
    top = lambda typ: sorted(([k, v[typ]] for k, v in by_k.items()), key=lambda x: -x[1])[:5]
    out["top_call_strikes"] = [{"k": k, "oi": oi, "usd": oi * spot} for k, oi in top("C")]
    out["top_put_strikes"] = [{"k": k, "oi": oi, "usd": oi * spot} for k, oi in top("P")]
    above = [(k, v["C"]) for k, v in by_k.items() if k > spot]
    below = [(k, v["P"]) for k, v in by_k.items() if k < spot]
    out["call_wall"] = max(above, key=lambda x: x[1])[0] if above else None
    out["put_wall"] = max(below, key=lambda x: x[1])[0] if below else None
    # 近处期权墙：现价 ±15% 以内持仓最大的行权价，用于支撑压力计算
    na = [(k, v["C"]) for k, v in by_k.items() if spot < k <= spot * 1.15]
    nb = [(k, v["P"]) for k, v in by_k.items() if spot * 0.85 <= k < spot]
    out["near_call_wall"] = max(na, key=lambda x: x[1])[0] if na else None
    out["near_put_wall"] = max(nb, key=lambda x: x[1])[0] if nb else None

    # 到期日历：未来 28 天
    cal = []
    total_oi = sum(r["oi"] for r in rows) or 1
    for e, days in exps:
        if days > 28:
            continue
        er = [r for r in rows if r["exp_s"] == e]
        oi = sum(r["oi"] for r in er)
        c_oi = sum(r["oi"] for r in er if r["typ"] == "C")
        d = dt.date.fromisoformat(e)
        last_friday = d.weekday() == 4 and (d + dt.timedelta(days=7)).month != d.month
        cal.append({"exp": e, "days": days, "oi": oi, "usd": oi * spot, "share": oi / total_oi,
                    "pc": (oi - c_oi) / (c_oi or 1), "max_pain": max_pain(er),
                    "big": last_friday or oi / total_oi >= 0.15, "monthly": last_friday})
    for c in cal:
        c["mp_dist_pct"] = (c["max_pain"] / spot - 1) * 100 if c["max_pain"] else None
        c["mp_grade"] = mp_grade(c["days"], c["mp_dist_pct"], c["share"])
    out["calendar"] = cal

    # 行权价阶梯：60 天内到期，现价 ±35% 以内，按看涨+看跌持仓取前 14 个价位，再按价格从高到低排
    near_k = [(k, v) for k, v in by_k.items() if spot * 0.65 <= k <= spot * 1.35]
    near_k = sorted(near_k, key=lambda kv: -(kv[1]["C"] + kv[1]["P"]))[:14]
    out["ladder"] = [{"k": k, "call_usd": v["C"] * spot, "put_usd": v["P"] * spot, "call_vol_usd": v["Cv"] * spot,
                      "put_vol_usd": v["Pv"] * spot} for k, v in sorted(near_k, key=lambda kv: -kv[0])]

    # 7 天内持仓最大的到期日：最大痛点有效性、痛点曲线、按现价交割、近处钉价位
    wk = [c for c in cal if c["days"] <= 7]
    focus = max(wk, key=lambda c: c["oi"]) if wk else None
    out["mp_focus"] = None
    if focus:
        er = [r for r in rows if r["exp_s"] == focus["exp"]]
        ks = sorted({r["k"] for r in er})
        pay = lambda x: sum(r["oi"] * (max(0, x - r["k"]) if r["typ"] == "C" else max(0, r["k"] - x)) for r in er) * 1
        grid = [k for k in ks if spot * 0.6 <= k <= spot * 1.6]
        curve = [[k, pay(k)] for k in grid]  # 美元：持仓（币）×（结算价与行权价之差）
        c_itm = sum(r["oi"] for r in er if r["typ"] == "C" and r["k"] < spot)
        c_otm = sum(r["oi"] for r in er if r["typ"] == "C" and r["k"] >= spot)
        p_itm = sum(r["oi"] for r in er if r["typ"] == "P" and r["k"] > spot)
        p_otm = sum(r["oi"] for r in er if r["typ"] == "P" and r["k"] <= spot)
        pin = [(k, sum(r["oi"] for r in rows if r["days"] <= 7 and r["k"] == k)) for k in {r["k"] for r in rows if r["days"] <= 7}
               if abs(k / spot - 1) <= 0.05]
        out["mp_focus"] = dict(focus, curve=curve, payout_at_spot_usd=pay(spot),
                               payout_at_mp_usd=pay(focus["max_pain"]) if focus["max_pain"] else None,
                               calls_itm=c_itm, calls_otm=c_otm, puts_itm=p_itm, puts_otm=p_otm,
                               pin=max(pin, key=lambda x: x[1])[0] if pin else None)
    main = max(cal, key=lambda c: c["oi"]) if cal else None
    out["main_expiry"], out["max_pain"] = (main["exp"], main["max_pain"]) if main else (None, None)
    out["pc_ratio"] = out["pc_oi"]

    # DVOL
    ms = int(now.timestamp() * 1000)
    dv = _get(f"/get_volatility_index_data?currency={cur}&resolution=1D&start_timestamp={ms - 10 * 86400000}&end_timestamp={ms}")["data"]
    out["dvol"] = dv[-1][4] if dv else None
    out["dvol_7d_ago"] = dv[-8][4] if len(dv) >= 8 else None

    # 异常交易量：对比自己保存的前几天记录；同时看持仓变化
    st_path = os.path.join(state_dir, f"options_{cur}.json")
    st = _load(st_path, {})
    prev_days = sorted(d for d in st if d < today)[-7:]
    yday = prev_days[-1] if prev_days else None
    min_usd = 3e6 if cur == "BTC" else 1e6
    unusual = []
    for r in rows:
        usd = r["vol"] * spot
        if usd < min_usd:
            continue
        hist = [st[d].get(r["name"], [0, 0])[1] for d in prev_days]
        if len(hist) >= 3:
            med = sorted(hist)[len(hist) // 2]
            ratio = r["vol"] / med if med > 0 else None
            flag = ratio is None or ratio >= 3
            basis = f"约为前 {len(hist)} 天中位数的 {ratio:.1f} 倍" if ratio else f"前 {len(hist)} 天几乎没有成交"
        else:
            flag = r["oi"] > 0 and r["vol"] >= 0.3 * r["oi"]
            basis = f"24h 成交量达到持仓的 {r['vol'] / r['oi'] * 100:.0f}%（历史记录不足 3 天）" if r["oi"] else "新合约"
        if not flag:
            continue
        doi = r["oi"] - st[yday][r["name"]][0] if yday and r["name"] in st[yday] else None
        action = "新建仓" if doi is not None and doi > 0.2 * r["vol"] else "平仓" if doi is not None and doi < -0.2 * r["vol"] else "换手为主" if doi is not None else "持仓变化未知"
        direction = ("偏多" if r["typ"] == "C" else "偏空") if action == "新建仓" else "无方向"
        unusual.append({"name": r["name"], "typ": r["typ"], "k": r["k"], "exp": r["exp_s"], "vol": r["vol"], "usd": usd, "direction": direction,
                        "oi": r["oi"], "doi": doi, "action": action, "basis": basis})
    out["unusual"] = sorted(unusual, key=lambda u: -u["usd"])[:8]
    st[today] = {r["name"]: [round(r["oi"], 2), round(r["vol"], 2)] for r in rows}
    for d in sorted(st)[:-10]:
        del st[d]
    _save(st_path, st)

    # 每日情绪历史（看趋势）
    hp = os.path.join(state_dir, "options_history.json")
    h = _load(hp, {})
    hc = h.setdefault(cur, {})
    hc[today] = {"skew30": (out["skew"]["30d"] or {}).get("skew"), "pc_oi": out["pc_oi"], "pc_vol": out["pc_vol"],
                 "atm30": (t30 or {}).get("atm_iv"), "dvol": out["dvol"]}
    for d in sorted(hc)[:-120]:
        del hc[d]
    _save(hp, h)
    past = [d for d in sorted(hc) if d <= str(now.date() - dt.timedelta(days=7))]
    out["week_ago"] = hc[past[-1]] if past else None
    out["history_days"] = len(hc)
    out["score"] = score_options(out, spot)
    return out


def mp_grade(days, dist, share):
    if dist is None:
        return "弱"
    if days <= 3 and abs(dist) <= 5 and share >= 0.15:
        return "强"
    if days <= 7 and abs(dist) <= 10 and share >= 0.10:
        return "中"
    return "弱"


def score_options(o, spot):
    """期权 7 项打分：+1 偏多，−1 偏空，0 中性。"""
    items, why, extreme = {}, {}, []
    sk = ((o.get("skew") or {}).get("30d") or {}).get("skew")
    if sk is not None:
        items["skew"] = 1 if sk <= -2 else -1 if sk >= 5 else 0
        why["skew"] = f"30 天偏度 {sk:.2f}：" + ("看涨期权更贵，偏多" if sk <= -2 else "下跌保护明显更贵，偏空" if sk >= 5 else "多空保护价格接近")
        if sk >= 15:
            extreme.append("偏度极高")
    pco = o.get("pc_oi")
    if pco is not None:
        items["pc_oi"] = 1 if pco <= 0.6 else -1 if pco >= 1.0 else 0
        why["pc_oi"] = f"持仓 Put/Call {pco:.2f}：" + ("看涨持仓明显占优" if pco <= 0.6 else "看跌持仓占优" if pco >= 1.0 else "看涨略多，不算极端")
    pcv = o.get("pc_vol")
    if pcv is not None:
        items["pc_vol"] = 1 if pcv <= 0.7 else -1 if pcv >= 1.2 else 0
        why["pc_vol"] = f"24h 成交 Put/Call {pcv:.2f}：" + ("今天主要在买看涨" if pcv <= 0.7 else "今天主要在买看跌" if pcv >= 1.2 else "多空成交接近")
        if pcv >= 1.5:
            extreme.append("成交 Put/Call 极高")
    iv = o.get("atm_iv") or {}
    t7, t30 = (iv.get("7d") or {}).get("atm_iv"), (iv.get("30d") or {}).get("atm_iv")
    if t7 is not None and t30 is not None:
        inv = t7 > t30 + 2
        items["term"] = (1 if sk is not None and sk <= -2 else -1 if sk is not None and sk >= 5 else 0) if inv else 0
        why["term"] = f"7 天 {t7:.1f} / 30 天 {t30:.1f}：" + (("近月倒挂且偏度偏空，预期短期大跌" if items["term"] < 0 else "近月倒挂且偏度偏多，预期短期大涨" if items["term"] > 0 else "近月倒挂，但方向不明确") if inv else "没有倒挂，市场没有预期短期剧烈波动")
    dv, dv7 = o.get("dvol"), o.get("dvol_7d_ago")
    if dv and dv7:
        ch = (dv / dv7 - 1) * 100
        items["dvol"] = 1 if ch <= -5 else -1 if ch >= 5 else 0
        why["dvol"] = f"DVOL {dv7:.1f} → {dv:.1f}（{ch:+.1f}%）：" + ("恐慌在缓解" if ch <= -5 else "恐慌在加剧" if ch >= 5 else "波动预期变化不大")
    cw, pw = o.get("near_call_wall"), o.get("near_put_wall")
    if cw and pw:
        du, dd = cw - spot, spot - pw
        items["walls"] = 1 if dd < du / 2 else -1 if du < dd / 2 else 0
        why["walls"] = f"看跌墙 {pw:,.0f}（{-dd / spot * 100:.1f}%）/ 看涨墙 {cw:,.0f}（+{du / spot * 100:.1f}%）：" + ("靠近看跌墙，下方有支撑" if items["walls"] > 0 else "靠近看涨墙，上方有压制" if items["walls"] < 0 else "在两道墙中间")
    f = o.get("mp_focus")
    if f and f.get("max_pain"):
        g, d = f["mp_grade"], f["mp_dist_pct"]
        items["max_pain"] = (1 if d > 0 else -1 if d < 0 else 0) if g in ("强", "中") else 0
        why["max_pain"] = f"{f['exp'][5:]} 到期（{f['days']:.1f} 天，占持仓 {f['share'] * 100:.0f}%）最大痛点 {f['max_pain']:,.0f}，离现价 {d:+.1f}%，有效性{g}" + (("，价格可能被拉" + ("高" if d > 0 else "低")) if g in ("强", "中") else "，不计方向")
    else:
        items["max_pain"], why["max_pain"] = 0, "7 天内没有到期日"
    total = sum(items.values())
    return {"items": items, "why": why, "total": total, "n": len(items),
            "verdict": "偏多" if total >= 3 else "偏空" if total <= -3 else "中性",
            "bull": sum(1 for v in items.values() if v > 0), "bear": sum(1 for v in items.values() if v < 0),
            "neutral": sum(1 for v in items.values() if v == 0), "extreme": extreme}
