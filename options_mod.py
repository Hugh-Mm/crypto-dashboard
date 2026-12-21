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
    out["calendar"] = cal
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
        unusual.append({"name": r["name"], "typ": r["typ"], "k": r["k"], "exp": r["exp_s"], "vol": r["vol"], "usd": usd,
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
    return out
