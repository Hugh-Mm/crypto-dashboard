"""多交易所合并：现货成交与 CVD、合约 CVD、持仓、资金费率、散户多空比、多空成本区的原始数据。

原则：
- 价格结构（高低点、均线、RSI、FVG）只用币安现货，各家价格几乎一致，合并没有意义
- 持仓变化只比较"现在和当时都有数据"的交易所，避免因为缺一家而算出假变化
- 每个合并值都记录实际用到的交易所（src_*），某家取不到时自动用剩下的
"""
import datetime as dt, json, time, urllib.request
from exchanges import _json, _pctile, UA

DAY, H4 = 86400, 14400
VENUES = ("OKX", "Gate", "币安", "Hyperliquid")


def _get(url, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            if i == tries - 1 or getattr(e, "code", None) == 404:
                raise
            time.sleep(2 * (i + 1))


def _day(ts):
    return str(dt.datetime.fromtimestamp(ts, dt.timezone.utc).date())


def _pct(a, b):
    return (a / b - 1) * 100 if a is not None and b else None


# ---------------- 现货：币安 + OKX（主动买卖），再加 Coinbase（只有成交量） ----------------
def spot(sym, d1, h4, errs):
    """返回 (日线带合并成交量, 日线带合并主动买卖, 4H 带合并主动买卖, 来源)。输入的币安 K 线不被修改。"""
    vol_src, cvd_src = ["币安"], ["币安"] if d1[-1].get("tbq") is not None else []
    vol = [dict(b) for b in d1]
    if cvd_src:  # d1 来自币安时才叠加 OKX、Coinbase；退回 OKX 时不重复加
        try:
            rows = _get(f"https://www.okx.com/api/v5/market/candles?instId={sym}-USDT&bar=1Dutc&limit=300")["data"]
            m = {int(r[0]): (float(r[5]), float(r[7])) for r in rows}
            if m:
                for b in vol:
                    v, q = m.get(b["t"], (0, 0))
                    b["v"] += v
                    b["qv"] += q
                vol_src.append("OKX")
        except Exception as e:
            errs.append(f"OKX 现货 K 线：{type(e).__name__}")
        try:
            rows = _get(f"https://api.exchange.coinbase.com/products/{sym}-USD/candles?granularity=86400")
            m = {int(r[0]) * 1000: (float(r[5]), (float(r[1]) + float(r[2]) + float(r[4])) / 3) for r in rows}
            if m:
                for b in vol:
                    v, px = m.get(b["t"], (0, 0))
                    b["v"] += v
                    b["qv"] += v * px
                vol_src.append("Coinbase")
        except Exception as e:
            errs.append(f"Coinbase K 线：{type(e).__name__}")
    else:
        vol_src = ["OKX"]
    dd, hh = [dict(b) for b in d1], [dict(b) for b in h4 or []]
    if cvd_src:
        try:  # 1H 数据按币数计，覆盖 30 天；聚合到 UTC 日和 4H
            rows = _get(f"https://www.okx.com/api/v5/rubik/stat/taker-volume?ccy={sym}&instType=SPOT&period=1H")["data"]
            for bars, step in ((dd, DAY), (hh, H4)):
                agg = {}
                for t, sell, buy in rows:
                    k = int(t) // 1000 // step * step * 1000
                    a = agg.setdefault(k, [0.0, 0.0])
                    a[0] += float(sell)
                    a[1] += float(buy)
                for b in bars:
                    if b["t"] in agg:
                        px = (b["h"] + b["l"] + b["c"]) / 3
                        s, y = agg[b["t"]]
                        b["qv"] += (s + y) * px
                        b["tbq"] += y * px
            if rows:
                cvd_src.append("OKX")
        except Exception as e:
            errs.append(f"OKX 现货主动买卖：{type(e).__name__}")
    return vol, dd, hh, vol_src, cvd_src


# ---------------- 合约：各家原始序列 ----------------
def gate_series(sym, contracts):
    c = contracts.get(f"{sym}_USDT")
    if not c:
        return None
    mult = float(c.get("quanto_multiplier") or 0)
    if not mult:
        return None
    base = f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract={sym}_USDT"
    h4 = sorted(_json(f"{base}&interval=4h&limit=100") or [], key=lambda r: r["time"])
    d1 = sorted(_json(f"{base}&interval=1d&limit=31") or [], key=lambda r: r["time"])
    fr = _json(f"https://api.gateio.ws/api/v4/futures/usdt/funding_rate?contract={sym}_USDT&limit=400") or []
    delta = lambda r: ((r.get("long_taker_size") or 0) - (r.get("short_taker_size") or 0)) * mult * (r.get("mark_price") or 0)
    gross = lambda r: ((r.get("long_taker_size") or 0) + (r.get("short_taker_size") or 0)) * mult * (r.get("mark_price") or 0)
    return {"oi4h": [(r["time"] * 1000, r["open_interest"] * mult) for r in h4],
            "side4h": {r["time"] * 1000: delta(r) for r in h4},
            "delta_d": {_day(r["time"]): delta(r) for r in d1}, "gross_d": {_day(r["time"]): gross(r) for r in d1},
            "ls_d": [r.get("lsr_account") for r in d1],
            "funding": [(int(x["t"]), float(x["r"])) for x in fr]}


def funding_buckets(rows):
    """[(结算时间秒, 当期费率)] -> {8 小时桶: 8 小时费率}。间隔按相邻两次结算推算，币种改过结算间隔也不会算错。"""
    rows = sorted(rows)
    out = {}
    for i, (t, r) in enumerate(rows):
        gap = (t - rows[i - 1][0]) if i else (rows[1][0] - t if len(rows) > 1 else 8 * 3600)
        h = min(max(round(gap / 3600), 1), 8)
        out.setdefault((t - 120) // 28800, []).append(r * 8 / h)
    return {k: sum(v) / len(v) for k, v in out.items()}


def funding(cur, hist, weight):
    """按持仓金额加权的当前费率和 30 天分位数。cur/weight：{交易所: 值}，hist：{交易所: {桶: 费率}}。"""
    vs = [v for v in cur if cur[v] is not None and weight.get(v) and hist.get(v)]
    if not vs:
        return None
    tot = sum(weight[v] for v in vs)
    now = sum(cur[v] * weight[v] for v in vs) / tot
    lo = int(time.time()) // 28800 - 90
    series = []
    for k in sorted(set().union(*(hist[v] for v in vs))):
        have = [v for v in vs if k in hist[v]]
        w = sum(weight[v] for v in have)
        if k >= lo and w >= 0.6 * tot:  # 主要交易所都有数据的时段才参与分位
            series.append(sum(hist[v][k] * weight[v] for v in have) / w)
    if len(series) < 30:
        return None
    return {"now": now, "pctile": _pctile(series, now), "avg30": sum(series) / len(series), "n": len(series), "src": vs}


def oi_change(pairs):
    """pairs：{交易所: (现在的币数, 当时的币数)}，只合计两头都有的交易所。"""
    ok = {k: p for k, p in pairs.items() if p and p[0] and p[1]}
    if not ok:
        return None, []
    return _pct(sum(p[0] for p in ok.values()), sum(p[1] for p in ok.values())), list(ok)


def cvd_daily(parts, days=30):
    """parts：{交易所: {日期: 净主动买入美元}} -> 合并日序列。"""
    ds = sorted(set().union(*(set(p) for p in parts.values())))[-days:]
    return ds, [sum(p.get(d, 0) for p in parts.values()) for d in ds]

