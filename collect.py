#!/usr/bin/env python3
"""前十加密货币指标面板：数据采集 + 选币（缓冲区规则）+ 打分。

数据源（全部为免费公开接口）：
  CoinGecko        市值排名、30 天平均市值、稳定币供应
  Binance 现货镜像  现货 K 线（RSI、EMA、现货 CVD）  data-api.binance.vision
  OKX              合约：主动买卖量（合约 CVD）、OI、资金费率、多空比、爆仓；现货/合约成交量
  Hyperliquid      链上永续 OI 与资金费率
  Coinbase         Coinbase 溢价
  Deribit          期权：DVOL、Put/Call、最大痛点
  FRED             宏观：美元指数（广义）、纳斯达克、10 年期美债
  alternative.me   恐惧贪婪指数

用法：python3 collect.py        -> 生成 data/latest.json，并更新 state/universe.json
"""
import json, math, os, sys, time, urllib.request, urllib.error, datetime as dt
from concurrent.futures import ThreadPoolExecutor
import levels, options_mod, exchanges, whales, merge, paper, hedge, trio, why, mix, macro, overview, superscore

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
STATE = os.path.join(ROOT, "state")
os.makedirs(os.path.join(DATA, "history"), exist_ok=True)
os.makedirs(STATE, exist_ok=True)

# ---------------- 规则参数 ----------------
FIXED = ["BTC", "ETH"]            # 固定层
CORE_SIZE = 10                    # 核心（含固定层）
WATCH_SIZE = 5                    # 候补
PROMOTE_RANK = 8                  # 候补币 30 天均值排名 <= 8 ...
DEMOTE_RANK = 12                  # 核心币 30 天均值排名 > 12 ...
STREAK_DAYS = 7                   # ... 且连续 7 天，才调整
REVIEW_WEEKDAY = 0                # 每周一（UTC）执行调整
EXCLUDE_SYMBOLS = {"TRX"}         # 用户要求剔除波场
EXCLUDE_CATEGORIES = [            # CoinGecko 分类：稳定币、包装/桥接、质押衍生、代币化黄金/股票
    "stablecoins", "wrapped-tokens", "bridged-tokens", "liquid-staking-tokens",
    "liquid-restaking-tokens", "tokenized-gold", "tokenized-commodities",
    "tokenized-stock", "xstocks-ecosystem", "bstocks-ecosystem",
]
MIN_PERP_OI_USD = 20e6            # OKX + Hyperliquid 合约持仓合计下限（且必须有 OKX USDT 永续）
CANDIDATES = 25                   # 计算 30 天平均市值的候选数量

FUNDING_POS = 0.00003              # 8 小时费率超过 ±0.003% 才算为正 / 为负，避免在 0 附近来回跳

UA = {"User-Agent": "crypto-indicator-dashboard/1.0", "Accept": "application/json"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def get(url, method="GET", body=None, tries=4, pause=0.0):
    data = json.dumps(body).encode() if body is not None else None
    headers = dict(UA)
    if data:
        headers["Content-Type"] = "application/json"
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode()
            if pause:
                time.sleep(pause)
            return raw
        except urllib.error.HTTPError as e:
            wait = 20 * (i + 1) if e.code == 429 else 3 * (i + 1)
            log(f"  HTTP {e.code} {url[:110]} -> retry in {wait}s")
            if e.code in (400, 404, 451):
                raise
            time.sleep(wait)
        except Exception as e:  # network hiccup
            log(f"  {type(e).__name__} {url[:110]} -> retry")
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"failed: {url}")


def jget(url, **kw):
    return json.loads(get(url, **kw))


def cg(path):
    """CoinGecko 公共接口：限速较严，每次调用后停 6 秒。"""
    return jget("https://api.coingecko.com/api/v3" + path, pause=6.5)


def okx(path):
    d = jget("https://www.okx.com" + path, pause=0.25)
    if d.get("code") != "0":
        raise RuntimeError(f"OKX {path}: {d.get('msg')}")
    return d["data"]


def safe(fn, default=None, label=""):
    try:
        return fn()
    except Exception as e:
        log(f"  [skip] {label}: {type(e).__name__}: {str(e)[:120]}")
        return default


# ---------------- 指标计算 ----------------
def ema(vals, n):
    if len(vals) < n:
        return None
    k = 2 / (n + 1)
    e = sum(vals[:n]) / n
    for v in vals[n:]:
        e = v * k + e * (1 - k)
    return e


def rsi_series(closes, n=14):
    if len(closes) <= n:
        return []
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out = [None] * n
    out.append(100 - 100 / (1 + ag / al) if al else 100.0)
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
        out.append(100 - 100 / (1 + ag / al) if al else 100.0)
    return out  # 与 closes 对齐


def divergence(lows, highs, osc, recent=5, lookback=25):
    """简单背离：最近 recent 根 vs 之前 lookback 根。
    底背离：价格创新低，指标没有创新低；顶背离：价格创新高，指标没有创新高。"""
    if len(lows) < recent + lookback or any(v is None for v in osc[-(recent + lookback):]):
        return None
    pl, ph, po = lows[-(recent + lookback):], highs[-(recent + lookback):], osc[-(recent + lookback):]
    a, b = slice(0, lookback), slice(lookback, None)
    i_old_low = min(range(lookback), key=lambda i: pl[i])
    i_new_low = lookback + min(range(recent), key=lambda i: pl[lookback + i])
    if pl[i_new_low] < pl[i_old_low] and po[i_new_low] > po[i_old_low]:
        return "bull"
    i_old_high = max(range(lookback), key=lambda i: ph[i])
    i_new_high = lookback + max(range(recent), key=lambda i: ph[lookback + i])
    if ph[i_new_high] > ph[i_old_high] and po[i_new_high] < po[i_old_high]:
        return "bear"
    return None


def sma_series(vals, n):
    out, acc = [], 0.0
    for i, v in enumerate(vals):
        acc += v
        if i >= n:
            acc -= vals[i - n]
        out.append(acc / n if i >= n - 1 else None)
    return out


def last_cross(fast, slow, within):
    """最近 within 根内最后一次交叉：返回 ("golden"|"death", 几根之前) 或 None。"""
    n = len(fast)
    for i in range(n - 1, max(n - within - 1, 0), -1):
        a0, b0, a1, b1 = fast[i - 1], slow[i - 1], fast[i], slow[i]
        if None in (a0, b0, a1, b1):
            break
        if a0 <= b0 and a1 > b1:
            return "golden", n - 1 - i
        if a0 >= b0 and a1 < b1:
            return "death", n - 1 - i
    return None


def pct(a, b):
    return (a / b - 1) * 100 if a is not None and b not in (None, 0) else None


def percentile(series, v):
    s = [x for x in series if x is not None]
    if not s or v is None:
        return None
    below = sum(1 for x in s if x < v)
    equal = sum(1 for x in s if x == v)
    return 100 * (below + 0.5 * equal) / len(s)  # 并列值取中间排位


# ---------------- 第一步：选币 ----------------
def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def excluded_ids():
    cache_path = os.path.join(STATE, "excluded_ids.json")
    cache = load_json(cache_path, {})
    if cache.get("ts", 0) > time.time() - 7 * 86400:
        return set(cache["ids"])
    ids, failed = set(), []
    for cat in EXCLUDE_CATEGORIES:
        rows = safe(lambda: cg(f"/coins/markets?vs_currency=usd&category={cat}&per_page=250&page=1"), None, f"category {cat}")
        if rows is None:
            failed.append(cat)
        ids.update(r["id"] for r in rows or [])
        log(f"  category {cat}: {len(rows or [])}")
    if failed:                                   # 没取全：并上旧名单，一天后再试，免得不完整的名单用满 7 天
        log(f"  排除名单有 {len(failed)} 类没取到，沿用旧名单补上：{'、'.join(failed)}")
        ids |= set(cache.get("ids", []))
    save_json(cache_path, {"ts": time.time() - (6 * 86400 if failed else 0), "ids": sorted(ids)})
    return ids


def looks_excluded(r):
    name, sym = (r.get("name") or "").lower(), (r.get("symbol") or "").upper()
    if sym in EXCLUDE_SYMBOLS:
        return True
    if any(w in name for w in ("wrapped", "bridged", "staked", "restaked", "tokenized", "usd ", " usd", "tether gold")):
        return True
    p = r.get("current_price") or 0
    if 0.97 < p < 1.03 and ("usd" in name or "usd" in sym.lower() or "dollar" in name):
        return True
    return False


def perp_universe():
    """有足够合约市场的币：OKX USDT 永续 + Hyperliquid 的合约持仓。"""
    oi = {}
    inst = {d["instId"]: d for d in okx("/api/v5/public/instruments?instType=SWAP")}
    for d in okx("/api/v5/public/open-interest?instType=SWAP"):
        if d["instId"].endswith("-USDT-SWAP"):
            sym = d["instId"].split("-")[0]
            oi[sym] = oi.get(sym, 0) + float(d.get("oiUsd") or 0)
    hl = safe(lambda: jget("https://api.hyperliquid.xyz/info", method="POST", body={"type": "metaAndAssetCtxs"}), None, "hyperliquid")
    hlmap = {}
    if hl:
        for meta, ctx in zip(hl[0]["universe"], hl[1]):
            sym = meta["name"]
            px = float(ctx.get("markPx") or 0)
            usd = float(ctx.get("openInterest") or 0) * px
            hlmap[sym] = {"oi_usd": usd, "funding_1h": float(ctx.get("funding") or 0), "mark": px}
            oi[sym] = oi.get(sym, 0) + usd
    return oi, inst, hlmap


def select_universe(markets, perp_oi, okx_swaps):
    today = dt.datetime.now(dt.timezone.utc).date()
    excl = excluded_ids()
    eligible = []
    for r in markets:
        sym = r["symbol"].upper()
        if r["id"] in excl or looks_excluded(r):
            continue
        if perp_oi.get(sym, 0) < MIN_PERP_OI_USD or f"{sym}-USDT-SWAP" not in okx_swaps:
            continue
        if any(e["sym"] == sym for e in eligible):
            continue
        eligible.append({"id": r["id"], "sym": sym, "name": r["name"], "mcap": r["market_cap"]})
        if len(eligible) >= CANDIDATES:
            break

    # 30 天平均市值（缓存当天结果，重跑不再请求）
    cache_path = os.path.join(STATE, "mcap30_cache.json")
    cache = load_json(cache_path, {})
    if cache.get("date") != str(today):
        cache = {"date": str(today), "avg": {}}
    for e in eligible:
        if e["id"] not in cache["avg"]:
            ch = safe(lambda: cg(f"/coins/{e['id']}/market_chart?vs_currency=usd&days=30&interval=daily"), None, f"mcap30 {e['sym']}")
            caps = [c[1] for c in (ch or {}).get("market_caps", []) if c[1]]
            cache["avg"][e["id"]] = sum(caps) / len(caps) if caps else e["mcap"]
            save_json(cache_path, cache)
        e["mcap30"] = cache["avg"][e["id"]]
    eligible.sort(key=lambda e: e["mcap30"] or 0, reverse=True)
    for i, e in enumerate(eligible, 1):
        e["rank30"] = i
    rank = {e["sym"]: e["rank30"] for e in eligible}

    # 缓冲区规则
    st_path = os.path.join(STATE, "universe.json")
    st = load_json(st_path, {})
    events = []
    if not st.get("core"):
        core = [e["sym"] for e in eligible if e["sym"] not in FIXED][: CORE_SIZE - len(FIXED)]
        st = {"core": core, "streak": {}, "last_day": None, "history": [{"date": str(today), "event": "初始化", "core": FIXED + core}]}
        events.append("首次运行：按 30 天平均市值初始化核心名单")
    core = [s for s in st["core"] if s not in FIXED]

    if st.get("last_day") != str(today):  # 每个 UTC 日只累计一次
        for e in eligible:
            s = e["sym"]
            if s in FIXED:
                continue
            k = st["streak"].setdefault(s, {"promote": 0, "demote": 0})
            if s in core:
                k["demote"] = k["demote"] + 1 if e["rank30"] > DEMOTE_RANK else 0
                k["promote"] = 0
            else:
                k["promote"] = k["promote"] + 1 if e["rank30"] <= PROMOTE_RANK else 0
                k["demote"] = 0
        for s in core:  # 掉出候选池（例如合约持仓不足）也算排名过低
            if s not in rank:
                k = st["streak"].setdefault(s, {"promote": 0, "demote": 0})
                k["demote"] += 1
        st["last_day"] = str(today)

    if today.weekday() == REVIEW_WEEKDAY and st.get("last_review") != str(today):
        st["last_review"] = str(today)
        outs = sorted([s for s in core if st["streak"].get(s, {}).get("demote", 0) >= STREAK_DAYS],
                      key=lambda s: -rank.get(s, 999))
        ins = sorted([e["sym"] for e in eligible if e["sym"] not in core and e["sym"] not in FIXED
                      and st["streak"].get(e["sym"], {}).get("promote", 0) >= STREAK_DAYS],
                     key=lambda s: rank[s])
        # 升级的币挤掉排名最差的核心币；降级的币由排名最好的候补补位
        while ins:
            new = ins.pop(0)
            old = outs.pop(0) if outs else max(core, key=lambda s: rank.get(s, 999))
            core[core.index(old)] = new
            events.append(f"{new} 升入核心，{old} 降为候补")
        for old in outs:
            pool = [e["sym"] for e in eligible if e["sym"] not in core and e["sym"] not in FIXED]
            if pool:
                core[core.index(old)] = pool[0]
                events.append(f"{old} 降为候补，{pool[0]} 补入核心")
        if events:
            st["history"].append({"date": str(today), "event": "；".join(events), "core": FIXED + core})
        for s in list(st["streak"]):
            st["streak"][s] = {"promote": 0, "demote": 0} if any(s in ev for ev in events) else st["streak"][s]
    st["core"] = core
    save_json(st_path, st)

    core_full = FIXED + core
    watch = [e["sym"] for e in eligible if e["sym"] not in core_full][:WATCH_SIZE]
    info = {e["sym"]: e for e in eligible}
    return core_full, watch, info, st, events


# ---------------- 第二步：单币指标 ----------------
def spot_klines(sym, interval, limit):
    rows = jget(f"https://data-api.binance.vision/api/v3/klines?symbol={sym}USDT&interval={interval}&limit={limit}", pause=0.1)
    return [{"t": r[0], "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]),
             "qv": float(r[7]), "v": float(r[5]), "tbq": float(r[10])} for r in rows]


def okx_spot_candles(sym, bar, limit):
    rows = okx(f"/api/v5/market/candles?instId={sym}-USDT&bar={bar}&limit={min(limit, 300)}")
    rows = list(reversed(rows))
    return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]),
             "qv": float(r[7]), "v": float(r[5]), "tbq": None} for r in rows]


def margin_tiers(sym, inst):
    """OKX 逐仓维持保证金率：前几档 [持仓上限（币）, 维持保证金率]，给仓位计算器估算爆仓价。"""
    ct = float(inst[f"{sym}-USDT-SWAP"].get("ctVal") or 0)
    rows = okx(f"/api/v5/public/position-tiers?instType=SWAP&tdMode=isolated&instFamily={sym}-USDT")
    rows = sorted(rows, key=lambda r: int(r["tier"]))[:8]
    return [[float(r["maxSz"]) * ct, float(r["mmr"])] for r in rows] if ct else None


def perp_bars(sym):
    """OKX 永续最近约 12 天已收盘的 1 小时 K 线 [开, 高, 低]，给网页连不上 OKX 时核对“我的持仓”用。"""
    rows = okx(f"/api/v5/market/candles?instId={sym}-USDT-SWAP&bar=1H&limit=300")[::-1]
    done = [x for x in rows if x[8] == "1"]
    return {"t0": int(done[0][0]), "r": [[float(v) for v in x[1:4]] for x in done], "c": float(rows[-1][4]), "at": int(time.time() * 1000)}


def coin_metrics(sym, mk, inst, hlmap, okx_spot_tk, okx_swap_tk):
    m = {"sym": sym, "name": mk.get("name"), "price": mk.get("current_price"),
         "chg24": mk.get("price_change_percentage_24h_in_currency"),
         "chg7d": mk.get("price_change_percentage_7d_in_currency"),
         "chg30d": mk.get("price_change_percentage_30d_in_currency"),
         "mcap": mk.get("market_cap"), "src": {}}
    swap = f"{sym}-USDT-SWAP"

    # --- 现货 K 线：Binance 镜像，缺失时退回 OKX 现货（无主动买卖拆分） ---
    d1 = safe(lambda: spot_klines(sym, "1d", 300), None, f"{sym} spot 1d")
    h4 = safe(lambda: spot_klines(sym, "4h", 330), None, f"{sym} spot 4h") if d1 else None
    m["_h4_long"], h4 = h4, h4[-300:] if h4 else None      # 多取 30 根，重算前几天的支撑压力区时也够 300 根
    w1 = safe(lambda: spot_klines(sym, "1w", 6), None, f"{sym} spot 1w") if d1 else None
    m["src"]["spot"] = "Binance 现货"
    if not d1:
        d1 = safe(lambda: okx_spot_candles(sym, "1Dutc", 300), [], f"{sym} okx 1D")
        h4 = safe(lambda: okx_spot_candles(sym, "4H", 300), [], f"{sym} okx 4H")
        w1 = safe(lambda: okx_spot_candles(sym, "1Wutc", 6), [], f"{sym} okx 1W")
        m["src"]["spot"] = "OKX 现货（无现货 CVD）"
    m["weekly"] = weekly_breakout(w1)
    dd = d1
    if d1:
        errs = []
        m["_vol_d1"], dd, m["_cvd_h4"], vsrc, csrc = merge.spot(sym, d1, h4, errs)
        m["src"].update({"vol": vsrc, "cvd": csrc})
        for e in errs:
            log(f"  [skip] {sym} {e}")
    if d1:
        closes = [k["c"] for k in d1]
        m["ema50"], m["ema200"] = ema(closes, 50), ema(closes, 200)
        ma = {n: sma_series(closes, n) for n in (20, 60, 50, 200)}
        for n in ma:
            m[f"ma{n}"] = ma[n][-1]
        m["ma60_5ago"] = ma[60][-6] if len(closes) > 66 else None
        c = last_cross(ma[20], ma[60], 30)
        m["cross_20_60"] = {"type": c[0], "days_ago": c[1]} if c else None
        if ma[50][-1] is not None and ma[200][-1] is not None:
            valid = sum(1 for v in ma[200] if v is not None)
            c = last_cross(ma[50], ma[200], valid - 1)
            m["regime_50_200"] = "golden" if ma[50][-1] > ma[200][-1] else "death"
            m["cross_50_200_days"] = c[1] if c else None
            m["cross_50_200_min"] = None if c else valid - 1
        r1 = rsi_series(closes)
        m["rsi1d"] = r1[-1] if r1 else None
        m["rsi1d_3ago"] = r1[-4] if len(r1) > 4 else None
        m["rsi_div"] = divergence([k["l"] for k in d1], [k["h"] for k in d1], r1)
        m["close"] = closes[-1]
        if dd[-1]["tbq"] is not None:  # 币安 + OKX 现货主动买卖
            deltas = [2 * k["tbq"] - k["qv"] for k in dd]
            m["spot_cvd_7d"] = sum(deltas[-7:])
            m["spot_cvd_30d"] = sum(deltas[-30:])
            m["spot_qv_7d"] = sum(k["qv"] for k in dd[-7:])
            cvd = []
            acc = 0
            for x in deltas:
                acc += x
                cvd.append(acc)
            m["spot_cvd_div"] = divergence([k["l"] for k in d1], [k["h"] for k in d1], cvd, recent=5, lookback=25)
            m["spot_cvd_series"] = [round(v - cvd[-30], 0) for v in cvd[-30:]]
        m["price_series"] = [k["c"] for k in d1[-30:]]
    if h4:
        r4 = rsi_series([k["c"] for k in h4])
        m["rsi4h"] = r4[-1] if r4 else None
        if h4[-1]["tbq"] is not None:
            m["spot_cvd_24h"] = sum(2 * k["tbq"] - k["qv"] for k in (m.get("_cvd_h4") or h4)[-6:])

    m["_d1"], m["_h4"] = d1, h4
    if sym == "BTC":
        m["_h1"] = safe(lambda: spot_klines(sym, "1h", 1000), None, "BTC 1h")
    if swap not in inst:
        m["src"]["futures"] = "OKX 无该永续合约"
        return m
    oi4 = safe(lambda: okx(f"/api/v5/rubik/stat/contracts/open-interest-history?instId={swap}&period=4H&limit=100"), [], f"{sym} oi 4H")
    tk4 = safe(lambda: okx(f"/api/v5/rubik/stat/taker-volume-contract?instId={swap}&period=4H&unit=2&limit=100"), [], f"{sym} taker 4H100")
    ox = m["_okx"] = {"oi4h": [(int(r[0]), float(r[2])) for r in oi4],
                      "side4h": {int(r[0]): float(r[2]) - float(r[1]) for r in tk4}}
    m["src"]["futures"] = "OKX USDT 永续"
    ct_val = float(inst[swap].get("ctVal") or 0)

    # --- 合约 CVD：OKX 主动买卖量（USD） ---
    tv = safe(lambda: okx(f"/api/v5/rubik/stat/taker-volume-contract?instId={swap}&period=1Dutc&unit=2&limit=30"), [], f"{sym} taker 1D")
    if tv:
        tv = list(reversed(tv))  # 旧 -> 新
        ox["delta_d"] = {merge._day(int(r[0]) / 1000): float(r[2]) - float(r[1]) for r in tv}
        ox["gross_d"] = {merge._day(int(r[0]) / 1000): float(r[2]) + float(r[1]) for r in tv}
        deltas = [float(r[2]) - float(r[1]) for r in tv]
        m["fut_cvd_7d"] = sum(deltas[-7:])
        m["fut_cvd_30d"] = sum(deltas)
        m["fut_qv_7d"] = sum(float(r[1]) + float(r[2]) for r in tv[-7:])
        acc, s = 0, []
        for x in deltas:
            acc += x
            s.append(round(acc, 0))
        m["fut_cvd_series"] = s
    tv4 = safe(lambda: okx(f"/api/v5/rubik/stat/taker-volume-contract?instId={swap}&period=4H&unit=2&limit=6"), [], f"{sym} taker 4H")
    if tv4:
        m["fut_cvd_24h"] = sum(float(r[2]) - float(r[1]) for r in tv4)
        b = sum(float(r[2]) for r in tv4)
        sv = sum(float(r[1]) for r in tv4)
        m["taker_buy_ratio_24h"] = b / (b + sv) if b + sv else None
        ox["tk24"] = [b, sv]

    # --- OI：OKX 持仓历史（币本位变化 + 美元值） ---
    oih = safe(lambda: okx(f"/api/v5/rubik/stat/contracts/open-interest-history?instId={swap}&period=1H&limit=25"), [], f"{sym} oi 1H")
    if oih:
        m["oi_okx_usd"] = float(oih[0][3])
        m["oi_okx_coin"] = float(oih[0][2])
        ox["oi24"] = (float(oih[0][2]), float(oih[24][2])) if len(oih) >= 25 else None
        if len(oih) >= 25:
            m["oi_chg24_coin"] = pct(float(oih[0][2]), float(oih[24][2]))
            m["oi_chg24_usd"] = pct(float(oih[0][3]), float(oih[24][3]))
    oid = safe(lambda: okx(f"/api/v5/rubik/stat/contracts/open-interest-history?instId={swap}&period=1Dutc&limit=31"), [], f"{sym} oi 1D")
    if oid:
        oid = list(reversed(oid))
        m["oi_series_coin"] = [round(float(r[2]), 2) for r in oid]
        if len(oid) >= 8:
            m["oi_chg7d_coin"] = pct(float(oid[-1][2]), float(oid[-8][2]))
            ox["oi7"] = (float(oid[-1][2]), float(oid[-8][2]))
    hl = hlmap.get(sym)
    if hl:
        m["oi_hl_usd"] = hl["oi_usd"]
        m["funding_hl_8h"] = hl["funding_1h"] * 8

    # --- 资金费率：统一换算成 8 小时费率，并算 30 天分位数 ---
    fr = safe(lambda: okx(f"/api/v5/public/funding-rate?instId={swap}"), [], f"{sym} funding")
    frh = safe(lambda: okx(f"/api/v5/public/funding-rate-history?instId={swap}&limit=400"), [], f"{sym} funding hist")
    ox["funding"] = [(int(r["fundingTime"]) // 1000, float(r["realizedRate"] or r["fundingRate"])) for r in frh or []]
    if frh:
        times = [int(r["fundingTime"]) for r in frh]
        gaps = sorted(times[i] - times[i + 1] for i in range(len(times) - 1)) or [8 * 3600e3]
        interval_h = gaps[len(gaps) // 2] / 3600e3 or 8
        scale = 8 / interval_h
        cutoff = times[0] - 30 * 86400e3
        hist8 = [float(r["realizedRate"] or r["fundingRate"]) * scale for r in frh if int(r["fundingTime"]) >= cutoff]
        m["funding_interval_h"] = interval_h
        m["funding_30d_avg"] = sum(hist8) / len(hist8) if hist8 else None
        cur = float(fr[0]["fundingRate"]) * scale if fr else hist8[0]
        m["funding_8h"] = cur
        m["funding_pctile"] = percentile(hist8, cur)

    # --- 多空比：OKX 全体账户（散户代理）+ 大户账户 + 大户持仓 ---
    def ls(path, period, limit):
        d = okx(f"/api/v5/rubik/stat/contracts/{path}?instId={swap}&period={period}&limit={limit}")
        return [float(r[1]) for r in d]  # 新 -> 旧
    acct = safe(lambda: ls("long-short-account-ratio-contract", "1Dutc", 30), [], f"{sym} ls acct")
    acct_now = safe(lambda: ls("long-short-account-ratio-contract", "1H", 25), [], f"{sym} ls acct 1H")
    top_acct = safe(lambda: ls("long-short-account-ratio-contract-top-trader", "1H", 25), [], f"{sym} ls top acct")
    top_pos = safe(lambda: ls("long-short-position-ratio-contract-top-trader", "1H", 25), [], f"{sym} ls top pos")
    top_pos_d = safe(lambda: ls("long-short-position-ratio-contract-top-trader", "1Dutc", 31), [], f"{sym} ls top pos 1D")
    if acct_now:
        m["ls_acct"] = acct_now[0]
        m["ls_acct_chg24"] = pct(acct_now[0], acct_now[-1]) if len(acct_now) >= 25 else None
        m["ls_acct_pctile"] = percentile(acct, acct_now[0]) if acct else None
        m["ls_acct_chg7d"] = pct(acct_now[0], acct[7]) if len(acct) > 7 else None
        m["ls_acct_chg30d"] = pct(acct_now[0], acct[-1]) if len(acct) >= 28 else None
        m["ls_acct_series"] = [round(x, 4) for x in reversed(acct)]
    if top_acct:
        m["ls_top_acct"] = top_acct[0]
    if top_pos:
        m["ls_top_pos"] = top_pos[0]
        m["ls_top_pos_chg24"] = pct(top_pos[0], top_pos[-1]) if len(top_pos) >= 25 else None
        m["ls_top_pos_chg7d"] = pct(top_pos[0], top_pos_d[7]) if len(top_pos_d) > 7 else None
        m["ls_top_pos_chg30d"] = pct(top_pos[0], top_pos_d[30 if len(top_pos_d) > 30 else -1]) if len(top_pos_d) >= 28 else None

    # --- 爆仓：OKX 最近成交的强平单（接口只返回最近一批，属于样本） ---
    liq = safe(lambda: okx(f"/api/v5/public/liquidation-orders?instType=SWAP&instFamily={sym}-USDT&state=filled&limit=100"), [], f"{sym} liq")
    if liq:
        now_ms = time.time() * 1000
        longs = shorts = 0.0
        oldest = now_ms
        for blk in liq:
            for d in blk.get("details", []):
                ts = int(d["ts"])
                oldest = min(oldest, ts)
                if now_ms - ts > 86400e3:
                    continue
                usd = float(d["sz"]) * ct_val * float(d["bkPx"])
                if d["posSide"] == "long" or (d["posSide"] == "net" and d["side"] == "sell"):
                    longs += usd
                else:
                    shorts += usd
        m["liq_okx_long_usd"], m["liq_okx_short_usd"] = longs, shorts
        m["liq_okx_window_h"] = min(24, (now_ms - oldest) / 3600e3)

    # --- 现货 vs 合约成交量（同在 OKX，口径一致） ---
    sp = okx_spot_tk.get(f"{sym}-USDT")
    sw = okx_swap_tk.get(swap)
    if sp and sw:
        spot_usd = float(sp["volCcy24h"])
        fut_usd = float(sw["volCcy24h"]) * float(sw["last"])
        m["okx_spot_vol"], m["okx_fut_vol"] = spot_usd, fut_usd
        m["fut_spot_ratio"] = fut_usd / spot_usd if spot_usd else None
    return m


# ---------------- 多交易所合并 ----------------
def combine(m, gs):
    """把 OKX、Gate、币安（晚 1～2 天）、Hyperliquid 合并成 m["agg"]，打分和支撑压力都用它。"""
    ox, g, b, h = m.get("_okx") or {}, m.get("gate") or {}, m.get("binance") or {}, m.get("hyperliquid") or {}
    gs, br, a = gs or {}, b.get("_raw") or {}, {}
    # 持仓：总量含币安（截至最近一份文件）；变化只比较实时且两头都有数据的交易所
    oi = {"OKX": m.get("oi_okx_usd"), "Gate": g.get("oi_usd"), "币安": b.get("oi_usd"), "Hyperliquid": h.get("oi_usd")}
    oi = {k: v for k, v in oi.items() if v}
    a["oi_usd"], a["oi_src"], a["oi_by"] = sum(oi.values()) or None, list(oi), oi
    a["oi_mcap_pct"] = a["oi_usd"] / m["mcap"] * 100 if a["oi_usd"] and m.get("mcap") else None
    go = g.get("_oi") or (None, None, None)
    a["oi_chg24"], a["oi_chg24_src"] = merge.oi_change({"OKX": ox.get("oi24"), "Gate": (go[0], go[1]), "Hyperliquid": (h.get("oi_coin"), h.get("_oi_24h"))})
    a["oi_chg7d"], a["oi_chg7d_src"] = merge.oi_change({"OKX": ox.get("oi7"), "Gate": (go[0], go[2]), "Hyperliquid": (h.get("oi_coin"), h.get("_oi_7d"))})
    # 资金费率：按持仓金额加权
    f = merge.funding({"OKX": m.get("funding_8h"), "Gate": g.get("funding_8h"), "Hyperliquid": h.get("_f8h")},
                      {"OKX": merge.funding_buckets(ox.get("funding") or []), "Gate": merge.funding_buckets(gs.get("funding") or []),
                       "Hyperliquid": merge.funding_buckets(h.get("_funding") or [])}, oi)
    if f:
        a["funding_8h"], a["funding_pctile"], a["funding_src"] = f["now"], f["pctile"], f["src"]
    # 合约 CVD：按 UTC 日合计；币安缺最近 1～2 天
    parts = {k: v for k, v in (("OKX", ox.get("delta_d")), ("Gate", gs.get("delta_d")), ("币安", br.get("delta_d"))) if v}
    if parts:
        ds, dl = merge.cvd_daily(parts)
        acc, ser = 0, []
        for x in dl:
            acc += x
            ser.append(round(acc))
        a["fut_cvd_series"], a["fut_cvd_7d"], a["fut_cvd_30d"], a["fut_cvd_src"] = ser, sum(dl[-7:]), sum(dl), list(parts)
        a["fut_cvd_end"] = ds[-1]
    tk = [t for t in (ox.get("tk24"), g.get("_tk24")) if t and sum(t)]
    if tk:
        buy, sell = sum(t[0] for t in tk), sum(t[1] for t in tk)
        a["fut_cvd_24h"], a["taker_buy_ratio_24h"] = buy - sell, buy / (buy + sell)
        a["tk24_src"] = [n for n, t in (("OKX", ox.get("tk24")), ("Gate", g.get("_tk24"))) if t and sum(t)]
    # 散户多空比：各家口径不同，数值不能相加，只平均各自的 30 天分位
    ls = [x for x in gs.get("ls_d") or [] if x]
    gp = percentile(ls, g.get("ls_acct")) if len(ls) >= 25 else None
    if m.get("gate"):
        m["gate"]["ls_acct_pctile"] = gp
    pp = {k: v for k, v in (("OKX", m.get("ls_acct_pctile")), ("Gate", gp), ("币安", b.get("ls_acct_pctile"))) if v is not None}
    a["ls_pctile"], a["ls_src"], a["ls_by"] = (sum(pp.values()) / len(pp) if pp else None), list(pp), pp
    m["agg"] = a
    m["_venues"] = {k: v for k, v in (("OKX", ox), ("Gate", gs), ("币安", br)) if v.get("oi4h") and v.get("side4h")}


# ---------------- 第三步：打分 ----------------
def weekly_breakout(w1):
    """已收盘的最新周线：收盘高于前两周最高点 +1，低于前两周最低点 −1，否则 0；另给本周进行中的预览。"""
    if not w1 or len(w1) < 4:
        return None
    now_ms = time.time() * 1000
    bars = list(w1)
    cur = bars[-1] if bars[-1]["t"] + 7 * 86400000 > now_ms else None
    done = bars[:-1] if cur else bars
    if len(done) < 3:
        return None
    c, p1, p2 = done[-1], done[-2], done[-3]
    hi, lo = max(p1["h"], p2["h"]), min(p1["l"], p2["l"])
    sig = 1 if c["c"] > hi else -1 if c["c"] < lo else 0
    out = {"week": str(dt.datetime.fromtimestamp(c["t"] / 1000, dt.timezone.utc).date()), "close": c["c"],
           "prev_high": hi, "prev_low": lo, "signal": sig}
    if cur:
        nhi, nlo = max(c["h"], p1["h"]), min(c["l"], p1["l"])
        out.update({"cur_close": cur["c"], "next_high": nhi, "next_low": nlo,
                    "preview": 1 if cur["c"] > nhi else -1 if cur["c"] < nlo else 0})
    return out


def score(m, rsi_mid=True):
    """rsi_mid：RSI 高于 50 为 +1、否则 −1（加密货币历史检验明显更好）；黄金、原油没有检验过，仍用旧的分段规则。"""
    s, why = {}, {}
    p, e50 = m.get("close"), m.get("ema50")
    if p and e50:
        s["trend"] = 1 if p > e50 * 1.01 else -1 if p < e50 * 0.99 else 0
        why["trend"] = f"价格{'高于' if p > e50 else '低于'} EMA50（{pct(p, e50):+.1f}%）"
    r, r3, dv = m.get("rsi1d"), m.get("rsi1d_3ago"), m.get("rsi_div")
    if r is not None and rsi_mid:
        s["rsi"] = 1 if r > 50 else -1
        why["rsi"] = f"日线 RSI {r:.1f}，" + ("高于 50，偏强" if r > 50 else "不高于 50，偏弱")
    elif r is not None:
        if r < 30:
            s["rsi"] = 1 if dv == "bull" else 0
            why["rsi"] = "超卖" + ("且底背离" if dv == "bull" else "，未见底背离")
        elif r < 40:
            s["rsi"], why["rsi"] = -1, "跌破 40，弱势"
        elif r <= 60:
            up = r3 is not None and r > r3
            s["rsi"], why["rsi"] = (1, "40~60 区间回升") if up else (0, "40~60 区间走平/回落")
        elif r < 70:
            s["rsi"], why["rsi"] = 0, "偏强未超买"
        else:
            s["rsi"] = -1 if dv == "bear" else 0
            why["rsi"] = "超买" + ("且顶背离" if dv == "bear" else "，未见顶背离")
    c7, q7 = m.get("spot_cvd_7d"), m.get("spot_qv_7d")
    if c7 is not None and q7:
        th = 0.02 * q7
        cd = m.get("spot_cvd_div")
        if cd == "bull" or c7 > th:
            s["cvd"] = 1
        elif cd == "bear" or c7 < -th:
            s["cvd"] = -1
        else:
            s["cvd"] = 0
        why["cvd"] = (f"现货 7 日净主动买入 {c7/q7*100:+.1f}% 成交额" + ({"bull": "，底背离", "bear": "，顶背离"}.get(cd, ""))
                      + f"（{' + '.join(m['src'].get('cvd') or [])}）")
    ag = m.get("agg") or {}
    pc, oc, fp, f8 = m.get("chg24"), ag.get("oi_chg24"), ag.get("funding_pctile"), ag.get("funding_8h")
    nm = lambda k: " + ".join(ag.get(k) or [])
    if pc is not None and oc is not None:
        if pc > 1 and oc > 2:
            s["oi"], why["oi"] = (-1, "价涨仓增但费率过热") if (fp or 0) >= 90 else (1, "价涨仓增，费率温和")
        elif pc < -1 and oc > 2:
            if (f8 or 0) > FUNDING_POS:
                s["oi"], why["oi"] = -1, "价跌仓增且费率为正（多头被套）"
            elif (f8 or 0) < -FUNDING_POS:
                s["oi"], why["oi"] = 0, "价跌仓增且费率为负，空头加仓"
            else:
                s["oi"], why["oi"] = 0, "价跌仓增，但费率接近 0，看不出是哪一方加仓"
        elif pc < -1 and oc < -5:
            s["oi"], why["oi"] = 1, "价跌仓降，杠杆出清"
        elif pc > 1 and oc < -2:
            s["oi"], why["oi"] = 0, "价涨仓降，空头回补"
        else:
            s["oi"], why["oi"] = 0, "价格或持仓变化不明显"
        why["oi"] += f"；合计持仓 24h {oc:+.1f}%（{nm('oi_chg24_src')}）"
    if fp is not None and f8 is not None:
        if f8 < 0 and fp <= 20:
            s["funding"], why["funding"] = 1, "费率为负且处于 30 天低位（空头拥挤）"
        elif fp >= 90 and f8 > 0.0001:
            s["funding"], why["funding"] = -1, "费率处于 30 天高位（多头拥挤）"
        else:
            s["funding"], why["funding"] = 0, f"费率处于 30 天第 {fp:.0f} 百分位"
        why["funding"] += f"；按持仓加权 {f8 * 100:+.4f}%（{nm('funding_src')}）"
    m20, m60, m60o, cx = m.get("ma20"), m.get("ma60"), m.get("ma60_5ago"), m.get("cross_20_60")
    if m20 is not None and m60 is not None:
        if cx and cx["days_ago"] <= 10:
            s["ma"] = 1 if cx["type"] == "golden" else -1
            why["ma"] = f"{cx['days_ago']} 天前 MA20 {'上穿' if cx['type'] == 'golden' else '下穿'} MA60（{'金叉' if cx['type'] == 'golden' else '死叉'}）"
        elif m60o is not None and m20 > m60 and m60 > m60o:
            s["ma"], why["ma"] = 1, "MA20 在 MA60 上方且 MA60 上升（多头排列）"
        elif m60o is not None and m20 < m60 and m60 < m60o:
            s["ma"], why["ma"] = -1, "MA20 在 MA60 下方且 MA60 下降（空头排列）"
        else:
            s["ma"], why["ma"] = 0, "MA20 与 MA60 方向不一致（震荡）"
        rg = m.get("regime_50_200")
        if rg:
            d = m.get("cross_50_200_days")
            why["ma"] += f"；长期 MA50/MA200 {'金叉' if rg == 'golden' else '死叉'}中" + (f"，已 {d} 天" if d is not None else f"，至少 {m.get('cross_50_200_min')} 天")
    lp, src = ag.get("ls_pctile"), nm("ls_src") + (" 平均" if len(ag.get("ls_src") or []) > 1 else "")
    if lp is not None:
        # 三家平均后很难到极端值，所以用 75 / 25；历史检验里 70/30 到 85/15 的效果接近
        if lp >= 75:
            s["ls"], why["ls"] = -1, f"散户多空比处于 30 天第 {lp:.0f} 百分位（散户偏多，反着看；{src}）"
        elif lp <= 25:
            s["ls"], why["ls"] = 1, f"散户多空比处于 30 天第 {lp:.0f} 百分位（散户偏空，反着看；{src}）"
        else:
            s["ls"], why["ls"] = 0, f"散户多空比处于第 {lp:.0f} 百分位（{src}）"
    wk = m.get("weekly")
    if wk and wk.get("signal") is not None:
        s["week"] = wk["signal"]
        why["week"] = (f"上周（{wk['week']} 起）收盘 {wk['close']:.6g}，"
                       + ("高于前两周最高点 " + f"{wk['prev_high']:.6g}，周线向上突破" if wk["signal"] > 0 else
                          "低于前两周最低点 " + f"{wk['prev_low']:.6g}，周线向下跌破" if wk["signal"] < 0 else
                          f"仍在前两周区间 {wk['prev_low']:.6g}–{wk['prev_high']:.6g} 内"))
    if m.get("whale_accounts"):
        wh = m.get("whale")
        if not wh:
            s["whale"], why["whale"] = 0, "盈利榜大户在这个币上没有持仓"
        else:
            side = "净多" if wh["net"] >= 0 else "净空"
            s["whale"] = wh["signal"]
            why["whale"] = (f"盈利榜大户{side} ${abs(wh['net']) / 1e6:.1f}M，{'多' if wh['dom'] == 'long' else '空'}方占 {wh['share'] * 100:.0f}%，"
                            f"{wh['dom_accts']} 个账户（仓位 ≥ $10 万）" + ("" if wh["signal"] else "；未达到净额 $1M、占比 65%、3 个账户的门槛"))
    total = sum(s.values())
    verdict = "偏多关注" if total >= 3 else "偏空或回避" if total <= -3 else "观望"
    return {"items": s, "why": why, "total": total, "n": len(s), "verdict": verdict}


# ---------------- 第四步：市场层面的补充数据 ----------------
def max_pain(book, expiry):
    strikes = {}
    for b in book:
        parts = b["instrument_name"].split("-")
        if len(parts) != 4 or parts[1] != expiry:
            continue
        k, typ, oi = float(parts[2]), parts[3], float(b.get("open_interest") or 0)
        strikes.setdefault(k, {"C": 0, "P": 0})[typ] += oi
    if not strikes:
        return None
    ks = sorted(strikes)
    pain = lambda s: sum(v["C"] * max(0, s - k) + v["P"] * max(0, k - s) for k, v in strikes.items())
    return min(ks, key=pain)


def options(cur):
    book = jget(f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={cur}&kind=option")["result"]
    calls = sum(b["open_interest"] for b in book if b["instrument_name"].endswith("-C"))
    puts = sum(b["open_interest"] for b in book if b["instrument_name"].endswith("-P"))
    by_exp = {}
    for b in book:
        e = b["instrument_name"].split("-")[1]
        by_exp[e] = by_exp.get(e, 0) + b["open_interest"]
    def exp_date(e):
        return dt.datetime.strptime(e, "%d%b%y").date()
    today = dt.datetime.now(dt.timezone.utc).date()
    upcoming = sorted([e for e in by_exp if 0 <= (exp_date(e) - today).days <= 35], key=lambda e: -by_exp[e])
    main = upcoming[0] if upcoming else None
    now_ms = int(time.time() * 1000)
    dv = jget(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency={cur}&resolution=1D"
              f"&start_timestamp={now_ms - 10 * 86400000}&end_timestamp={now_ms}")["result"]["data"]
    return {"pc_ratio": puts / calls if calls else None, "main_expiry": str(exp_date(main)) if main else None,
            "main_expiry_oi": by_exp.get(main), "max_pain": max_pain(book, main) if main else None,
            "dvol": dv[-1][4] if dv else None, "dvol_7d_ago": dv[-8][4] if len(dv) >= 8 else None}


def fred(series):
    """FRED 偶尔返回 403：取不到时沿用上次成功的值，并标记 stale。"""
    cache_path = os.path.join(STATE, "fred_cache.json")
    cache = load_json(cache_path, {})
    try:
        out = _fred(series)
    except Exception:
        time.sleep(15)
        try:
            out = _fred(series)
        except Exception:
            if series in cache:
                return dict(cache[series], stale=True)
            raise
    cache[series] = out
    save_json(cache_path, cache)
    return out


def _fred(series):
    raw = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}")
    rows = []
    for line in raw.strip().splitlines()[1:]:
        d, v = line.split(",")
        if v not in (".", ""):
            rows.append((d, float(v)))
    last = rows[-1]
    return {"date": last[0], "value": last[1], "chg5": pct(last[1], rows[-6][1]), "chg20": pct(last[1], rows[-21][1]),
            "series": [v for _, v in rows[-60:]]}


def market_level(btc_spot_price, eth_spot_price, opts):
    out = {}
    def cb(sym, ref):
        p = float(jget(f"https://api.exchange.coinbase.com/products/{sym}-USD/ticker")["price"])
        return {"coinbase": p, "binance": ref, "premium_pct": pct(p, ref)}
    out["coinbase_premium"] = {
        "BTC": safe(lambda: cb("BTC", btc_spot_price), None, "cb BTC"),
        "ETH": safe(lambda: cb("ETH", eth_spot_price), None, "cb ETH")}
    out["options"] = opts
    out["macro"] = {
        "usd_broad": safe(lambda: fred("DTWEXBGS"), None, "fred dollar"),
        "nasdaq": safe(lambda: fred("NASDAQCOM"), None, "fred nasdaq"),
        "us10y": safe(lambda: fred("DGS10"), None, "fred 10y")}
    fng = safe(lambda: jget("https://api.alternative.me/fng/?limit=8")["data"], None, "fng")
    if fng:
        out["fear_greed"] = {"value": int(fng[0]["value"]), "label": fng[0]["value_classification"],
                             "value_7d_ago": int(fng[-1]["value"])}
    stab = {}
    for cid in ("tether", "usd-coin"):
        ch = safe(lambda: cg(f"/coins/{cid}/market_chart?vs_currency=usd&days=30&interval=daily"), None, f"stable {cid}")
        if ch:
            caps = [c[1] for c in ch["market_caps"]]
            stab[cid] = {"now": caps[-1], "chg7d": pct(caps[-1], caps[-8]), "chg30d": pct(caps[-1], caps[0])}
    if stab:
        now = sum(v["now"] for v in stab.values())
        out["stablecoins"] = {"parts": stab, "total": now}
    return out



# ---------------- 命中率跟踪 ----------------
def track_levels(coins, today):
    """记录每天给出的支撑压力区；7 天后检查：价格有没有碰到、碰到后守住还是跌破/突破。"""
    path = os.path.join(DATA, "levels_log.json")
    lg = load_json(path, {})
    lg[str(today)] = {c["sym"]: [{"side": side, "lo": z["lo"], "hi": z["hi"], "label": z["label"]}
                                 for side in ("support", "resistance") for z in (c.get("levels") or {}).get(side, [])]
                      for c in coins if c.get("levels")}
    for d in sorted(lg)[:-90]:
        del lg[d]
    save_json(path, lg)
    bars = {c["sym"]: c.get("_d1") or [] for c in coins}
    stats = {}
    evaluated = 0
    for d, per in lg.items():
        d0 = dt.date.fromisoformat(d)
        if (today - d0).days < 8:
            continue
        for sym, zones in per.items():
            win = [b for b in bars.get(sym, []) if d0 < dt.datetime.fromtimestamp(b["t"] / 1000, dt.timezone.utc).date() <= d0 + dt.timedelta(days=7)]
            if len(win) < 7:
                continue
            for z in zones:
                if z["side"] == "support":
                    touched = any(b["l"] <= z["hi"] for b in win)
                    broken = any(b["c"] < z["lo"] for b in win)
                else:
                    touched = any(b["h"] >= z["lo"] for b in win)
                    broken = any(b["c"] > z["hi"] for b in win)
                k = stats.setdefault(z["label"], {"n": 0, "touched": 0, "held": 0, "broken": 0})
                k["n"] += 1
                k["touched"] += touched
                k["held"] += touched and not broken
                k["broken"] += broken
                evaluated += 1
    first = min(lg) if lg else str(today)
    return {"by_label": stats, "evaluated": evaluated, "log_days": len(lg), "first_log": first,
            "first_eval_date": str(dt.date.fromisoformat(first) + dt.timedelta(days=8))}


# ---------------- CFTC 机构持仓：变化与方向判断 ----------------
def cftc_view(cf, coins, gen_date):
    """给 CME 机构持仓加上周、4 周变化、一年分位和方向判断。
    资产管理机构、杠杆基金按净持仓变化判断（变化小于总持仓 1% 视为不明显）；交易商只显示；
    再结合同期价格看总持仓结构。5 项合计 ≥ +2 偏多，≤ −2 偏空。"""
    if not cf:
        return cf
    for sym, x in cf.items():
        L, P, A = x["latest"], x.get("prev"), x.get("ago4w")
        hist = x["history"]
        th = 0.01 * (L["oi"] or 1)
        def d(k, ref):
            return L[k] - ref[k] if ref else None
        def leg(ref, pre):
            if not ref:
                return None
            dl, ds = L[pre + "_long"] - ref[pre + "_long"], L[pre + "_short"] - ref[pre + "_short"]
            parts = []
            if abs(dl) >= th / 2:
                parts.append(("增持多头" if dl > 0 else "减持多头"))
            if abs(ds) >= th / 2:
                parts.append(("增持空头" if ds > 0 else "减持空头"))
            return {"d_long": dl, "d_short": ds, "action": "、".join(parts) or "变化不大"}
        def pctl(k):
            vals = [h[k] for h in hist]
            v = L[k]
            return 100 * (sum(1 for z in vals if z < v) + 0.5 * sum(1 for z in vals if z == v)) / len(vals)
        cats = {}
        for key, name in (("am", "资产管理机构"), ("lm", "杠杆基金"), ("dl", "交易商")):
            cats[key] = {"name": name, "net": L[key + "_net"], "d1w": d(key + "_net", P), "d4w": d(key + "_net", A),
                         "pctl": pctl(key + "_net"), "weeks": len(hist)}
            cats[key]["leg1w"] = leg(P, key)
            cats[key]["leg4w"] = leg(A, key)
        sig = lambda v: 0 if v is None or abs(v) < th else (1 if v > 0 else -1)
        items, why = {}, {}
        am, lm = cats["am"], cats["lm"]
        items["am_1w"] = sig(am["d1w"])
        why["am_1w"] = "资产管理机构较上期" + ("净多增加，在增持" if items["am_1w"] > 0 else "净多减少，在减持" if items["am_1w"] < 0 else "变化不大")
        items["am_4w"] = sig(am["d4w"])
        why["am_4w"] = "资产管理机构近 4 周" + ("净多累计增加" if items["am_4w"] > 0 else "净多累计减少" if items["am_4w"] < 0 else "变化不大")
        items["lm_1w"] = sig(lm["d1w"])
        why["lm_1w"] = "杠杆基金较上期" + ("净空减少（空头回补或加多）" if items["lm_1w"] > 0 else "净空增加（加空，也可能是基差套利）" if items["lm_1w"] < 0 else "变化不大")
        items["lm_4w"] = sig(lm["d4w"])
        why["lm_4w"] = "杠杆基金近 4 周" + ("净空减少（空头回补或加多）" if items["lm_4w"] > 0 else "净空增加（加空，也可能是基差套利）" if items["lm_4w"] < 0 else "变化不大")
        # 总持仓与价格：用同期现货价格
        c = next((c for c in coins if c["sym"] == sym), None)
        ps, pchg = (c or {}).get("price_series") or [], None
        if ps and P:
            n = len(ps)
            back = (gen_date - dt.date.fromisoformat(P["date"])).days
            back_l = (gen_date - dt.date.fromisoformat(L["date"])).days
            if back < n and back_l < n:
                pchg = (ps[n - 1 - back_l] / ps[n - 1 - back] - 1) * 100
        oichg = (L["oi"] / P["oi"] - 1) * 100 if P and P["oi"] else None
        if pchg is not None and oichg is not None and abs(oichg) >= 2 and abs(pchg) >= 1:
            items["oi_px"] = 1 if (pchg > 0 and oichg > 0) else -1 if (pchg < 0 and oichg > 0) else 0
            why["oi_px"] = f"上期到本期价格 {pchg:+.1f}%、总持仓 {oichg:+.1f}%：" + (
                "价涨仓增，新资金做多" if pchg > 0 and oichg > 0 else "价跌仓增，新资金做空" if pchg < 0 and oichg > 0 else
                "价涨仓减，空头回补" if pchg > 0 else "价跌仓减，多头离场")
        else:
            items["oi_px"] = 0
            why["oi_px"] = "总持仓或价格变化不明显" + (f"（价格 {pchg:+.1f}%、持仓 {oichg:+.1f}%）" if pchg is not None and oichg is not None else "")
        total = sum(items.values())
        x["cats"] = cats
        x["score"] = {"items": items, "why": why, "total": total,
                      "verdict": "偏多" if total >= 2 else "偏空" if total <= -2 else "中性",
                      "price_chg": pchg, "oi_chg": oichg}
    return cf

# ---------------- 主流程 ----------------
def main():
    t0 = time.time()
    log("1/4 市值与合约市场 ...")
    markets = []
    for page in (1, 2):
        markets += cg(f"/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=100&page={page}"
                      f"&price_change_percentage=24h,7d,30d")
    mk = {}
    for r in markets:  # 同代码取市值最大者
        mk.setdefault(r["symbol"].upper(), r)
    perp_oi, inst, hlmap = perp_universe()
    log("2/4 选币（30 天平均市值 + 缓冲区）...")
    core, watch, info, st, events = select_universe(markets, perp_oi, inst)
    log(f"  核心: {core}\n  候补: {watch}")

    log("3/4 期权与单币指标 ...")
    opts = {c: safe(lambda c=c: options_mod.analyze(c, STATE), None, f"options {c}") for c in ("BTC", "ETH")}
    gate_c = safe(exchanges.gate_contracts, {}, "gate contracts")
    hl_ctx = safe(exchanges.hl_contexts, {}, "hyperliquid contexts")
    marks = {k: float(v.get("markPx") or 0) for k, v in (hl_ctx or {}).items()} or None
    hl_whales = safe(lambda: whales.collect_all(STATE, core + watch, marks), None, "hyperliquid whales")
    whale_map, whale_accts = safe(lambda: whales.coin_view(hl_whales), ({}, 0), "whale coin view")
    okx_spot_tk = {d["instId"]: d for d in okx("/api/v5/market/tickers?instType=SPOT")}
    okx_swap_tk = {d["instId"]: d for d in okx("/api/v5/market/tickers?instType=SWAP")}
    bars = {}
    def one(sym, full=True):
        """full=False：名单外的币，只给“新对冲”打分用，不取和打分无关的数据。"""
        m = coin_metrics(sym, mk.get(sym, {}), inst, hlmap, okx_spot_tk, okx_swap_tk)
        e = info.get(sym, {})
        m["tier"] = "fixed" if sym in FIXED else "core" if sym in core else "watch"
        m["rank30"], m["mcap30"] = e.get("rank30"), e.get("mcap30")
        k = st.get("streak", {}).get(sym, {})
        m["streak_promote"], m["streak_demote"] = k.get("promote", 0), k.get("demote", 0)
        m["gate"] = safe(lambda: exchanges.gate(sym, gate_c), None, f"{sym} gate")
        m["binance"] = safe(lambda: exchanges.binance(sym, STATE), None, f"{sym} binance") if full else None
        m["hyperliquid"] = safe(lambda: exchanges.hyperliquid(sym, hl_ctx, STATE), None, f"{sym} hyperliquid") if full else None
        combine(m, safe(lambda: merge.gate_series(sym, gate_c), None, f"{sym} gate series"))
        m["whale"] = whale_map.get(sym)
        m["whale_accounts"] = whale_accts
        m["score"] = score(m)
        o = opts.get(sym) or {}
        m["levels"] = safe(lambda: levels.build(
            m.get("_d1"), m.get("_h4"), m.get("_h1"), m.get("_venues"),
            ma={"MA20": m.get("ma20"), "MA60": m.get("ma60"), "EMA50": m.get("ema50"), "MA200": m.get("ma200")},
            walls={"call_wall": o.get("near_call_wall"), "put_wall": o.get("near_put_wall")} if o else None,
            dvol=o.get("dvol"), vol_d1=m.get("_vol_d1"), cvd_h4=m.get("_cvd_h4")), None, f"{sym} levels")
        if not full:
            return m
        m["atr1d_closed"] = paper.atr_closed(m.get("_d1"), time.time() * 1000)
        m["mmr_tiers"] = safe(lambda: margin_tiers(sym, inst), None, f"{sym} margin tiers")
        bars[sym] = safe(lambda: perp_bars(sym), None, f"{sym} perp 1H")
        log(f"  {sym}")
        return m
    with ThreadPoolExecutor(3) as ex:  # 三个币并行；各接口按币种或 IP 限速，超限会自动等待重试
        coins = list(ex.map(one, core + watch))
    lots = safe(lambda: exchanges.binance_lots([c["sym"] for c in coins], load_json(os.path.join(STATE, "binance_lots.json"), {})), {}, "binance lots")
    if lots:
        save_json(os.path.join(STATE, "binance_lots.json"), lots)
    for c in coins:
        if lots.get(c["sym"]):
            c["lot"] = {**lots[c["sym"]], "min_usd": exchanges.MIN_USD.get(c["sym"], 5)}
    tracking = safe(lambda: track_levels(coins, dt.datetime.now(dt.timezone.utc).date()), None, "tracking")
    lv_log = load_json(os.path.join(DATA, "levels_log.json"), {})
    def add_view(m):
        if m.get("levels"):
            log_m = safe(lambda: levels.fill_log(lv_log, m["sym"], m.get("_d1"), m.get("_h4_long") or m.get("_h4")), lv_log, f"{m['sym']} level log")
            m["levels"]["view"] = safe(lambda: levels.view(m["levels"], m.get("_d1"), log_m, m["sym"]), None, f"{m['sym']} level view")
    for m in coins:
        add_view(m)
        for x in (m, m.get("gate"), m.get("binance"), m.get("hyperliquid")):
            for k in [k for k in x or {} if k.startswith("_")]:
                del x[k]

    log("4/4 市场层面数据 ...")
    btc = next((c for c in coins if c["sym"] == "BTC"), {})
    eth = next((c for c in coins if c["sym"] == "ETH"), {})
    mkt = market_level(btc.get("close"), eth.get("close"), opts)
    mkt["cftc"] = safe(exchanges.cftc, None, "cftc")
    mkt["cftc"] = safe(lambda: cftc_view(mkt["cftc"], coins, dt.datetime.now(dt.timezone.utc).date()), mkt["cftc"], "cftc view")
    mkt["hl_whales"] = hl_whales
    safe(lambda: macro.attach(mkt, sys.modules[__name__], STATE), None, "macro")

    # 纸上账户：前三个只有开仓分数不同，鲸鱼策略用矩阵分数、换打法；行情只取一次
    memo = {}
    def once(kind, fn):
        def f(s, t):
            if (kind, s, t) not in memo:
                memo[kind, s, t] = fn(okx, s, t)
            return memo[kind, s, t]
        return f
    def signal(key, c):
        key = paper.SIGNAL.get(key, key)
        if key == "paper_combo":
            return paper.combo(c["score"]["items"])
        if key == "paper_super":
            r = superscore.row(c, mkt)
            return r["total"], r["n"]
        return c["score"]["total"], c["score"]["n"]
    hd = {}
    def hedge_data(now):
        """对冲名单的收盘价和费率，一次更新只取一次；取不到时为 (None, None)，仓位不动，下次再试。"""
        if not hd:
            ex, vol, path = excluded_ids(), {}, os.path.join(STATE, "hedge_universe.json")
            for r in markets:
                s = r["symbol"].upper()
                t = okx_swap_tk.get(f"{s}-USDT-SWAP")
                if t and s not in vol and r["id"] not in ex and not looks_excluded(r):
                    vol[s] = float(t["volCcy24h"] or 0) * float(t["last"] or 0)
            hd["closes"], hd["fund"], cached = safe(lambda: hedge.fetch(okx, sorted(vol, key=lambda s: -vol[s]), load_json(path, None), now), (None, None, None), "对冲策略打分")
            if cached:
                save_json(path, cached)
        return hd["closes"], hd["fund"]
    def tested_scores(syms):
        """{币: 回测过的 10 条合计分}；不在 15 币名单里的现算。"""
        have = {c["sym"]: c for c in coins}
        def f(s):
            if s in have:
                return superscore.tested(have[s])
            m = one(s, False)
            add_view(m)
            return superscore.tested(m)
        with ThreadPoolExecutor(3) as ex:
            return {s: x for s, x in zip(syms, ex.map(lambda s: safe(lambda: f(s), None, f"{s} 新对冲打分"), syms)) if x is not None}
    def run_hedge(st, now, new=False):
        rows = None
        if hedge.due(st, now):
            closes, fund = hedge_data(now)
            if closes:
                sc = tested_scores(list(closes)) if new else None
                rows = hedge.book(closes, fund, sc) if not new or hedge.enough(sc, closes) else None
        return hedge.run(st, rows, now, once("bars", paper.okx_bars), once("fund", paper.okx_funding), label="超级分" if new else "强弱")
    pstates, pviews = {}, {}
    for key, fname, name, entry, least in paper.ACCOUNTS:
        def go():
            now, old = int(time.time() * 1000), paper.load(os.path.join(STATE, fname))
            if key in (paper.HEDGE, paper.HEDGE2):
                return run_hedge(old, now, key == paper.HEDGE2)
            sig = paper.MAIN if key == paper.BOTH else key
            pin = [{"sym": c["sym"], "tier": c["tier"], "atr": c["atr1d_closed"], "total": t, "n": n, "rank": c.get("rank30"), "trend": c["score"]["items"].get("trend")} for c in coins for t, n in [signal(sig, c)]]
            f = lambda x: (paper.run_whale if key == paper.WHALE else paper.run)(x, pin, now, once("bars", paper.okx_bars), once("fund", paper.okx_funding), entry, least, **paper.OPTS.get(sig, {}))
            return hedge.run_both(old, now, f, lambda x: run_hedge(x, now)) if key == paper.BOTH else f(old)
        pstates[key], pviews[key] = safe(go, (None, None), name)
        for w in (pviews[key] or {}).get("warn", []):
            log(f"  [paper] {name}：{w}")

    if pviews.get(paper.MAIN):                   # 页面的平仓表只带最近 50 笔，“有没有照规则做”要冻结后的全部
        pviews[paper.MAIN]["frozen_closed"] = paper.frozen_closed(pstates[paper.MAIN])

    # 数王策略（trio.py，原名三合一）：趋势部分用五仓账户这次的持仓，另外两部分自己取数；why.step = trio.step 加上每一笔的原因。不在 paper.ACCOUNTS 里，出错也不影响别的账户
    tx = {}                                      # 这次用到的时间、强弱差、多空比和五仓账户，下面的测试账户接着用
    def run_trio():
        p = lambda f: os.path.join(STATE, f)
        def names():
            ex = excluded_ids()
            return trio.candidates(markets, okx_swap_tk, lambda r: r["id"] in ex or looks_excluded(r))
        ls = paper.load(p("trio_ls.json")) or {}        # 读不出来就报错，不当成空的：过期的历史拿不回来
        five, now = pstates.get(paper.MAIN) or paper.load(p("paper_five.json")), int(time.time() * 1000)
        st, v, data = why.step(paper.load(p(trio.FILE)), five, load_json(p("trio_data.json"), {}), ls, okx, names, now, once("bars", paper.okx_bars), once("fund", paper.okx_funding), log)
        tx.update(now=now, look=(data, ls, five))
        exchanges._save(p("trio_ls.json"), ls)
        exchanges._save(p("trio_data.json"), data)
        v["px"] = {s: float(t["last"]) for s in {*v["order"], *(q["sym"] for q in v["positions"])} for t in [okx_swap_tk.get(f"{s}-USDT-SWAP")] if t and float(t["last"] or 0) > 0}      # 只给页面算用户自己的盈亏用：策略平掉了、用户还拿着的币也要有价格
        return st, v
    tstate, tview = safe(run_trio, (None, None), trio.NAME)
    for w in (tview or {}).get("warn", []):
        log(f"  [paper] {trio.NAME}：{w}")

    # 数王策略的三个测试账户（mix.py）：数王部分照用上面算好的目标，组合加码部分和 paper_c5 的信号、参数一样
    def run_mix(fname, m, share):
        now, entry, least = tx.get("now") or int(time.time() * 1000), *next(a[3:] for a in paper.ACCOUNTS if a[0] == mix.C5)
        pin = [{"sym": c["sym"], "tier": c["tier"], "atr": c["atr1d_closed"], "total": t, "n": n, "rank": c.get("rank30"), "trend": c["score"]["items"].get("trend")} for c in coins for t, n in [signal(mix.C5, c)]]
        b, f = once("bars", paper.okx_bars), once("fund", paper.okx_funding)
        return mix.step(paper.load(os.path.join(STATE, fname)), m, share, (tview or {}).get("goal"), now, b, f, lambda x: paper.run(x, pin, now, b, f, entry, least, **paper.OPTS[mix.C5]),
                        {c["sym"]: c["score"] for c in coins}, tx.get("look"), log)
    mstates, mviews = {}, {}
    for key, fname, name, m, share in mix.ACCOUNTS:
        mstates[key], mviews[key] = safe(lambda: run_mix(fname, m, share), (None, None), name)
        for w in (mviews[key] or {}).get("warn", []):
            log(f"  [paper] {name}：{w}")

    ranking = sorted(info.values(), key=lambda e: e["rank30"])
    now = dt.datetime.now(dt.timezone.utc)
    out = {
        "generated_utc": now.strftime("%Y-%m-%d %H:%M"),
        "rules": {"fixed": FIXED, "core_size": CORE_SIZE, "watch_size": WATCH_SIZE, "promote_rank": PROMOTE_RANK,
                  "demote_rank": DEMOTE_RANK, "streak_days": STREAK_DAYS, "review": "每周一（UTC）",
                  "min_perp_oi_usd": MIN_PERP_OI_USD, "excluded": "稳定币、波场 TRX、包装/桥接币、质押衍生币、代币化黄金和股票"},
        "events": events,
        "universe_history": st.get("history", [])[-10:],
        "ranking": [{"sym": e["sym"], "name": e["name"], "rank30": e["rank30"], "mcap30": e["mcap30"], "mcap": e["mcap"]}
                    for e in ranking],
        "coins": coins,
        "market": mkt,
        "tracking": tracking,
        "freeze": paper.FREEZE,
        **pviews,
        "paper_cmp": safe(lambda: paper.compare({k: v for k, v in pstates.items() if v}), None, "paper compare"),
        "paper_pair": safe(lambda: hedge.race(five=pstates[paper.MAIN], hedge=pstates[paper.HEDGE], both=pstates[paper.BOTH]), None, "paper pair"),
        "paper_hedges": safe(lambda: hedge.race(hedge=pstates[paper.HEDGE], new=pstates[paper.HEDGE2]), None, "paper hedges"),
        trio.KEY: tview,
        "trio_cmp": safe(lambda: hedge.race(trio=tstate, five=pstates[paper.MAIN], hedge=pstates[paper.HEDGE], both=pstates[paper.BOTH]), None, "trio compare"),
        **mviews,
        "mix_cmp": safe(lambda: hedge.race(king=tstate, **mstates, c5=pstates[mix.C5]), None, "mix compare"),
        "elapsed_s": round(time.time() - t0),
    }
    slog = os.path.join(DATA, "super_log.json")
    out["super"], srec = safe(lambda: superscore.build(out, load_json(slog, [])), (None, None), "super score")
    out["overview"] = safe(lambda: overview.build(load_json(os.path.join(DATA, "latest.json"), None), out, now), None, "overview")
    if srec:
        with open(slog, "w") as f:
            json.dump(srec, f, separators=(",", ":"))
    for key, fname, *_ in paper.ACCOUNTS:  # 和页面数据一起保存；中途出错时账户状态不变，下次从上次检查的时间补查
        if pstates[key]:
            save_json(os.path.join(STATE, fname), pstates[key])
    if tstate:
        save_json(os.path.join(STATE, trio.FILE), tstate)
    for key, fname, *_ in mix.ACCOUNTS:
        if mstates[key]:
            save_json(os.path.join(STATE, fname), mstates[key])
    with open(os.path.join(DATA, "bars.json"), "w") as f:   # 单独存，不进每日历史
        json.dump({k: v for k, v in bars.items() if v}, f, separators=(",", ":"))
    save_json(os.path.join(DATA, "latest.json"), out)
    save_json(os.path.join(DATA, "history", now.strftime("%Y-%m-%d") + ".json"), out)
    log(f"完成，用时 {out['elapsed_s']} 秒 -> data/latest.json")


if __name__ == "__main__":
    main()
