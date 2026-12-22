#!/usr/bin/env python3
"""美股策略网站的数据：python3 us_collect.py -> data/us_latest.json。只读行情，不下单，也不影响加密货币面板。

- 股票日线（复权）：腾讯财经；只用已收盘的日线
- 合约：Gate、OKX 实时，Binance 公开数据仓库（晚 1～2 天）
- 财报：美国证监会 data.sec.gov（8-K 2.02 发布时间、GAAP 摊薄 EPS），缓存在 state/us_earnings.json
历史回测和因子检验结果是固定文件 data/us_research.json，这里不重算。
"""
import bisect, datetime as dt, gzip, json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
import stocks
from exchanges import _bn_kline, _bn_metrics, _json, _load, _save

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT, CACHE = os.path.join(ROOT, "data", "us_latest.json"), os.path.join(ROOT, "state", "us_earnings.json")
NY = ZoneInfo("America/New_York")
NAMES = {"QQQ": "纳指 100 ETF", "SPY": "标普 500 ETF", "NVDA": "英伟达", "GOOGL": "谷歌", "AAPL": "苹果", "MSFT": "微软", "AMZN": "亚马逊", "META": "Meta",
         "TSLA": "特斯拉", "AMD": "超威", "AVGO": "博通", "TSM": "台积电", "MU": "美光", "INTC": "英特尔"}
SUFFIX = {"SPY": "AM", "TSM": "N"}                       # 其余都在纳斯达克（OQ）
CIK = {"NVDA": 1045810, "GOOGL": 1652044, "AAPL": 320193, "MSFT": 789019, "AMZN": 1018724, "META": 1326801, "TSLA": 1318605, "AMD": 2488,
       "AVGO": 1730168, "MU": 723125, "INTC": 50863}     # 台积电是外国公司，没有 8-K
MA, LOOK, SKIP, VOL, TOP = 200, 126, 5, 60, 5
COST, FUND = 0.0007, 0.05 / 252                          # 每边手续费 + 滑点；多头资金费按年化 5% 估算，和回测一致
TRACK = "2026-12-22"                                     # 从这天的收盘起算实际跟踪，之前的曲线是回测
HOLD = 20                                                # 财报双重信号持有的交易日数


# ---------- 股票日线 ----------
def closed(rows, now):
    """去掉还没收盘的当天日线（美东 16:15 以后才算收盘）。"""
    n = now.astimezone(NY)
    today = str(n.date())
    return [r for r in rows if r[0] < today or (r[0] == today and (n.hour, n.minute) >= (16, 15))]


def daily(sym, now):
    s = f"us{sym}.{SUFFIX.get(sym, 'OQ')}"
    d = _json(f"https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?param={s},day,{now.year - 3}-01-01,{now.date()},640,qfq")
    k = d["data"][s]
    rows = [[r[0]] + [float(x) for x in r[1:5]] for r in (k.get("qfqday") or k["day"])]      # 日期、开、收、高、低
    return closed(rows, now)


# ---------- 指标和策略 ----------
def sma(v, i, n):
    return sum(v[i - n + 1:i + 1]) / n if i >= n - 1 else None


def momentum(c, i):
    return c[i - SKIP] / c[i - LOOK] - 1 if i >= LOOK else None


def vol(c, i, n=VOL):
    if i < n:
        return None
    r = [c[j] / c[j - 1] - 1 for j in range(i - n + 1, i + 1)]
    m = sum(r) / n
    return (sum((x - m) ** 2 for x in r) / (n - 1)) ** .5


def week_end(days, i):
    """days[i] 是不是它那一周最后一个已知交易日；最新一天只有在周五才算（周五休市时顺延到下周再确认）。"""
    a = dt.date.fromisoformat(days[i])
    if i + 1 < len(days):
        return dt.date.fromisoformat(days[i + 1]).isocalendar()[:2] != a.isocalendar()[:2]
    return a.weekday() == 4


def rule_weights(days, C):
    """每个收盘日决定的目标仓位（次日开盘执行）。规则：QQQ 和个股都在 200 日均线上方，取 6 个月动量前 5，按波动率倒数分配；
    每周最后一个交易日换股，平时只负责把跌破均线的剔除。"""
    out, w = [], {}
    for i in range(len(days)):
        above = {s: (m := sma(c, i, MA)) is not None and c[i] > m for s, c in C.items()}
        if week_end(days, i):
            r = sorted((s for s in C if above[s] and momentum(C[s], i) is not None), key=lambda s: -momentum(C[s], i))[:TOP]
            iv = {s: 1 / vol(C[s], i) for s in r}
            w = {s: v / sum(iv.values()) * len(r) / TOP for s, v in iv.items()}
        else:
            w = {s: v for s, v in w.items() if above[s]}
        out.append(dict(w) if above["QQQ"] else {})
    return out


def equity(days, O, C, W, start):
    """W[i] 在 i+1 日开盘成交。从 start（下标）收盘的 100 开始，返回每个收盘日的净值。"""
    e, cur, eq = 100.0, W[start - 1] if start else {}, [100.0]
    for i in range(start + 1, len(days)):
        night = sum(v * (O[s][i] / C[s][i - 1] - 1) for s, v in cur.items())
        new = W[i - 1]
        turn = sum(abs(new.get(s, 0) - cur.get(s, 0)) for s in set(new) | set(cur))
        day = sum(v * (C[s][i] / O[s][i] - 1) for s, v in new.items())
        e *= (1 + night) * (1 - turn * COST) * (1 + day - sum(new.values()) * FUND)
        cur = new
        eq.append(round(e, 3))
    return eq


# ---------- 财报 ----------
def sec(url):
    req = urllib.request.Request(url, headers={"User-Agent": "research-script/1.0", "Accept-Encoding": "gzip"})
    for i in range(3):
        try:
            b = urllib.request.urlopen(req, timeout=25).read()
            return json.loads(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b)
        except Exception:
            if i == 2:
                raise
            time.sleep(2 * (i + 1))


def _d(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def releases(ev, filed):
    """业绩公告 = 10-Q / 10-K 提交前 40 天内最后一份 8-K 2.02（排除特斯拉交付量这类公告）；最新一季的 10-Q 可能还没提交，单独补上。"""
    out = []
    for f in sorted(set(filed)):
        c = [t for t in ev if 0 <= _d(t[:10], f) <= 40]
        if c and c[-1] not in out:
            out.append(c[-1])
    if filed:
        out += [t for t in ev if t[:10] > max(filed) and (not out or _d(out[-1][:10], t[:10]) > 80)][-1:]
    return sorted(out)


def growth(eps, d):
    """最近一季 EPS 和上年同期相比：(a−b)/(|a|+|b|)，范围 −1～1。两个数取自同一份报告，拆股不影响；第四季用全年减前三季。"""
    q = [r for r in eps if 80 <= _d(r["start"], r["end"]) <= 100]
    y = [r for r in eps if 350 <= _d(r["start"], r["end"]) <= 380]
    n = [r for r in eps if 260 <= _d(r["start"], r["end"]) <= 285]
    sc = lambda a, b: (a - b) / (abs(a) + abs(b)) if a or b else 0.0

    def pair(rows, lo, hi, ref):
        c = [r for r in rows if lo <= _d(r["end"], ref) <= hi]
        if not c:
            return None
        e = max(r["end"] for r in c)
        a = min((r for r in c if r["end"] == e), key=lambda r: r["filed"])
        b = [r for r in rows if r["accn"] == a["accn"] and 355 <= _d(r["end"], e) <= 375]
        return (a, b[0]) if b else None
    p = pair(q, 5, 95, d)
    if p:
        return sc(p[0]["val"], p[1]["val"])
    p = pair(y, 5, 95, d)
    m = pair(n, 80, 100, p[0]["end"]) if p else None
    return sc(p[0]["val"] - m[0]["val"], p[1]["val"] - m[1]["val"]) if m else None


def earnings(sym, cache):
    base = f"https://data.sec.gov/%s/CIK{CIK[sym]:010d}%s.json"
    r = sec(base % ("submissions", ""))["filings"]["recent"]
    ev = sorted(r["acceptanceDateTime"][i] for i in range(len(r["form"])) if r["form"][i] == "8-K" and "2.02" in r["items"][i])
    filed = [r["filingDate"][i] for i in range(len(r["form"])) if r["form"][i] in ("10-Q", "10-K")]
    old = cache.get(sym) or {}
    if old.get("filed") != max(filed):                     # 有新的 10-Q / 10-K 才重新取 EPS
        e = sec(base % ("api/xbrl/companyconcept", "/us-gaap/EarningsPerShareDiluted"))
        cut = str(dt.date.today() - dt.timedelta(days=1100))
        old = {"filed": max(filed), "eps": [{k: x[k] for k in ("start", "end", "val", "accn", "filed")} for x in e["units"]["USD/shares"] if x.get("start") and x["end"] > cut]}
    cache[sym] = old
    return {"t": releases(ev, filed), "eps": old["eps"]}


def react_index(days, t):
    """公告对应的反应日：美东 16 点以后发布算下一个交易日。"""
    k = dt.datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(NY)
    d = str(k.date())
    i = bisect.bisect_left(days, d)
    return i + 1 if i < len(days) and days[i] == d and k.hour >= 16 else i


def earnings_view(sym, E, days, O, C, th, today):
    rows = []
    for t in E["t"]:
        i = react_index(days, t)
        if i <= VOL or t[:10] < str(today - dt.timedelta(days=400)):
            continue
        g = growth(E["eps"], t[:10])
        row = {"sym": sym, "at": t, "eps_g": g, "dir": 0}
        if i < len(days):
            r = C[sym][i] / C[sym][i - 1] - C["SPY"][i] / C["SPY"][i - 1]
            z = r / vol(C[sym], i - 1)
            row.update({"day": days[i], "react": r, "z": z})
            if g is not None:
                row["dir"] = 1 if z > th["z80"] and g > th["g60"] else -1 if z <= th["z20"] and g <= th["g40"] else 0
            if i + 1 < len(days):                          # 反应日的下一个交易日开盘进场
                j = min(i + HOLD, len(days) - 1)
                ex = lambda s: C[s][j] / O[s][i + 1] - 1
                row.update({"held": j - i, "after": ex(sym) - ex("SPY")})
        rows.append(row)
    nxt = None
    for t in E["t"]:                                       # 预计：去年同一季的日期加 52 周
        d = dt.date.fromisoformat(t[:10]) + dt.timedelta(days=364)
        if d >= today - dt.timedelta(days=7) and (not E["t"] or _d(E["t"][-1][:10], str(d)) > 45):
            nxt = str(d)
            break
    return rows, nxt


# ---------- 合约 ----------
def okx_all():
    g = lambda p: {x["instId"]: x for x in (_json("https://www.okx.com/api/v5/" + p) or {}).get("data") or []}
    return g("market/tickers?instType=SWAP"), g("public/open-interest?instType=SWAP")


def okx(sym, tk, oi):
    i = f"{sym}-USDT-SWAP"
    t = tk.get(i)
    if not t:
        return None
    p, b, a = (float(t[k] or 0) for k in ("last", "bidPx", "askPx"))
    h = (_json(f"https://www.okx.com/api/v5/public/funding-rate-history?instId={i}&limit=100") or {}).get("data") or []
    return {"price": p, "spread_bp": (a - b) / p * 1e4 if p and a and b else None, "vol24h_usd": float(t["volCcy24h"] or 0) * p,
            "oi_usd": float((oi.get(i) or {}).get("oiUsd") or 0) or None,
            "funding_annual_30d": stocks.funding_annual([{"t": int(x["fundingTime"]) // 1000, "r": x["realizedRate"]} for x in h])}


def binance(sym, today):
    for n in (1, 2, 3):
        d = str(today - dt.timedelta(days=n))
        m = _bn_metrics(sym, d)
        if m:
            k = _bn_kline(sym, d) or {}
            return {"as_of": d, "price": k.get("close"), "vol24h_usd": k.get("qv"), "oi_usd": m["oi_usd"], "ls_acct": m["ls_acct"]}
    return None


# ---------- 汇总 ----------
def build(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    pool, errs = stocks.POOL, []

    def many(fn, keys, label):
        def one(k):
            try:
                return k, fn(k)
            except Exception as e:
                errs.append(f"{label} {k}：{type(e).__name__}")
                return k, None
        with ThreadPoolExecutor(5) as ex:
            return dict(ex.map(one, keys))
    raw = many(lambda s: daily(s, now), pool, "日线")
    if any(not raw[s] for s in ("QQQ", "SPY")):
        raise SystemExit(f"QQQ / SPY 日线没取到，保留上次的数据：{errs}")
    syms = [s for s in pool if raw[s]]
    days = sorted(set.intersection(*({r[0] for r in raw[s]} for s in syms)))
    B = {s: {r[0]: r for r in raw[s]} for s in syms}
    O, C = ({s: [B[s][d][k] for d in days] for s in syms} for k in (1, 2))
    n = len(days) - 1

    # 策略曲线：最近一年
    W = rule_weights(days, C)
    s0 = max(MA + 1, min(n - 252, days.index(TRACK) if TRACK in days else n))   # 跟踪起点始终留在图里
    q_on = [(m := sma(C["QQQ"], i, MA)) is not None and C["QQQ"][i] > m for i in range(n + 1)]
    curves = {"rule": equity(days, O, C, W, s0), "qqq_ma": equity(days, O, C, [{"QQQ": 1.0} if x else {} for x in q_on], s0),
              "qqq": equity(days, O, C, [{"QQQ": 1.0}] * (n + 1), s0), "ew": equity(days, O, C, [{s: 1 / len(syms) for s in syms}] * (n + 1), s0)}
    since = next(i for i in range(n, -1, -1) if i == 0 or q_on[i - 1] != q_on[n])

    # 财报
    cache, th = _load(CACHE, {}), _load(os.path.join(ROOT, "data", "us_research.json"), {})["pead_th"]
    today = now.astimezone(NY).date()
    E = {}
    for s in (x for x in syms if x in CIK):                # 逐个请求，远低于证监会每秒 10 次的上限
        try:
            E[s] = earnings(s, cache)
        except Exception as e:
            errs.append(f"财报 {s}：{type(e).__name__}")
        time.sleep(.15)
    _save(CACHE, cache)
    events, nxt = [], {}
    for s, e in E.items():
        r, nxt[s] = earnings_view(s, e, days, O, C, th, today)
        events += r
    events.sort(key=lambda r: r["at"], reverse=True)

    # 合约
    g = stocks.collect(syms)
    errs += [f"Gate {s}：{e}" for s, e in g["errors"].items()]
    try:
        tk, oi = okx_all()
    except Exception as e:
        tk, oi = {}, {}
        errs.append(f"OKX：{type(e).__name__}")
    ox, bn = many(lambda s: okx(s, tk, oi), syms, "OKX"), many(lambda s: binance(s, now.date()), syms, "Binance")

    rank = {s: k + 1 for k, s in enumerate(sorted(syms, key=lambda s: -(momentum(C[s], n) or -9)))}
    rows = []
    for s in syms:
        ma, gt = sma(C[s], n, MA), g["stocks"].get(s)
        if gt:
            gt = {k: v for k, v in gt.items() if k != "d1"}
        lo = max(0, n - 251)
        rows.append({"sym": s, "name": NAMES[s], "close": C[s][n], "chg": C[s][n] / C[s][n - 1] - 1, "ma200": ma, "gap": C[s][n] / ma - 1, "above": C[s][n] > ma,
                     "mom": momentum(C[s], n), "rank": rank[s], "vol_y": vol(C[s], n) * 252 ** .5, "w": W[n].get(s, 0), "next_er": nxt.get(s),
                     "venues": {"OKX": ox[s], "Gate": gt, "Binance": bn[s]}, "c": [round(x, 2) for x in C[s][lo:]], "m": [round(sma(C[s], i, MA), 2) if i >= MA - 1 else None for i in range(lo, n + 1)]})
    return {"generated": now.isoformat(timespec="seconds"), "asof": days[n], "track": TRACK, "days": days[max(0, n - 251):], "curve_days": days[s0:], "curves": curves,
            "qqq_on": q_on[n], "qqq_since": days[since], "week_end": week_end(days, n), "rows": rows, "events": events, "th": th, "errors": errs}


if __name__ == "__main__":
    d = build()
    _save(OUT, d)
    print(f"收盘日 {d['asof']}，QQQ {'高于' if d['qqq_on'] else '低于'} 200 日均线（自 {d['qqq_since']}），高于均线 {sum(r['above'] for r in d['rows'])}/{len(d['rows'])}")
    print("持仓", {r["sym"]: round(r["w"], 3) for r in d["rows"] if r["w"]}, "| 一年", {k: v[-1] for k, v in d["curves"].items()})
    print("财报", [(e["sym"], e.get("day"), round(e.get("react", 0) * 100, 1), e["dir"]) for e in d["events"][:6]], "预计", {r["sym"]: r["next_er"] for r in d["rows"] if r["next_er"]})
    for e in d["errors"]:
        print("失败", e)
