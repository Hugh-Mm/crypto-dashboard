"""数王策略（原名三合一）：把趋势、逆散户、强弱差三个几乎不相关的来源合成一张目标仓位表，每次更新出一张“每日单子”。纸上账户 state/paper_trio.json。

2027-01-02 用户同意加入，按“手动、每天三次”设计：最多 10 个币、单个币不超过本金 20%、偏差够大才动。依据见 README“数王策略”。每一笔的原因由 why.py 写，不影响这里。
平仓看目标：每次更新重算，目标小了就减，没了就平，不看价格跌了多少。另有一条兜底：一个仓位累计亏到本金的 5% 就平掉，14 天内不再开同方向。
  趋势    五仓策略账户（paper.MAIN）当时的持仓，规则不变，只按比例缩小
  逆散户  成交额前 10 / 15 / 20 名。散户多空比在它自己过去 15、30、60 天里的分位，越高越做空、越低越做多；
          OKX、Gate、币安三家平均（币安只有公开日文件，晚 8～24 小时），仓位和日波动成反比
  强弱差  打分同对冲策略（涨跌强弱 + 低资金费率），名单取前 10～30 名共 7 种，各做多 3 个、做空 3 个，再平均；每天算一次，用最近 7 天的平均
三部分按 PARTS 相加，同一个币多空先抵掉。其他账户的规则和状态都不受影响。
"""
import datetime as dt, math
from concurrent.futures import ThreadPoolExecutor

import exchanges, hedge, paper

KEY, FILE, NAME = "paper_trio", "paper_trio.json", "数王策略"
DAY, H4 = 86_400_000, 14_400_000
PARTS = {"trend": 0.47, "crowd": 0.31, "spread": 0.66}      # 三部分风险相同时的倍数，固定不调（回放里按波动动态调都更差）
LISTS, DAYS = (10, 12, 15, 18, 20, 25, 30), 7               # 强弱差：名单大小；最近几天的平均
CROWD, WINDOWS, FULL, UNIT = (10, 15, 20), (15, 30, 60), 25, 0.06      # 逆散户：名单大小；分位窗口（天）；离 50 差多少算满；仓位系数
TOP, CAP, GAP, STRETCH = 10, 0.20, 0.6, 1.6                 # 最多几个币；单币上限；偏差超过平均仓位的几倍才动；只留前几个币后最多放大几倍
PICK, MIN_DAYS = 60, 75                                     # 选名单时看 24 小时成交额前几名；90 天里至少几天有数据
LOSS, BAN = 0.05, 14                                        # 兜底：一个仓位累计亏到本金的多少就平掉，之后几天内不再开同方向（只按比例补仓的话，遇到 LUNA 那样的暴跌会越跌越买，亏得比单币上限还多）
SKIP, GONE = 3, 3                                           # 算强弱差时最多几个币可以取不到；持有的币几天没有行情就当作下架
STALE = {"OKX": 3, "Gate": 3, "币安": 9}                    # 多空比最新一格最多旧几个 4 小时，再旧就不用这一家
KEEP = 400 * 6                                              # 多空比保存多少个 4 小时：OKX 只给约 200 天、Gate 180 天，过期拿不回来


# ---------- 三个来源 ----------
def pctile(v):
    """最后一个值在这串里的分位（0～100），含自己。"""
    return 100 * (sum(x < v[-1] for x in v) + 0.5 * sum(x == v[-1] for x in v)) / len(v)


def crowd(series):
    """一家交易所、一个币的逆散户信号：−1（散户很偏多，做空）～1（散户很偏空，做多）。series：每 4 小时一个值，旧→新，缺的为 None。"""
    if not series or series[-1] is None:
        return None
    out = []
    for w in WINDOWS:
        v = [x for x in series[-w * 6:] if x is not None]
        if len(v) >= w * 3:                                 # 至少有一半的数据
            out.append(max(-1.0, min(1.0, (50 - pctile(v)) / FULL)))
    return sum(out) / len(out) if out else None


def crowd_weights(sig, vol, order):
    """sig：{币: 信号}；vol：{币: 日波动}；order：按成交额排的名单。返回 {币: 占本金}，正数做多。"""
    w = {}
    for n in CROWD:
        names = [s for s in order[:n] if vol.get(s)]
        for s in names:
            w[s] = w.get(s, 0.0) + UNIT / len(names) * (sig.get(s) or 0.0) / vol[s] / len(CROWD)
    return w


def spread_weights(closes, fund, order):
    """强弱差当天的目标：每种名单按对冲策略的规则各做多、做空 3 个，再平均。closes：{币: 收盘价}；fund：{币: 近 7 天费率合计}。"""
    books = [b for b in (hedge.book({s: closes[s] for s in order[:n] if s in closes}, fund) for n in LISTS) if b]
    w = {}
    for b in books:
        for s, (d, x) in hedge.targets(b).items():
            w[s] = w.get(s, 0.0) + d * x / len(books)
    return w


def mean(books):
    """最近几天的平均。"""
    w = {}
    for b in books:
        for s, x in b.items():
            w[s] = w.get(s, 0.0) + x / len(books)
    return w


def trend_weights(five):
    """五仓策略账户现在每个币占它权益的比例。five：那个账户的状态。"""
    eq = paper._equity(five) if five else 0
    return {s: p["dir"] * p["qty"] * p["last"] / eq for s, p in five["positions"].items()} if eq > 0 else {}


# ---------- 合成和下单 ----------
def blend(parts):
    """parts：{来源: {币: 占比}} -> 合计。"""
    w = {}
    for k, m in PARTS.items():
        for s, x in (parts.get(k) or {}).items():
            w[s] = w.get(s, 0.0) + m * x
    return w


def pick(w):
    """只留最大的 TOP 个币，按原来的总仓位放大，再套单币上限。"""
    top = sorted((s for s in w if abs(w[s]) > 1e-9), key=lambda s: -abs(w[s]))[:TOP]
    have = sum(abs(w[s]) for s in top)
    k = min(sum(map(abs, w.values())) / have, STRETCH) if have else 1.0
    return {s: max(-CAP, min(CAP, w[s] * k)) for s in top}


def plan(cur, goal):
    """要动的币 {币: 新的目标占比}：目标没有了就平掉；其余偏差超过 GAP × 平均目标仓位才动。"""
    gap = GAP * sum(map(abs, goal.values())) / len(goal) if goal else 0.0
    return {s: goal.get(s, 0.0) for s in {**goal, **cur} if (s not in goal and abs(cur[s]) > 1e-9) or (s in goal and abs(goal[s] - cur.get(s, 0.0)) > gap)}


def act(a, b):
    """仓位从 a 到 b 的叫法。"""
    side = lambda x: "多" if x > 0 else "空"
    if not b:
        return "平" + side(a)
    if not a:
        return "开" + side(b)
    return "反手做" + side(b) if a * b < 0 else ("加" if abs(b) > abs(a) else "减") + side(b)


def run(st, goal, now, get_bars, get_funding, start=paper.START_EQUITY, loss=None):
    """结资金费、按现价算权益，再照单子调仓。goal：目标占比，数据没取全时为 None（只更新盈亏、检查兜底，别的仓位不动）。loss：兜底线，不给就是 LOSS；仓位放大的测试账户（mix.py）跟着放大。返回 (新状态, 页面数据)。"""
    st, loss = st or paper.new_state(now, start), LOSS if loss is None else loss
    warn, last, gone = [], {}, []

    def price(sym, since):
        try:
            b = get_bars(sym, since)
            last[sym] = b[-1]["c"]
            return b
        except Exception as e:
            warn.append(f"{sym} 的 OKX K 线没取到（{type(e).__name__}），这次不动它，下次再补")

    for sym, p in st["positions"].items():
        b = price(sym, p["checked"])
        if not b:
            if now - p["checked"] > GONE * DAY:
                gone.append(sym)
            continue
        at = {x["t"]: x["o"] for x in b}
        try:
            for t, rate in get_funding(sym, p["fund_to"]):
                paper._fund(st, p, t, rate, at.get(t - t % paper.BAR, last[sym]))
        except Exception as e:
            warn.append(f"{sym} 的资金费率没取到（{type(e).__name__}），下次补查")
        p["last"], p["checked"] = last[sym], max([p["checked"]] + [x["t"] + paper.BAR for x in b if x["done"]])

    for sym in gone:
        p = st["positions"][sym]
        pid, pnl = p["id"], paper._reduce(st, p, p["qty"], p["last"], now, "下架")
        paper._log(st, now, sym, "平" + ("多" if p["dir"] > 0 else "空"), p["last"], f"连续 {GONE} 天没有行情，按最后价格平掉", pid, pnl)

    eq = paper._equity(st)
    weight = lambda s: st["positions"][s]["dir"] * st["positions"][s]["qty"] * st["positions"][s]["last"] / eq if s in st["positions"] else 0.0
    lost = {s: (p["realized"] + p["dir"] * (p["last"] - p["entry"]) * p["qty"] - p["fees"] - p["funding"]) / eq for s, p in st["positions"].items() if s in last} if eq > 0 else {}
    lost = {s: -x for s, x in lost.items() if x < -loss}         # 碰到兜底的仓位：累计亏了本金的多少，含已经平掉的部分
    for s in lost:
        st["stops"][f"{s}:{st['positions'][s]['dir']}"] = now
    if goal is not None:
        goal = {s: w for s, w in goal.items() if s not in lost and now - st["stops"].get(f"{s}:{1 if w > 0 else -1}", -math.inf) >= BAN * DAY}
    orders = []
    if (goal is not None or lost) and eq > 0:
        todo = {**(plan({s: weight(s) for s in st["positions"]}, goal) if goal is not None else {}), **{s: 0.0 for s in lost}}
        for s in todo:
            if s not in last and s not in st["positions"]:
                price(s, None)
        for s in sorted((s for s in todo if s in last), key=lambda s: (abs(todo[s]) > abs(weight(s)), -abs(todo[s] - weight(s)))):     # 先减后加，同类里金额大的先做
            a, b, px = weight(s), todo[s], last[s]
            what, pid, pnl = act(a, b), None, None
            p = st["positions"].get(s)
            if p and (a * b <= 0 or abs(b) < abs(a)):                       # 平掉或减仓；反手先全平
                q = p["qty"] if a * b <= 0 else (abs(a) - abs(b)) * eq / px
                pid, pnl = p["id"], paper._reduce(st, p, q, px, now, "减仓" if a * b > 0 else "兜底" if s in lost else "不在目标里" if not b else "反手")
            if b and (a * b <= 0 or abs(b) > abs(a)):                       # 开仓或加仓
                size = (abs(b) - (abs(a) if a * b > 0 else 0.0)) * eq
                q, fee, p = size / px, size * paper.COST, st["positions"].get(s)
                st["balance"] -= fee
                if p:
                    p["entry"] = (p["entry"] * p["qty"] + px * q) / (p["qty"] + q)
                    p["qty"] += q
                    p["qty0"] += q
                    p["fees"] += fee
                else:
                    st["seq"] += 1
                    p = st["positions"][s] = {"id": st["seq"], "sym": s, "style": "trio", "dir": 1 if b > 0 else -1, "opened": paper.iso(now), "opened_ms": now, "entry": px,
                                              "qty0": q, "qty": q, "eq0": eq, "risk": None, "tp1_done": False, "realized": 0.0, "fees": fee, "funding": 0.0, "exits": [],
                                              "score_in": None, "last": px, "checked": -(-now // paper.BAR) * paper.BAR, "fund_to": now}
                pid = p["id"]
            note = f"兜底：这个仓位累计亏了本金的 {lost[s] * 100:.1f}%，{BAN} 天内不再做{'多' if a > 0 else '空'}" if s in lost else f"占本金 {f'{abs(a) * 100:.1f}% → ' if a else ''}{abs(b) * 100:.1f}%"
            paper._log(st, now, s, what, px, note, pid, pnl)
            orders.append({"sym": s, "act": what, "from": a, "to": b, "price": px, **({"lost": lost[s]} if s in lost else {})})
    if goal is not None:
        st["made"] = paper.iso(now)

    eq = paper._equity(st)
    st["peak"] = max(st["peak"], eq)
    st["max_dd"] = max(st["max_dd"], 1 - eq / st["peak"])
    st["curve"].append({"t": paper.iso(now), "equity": round(eq, 2), "balance": round(st["balance"], 2)})
    st["updated"] = paper.iso(now)
    v = paper.view(st, eq, [], warn)
    for q in v["positions"]:
        q["w"], q["pct"] = q["dir"] * q["notional"] / eq, q["net"] / st["positions"][q["sym"]]["eq0"] * 100
    longs = sum(q["w"] for q in v["positions"] if q["dir"] > 0)
    v.update(heat=None, heat_pct=None, orders=orders, made=st.get("made"), fresh=goal is not None, longs=longs, shorts=longs - sum(q["w"] for q in v["positions"]))
    v["rules"].update(style="trio", parts=PARTS, top=TOP, cap=CAP, gap=GAP, loss=loss, ban=BAN)
    return st, v


# ---------- 取数 ----------
def candidates(markets, tickers, bad):
    """可以选的币，按 OKX 永续 24 小时成交额从大到小；剔除规则同对冲策略（稳定币、包装币、代币化资产、TRX）。markets：CoinGecko 前 200；bad(r)：要剔除的。"""
    vol = {}
    for r in markets:
        s, t = r["symbol"].upper(), tickers.get(f"{r['symbol'].upper()}-USDT-SWAP")
        if t and s not in vol and not bad(r):
            vol[s] = float(t["volCcy24h"] or 0) * float(t["last"] or 0)
    return sorted(vol, key=lambda s: -vol[s])


def universe(okx, syms, cached, now):
    """成交额前 30 名，每月第一次更新时重选：最近 90 天 OKX 永续日成交额的中位数。syms：可以选的币，按 24 小时成交额从大到小。"""
    month = paper.iso(now)[:7]
    if (cached or {}).get("month") == month:
        return cached
    med = {}
    for s in syms[:PICK]:
        v = [float(r[7]) for r in okx(f"/api/v5/market/candles?instId={s}-USDT-SWAP&bar=1Dutc&limit=100") if r[8] == "1"][:90]      # 接口是新→旧
        if len(v) >= MIN_DAYS:
            med[s] = sorted(v)[len(v) // 2]
    if len(med) < max(LISTS):
        raise RuntimeError(f"只有 {len(med)} 个币够条件")
    return {"month": month, "syms": sorted(med, key=lambda s: -med[s])[:max(LISTS)]}


def daily(okx, syms, have, now):
    """每天第一次更新时算强弱差。have：{日期: 当天的目标}；缺的日子（刚开始时是 7 天）用同一批日线补算。返回 ({日期: 目标}, {币: 日波动})。
    名单一个月才换一次，中途下架的币会取不到：不超过 SKIP 个就跳过，再多就算失败。"""
    today, bars, fund, bad = now // DAY, {}, {}, []
    for s in syms:
        try:
            b = {int(r[0]) // DAY: float(r[4]) for r in okx(f"/api/v5/market/candles?instId={s}-USDT-SWAP&bar=1Dutc&limit=100") if r[8] == "1"}
            fund[s] = [(int(r["fundingTime"]), float(r.get("realizedRate") or r["fundingRate"])) for r in okx(f"/api/v5/public/funding-rate-history?instId={s}-USDT-SWAP&limit=400")]
            bars[s] = b
        except Exception:
            bad.append(s)
            if len(bad) > SKIP:
                raise
    name, books = lambda d: paper.iso(d * DAY)[:10], {}
    for d in range(today - DAYS + 1, today + 1):
        if d != today and name(d) in have:
            books[name(d)] = have[name(d)]
            continue
        c = {s: [b[k] for k in sorted(b) if k < d] for s, b in bars.items()}                    # 只用那天 0 点以前收盘的
        f = {s: sum(r for t, r in v if (d - hedge.FUND_DAYS) * DAY + 60_000 < t <= d * DAY + 60_000) for s, v in fund.items() if s in bars}
        books[name(d)] = spread_weights({s: x for s, x in c.items() if len(x) > max(hedge.LOOKS)}, f, syms)
    if not books[name(today)]:
        raise RuntimeError("强弱差没算出来")
    return books, {s: v for s, b in bars.items() for v in [hedge.strength([b[k] for k in sorted(b)])[1]] if v}


def put(box, got):
    """把 {第几个 4 小时: 值} 并进 {"i": 起点, "v": [值]}。"""
    old = {box["i"] + k: x for k, x in enumerate(box["v"]) if x is not None} if box else {}
    old.update({i: round(float(x), 4) for i, x in got.items() if x})
    if not old:
        return box
    hi = max(old)
    lo = max(min(old), hi - KEEP + 1)
    return {"i": lo, "v": [old.get(i) for i in range(lo, hi + 1)]}


def ls_okx(okx, sym, lo, hi):
    """OKX：第 lo～hi 个 4 小时结束时的散户多空比。每页 100 条，新→旧。"""
    out, end = {}, None
    for _ in range(15):
        rows = okx(f"/api/v5/rubik/stat/contracts/long-short-account-ratio-contract?instId={sym}-USDT-SWAP&period=4H&limit=100" + (f"&end={end}" if end else ""))
        out.update({int(r[0]) // H4: r[1] for r in rows})
        if not rows or int(rows[-1][0]) // H4 <= lo or int(rows[-1][0]) == end:
            break
        end = int(rows[-1][0])
    return {i: x for i, x in out.items() if lo <= i <= hi}


def ls_gate(sym, lo, hi):
    out, t = {}, lo * H4 // 1000
    while t <= hi * H4 // 1000:
        rows = exchanges._json(f"https://api.gateio.ws/api/v4/futures/usdt/contract_stats?contract={sym}_USDT&interval=4h&limit=500&from={t}") or []
        out.update({r["time"] * 1000 // H4: r.get("lsr_account") for r in rows})
        if not rows or max(r["time"] for r in rows) < t + 14_400 * 2:
            break
        t = max(r["time"] for r in rows) + 1
    return {i: x for i, x in out.items() if lo <= i <= hi}


def ls_binance(sym, lo, hi, pre):
    """币安公开仓库的日文件（第二天 UTC 7 点左右才有），只取到昨天。pre：币安代号的前缀，低价币前面带 1000。"""
    out, day = {}, lambda i: dt.datetime.fromtimestamp(i * H4 / 1000, dt.timezone.utc).date()
    for i in range((lo + 1) // 6 * 6, (hi + 1) // 6 * 6, 6):
        got = exchanges._zip_csv(f"{exchanges.BV}/metrics/{pre}{sym}USDT/{pre}{sym}USDT-metrics-{day(i)}.zip")
        if not got:
            continue
        ix, rows = {k: n for n, k in enumerate(got[0])}, sorted(got[1])            # 官方文件不保证按时间排序
        for r in rows:
            t = r[ix["create_time"]]
            if t[14:16] == "00" and int(t[11:13]) % 4 == 0 and r[ix["count_long_short_ratio"]]:
                out[i + int(t[11:13]) // 4 - 1] = r[ix["count_long_short_ratio"]]   # 某个整点的值 = 前一个 4 小时结束时的值
        out[i + 5] = rows[-1][ix["count_long_short_ratio"]]                         # 23:55 那条先当作 0 点，下一天的文件会换成真正的 0 点
    return {i: x for i, x in out.items() if lo <= i <= hi}


def bn_prefix(sym, hi):
    """币安的代号带不带 1000；前天的文件肯定已经有了，用它来试。没有这个币时为 None。"""
    d = dt.datetime.fromtimestamp((hi * H4 - 2 * DAY) / 1000, dt.timezone.utc).date()
    return next((p for p in ("", "1000") if exchanges._raw(f"{exchanges.BV}/metrics/{p}{sym}USDT/{p}{sym}USDT-metrics-{d}.zip")), None)


def refresh(cache, okx, syms, now, log=print):
    """补上缺的多空比。cache：{交易所: {币: {"i": 第几个 4 小时, "v": [值]}}, "代号": {币: 币安前缀}}，直接改。"""
    hi, names = now // H4 - 1, cache.setdefault("代号", {})     # hi：最近一个走完的 4 小时

    def fill(venue, s):
        box = cache.setdefault(venue, {}).get(s)
        lo = box["i"] + len(box["v"]) if box else hi - (max(WINDOWS) + 1) * 6
        try:
            if venue == "币安":
                if box and lo > (hi + 1) // 6 * 6 - 1:          # 昨天的文件已经有了
                    return
                if names.get(s) is None:
                    names[s] = bn_prefix(s, hi)
                got = ls_binance(s, lo - 1 if box else lo, hi, names[s]) if names[s] is not None else {}
            elif lo > hi:
                return
            else:
                got = ls_okx(okx, s, lo, hi) if venue == "OKX" else ls_gate(s, lo, hi)
            new = put(box, got)
            if new:
                cache[venue][s] = new
        except Exception as e:
            log(f"  [skip] {s} {venue} 多空比: {type(e).__name__}: {str(e)[:100]}")
    for s in syms:                                              # OKX 这个接口限速较严，逐个取
        fill("OKX", s)
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda a: fill(*a), [(v, s) for v in ("Gate", "币安") for s in syms]))


def signals(cache, syms, now):
    """{币: 逆散户信号}，{币: 用了哪几家}。"""
    hi, sig, src = now // H4 - 1, {}, {}
    for s in syms:
        v = {}
        for venue, old in STALE.items():
            b = (cache.get(venue) or {}).get(s)
            if b and hi - (b["i"] + len(b["v"]) - 1) <= old:
                x = crowd(b["v"])
                if x is not None:
                    v[venue] = x
        if v:
            sig[s], src[s] = sum(v.values()) / len(v), list(v)
    return sig, src


def step(st, five, data, ls, okx, syms, now, get_bars, get_funding, log=print):
    """一次更新。data：名单、强弱差、波动的缓存；ls：多空比缓存（直接改）。返回 (账户状态, 页面数据, 新的 data)。取数失败时仓位不动，下次再试。"""
    data, warn = dict(data or {}), []
    def need(what, fn):
        try:
            return fn()
        except Exception as e:
            log(f"  [skip] {NAME} {what}: {type(e).__name__}: {str(e)[:120]}")
            warn.append(f"{what}没取到（{type(e).__name__}）")
    u = need("成交额名单", lambda: universe(okx, syms(), data, now))
    if u:
        data.update(u)
    order, today = data.get("syms") or [], paper.iso(now)[:10]
    if order and data.get("day") != today:
        got = need("强弱差", lambda: daily(okx, order, data.get("books") or {}, now))
        if got:
            data["books"], data["vol"], data["day"] = *got, today
    if order:
        refresh(ls, okx, order[:max(CROWD)], now, log)
    sig, src = signals(ls, order[:max(CROWD)], now)
    goal, parts = None, {}
    late = not data.get("books") or (dt.date.fromisoformat(today) - dt.date.fromisoformat(data["day"])).days > 2      # 强弱差最多用两天前的
    if five and not late and len(sig) >= 0.8 * max(CROWD):
        parts = {"trend": trend_weights(five), "crowd": crowd_weights(sig, data["vol"], order), "spread": mean(list(data["books"].values())[-DAYS:])}
        goal = pick(blend(parts))
    else:
        warn.append("目标没算全，这次只执行兜底，别的仓位不动")
    st, v = run(st, goal, now, get_bars, get_funding)
    v["warn"] = warn + v["warn"]
    names = {s for p in (goal or {}, {q["sym"]: 0 for q in v["positions"]}) for s in p}
    alias = {s: p + s for s, p in (ls.get("代号") or {}).items() if p and s in names}        # 币安里的叫法，比如 1000PEPE
    v.update(alias=alias, goal=goal, parts={s: {k: round(PARTS[k] * w.get(s, 0.0), 4) for k, w in parts.items()} for s in names}, order=order, venues={k: sum(k in x for x in src.values()) for k in STALE})
    return st, v, data
