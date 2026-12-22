"""更多交易所与机构数据：Gate（实时）、币安公开数据仓库（约晚 1 天）、CFTC 持仓报告（每周）。"""
import csv, io, json, math, os, threading, time, zipfile, datetime as dt, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "crypto-indicator-dashboard/1.0"}


def _raw(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if i == tries - 1:
                raise
        except Exception:
            if i == tries - 1:
                raise
        time.sleep(2 * (i + 1))


def _json(url):
    b = _raw(url)
    return json.loads(b.decode()) if b else None


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


def _pctile(series, v):
    s = [x for x in series if x is not None]
    if not s or v is None:
        return None
    return 100 * (sum(1 for x in s if x < v) + 0.5 * sum(1 for x in s if x == v)) / len(s)


def _pct(a, b):
    return (a / b - 1) * 100 if a is not None and b else None


# ---------------- Gate ----------------
def gate_contracts():
    d = _json("https://api.gateio.ws/api/v4/futures/usdt/contracts") or []
    return {c["name"]: c for c in d}


def gate(sym, contracts):
    name = f"{sym}_USDT"
    if name not in contracts:
        return None
    rows = _json(f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract={name}&interval=1h&limit=168") or []
    time.sleep(0.15)
    if not rows:
        return None
    rows.sort(key=lambda r: r["time"])
    last = rows[-1]
    d24, d7 = rows[-24:], rows
    c = contracts[name]
    mult = float(c.get("quanto_multiplier") or 0)
    interval_h = (c.get("funding_interval") or 28800) / 3600
    oi_coin = lambda r: r["open_interest"] * mult if mult else None
    out = {
        "oi_usd": last.get("open_interest_usd"),
        "oi_chg24_coin": _pct(oi_coin(last), oi_coin(rows[-25])) if len(rows) >= 25 else None,
        "oi_chg7d_coin": _pct(oi_coin(last), oi_coin(rows[0])) if len(rows) >= 160 else None,
        "ls_acct": last.get("lsr_account"),
        "ls_acct_pctile7d": _pctile([r.get("lsr_account") for r in rows], last.get("lsr_account")),
        "ls_top_pos": last.get("top_lsr_size"),
        "taker_ratio_24h": (sum(r.get("long_taker_size") or 0 for r in d24) / (sum(r.get("short_taker_size") or 0 for r in d24) or 1)),
        "liq_long_24h": sum(r.get("long_liq_usd") or 0 for r in d24),
        "liq_short_24h": sum(r.get("short_liq_usd") or 0 for r in d24),
        "liq_long_7d": sum(r.get("long_liq_usd") or 0 for r in d7),
        "liq_short_7d": sum(r.get("short_liq_usd") or 0 for r in d7),
        "funding_8h": float(c.get("funding_rate") or 0) * 8 / interval_h,
        "liq_hourly": [[r["time"], round(r.get("long_liq_usd") or 0), round(r.get("short_liq_usd") or 0)] for r in d24],
    }
    out["_oi"] = (oi_coin(last), oi_coin(rows[-25]) if len(rows) >= 25 else None, oi_coin(rows[0]) if len(rows) >= 160 else None)
    out["_tk24"] = [sum(r.get(k) or 0 for r in d24) * mult * (last.get("mark_price") or 0) for k in ("long_taker_size", "short_taker_size")]
    g = lambda r, k: r.get(k) if r else None
    ago24 = rows[-25] if len(rows) >= 25 else None
    ago7 = rows[0] if len(rows) >= 160 else None
    out["ls_acct_chg24"] = _pct(last.get("lsr_account"), g(ago24, "lsr_account"))
    out["ls_acct_chg7d"] = _pct(last.get("lsr_account"), g(ago7, "lsr_account"))
    out["top_pos_chg24"] = _pct(last.get("top_lsr_size"), g(ago24, "top_lsr_size"))
    out["top_pos_chg7d"] = _pct(last.get("top_lsr_size"), g(ago7, "top_lsr_size"))
    daily = _json(f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract={name}&interval=1d&limit=31") or []
    time.sleep(0.15)
    daily.sort(key=lambda r: r["time"])
    if len(daily) >= 28:
        out["ls_acct_chg30d"] = _pct(last.get("lsr_account"), daily[0].get("lsr_account"))
        out["top_pos_chg30d"] = _pct(last.get("top_lsr_size"), daily[0].get("top_lsr_size"))
    return out


# ---------------- 币安公开数据仓库 ----------------
BV = "https://data.binance.vision/data/futures/um/daily"


def _zip_csv(url):
    b = _raw(url)
    if not b:
        return None
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        text = z.read(z.namelist()[0]).decode()
    rows = list(csv.reader(io.StringIO(text)))
    if rows and not rows[0][0].replace(".", "").isdigit() and not rows[0][0][:4].isdigit():
        hdr, rows = rows[0], rows[1:]
    else:
        hdr = None
    return hdr, rows


def _bn_metrics(sym, d):
    got = _zip_csv(f"{BV}/metrics/{sym}USDT/{sym}USDT-metrics-{d}.zip")
    if not got:
        return None
    hdr, rows = got
    ix = {k: i for i, k in enumerate(hdr or [])}
    rows.sort(key=lambda r: r[ix["create_time"]])  # 官方文件不保证按时间排序，必须先排
    f = lambda r, k: float(r[ix[k]]) if r[ix[k]] not in ("", None) else None
    last = rows[-1]
    tk = [f(r, "sum_taker_long_short_vol_ratio") for r in rows if r[ix["sum_taker_long_short_vol_ratio"]]]
    oi4 = [None] * 6  # 每根 4H K 线结束时的持仓（币）
    for r in rows:
        oi4[int(r[ix["create_time"]][11:13]) // 4] = f(r, "sum_open_interest")
    return {"oi_coin": f(last, "sum_open_interest"), "oi_usd": f(last, "sum_open_interest_value"),
            "ls_acct": f(last, "count_long_short_ratio"), "top_acct": f(last, "count_toptrader_long_short_ratio"),
            "top_pos": f(last, "sum_toptrader_long_short_ratio"), "taker": sum(tk) / len(tk) if tk else None, "oi4": oi4}


def _bn_kline(sym, d):
    got = _zip_csv(f"{BV}/klines/{sym}USDT/4h/{sym}USDT-4h-{d}.zip")
    if not got:
        return None
    rows = sorted(got[1], key=lambda r: int(r[0]))
    dl = [round(2 * float(r[10]) - float(r[7])) for r in rows]
    return {"close": float(rows[-1][4]), "qv": sum(float(r[7]) for r in rows), "delta": sum(dl),
            "d4": {str(int(r[0])): x for r, x in zip(rows, dl)}}


def binance(sym, state_dir, days=31):
    """按天缓存汇总值：metrics（持仓、多空比、主动买卖比）和 4H 合约 K 线（合约 CVD）。只下载缺少的日期。"""
    path = os.path.join(state_dir, "binance", f"{sym}.json")
    st = _load(path, {})
    if st.get("v") != 2:  # v1 没有给原始行排序，数值不可靠，整体重新下载
        st = {"v": 2, "metrics": {}, "kl": {}, "missing": {}}
    today = dt.datetime.now(dt.timezone.utc).date()
    want = [str(today - dt.timedelta(days=i)) for i in range(1, days + 1)]
    hour = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H")
    jobs = [(k, fn, d) for k, fn in (("metrics", _bn_metrics), ("kl", _bn_kline)) for d in want
            if d not in st[k] and st["missing"].get(k + d) != hour]
    with ThreadPoolExecutor(6) as ex:
        for (k, _, d), got in zip(jobs, ex.map(lambda j: j[1](sym, j[2]), jobs)):
            if got:
                st[k][d] = got
            else:
                st["missing"][k + d] = hour
    keep = set(want)
    for k in ("metrics", "kl"):
        st[k] = {d: v for d, v in st[k].items() if d in keep}
    st["missing"] = {k: v for k, v in st["missing"].items() if v == hour}
    _save(path, st)

    md = sorted(st["metrics"])
    kd = sorted(st["kl"])
    if not md:
        return None
    m = st["metrics"]
    last = m[md[-1]]
    out = {"as_of": md[-1], "oi_usd": last["oi_usd"], "ls_acct": last["ls_acct"], "top_acct": last["top_acct"],
           "top_pos": last["top_pos"], "taker": last["taker"],
           "oi_chg1d_coin": _pct(last["oi_coin"], m[md[-2]]["oi_coin"]) if len(md) >= 2 else None,
           "oi_chg7d_coin": _pct(last["oi_coin"], m[md[-8]]["oi_coin"]) if len(md) >= 8 else None,
           "ls_acct_pctile": _pctile([m[d]["ls_acct"] for d in md], last["ls_acct"]) if len(md) >= 10 else None,
           "days": len(md)}
    for key in ("ls_acct", "top_pos"):
        cur = last[key]
        out[key + "_chg1d"] = _pct(cur, m[md[-2]][key]) if len(md) >= 2 else None
        out[key + "_chg7d"] = _pct(cur, m[md[-8]][key]) if len(md) >= 8 else None
        out[key + "_chg30d"] = _pct(cur, m[md[0]][key]) if len(md) >= 28 else None
    if kd:
        out["cvd_as_of"] = kd[-1]
        out["fut_cvd_7d"] = sum(st["kl"][d]["delta"] for d in kd[-7:])
        out["fut_cvd_30d"] = sum(st["kl"][d]["delta"] for d in kd)
        out["fut_qv_7d"] = sum(st["kl"][d]["qv"] for d in kd[-7:])
        acc, s = 0, []
        for d in kd:
            acc += st["kl"][d]["delta"]
            s.append(round(acc))
        out["fut_cvd_series"] = s
    base = lambda d: int(dt.datetime.fromisoformat(d + "T00:00:00+00:00").timestamp() * 1000)
    out["_raw"] = {"delta_d": {d: st["kl"][d]["delta"] for d in kd}, "gross_d": {d: st["kl"][d]["qv"] for d in kd},
                   "oi4h": [(base(d) + i * 14400000, v) for d in md for i, v in enumerate(m[d]["oi4"]) if v],
                   "side4h": {int(t): x for d in kd for t, x in st["kl"][d]["d4"].items()}}
    return out


# ---------------- CFTC 持仓报告（金融期货交易者分类） ----------------
def _ago(hist, days):
    """返回报告日期不晚于"最新日期 − days 天"的最近一期。"""
    last = dt.date.fromisoformat(hist[-1]["date"])
    cands = [h for h in hist if dt.date.fromisoformat(h["date"]) <= last - dt.timedelta(days=days)]
    return cands[-1] if cands else None


CFTC_MARKETS = {  # 合约代码: (币, 每张合约的币数, 名称)
    "133741": ("BTC", 5, "CME 比特币"), "133742": ("BTC", 0.1, "CME 微型比特币"),
    "146021": ("ETH", 50, "CME 以太坊"), "146022": ("ETH", 0.1, "CME 微型以太坊"),
}


def cftc(weeks=52):
    codes = ",".join(f"'{c}'" for c in CFTC_MARKETS)
    q = (f"https://publicreporting.cftc.gov/resource/gpe5-46if.json?$where=cftc_contract_market_code%20in({codes})"
         f"&$order=report_date_as_yyyy_mm_dd%20DESC&$limit={weeks * len(CFTC_MARKETS) + 8}").replace("'", "%27")
    rows = _json(q) or []
    by = {}  # (币, 日期) -> 合计
    for r in rows:
        code = r.get("cftc_contract_market_code")
        if code not in CFTC_MARKETS:
            continue
        coin, size, _ = CFTC_MARKETS[code]
        d = r["report_date_as_yyyy_mm_dd"][:10]
        g = by.setdefault((coin, d), {"oi": 0.0, "am_l": 0.0, "am_s": 0.0, "lm_l": 0.0, "lm_s": 0.0, "dl_l": 0.0, "dl_s": 0.0})
        n = lambda k: float(r.get(k) or 0) * size
        g["oi"] += n("open_interest_all")
        g["am_l"] += n("asset_mgr_positions_long")
        g["am_s"] += n("asset_mgr_positions_short")
        g["lm_l"] += n("lev_money_positions_long")
        g["lm_s"] += n("lev_money_positions_short")
        g["dl_l"] += n("dealer_positions_long_all")
        g["dl_s"] += n("dealer_positions_short_all")
    out = {}
    for coin in ("BTC", "ETH"):
        ds = sorted(d for c, d in by if c == coin)
        if not ds:
            continue
        hist = [{"date": d, "oi": by[(coin, d)]["oi"],
                 "am_net": by[(coin, d)]["am_l"] - by[(coin, d)]["am_s"],
                 "lm_net": by[(coin, d)]["lm_l"] - by[(coin, d)]["lm_s"],
                 "dl_net": by[(coin, d)]["dl_l"] - by[(coin, d)]["dl_s"],
                 "am_long": by[(coin, d)]["am_l"], "am_short": by[(coin, d)]["am_s"],
                 "lm_long": by[(coin, d)]["lm_l"], "lm_short": by[(coin, d)]["lm_s"],
                 "dl_long": by[(coin, d)]["dl_l"], "dl_short": by[(coin, d)]["dl_s"]} for d in ds[-weeks:]]
        out[coin] = {"latest": hist[-1], "prev": hist[-2] if len(hist) >= 2 else None, "history": hist}
        out[coin]["ago4w"] = _ago(hist, 28)
    return out


# ---------------- Hyperliquid ----------------
HL = "https://api.hyperliquid.xyz/info"
HL_LOCK = threading.Lock()


def _hl(body):
    req = urllib.request.Request(HL, data=json.dumps(body).encode(), headers=dict(UA, **{"Content-Type": "application/json"}))
    for i in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            if i == 4:
                raise
            time.sleep((8 if getattr(e, "code", 0) == 429 else 2) * (i + 1))


def hl_contexts():
    meta, ctxs = _hl({"type": "metaAndAssetCtxs"})
    return {u["name"]: c for u, c in zip(meta["universe"], ctxs)}


def hyperliquid(sym, ctxs, state_dir):
    """持仓量、资金费率（30 天分位）、24h 成交额、溢价；持仓变化靠每天自己记录的快照。"""
    c = ctxs.get(sym)
    if not c:
        return None
    mark = float(c.get("markPx") or 0)
    oi_coin = float(c.get("openInterest") or 0)
    f1h = float(c.get("funding") or 0)
    out = {"oi_coin": oi_coin, "oi_usd": oi_coin * mark, "funding_8h": f1h * 8,
           "vol24_usd": float(c.get("dayNtlVlm") or 0), "premium_pct": float(c.get("premium") or 0) * 100}
    # 资金费率历史（每小时一条，一次最多 500 条，分页取 30 天）
    start = int((time.time() - 30 * 86400) * 1000)
    hist = []
    for _ in range(3):
        rows = _hl({"type": "fundingHistory", "coin": sym, "startTime": start}) or []
        hist += rows
        if len(rows) < 500:
            break
        start = rows[-1]["time"] + 1
    rates = [float(r["fundingRate"]) * 8 for r in hist]
    if rates:
        out["funding_pctile"] = _pctile(rates, f1h * 8)
        out["funding_30d_avg"] = sum(rates) / len(rates)
    out["_f8h"] = sum(rates[-7:] + [f1h * 8]) / (len(rates[-7:]) + 1)  # 最近 8 小时平均，和其他交易所的 8 小时费率可比
    out["_funding"] = [(int(r["time"]) // 1000, float(r["fundingRate"])) for r in hist]
    # 持仓量快照：接口不给历史，每次运行带时间戳记一条，变化只和真正隔了 24 小时 / 7 天的快照比
    path = os.path.join(state_dir, "hyperliquid_oi.json")
    now = int(time.time())
    with HL_LOCK:
        st = _load(path, {})
        if st.get("v") != 2:
            st = {"v": 2, "snaps": {}}
        sn = st["snaps"].setdefault(sym, [])
        sn.append([now, oi_coin])
        st["snaps"][sym] = sn = sorted(x for x in sn if x[0] > now - 40 * 86400)
        _save(path, st)
    def ago(sec, tol):
        c = [x for x in sn if abs(now - sec - x[0]) <= tol]
        return min(c, key=lambda x: abs(now - sec - x[0]))[1] if c else None
    out["_oi_24h"], out["_oi_7d"] = ago(86400, 3 * 3600), ago(7 * 86400, 12 * 3600)
    out["oi_chg24_coin"] = _pct(oi_coin, out["_oi_24h"])
    out["oi_chg7d_coin"] = _pct(oi_coin, out["_oi_7d"])
    out["oi_history_days"] = round((now - sn[0][0]) / 86400, 1)
    return out


# ---------------- 币安合约下单规则 ----------------
# 币安合约接口在部分地区不可用，步长从公开的 1 分钟 K 线反推：成交量、价格都是步长的整数倍，取最大公约数。
# 最小下单额按公告手动维护：BTC 50（2026-04-14 起），其余默认 5；ETH、LINK、LTC、BCH、ETC 按较高的 20 估，宁可多跳过
MIN_USD = {"BTC": 50, "ETH": 20, "LINK": 20, "LTC": 20, "BCH": 20, "ETC": 20}


def _step(texts):
    d = max((len(t.split(".")[1].rstrip("0")) if "." in t else 0) for t in texts)
    g = 0
    for t in texts:
        g = math.gcd(g, round(float(t) * 10 ** d))
    return g / 10 ** d if g else None


def binance_lots(syms, cache):
    """{币: {step 数量步长, tick 价格步长, min_usd 最小下单额}}；取不到的沿用上次的。"""
    today = dt.datetime.now(dt.timezone.utc).date()
    def one(sym):
        old = cache.get(sym) or {}
        if old.get("day") and (today - dt.date.fromisoformat(old["day"])).days < 7:      # 很少变，一周查一次
            return sym, old
        for n in (1, 2, 3):
            day = str(today - dt.timedelta(days=n))
            try:
                r = _zip_csv(f"{BV}/klines/{sym}USDT/1m/{sym}USDT-1m-{day}.zip")[1]
                step, tick = _step([x[5] for x in r]), _step([v for x in r for v in x[1:5]])
                if len(r) > 600 and step and tick:
                    return sym, {"step": step, "tick": tick, "day": day}
            except Exception:
                continue
        return sym, old or None
    with ThreadPoolExecutor(5) as ex:
        return {s: x for s, x in ex.map(one, syms) if x}
