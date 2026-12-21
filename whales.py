"""Hyperliquid 盈利榜大资金账户的多空情绪（只统计评分矩阵里的币）。

选账户（累计总盈利榜、本月盈利榜各自独立）：
- 按盈利从高到低往下找，最多到第 100 名，不硬凑
- 跳过账户规模 > $10 亿的疑似系统账户
- 只要"加密货币仓位总价值 ≥ $500 万"的账户（股票、黄金、HIP-3 子市场不计入），找满 10 个为止
- 空仓账户自然被跳过；它们之后重新开仓，下次运行就会重新计入

统计：
- 每个入选账户在评分矩阵币上的全部仓位，不论大小，按币种和方向按金额合计
- 打分用的"同方向账户数"只计入 ≥ $10 万的仓位
"""
import json, os, time, datetime as dt, urllib.request, urllib.error

LB = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
INFO = "https://api.hyperliquid.xyz/info"
UA = {"User-Agent": "crypto-indicator-dashboard/1.0"}
TOP_N, MAX_RANK = 10, 100
MIN_CRYPTO_USD = 5e6
MAX_ACCOUNT_USD = 1e9
COUNT_MIN_USD = 1e5
MIN_NET_USD, MIN_SHARE, MIN_ACCTS = 1e6, 0.65, 3
NON_CRYPTO = {"PAXG", "XAUT", "XAU", "XAG", "GOLD", "SILVER"}
WINDOWS = {"allTime": ("累计总盈利", "hl_whales.json"), "month": ("本月盈利", "hl_whales_month.json")}


def _get(url, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(UA, **({"Content-Type": "application/json"} if data else {}))
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if i == 5:
                raise
            time.sleep(10 * (i + 1) if e.code == 429 else 3 * (i + 1))
        except Exception:
            if i == 5:
                raise
            time.sleep(3 * (i + 1))


def is_crypto(coin):
    return ":" not in coin and coin.upper() not in NON_CRYPTO


def to_sym(coin):
    """Hyperliquid 的 1000 倍合约（kPEPE、kSHIB、kBONK）对应到原币。"""
    return coin[1:] if coin.startswith("k") and coin[1:].isupper() else coin


def perf(r, w):
    return float(dict(r["windowPerformances"]).get(w, {}).get("pnl") or 0)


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


def _positions(addr, cache):
    if addr not in cache:
        st = _get(INFO, {"type": "clearinghouseState", "user": addr})
        cache[addr] = [p["position"] for p in st.get("assetPositions", [])]
        time.sleep(0.35)
    return cache[addr]


def _window(rows, window, matrix, marks, cache, state_dir):
    ranked = sorted(rows, key=lambda r: -perf(r, window))[:MAX_RANK]
    accounts, scanned = [], 0
    for rank, r in enumerate(ranked, 1):
        if len(accounts) >= TOP_N:
            break
        scanned = rank
        if float(r.get("accountValue") or 0) > MAX_ACCOUNT_USD:
            continue
        pos = [p for p in _positions(r["ethAddress"], cache) if is_crypto(p["coin"])]
        crypto_total = sum(float(p.get("positionValue") or 0) for p in pos)
        if crypto_total < MIN_CRYPTO_USD:
            continue
        mine, outside_v, outside_n = [], 0.0, 0
        for p in pos:
            v = float(p.get("positionValue") or 0)
            sym = to_sym(p["coin"])
            if sym not in matrix:
                outside_v += v
                outside_n += 1
                continue
            szi = float(p["szi"])
            mine.append({"coin": sym, "side": "long" if szi > 0 else "short", "value": v, "size": abs(szi),
                         "entry": float(p.get("entryPx") or 0), "upnl": float(p.get("unrealizedPnl") or 0),
                         "lev": (p.get("leverage") or {}).get("value"), "mark": marks.get(p["coin"]),
                         "liq": float(p["liquidationPx"]) if p.get("liquidationPx") else None})
        mine.sort(key=lambda q: -q["value"])
        accounts.append({"rank": rank, "seq": len(accounts) + 1, "address": r["ethAddress"], "name": r.get("displayName"),
                         "account_value": float(r.get("accountValue") or 0), "crypto_total": crypto_total,
                         "pnl_all": perf(r, "allTime"), "pnl_month": perf(r, "month"), "pnl_week": perf(r, "week"),
                         "positions": mine, "outside_value": outside_v, "outside_n": outside_n})
    sent = aggregate(accounts, matrix)

    # 和上一天比较：每个币的多空金额，以及名单的进出
    path = os.path.join(state_dir, WINDOWS[window][1])
    hist = _load(path, {})
    today = str(dt.datetime.now(dt.timezone.utc).date())
    prev_days = sorted(d for d in hist if d < today and isinstance(hist[d], dict) and "coins" in hist[d])
    prev = hist[prev_days[-1]] if prev_days else None
    for c in sent:
        p = (prev or {}).get("coins", {}).get(c["coin"]) if prev else None
        c["prev_net"] = p["net"] if p else None
    cur_addrs = [a["address"] for a in accounts]
    joined = [a["address"] for a in accounts if prev and a["address"] not in prev.get("accounts", [])]
    left = [x for x in (prev or {}).get("accounts", []) if x not in cur_addrs]
    hist[today] = {"accounts": cur_addrs, "coins": {c["coin"]: {"long": round(c["long"]), "short": round(c["short"]), "net": round(c["net"])} for c in sent}}
    for d in sorted(hist)[:-60]:
        del hist[d]
    _save(path, hist)
    for a in accounts:
        a["new"] = a["address"] in joined
    return {"accounts": accounts, "sentiment": sent, "scanned": scanned, "found": len(accounts),
            "left": left, "prev_date": prev_days[-1] if prev_days else None,
            "long_total": sum(c["long"] for c in sent), "short_total": sum(c["short"] for c in sent),
            "ranked_by": WINDOWS[window][0], "window": window}


def aggregate(accounts, matrix):
    per = {}
    for a in accounts:
        for q in a["positions"]:
            c = per.setdefault(q["coin"], {"coin": q["coin"], "long": 0.0, "short": 0.0, "long_accts": set(), "short_accts": set(),
                                           "long_accts_all": set(), "short_accts_all": set()})
            c[q["side"]] += q["value"]
            c[q["side"] + "_accts_all"].add(a["address"])
            if q["value"] >= COUNT_MIN_USD:
                c[q["side"] + "_accts"].add(a["address"])
    out = []
    for c in per.values():
        tot = c["long"] + c["short"]
        dom = "long" if c["long"] >= c["short"] else "short"
        row = {"coin": c["coin"], "long": c["long"], "short": c["short"], "net": c["long"] - c["short"],
               "share": max(c["long"], c["short"]) / tot if tot else 0, "dom": dom,
               "n_long": len(c["long_accts"]), "n_short": len(c["short_accts"]),
               "n_long_all": len(c["long_accts_all"]), "n_short_all": len(c["short_accts_all"])}
        row["dom_accts"] = row["n_long"] if dom == "long" else row["n_short"]
        row["signal"] = ((1 if dom == "long" else -1)
                         if abs(row["net"]) >= MIN_NET_USD and row["share"] >= MIN_SHARE and row["dom_accts"] >= MIN_ACCTS else 0)
        out.append(row)
    out.sort(key=lambda r: -(r["long"] + r["short"]))
    return out


def collect_all(state_dir, matrix, marks=None):
    matrix = set(matrix)
    rows = _get(LB, timeout=120)["leaderboardRows"]
    if marks is None:
        meta, ctxs = _get(INFO, {"type": "metaAndAssetCtxs"})
        marks = {u["name"]: float(c.get("markPx") or 0) for u, c in zip(meta["universe"], ctxs)}
    cache, out = {}, {}
    for w in WINDOWS:
        try:
            out[w] = _window(rows, w, matrix, marks, cache, state_dir)
        except Exception:
            out[w] = None
    tops = {w: {a["address"] for a in (v or {}).get("accounts", [])} for w, v in out.items()}
    both = tops.get("allTime", set()) & tops.get("month", set())
    for v in out.values():
        if v:
            for a in v["accounts"]:
                a["in_both"] = a["address"] in both
    out["matrix"] = sorted(matrix)
    return out


def coin_view(all_windows):
    """评分用：两个榜单合并，同一账户只算一次。"""
    seen, accounts = set(), []
    for w in WINDOWS:
        for a in ((all_windows or {}).get(w) or {}).get("accounts", []):
            if a["address"] not in seen:
                seen.add(a["address"])
                accounts.append(a)
    rows = aggregate(accounts, set())
    return {r["coin"]: r for r in rows}, len(accounts)
