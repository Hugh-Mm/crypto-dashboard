"""Hyperliquid 盈利榜前 10 名账户的仓位监测（只看加密货币）。

规则：
- 榜单按累计总盈利（allTime PnL）排名，取前 10 个账户
- 每个账户按仓位价值从大到小，只取加密货币仓位，跳过股票、黄金等（遇到就往下顺延），取满 5 个
- 10 个账户的仓位按"币种 + 方向"合并；同一币种多空分开
- 只查主市场（加密货币永续）；HIP-3 子市场（xyz 等，主要是股票、指数、商品）不计入
"""
import json, os, time, datetime as dt, urllib.request

LB = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
INFO = "https://api.hyperliquid.xyz/info"
UA = {"User-Agent": "crypto-indicator-dashboard/1.0"}
TOP_N, POS_N = 10, 5
NON_CRYPTO = {"PAXG", "XAUT", "XAU", "XAG", "GOLD", "SILVER"}  # 主市场里的黄金类代币


def _get(url, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(UA, **({"Content-Type": "application/json"} if data else {}))
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception:
            if i == 2:
                raise
            time.sleep(3 * (i + 1))


def is_crypto(coin):
    return ":" not in coin and coin.upper() not in NON_CRYPTO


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


WINDOWS = {"allTime": ("累计总盈利", "hl_whales.json"), "month": ("本月盈利", "hl_whales_month.json")}


def perf(r, w):
    return float(dict(r["windowPerformances"]).get(w, {}).get("pnl") or 0)


def collect_all(state_dir, marks=None):
    """下载一次榜单，分别按累计总盈利和本月盈利取前 10 名。"""
    rows = _get(LB, timeout=120)["leaderboardRows"]
    out = {}
    for w in WINDOWS:
        try:
            out[w] = collect(state_dir, marks, rows=rows, window=w)
        except Exception as e:
            out[w] = None
    tops = {w: {a["address"] for a in (v or {}).get("accounts", [])} for w, v in out.items()}
    both = tops.get("allTime", set()) & tops.get("month", set())
    for v in out.values():
        if v:
            for a in v["accounts"]:
                a["in_both"] = a["address"] in both
    return out


def collect(state_dir, marks=None, rows=None, window="allTime"):
    rows = rows if rows is not None else _get(LB, timeout=120)["leaderboardRows"]
    top = sorted(rows, key=lambda r: -perf(r, window))[:TOP_N]
    if marks is None:
        meta, ctxs = _get(INFO, {"type": "metaAndAssetCtxs"})
        marks = {u["name"]: float(c.get("markPx") or 0) for u, c in zip(meta["universe"], ctxs)}

    accounts, agg = [], {}
    for rank, r in enumerate(top, 1):
        addr = r["ethAddress"]
        st = _get(INFO, {"type": "clearinghouseState", "user": addr})
        time.sleep(0.2)
        allpos = [p["position"] for p in st.get("assetPositions", [])]
        allpos.sort(key=lambda p: -float(p.get("positionValue") or 0))
        crypto = [p for p in allpos if is_crypto(p["coin"])]
        picked = []
        for p in crypto[:POS_N]:
            szi = float(p["szi"])
            q = {"coin": p["coin"], "side": "long" if szi > 0 else "short", "size": abs(szi),
                 "value": float(p.get("positionValue") or 0), "entry": float(p.get("entryPx") or 0),
                 "upnl": float(p.get("unrealizedPnl") or 0), "lev": (p.get("leverage") or {}).get("value"),
                 "liq": float(p["liquidationPx"]) if p.get("liquidationPx") else None, "mark": marks.get(p["coin"])}
            picked.append(q)
            k = f'{q["coin"]}|{q["side"]}'
            a = agg.setdefault(k, {"coin": q["coin"], "side": q["side"], "size": 0.0, "value": 0.0, "cost": 0.0,
                                   "upnl": 0.0, "levw": 0.0, "accounts": [], "liqs": []})
            a["size"] += q["size"]
            a["value"] += q["value"]
            a["cost"] += q["size"] * q["entry"]
            a["upnl"] += q["upnl"]
            a["levw"] += (q["lev"] or 0) * q["value"]
            a["accounts"].append(rank)
            if q["liq"]:
                a["liqs"].append(q["liq"])
        accounts.append({"rank": rank, "address": addr, "name": r.get("displayName"),
                         "account_value": float(r.get("accountValue") or 0),
                         "pnl_all": perf(r, "allTime"), "pnl_month": perf(r, "month"), "pnl_week": perf(r, "week"),
                         "pnl_day": perf(r, "day"), "n_crypto": len(crypto), "n_other": len(allpos) - len(crypto),
                         "positions": picked})

    combined = []
    for k, a in agg.items():
        mark = marks.get(a["coin"])
        if a["liqs"]:
            near = max(a["liqs"]) if a["side"] == "long" else min(a["liqs"])
        else:
            near = None
        combined.append({"coin": a["coin"], "side": a["side"], "size": a["size"], "value": a["value"],
                         "entry": a["cost"] / a["size"] if a["size"] else None, "mark": mark, "upnl": a["upnl"],
                         "lev": a["levw"] / a["value"] if a["value"] else None, "accounts": a["accounts"],
                         "nearest_liq": near,
                         "liq_dist_pct": (near / mark - 1) * 100 if near and mark else None})
    combined.sort(key=lambda x: -x["value"])

    # 每日快照，用来看和上一次相比的变化
    path = os.path.join(state_dir, WINDOWS[window][1])
    hist = _load(path, {})
    today = str(dt.datetime.now(dt.timezone.utc).date())
    prev_days = sorted(d for d in hist if d < today)
    prev = hist[prev_days[-1]] if prev_days else None
    for c in combined:
        k = f'{c["coin"]}|{c["side"]}'
        c["prev_value"] = prev.get(k) if prev else None
    hist[today] = {f'{c["coin"]}|{c["side"]}': round(c["value"]) for c in combined}
    for d in sorted(hist)[:-60]:
        del hist[d]
    _save(path, hist)
    closed = []
    if prev:
        cur = set(hist[today])
        closed = [{"coin": k.split("|")[0], "side": k.split("|")[1], "prev_value": v} for k, v in prev.items() if k not in cur]

    net = {}
    for c in combined:
        net[c["coin"]] = net.get(c["coin"], 0) + (c["value"] if c["side"] == "long" else -c["value"])
    return {"accounts": accounts, "combined": combined, "closed": closed, "prev_date": prev_days[-1] if prev_days else None,
            "net": sorted(([k, v] for k, v in net.items()), key=lambda x: -abs(x[1])),
            "long_total": sum(c["value"] for c in combined if c["side"] == "long"),
            "short_total": sum(c["value"] for c in combined if c["side"] == "short"),
            "active": sum(1 for a in accounts if a["positions"]), "ranked_by": WINDOWS[window][0], "window": window}


# ---------------- 评分用：按币汇总两个榜单（去重） ----------------
MIN_NET_USD, MIN_SHARE, MIN_ACCTS = 1e6, 0.65, 2


def coin_view(all_windows):
    """两个榜单合并：同一账户只算一次，用它最大的 5 个加密货币仓位。"""
    seen, per = set(), {}
    for w in ("allTime", "month"):
        data = (all_windows or {}).get(w)
        if not data:
            continue
        for a in data["accounts"]:
            if a["address"] in seen:
                continue
            seen.add(a["address"])
            for q in a["positions"]:
                c = per.setdefault(q["coin"], {"long": 0.0, "short": 0.0, "long_accts": [], "short_accts": []})
                c[q["side"]] += q["value"]
                c[q["side"] + "_accts"].append(a["address"])
    for c in per.values():
        tot = c["long"] + c["short"]
        c["net"] = c["long"] - c["short"]
        c["share"] = max(c["long"], c["short"]) / tot if tot else 0
        dom = "long" if c["long"] >= c["short"] else "short"
        c["dom"] = dom
        c["dom_accts"] = len(set(c[dom + "_accts"]))
        c["signal"] = (1 if dom == "long" else -1) if abs(c["net"]) >= MIN_NET_USD and c["share"] >= MIN_SHARE and c["dom_accts"] >= MIN_ACCTS else 0
    return per, len(seen)
