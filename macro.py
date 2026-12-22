"""市场与宏观：美联储利率与情绪、黄金、原油，以及各项对加密货币的影响。只显示，不计入 9 项评分。

数据：FRED（联邦基金利率、国债、CPI、PCE、失业率）、Kalshi（每次议息会议的加息 / 降息概率）、美联储官网（声明与讲话原文）、OKX 永续（XAU、CL 日线和周线）、CFTC 分类持仓报告（管理基金）。
"""
import csv, datetime as dt, email.utils, html, io, json, math, os, re, time, urllib.parse, urllib.request, zipfile
from overview import tally

UA = {"User-Agent": "crypto-indicator-dashboard/1.0", "Accept": "*/*"}   # 缺 Accept 时 FRED 不响应
CPI_TARGET = 2.0
CORR_DAYS, CORR_MIN = 60, 0.3        # 与 BTC 的 60 日收益相关系数，绝对值低于 0.3 视为关系弱
ASSETS = {"gold": {"name": "黄金", "inst": "XAU", "unit": "美元/盎司", "cftc": "088691"},
          "oil": {"name": "原油 WTI", "inst": "CL", "unit": "美元/桶", "cftc": "067651"}}


def _get(url, tries=3, timeout=30):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(4 * (i + 1))


def sign(v, th=0.0):
    return 0 if v is None else 1 if v > th else -1 if v < -th else 0


def verdict(total, up, dn, flat="中性", th=2):
    return up if total >= th else dn if total <= -th else flat


# ---------- 利率 ----------
def fred_multi(ids):
    """一次取多个 FRED 序列，返回 {id: [(日期, 值)]}；不同频率时 FRED 返回 zip。"""
    raw = _get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=" + ",".join(ids) + f"&cosd={dt.date.today().year - 3}-01-01", tries=2, timeout=20)
    z = zipfile.ZipFile(io.BytesIO(raw))
    out = {i: [] for i in ids}
    for n in z.namelist():
        if not n.endswith(".csv"):
            continue
        for r in csv.DictReader(io.StringIO(z.read(n).decode())):
            for i in ids:
                if r.get(i) not in (None, "", "."):
                    out[i].append((r["observation_date"], float(r[i])))
    return out


def _yoy(rows):
    d, v = rows[-1]
    prev = dict(rows).get(f"{int(d[:4]) - 1}{d[4:]}")
    return {"date": d[:7], "yoy": (v / prev - 1) * 100} if prev else None


def rates(state_dir):
    ids = ["DFEDTARU", "DFEDTARL", "DFF", "DGS2", "DGS1", "DGS10", "DFII10", "CPIAUCSL", "PCEPILFE", "UNRATE"]
    path = os.path.join(state_dir, "rates_cache.json")
    try:
        s = fred_multi(ids)
        moves, up = [], s["DFEDTARU"]
        for (_, a), (d, b) in zip(up, up[1:]):
            if a != b:
                moves.append({"date": str(dt.date.fromisoformat(d) - dt.timedelta(days=1)), "upper": b, "bp": round((b - a) * 100)})   # FRED 记的是生效日，即会议次日
        def bp20(i):
            r = s[i]
            return round((r[-1][1] - r[-21][1]) * 100)
        out = {"upper": up[-1][1], "lower": s["DFEDTARL"][-1][1], "effr": s["DFF"][-1][1], "effr_date": s["DFF"][-1][0],
               "moves": moves[-8:][::-1],
               "y2": s["DGS2"][-1][1], "y2_bp20": bp20("DGS2"), "y1": s["DGS1"][-1][1], "y10": s["DGS10"][-1][1],
               "y10_bp20": bp20("DGS10"), "real10": s["DFII10"][-1][1], "real10_bp20": bp20("DFII10"), "date": s["DGS2"][-1][0],
               "y2_series": [v for _, v in s["DGS2"][-120:]],
               "cpi": _yoy(s["CPIAUCSL"]), "core_pce": _yoy(s["PCEPILFE"]),
               "unrate": {"date": s["UNRATE"][-1][0][:7], "value": s["UNRATE"][-1][1], "chg3": s["UNRATE"][-1][1] - s["UNRATE"][-4][1]}}
        with open(path, "w") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        return out
    except Exception:
        if not os.path.exists(path):
            raise
        with open(path) as f:
            return dict(json.load(f), stale=True)


# ---------- 黄金、原油 ----------
def fund_position(code):
    """CFTC 管理基金净持仓：最新一期与约 4 周前相比。"""
    q = urllib.parse.urlencode({"cftc_contract_market_code": code, "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": "8",
                                "$select": "report_date_as_yyyy_mm_dd,open_interest_all,m_money_positions_long_all,m_money_positions_short_all"})
    rows = [(r["report_date_as_yyyy_mm_dd"][:10], int(r["m_money_positions_long_all"]) - int(r["m_money_positions_short_all"]),
             int(r["open_interest_all"])) for r in json.loads(_get("https://publicreporting.cftc.gov/resource/72hh-3qpy.json?" + q))]
    d0 = dt.date.fromisoformat(rows[0][0])
    old = min(rows[1:], key=lambda r: abs((d0 - dt.date.fromisoformat(r[0])).days - 28))
    return {"date": rows[0][0], "net": rows[0][1], "prev_date": old[0], "chg": rows[0][1] - old[1], "chg_oi": (rows[0][1] - old[1]) / rows[0][2] * 100}


def corr(a, b):
    """两组 {日期毫秒: 收盘} 的日收益相关系数，取最近 CORR_DAYS 个共同日期。"""
    ds = sorted(set(a) & set(b))[-CORR_DAYS - 1:]
    if len(ds) < 40:
        return None
    x = [math.log(a[q] / a[p]) for p, q in zip(ds, ds[1:])]
    y = [math.log(b[q] / b[p]) for p, q in zip(ds, ds[1:])]
    mx, my = sum(x) / len(x), sum(y) / len(y)
    c = sum((i - mx) * (j - my) for i, j in zip(x, y))
    return c / math.sqrt(sum((i - mx) ** 2 for i in x) * sum((j - my) ** 2 for j in y))


def commodity(key, C, btc, usd20, real_bp20):
    """技术面 4 项沿用评分矩阵的趋势 / 均线 / 周线 / RSI 规则，再加基金持仓、美元；黄金另加实际利率。"""
    A = ASSETS[key]
    def candles(bar, n):
        rows = C.okx(f"/api/v5/market/candles?instId={A['inst']}-USDT-SWAP&bar={bar}&limit={n}")[::-1]
        return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4])} for r in rows]
    d1 = candles("1Dutc", 300)
    c = [b["c"] for b in d1]
    m20, m60, rsi = C.sma_series(c, 20), C.sma_series(c, 60), C.rsi_series(c)
    x = C.last_cross(m20, m60, 60)
    sc = C.score({"close": c[-1], "ema50": C.ema(c, 50), "ma20": m20[-1], "ma60": m60[-1], "ma60_5ago": m60[-6],
                  "cross_20_60": {"type": x[0], "days_ago": x[1]} if x else None, "rsi1d": rsi[-1], "rsi1d_3ago": rsi[-4],
                  "weekly": C.weekly_breakout(candles("1Wutc", 6)), "src": {}}, rsi_mid=False)
    items, why = sc["items"], sc["why"]
    items = {k: items[k] for k in ("trend", "ma", "week", "rsi") if k in items}
    fp = C.safe(lambda: fund_position(A["cftc"]), None, f"cftc {key}")
    if fp:
        items["fund"] = sign(fp["chg_oi"], 1)
        why["fund"] = (f"管理基金净{'多' if fp['net'] >= 0 else '空'} {abs(fp['net']):,} 张，比 {fp['prev_date']} "
                       f"{'多了' if fp['chg'] >= 0 else '少了'} {abs(fp['chg']):,} 张净多头（占总持仓 {fp['chg_oi']:+.1f}%），截至 {fp['date']}")
    if usd20 is not None:
        items["usd"] = -sign(usd20, 1)
        why["usd"] = f"美元 20 日 {usd20:+.1f}%，" + ("美元走强压制以美元计价的商品" if usd20 > 1 else "美元走弱利好以美元计价的商品" if usd20 < -1 else "变化不大")
    if key == "gold" and real_bp20 is not None:
        items["real"] = -sign(real_bp20, 10)
        why["real"] = f"10 年期实际利率 20 日 {real_bp20:+d} 个基点，" + ("持有黄金的成本上升" if real_bp20 > 10 else "持有黄金的成本下降" if real_bp20 < -10 else "变化不大")
    total = sum(items.values())
    days = {b["t"]: b["c"] for b in d1}
    r = corr(days, btc) if btc else None
    ref = lambda n: (c[-1] / c[-1 - n] - 1) * 100
    d = 1 if total >= 2 else -1 if total <= -2 else 0
    return {"name": A["name"], "unit": A["unit"], "price": c[-1], "chg1": ref(1), "chg7": ref(7), "chg30": ref(30),
            "series": c[-90:], "items": items, "why": {k: why[k] for k in items}, "total": total, "n": len(items),
            "dir": d, "verdict": verdict(total, "看涨", "看跌", "震荡"), "corr_btc": r,
            "hi52": max(b["h"] for b in d1), "lo52": min(b["l"] for b in d1), "days": len(d1)}


# ---------- 加息 / 降息概率 ----------
BP = {"H26": 50, "H25": 25, "H0": 0, "C25": -25, "C26": -50}   # H26 / C26 是“超过 25 个基点”，按 50 计


def kalshi(state_dir):
    """未来每次议息会议的市场定价。概率取买卖价中点，同一次会议归一到 100%。"""
    path = os.path.join(state_dir, "fed_odds.json")
    try:
        with open(path) as f:
            hist = json.load(f)
    except Exception:
        hist = []
    try:
        ms = json.loads(_get("https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=KXFEDDECISION&status=open&limit=200"))["markets"]
        ev = {}
        for m in ms:
            k = m["ticker"].rsplit("-", 1)[-1]
            if k in BP:
                b, a = float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])
                e = ev.setdefault(m["close_time"], {"p": {}, "vol": 0.0})
                e["p"][k] = (a + b) / 2 if a > 0 else float(m["last_price_dollars"])
                e["vol"] += float(m.get("volume_fp") or 0)
        now, out = dt.datetime.now(dt.timezone.utc), []
        for t in sorted(ev):
            when, p = dt.datetime.fromisoformat(t.replace("Z", "+00:00")), ev[t]["p"]
            tot = sum(p.values())
            if when <= now or len(p) < 5 or tot <= 0:
                continue
            p = {k: v / tot for k, v in p.items()}
            out.append({"date": t[:10], "utc": t[:16].replace("T", " "), "hike": (p["H25"] + p["H26"]) * 100, "hold": p["H0"] * 100,
                        "cut": (p["C25"] + p["C26"]) * 100, "exp_bp": sum(BP[k] * v for k, v in p.items()), "vol": ev[t]["vol"]})
        out = out[:4]
        if not out:
            raise ValueError("没有未来会议的市场")
        ts = int(now.timestamp())
        def before(sec, tol):   # 同一次会议在约一周前的概率
            c = [h for h in hist if abs(ts - sec - h["ts"]) <= tol]
            return min(c, key=lambda h: abs(ts - sec - h["ts"])) if c else None
        old = before(7 * 86400, 43200)
        prev = next((x for x in (old or {}).get("m", []) if x["date"] == out[0]["date"]), None)
        hist = [h for h in hist if h["ts"] > ts - 40 * 86400] + [{"ts": ts, "m": [{k: x[k] for k in ("date", "hike", "hold", "cut", "exp_bp")} for x in out]}]
        with open(path, "w") as f:
            json.dump(hist, f, separators=(",", ":"))
        return {"meetings": out, "week_ago": prev, "path_bp": sum(x["exp_bp"] for x in out)}
    except Exception:
        fut = [x for x in (hist[-1]["m"] if hist else []) if x["date"] > str(dt.date.today())]
        if not fut or time.time() - hist[-1]["ts"] > 3 * 86400:
            raise
        return {"meetings": fut, "week_ago": None, "path_bp": sum(x["exp_bp"] for x in fut), "stale": True}


# ---------- 声明与讲话的措辞 ----------
HAWK = [r"inflation (?:\w+ ){0,3}(?:elevated|too high|persistent|sticky|stubborn)", r"(?:upside|upward) risks?(?: \w+){0,3} (?:to|for|of|on) (?:\w+ ){0,3}(?:inflation|prices?)",
        r"(?:inflation(?:ary)?|price) pressures? (?:\w+ ){0,5}(?:persist|broaden|intensif|spread|build)\w*", r"rais(?:e|ed|ing) the (?:target|policy|federal funds)",
        r"(?:rate|further|additional) (?:hikes?|increases|firming|tightening)", r"tight(?:en|er|ening) (?:\w+ ){0,2}(?:policy|stance)",
        r"(?:restrictive|higher) (?:\w+ ){0,2}for (?:longer|some time)", r"(?:sufficiently|remain|more|modestly|moderately) restrictive", r"deliver price stability",
        r"progress (?:\w+ ){0,4}(?:stalled|slowed)", r"(?:bring|bringing|return|returning) (?:of )?inflation (?:\w+ ){0,2}(?:down|to)", r"(?:strong|solid|robust|tight) (?:labor market|job|pace|demand|growth)",
        r"overheat\w*", r"inflation (?:\w+ ){0,2}(?:rose|risen|increased|accelerated|moved up|picked up)"]
DOVE = [r"lower(?:ed|ing)? the (?:target|policy|federal funds)", r"(?:rate|further|additional) (?:cuts?|reductions|easing)", r"eas(?:e|ed|ing) (?:\w+ ){0,2}(?:policy|stance)",
        r"inflation (?:\w+ ){0,3}(?:eased|moderat\w*|declin\w*|reced\w*|cool\w*|abat\w*|wane\w*|fall\w*|fallen|slow\w*)", r"disinflation\w*",
        r"(?:labor market|job gains|hiring|employment|payrolls?) (?:\w+ ){0,4}(?:weak\w*|soft\w*|cool\w*|slow\w*|deteriorat\w*|fragil\w*|ticked down|low\b)",
        r"downside risks?", r"unemployment (?:rate )?(?:\w+ ){0,3}(?:edged up|risen|rose|moved up|increased|higher)", r"less restrictive", r"(?:toward|closer to) (?:a )?(?:more )?neutral",
        r"(?:weaker|slower|soften\w*|slowing) (?:\w+ ){0,2}(?:growth|activity|economy|demand|labor)", r"(?:growth|activity|spending) (?:\w+ ){0,3}(?:moderated|slowed|softened|weakened)",
        r"look(?:ing)? through", r"(?:energy|oil|gasoline) prices (?:\w+ ){0,3}(?:declin\w*|fall\w*|fell|eased|dropped)"]
WHO = {"Warsh": "沃什", "Powell": "鲍威尔", "Bowman": "鲍曼", "Waller": "沃勒", "Jefferson": "杰斐逊", "Cook": "库克", "Barr": "巴尔", "Miran": "米兰"}
FED = "https://www.federalreserve.gov"


def tone(text):
    """数偏鹰 / 偏鸽短语；净占比超过 20% 且至少 3 处才给方向。"""
    t = re.sub(r"\s+", " ", text.lower())
    h, d = (sum(len(re.findall(p, t)) for p in ps) for ps in (HAWK, DOVE))
    net = (h - d) / (h + d) if h + d else 0
    return {"hawk": h, "dove": d, "dir": 0 if h + d < 3 else -1 if net > 0.2 else 1 if net < -0.2 else 0}


def _article(url):
    raw = _get(url).decode("utf-8", "replace")
    a = raw.find('id="article"')
    if a < 0:
        raise ValueError("页面里没有正文")
    body = raw[a:raw.find('id="lastUpdate"', a)]
    body = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", body)
    text = html.unescape(re.sub(r"<[^>]+>", " ", body))
    cut = re.search(r"\b1\. The views expressed", text)   # 去掉脚注
    return text[:cut.start()] if cut else text


def _feed(name):
    raw = _get(f"{FED}/feeds/{name}.xml").decode("utf-8-sig", "replace")
    out = []
    for it in re.findall(r"<item>([\s\S]*?)</item>", raw):
        f = lambda tag: html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", (re.search(rf"<{tag}>([\s\S]*?)</{tag}>", it) or [None, ""])[1])).strip()
        if f("link").startswith(FED + "/"):
            out.append({"title": f("title"), "url": f("link"), "ts": email.utils.parsedate_to_datetime(f("pubDate")).timestamp()})
    return out


def fed_news(state_dir):
    """最近一次 FOMC 声明、近 45 天谈到货币政策的讲话，逐篇判断措辞偏鹰还是偏鸽。"""
    path = os.path.join(state_dir, "fed_text.json")
    try:
        with open(path) as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    now, items, failed = time.time(), [], 0
    day = lambda x: dt.datetime.fromtimestamp(x["ts"], dt.timezone.utc).strftime("%Y-%m-%d")
    def read(x, kind):
        nonlocal failed
        c = cache.get(x["url"])
        if not c:
            try:
                text = _article(x["url"])
            except Exception:
                failed += 1
                return None
            v = re.search(r"by an? (\d+)\s*[-–]\s*(\d+) vote", text)
            c = cache[x["url"]] = {**tone(text), "words": len(text.split()), "policy": len(re.findall(r"monetary policy|federal funds rate|inflation", text.lower())),
                                   "vote": f"{v[1]}:{v[2]}" if v else None, "ts": x["ts"]}
        return {"kind": kind, "date": day(x), "url": x["url"], **{k: c[k] for k in ("hawk", "dove", "dir", "policy", "vote")}}
    press = _feed("press_monetary")
    st = next((x for x in press if "FOMC statement" in x["title"]), None)
    if st:
        r = read(st, "声明")
        if r:
            items.append({**r, "who": "FOMC", "title": "议息会议声明" + (f"（投票 {r['vote']}）" if r["vote"] else "")})
    for x in [x for x in _feed("speeches") if now - x["ts"] < 45 * 86400][:14]:
        r = read(x, "讲话")
        if r and r["policy"] >= 10:     # 只留真正谈通胀和利率的
            who, _, title = x["title"].partition(", ")
            items.append({**r, "who": WHO.get(who, who), "title": title})
    with open(path, "w") as f:
        json.dump({k: v for k, v in cache.items() if v["ts"] > now - 200 * 86400}, f, ensure_ascii=False, separators=(",", ":"))
    other = [{"date": day(x), "url": x["url"], "title": x["title"]} for x in press if x is not st][:4]
    return {"items": items, "press": other, "failed": failed}


# ---------- 美联储情绪：+1 偏鸽（利好加密），−1 偏鹰（利空加密） ----------
def fed_view(R, K, N):
    s, why = {}, {}
    if R:
        mv = R["moves"][0] if R["moves"] else None
        if mv:
            days = (dt.date.today() - dt.date.fromisoformat(mv["date"])).days
            s["move"] = -sign(mv["bp"]) if days <= 90 else 0
            why["move"] = f"最近一次是{'加息' if mv['bp'] > 0 else '降息'} {abs(mv['bp'])} 个基点（{mv['date']}，{days} 天前）" + ("" if days <= 90 else "，已超过 90 天")
    if K:
        m = K["meetings"][0]
        s["next"] = -1 if m["hike"] >= 50 else 1 if m["cut"] >= 50 else 0
        why["next"] = f"{m['date']} 会议：加息 {m['hike']:.0f}%，不变 {m['hold']:.0f}%，降息 {m['cut']:.0f}%"
        s["path"] = -sign(K["path_bp"], 12.5)
        why["path"] = f"未来 {len(K['meetings'])} 次会议合计定价{'加息' if K['path_bp'] >= 0 else '降息'}约 {abs(K['path_bp']):.0f} 个基点"
    elif R:
        g = round((R["y2"] - R["effr"]) * 100)
        s["path"], why["path"] = -sign(g, 25), f"2 年期国债收益率比联邦基金利率{'高' if g >= 0 else '低'} {abs(g)} 个基点（没取到会议概率，用它代替）"
    if R:
        s["y2"] = -sign(R["y2_bp20"], 10)
        why["y2"] = f"2 年期国债收益率 {R['y2']:.2f}%，20 日 {R['y2_bp20']:+d} 个基点"
        c = R["core_pce"]
        if c:
            s["infl"] = -1 if c["yoy"] >= 2.5 else 1 if c["yoy"] <= 2.1 else 0
            why["infl"] = f"核心 PCE 同比 {c['yoy']:.1f}%（{c['date']}），目标 2%" + (f"；CPI 同比 {R['cpi']['yoy']:.1f}%（{R['cpi']['date']}）" if R["cpi"] else "")
        u = R["unrate"]
        s["jobs"] = sign(round(u["chg3"], 2), 0.25)
        why["jobs"] = f"失业率 {u['value']:.1f}%（{u['date']}），3 个月 {u['chg3']:+.1f} 个百分点"
    if N and N["items"]:
        n = [sum(i["dir"] == d for i in N["items"]) for d in (-1, 0, 1)]
        net = n[2] - n[0]
        s["talk"] = sign(net) if abs(net) >= 2 or len(N["items"]) == 1 else 0
        why["talk"] = f"最近声明和近 45 天讲话 {len(N['items'])} 篇：偏鹰 {n[0]}，中性 {n[1]}，偏鸽 {n[2]}"
    total = sum(s.values())
    return {"items": s, "why": why, "total": total, "n": len(s), "dir": 1 if total >= 2 else -1 if total <= -2 else 0,
            "verdict": verdict(total, "偏鸽", "偏鹰")}


# ---------- 各项对加密货币的影响 ----------
def crypto_view(mkt):
    s, why = {}, {}
    mac, fed, com = mkt.get("macro") or {}, mkt.get("fed") or {}, mkt.get("commodities") or {}
    v = fed.get("view")
    if v and v["n"]:
        s["fed"], why["fed"] = v["dir"], f"美联储情绪{v['verdict']}（{tally(v['items'])}）" + {1: "，利率压力减轻", -1: "，资金成本上升，压制风险资产", 0: ""}[v["dir"]]
    x = mac.get("us10y")
    if x and len(x.get("series") or []) > 20:
        bp = round((x["series"][-1] - x["series"][-21]) * 100)
        s["us10y"], why["us10y"] = -sign(bp, 15), f"10 年期国债 20 日 {bp:+d} 个基点" + ("" if abs(bp) > 15 else "，变化不大")
    x = mac.get("usd_broad")
    if x:
        s["usd"], why["usd"] = -sign(x["chg20"], 1), f"美元 20 日 {x['chg20']:+.1f}%" + ("，美元走强压制加密资产" if x["chg20"] > 1 else "，美元走弱利好加密资产" if x["chg20"] < -1 else "，变化不大")
    x = mac.get("nasdaq")
    if x:
        s["nasdaq"], why["nasdaq"] = sign(x["chg20"], 3), f"纳斯达克 20 日 {x['chg20']:+.1f}%" + ("，风险偏好回升" if x["chg20"] > 3 else "，风险偏好下降" if x["chg20"] < -3 else "，变化不大")
    for k in ("gold", "oil"):
        x = com.get(k)
        if x:
            r = x["corr_btc"]
            strong = r is not None and abs(r) >= CORR_MIN
            s[k] = x["dir"] * (1 if r > 0 else -1) if strong else 0
            why[k] = f"{x['name']} {x['verdict']}；与 BTC 的 60 日相关系数 " + ("没有数据" if r is None else f"{r:+.2f}，" + (("同向" if r > 0 else "反向") if strong else "关系弱，不计方向"))
    x = mkt.get("stablecoins")
    if x and len(x["parts"]) == 2:
        g = (x["total"] / sum(p["now"] / (1 + p["chg30d"] / 100) for p in x["parts"].values()) - 1) * 100
        s["stable"], why["stable"] = sign(g, 1), f"USDT + USDC 供应 30 天 {g:+.1f}%" + ("，场外资金流入" if g > 1 else "，资金流出" if g < -1 else "，变化不大")
    x = (mkt.get("coinbase_premium") or {}).get("BTC")
    if x:
        q = x["premium_pct"]
        s["premium"], why["premium"] = sign(q, 0.05), f"BTC 溢价 {q:+.3f}%" + ("，美国买盘强" if q > 0.05 else "，美国资金在卖" if q < -0.05 else "，接近 0")
    x = mkt.get("fear_greed")
    if x:
        f = x["value"]
        s["fng"], why["fng"] = (1 if f <= 20 else -1 if f >= 80 else 0), f"恐惧贪婪 {f}" + ("，极度恐慌，反向看偏多" if f <= 20 else "，极度贪婪，反向看偏空" if f >= 80 else "，没到极端")
    total = sum(s.values())
    return {"items": s, "why": why, "total": total, "n": len(s), "dir": 1 if total >= 3 else -1 if total <= -3 else 0,
            "verdict": verdict(total, "偏多", "偏空", "中性", 3)}


def attach(mkt, C, state_dir):
    """给市场数据补上美联储、黄金、原油和综合判断；任一来源失败只缺那一块。"""
    R = C.safe(lambda: rates(state_dir), None, "fred rates")
    K = C.safe(lambda: kalshi(state_dir), None, "kalshi fed odds")
    N = C.safe(lambda: fed_news(state_dir), None, "fed news")
    if N and N["failed"]:
        C.log(f"  [fed news] {N['failed']} 篇正文没取到")
    mkt["fed"] = {"rates": R, "odds": K, "news": N, "view": fed_view(R, K, N)}
    btc = C.safe(lambda: {b["t"]: b["c"] for b in C.spot_klines("BTC", "1d", 100)}, None, "btc daily for corr")
    usd = ((mkt.get("macro") or {}).get("usd_broad") or {}).get("chg20")
    mkt["commodities"] = {k: C.safe(lambda k=k: commodity(k, C, btc, usd, (R or {}).get("real10_bp20")), None, f"{k} price") for k in ASSETS}
    mkt["macro_view"] = crypto_view(mkt)
    return mkt
