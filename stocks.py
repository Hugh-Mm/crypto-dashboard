"""美股永续合约数据（Gate）。单独运行：python3 stocks.py -> data/stocks_gate.json。
只采集，不参与加密货币评分；us_collect.py 会调用它。"""
import datetime as dt, os, sys, time
from concurrent.futures import ThreadPoolExecutor
from exchanges import _json, _save, gate_contracts

GATE = "https://api.gateio.ws/api/v4/futures/usdt"
POOL = ["QQQ", "SPY", "NVDA", "GOOGL", "AAPL", "MSFT", "AMZN", "META", "TSLA", "AMD", "AVGO", "TSM", "MU", "INTC"]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "stocks_gate.json")


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def oi_usd(contract):
    """单边持仓金额。不能用 contract_stats 的 open_interest：它把多空两边加在一起，正好是 2 倍。"""
    size, mult, px = (_f(contract.get(k)) for k in ("position_size", "quanto_multiplier", "mark_price"))
    return size * mult * px if None not in (size, mult, px) else None


def funding_annual(rows, days=30, now=None):
    """[{t, r}] -> 最近 days 天已结算费率之和折算的年化 %。上市不足 days 天按实际天数，少于 7 天不给。"""
    now = now or time.time()
    rows = [(int(x["t"]), float(x["r"])) for x in rows]
    if not rows:
        return None
    span = min(days, (now - min(t for t, _ in rows)) / 86400)
    if span < 7:
        return None
    return sum(r for t, r in rows if t > now - days * 86400) * 100 / span * 365


def bars(sym, interval="1d", limit=2000):
    """[[开盘时间秒, 开, 高, 低, 收, 成交额 USDT]]，按时间升序；最后一根通常还没收盘。日线按 UTC 0 点切分，不是美股收盘。"""
    rows = _json(f"{GATE}/candlesticks?contract={sym}_USDT&interval={interval}&limit={limit}") or []
    return sorted([int(r["t"])] + [float(r[k]) for k in ("o", "h", "l", "c", "sum")] for r in rows)


def stock(sym, contracts, tickers):
    name = f"{sym}_USDT"
    c, t = contracts.get(name), tickers.get(name)
    if not c or not t or c.get("contract_type") != "stocks" or c.get("in_delisting"):
        return None
    bid, ask, last = _f(t.get("highest_bid")), _f(t.get("lowest_ask")), _f(t.get("last"))
    d1 = bars(sym)
    st = _json(f"{GATE}/contract_stats?contract={name}&interval=1h&limit=1") or []
    fr = _json(f"{GATE}/funding_rate?contract={name}&limit=1000") or []
    st = st[-1] if st else {}
    return {"price": last, "index": _f(c.get("index_price")), "mark": _f(c.get("mark_price")),
            "spread_bp": (ask - bid) / last * 1e4 if bid and ask and last else None,
            "vol24h_usd": _f(t.get("volume_24h_quote")), "oi_usd": oi_usd(c),
            "funding_now": _f(c.get("funding_rate")), "funding_annual_30d": funding_annual(fr),
            "ls_acct": st.get("lsr_account"), "ls_top_pos": st.get("top_lsr_size"),
            "taker_fee": _f(c.get("taker_fee_rate")), "lever_max": _f(c.get("leverage_max")),
            "days": len(d1), "d1": d1}


def collect(pool=POOL):
    contracts = gate_contracts()
    tickers = {t["contract"]: t for t in _json(f"{GATE}/tickers") or []}
    errs = {}

    def one(s):
        try:
            r = stock(s, contracts, tickers)
            if r is None:
                errs[s] = "Gate 没有可用的股票合约"
            return r
        except Exception as e:  # 单个品种失败不影响其他品种
            errs[s] = f"{type(e).__name__}: {e}"
    with ThreadPoolExecutor(4) as ex:
        got = dict(zip(pool, ex.map(one, pool)))
    return {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "source": "Gate",
            "stocks": {s: r for s, r in got.items() if r}, "errors": errs}


if __name__ == "__main__":
    d = collect()
    if not d["stocks"]:
        sys.exit(f"没有取到任何数据：{d['errors']}")
    _save(OUT, d)
    n = lambda v, f="{:.1f}": "-" if v is None else f.format(v)
    print("品种      现价   价差bp  24h成交$M  持仓$M  资金费年化%  账户多空比  日线根数")
    for s, r in d["stocks"].items():
        print(f"{s:6s}{n(r['price'], '{:.2f}'):>9}{n(r['spread_bp']):>8}{n((r['vol24h_usd'] or 0) / 1e6):>10}{n((r['oi_usd'] or 0) / 1e6):>9}"
              f"{n(r['funding_annual_30d']):>11}{n(r['ls_acct'], '{:.2f}'):>11}{r['days']:>10}")
    for s, e in d["errors"].items():
        print("失败", s, e)
