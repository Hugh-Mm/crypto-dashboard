"""更多交易所与机构数据：Gate（实时）、币安公开数据仓库（约晚 1 天）、CFTC 持仓报告（每周）。"""
import csv, io, json, os, time, zipfile, datetime as dt, urllib.request, urllib.error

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


def binance(sym, state_dir, days=31):
    """按天缓存汇总值：metrics（持仓、多空比、主动买卖比）和 1d 合约 K 线（合约 CVD）。"""
    path = os.path.join(state_dir, "binance", f"{sym}.json")
    st = _load(path, {"metrics": {}, "kl": {}, "missing": {}})
    today = dt.datetime.now(dt.timezone.utc).date()
    want = [str(today - dt.timedelta(days=i)) for i in range(1, days + 1)]
    for d in want:
        if d not in st["metrics"] and st["missing"].get("m" + d) != str(today):
            got = _zip_csv(f"{BV}/metrics/{sym}USDT/{sym}USDT-metrics-{d}.zip")
            if got:
                hdr, rows = got
                ix = {k: i for i, k in enumerate(hdr or [])}
                f = lambda r, k: float(r[ix[k]]) if r[ix[k]] not in ("", None) else None
                last = rows[-1]
                tk = [f(r, "sum_taker_long_short_vol_ratio") for r in rows if r[ix["sum_taker_long_short_vol_ratio"]]]
                st["metrics"][d] = {"oi_coin": f(last, "sum_open_interest"), "oi_usd": f(last, "sum_open_interest_value"),
                                    "ls_acct": f(last, "count_long_short_ratio"), "top_acct": f(last, "count_toptrader_long_short_ratio"),
                                    "top_pos": f(last, "sum_toptrader_long_short_ratio"), "taker": sum(tk) / len(tk) if tk else None}
            else:
                st["missing"]["m" + d] = str(today)
            time.sleep(0.05)
        if d not in st["kl"] and st["missing"].get("k" + d) != str(today):
            got = _zip_csv(f"{BV}/klines/{sym}USDT/1d/{sym}USDT-1d-{d}.zip")
            if got:
                _, rows = got
                r = rows[0]
                qv, tbq = float(r[7]), float(r[10])
                st["kl"][d] = {"close": float(r[4]), "qv": qv, "delta": 2 * tbq - qv}
            else:
                st["missing"]["k" + d] = str(today)
            time.sleep(0.05)
    keep = set(want)
    st["metrics"] = {d: v for d, v in st["metrics"].items() if d in keep}
    st["kl"] = {d: v for d, v in st["kl"].items() if d in keep}
    st["missing"] = {k: v for k, v in st["missing"].items() if v == str(today)}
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


def _hl(body):
    req = urllib.request.Request(HL, data=json.dumps(body).encode(), headers=dict(UA, **{"Content-Type": "application/json"}))
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except Exception:
            if i == 2:
                raise
            time.sleep(2 * (i + 1))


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
    # 持仓量快照：每个 UTC 日保留最后一次
    path = os.path.join(state_dir, "hyperliquid_oi.json")
    st = _load(path, {})
    today = dt.datetime.now(dt.timezone.utc).date()
    st.setdefault(str(today), {})[sym] = oi_coin
    for d in sorted(st)[:-40]:
        del st[d]
    _save(path, st)
    def ago(n):
        d = str(today - dt.timedelta(days=n))
        return (st.get(d) or {}).get(sym)
    out["oi_chg24_coin"] = _pct(oi_coin, ago(1))
    out["oi_chg7d_coin"] = _pct(oi_coin, ago(7))
    out["oi_history_days"] = sum(1 for d in st if sym in st[d])
    return out
