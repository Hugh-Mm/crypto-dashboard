"""数王策略（../trio.py，原名三合一）的回放，实盘口径：每 8 小时一次，日线里带上当天还没收盘的那根。

python3 trio.py A|B|C   还原每 8 小时的评分 -> data/<段>/sig8.pkl（先跑过 fetch.py、signals.py）
python3 trio.py         回放：五仓（../paper.py）、数王策略（../trio.py）和它的三个测试账户（../mix.py）都直接调用正式代码，打印分段、逐年结果
成交按那个时点的收盘价；散户多空比只有币安的历史，实盘是 OKX、Gate、币安三家平均。
"""
import importlib.util, sys
from concurrent.futures import ProcessPoolExecutor

from lib import *
from signals import L, ema, pct
import bisect, datetime as dt

sys.path.insert(0, os.path.dirname(HERE))
import hedge, paper

SPAN["B"] = ("2023-10-12", "2026-12-31")                     # 其他回放停在规则冻结的前一天（12-21）；这里算到年底，最后 10 天是亏的，不能漏掉
spec = importlib.util.spec_from_file_location("trio_live", os.path.join(os.path.dirname(HERE), "trio.py"))      # 和本文件同名，按路径载入
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)
sys.modules["trio"] = live                                   # mix.py 里的 import trio 用同一份
import mix


def one(a):
    """一个币每天 0、8、16 点（UTC）的超级评分条目，加上组合评分要用的资金费率。规则同 signals.one，只是最后一根日线是当天走到一半的。"""
    path, s, ok = a
    x = json.load(open(f"{path}/k_{s}.json"))
    b, FU = [y for y in x["b"] if y[4] > 0], [(t - t % 60000, r) for t, r in x["f"]]
    FT, days, close = [t for t, _ in FU], {}, {y[0]: y[4] for y in b}
    try:
        M = {t: (o, l) for t, o, l in json.load(open(f"{path}/m_{s}.json"))}
    except FileNotFoundError:
        M = {}
    for y in b:
        days.setdefault(y[0] // D, []).append(y)
    bar = lambda k, g: dict(t=k * D, o=g[0][1], h=max(y[2] for y in g), l=min(y[3] for y in g), c=g[-1][4], qv=sum(y[5] for y in g), v=sum(y[5] / y[4] for y in g), tbq=sum(y[6] for y in g))
    K = [k for k in sorted(days) if len(days[k]) == 6]
    kd = [bar(k, days[k]) for k in K]
    C, kb = [y["c"] for y in kd], [dict(t=y[0], o=y[1], h=y[2], l=y[3], c=y[4], qv=y[5], v=y[5] / y[4], tbq=y[6]) for y in b]
    pos, gl, g, l = {y["t"]: i for i, y in enumerate(kb)}, [(0, 0)], 0, 0
    for i in range(1, len(C)):                                                # RSI 的平均涨、跌幅，走到一半的那天接着算
        u, v = max(C[i] - C[i - 1], 0), max(C[i - 1] - C[i], 0)
        g, l = (g + u / 14, l + v / 14) if i <= 14 else ((g * 13 + u) / 14, (l * 13 + v) / 14)
        gl.append((g, l))
    out, log, start = {}, {}, 0
    for i in range(1, len(K)):
        if K[i] - K[i - 1] > 3:
            start = i
        T0 = (K[i] + 1) * D
        if i < 69 or T0 not in ok:
            continue
        for off in (0, 2, 4):
            T = T0 + off * H4
            td = [y for y in days.get(K[i] + 1, []) if y[0] < T]
            if off and (len(td) < off or T - H4 not in pos):
                continue
            p, it = td[-1][4] if td else C[i], {}
            now = bar(K[i] + 1, td) if td else dict(t=T0, o=p, h=p, l=p, c=p, qv=p * 1e-6, v=1e-6, tbq=p * 5e-7)
            Z = C[max(start, i - 299):i + 1] + [p]
            n, m = len(Z), lambda w, k=-1: sum(Z[len(Z) + k - w + 1:len(Z) + k + 1]) / w
            if i - start >= 69:
                e = ema(Z, 50)
                it["trend"] = 1 if p > e * 1.01 else -1 if p < e * .99 else 0
                z, q = [m(20, k) > m(60, k) for k in range(-min(11, n - 59), 0)], 0
                for u, v in zip(z, z[1:]):
                    if u != v:
                        q = 1 if v else -1
                it["ma"] = q or (1 if m(20) > m(60) > m(60, -6) else -1 if m(20) < m(60) < m(60, -6) else 0)
                w, W = (T // D + 3) // 7, {}
                for y in kd[max(start, i - 35):i + 1]:
                    W.setdefault((y["t"] // D + 3) // 7, []).append(y)
                it["week"] = 0
                if all(w - k in W for k in (1, 2, 3)):
                    a1, a2, a3 = [(max(y["h"] for y in W[w - k]), min(y["l"] for y in W[w - k]), W[w - k][-1]["c"]) for k in (1, 2, 3)]
                    it["week"] = 1 if a1[2] > max(a2[0], a3[0]) else -1 if a1[2] < min(a2[1], a3[1]) else 0
                u, v = (gl[i][0] * 13 + max(p - C[i], 0)) / 14, (gl[i][1] * 13 + max(C[i] - p, 0)) / 14
                it["rsi"] = 1 if v == 0 or 100 - 100 / (1 + u / v) > 50 else -1
                j, f8 = bisect.bisect_right(FT, T), None
                if j > 60 and T - FT[j - 1] < 9 * 3_600_000:
                    h = [FU[k][1] for k in range(max(0, j - 720), j) if FT[k] > T - 30 * D]
                    f8, fp = FU[j - 1][1] * 8 / max(1, round(720 / len(h))), pct(h, FU[j - 1][1])
                    it["funding"] = 1 if f8 < 0 and fp <= 20 else -1 if fp >= 90 and f8 > 1e-4 else 0
                k, q = M.get(T), M.get(T - D)
                if k and q and k[0] and q[0] and T - H4 in close and T - D - H4 in close and f8 is not None:
                    o, c = (k[0] / q[0] - 1) * 100, (close[T - H4] / close[T - D - H4] - 1) * 100
                    it["oi"] = (-1 if fp >= 90 else 1) if c > 1 and o > 2 else (-1 if f8 > 3e-5 else 0) if c < -1 and o > 2 else 1 if c < -1 and o < -5 else 0
                h = [M[t][1] for t in range(T - 30 * D, T + 1, H4) if t in M and M[t][1]]
                if len(h) > 150 and T in M and M[T][1]:
                    r = pct(h, M[T][1])
                    it["ls"] = -1 if r >= 75 else 1 if r <= 25 else 0
            if T - H4 in pos:
                j, Y = pos[T - H4], C[max(0, i - 299):i + 1] + [p]
                dd, h4, day, av = kd[max(0, i - 299):i + 1] + [now], kb[max(0, j - 299):j + 1], str(dt.datetime.fromtimestamp(T0 / 1000, dt.timezone.utc).date()), lambda w: sum(Y[-w:]) / w
                lv = L.build(dd, h4, ma={"MA20": av(20), "MA60": av(60), "EMA50": ema(Y, 50), **({"MA200": av(200)} if len(Y) >= 200 else {})})
                if not off:                                                   # 突破只看每天 0 点的区域，和正式代码一样
                    log[day] = {s: [dict(side=k, lo=z["lo"], hi=z["hi"], label=z["label"]) for k in ("support", "resistance") for z in lv[k]]}
                v = L.view(lv, dd, {k: log[k] for k in list(log)[-6:]}, s)["items"]
                it.update({k: v.get(k, 0) for k in ("power", "brk", "avwap")})
                h = h4[-100:]
                ob = L.oi_buildup(h, {"币安": {"oi4h": [(y["t"], M[y["t"] + H4][0]) for y in h if M.get(y["t"] + H4, (0,))[0]], "side4h": {y["t"]: 2 * y["tbq"] - y["qv"] for y in h}}})
                if ob:
                    it["cost"] = int("short" in ob and p > ob["short"]["hi"]) - int("long" in ob and p < ob["long"]["lo"])
            out[T] = it
    return s, out


def scores(p):
    path, ok = f"{HERE}/data/{p}", {}
    for m, t in json.load(open(path + "/uni.json"))["top"].items():
        for s in t[:15]:
            ok.setdefault(s, set()).update(ts(m + "-01") + i * D for i in range(-6, 32))
    with ProcessPoolExecutor() as ex:
        pickle.dump(dict(ex.map(one, [(path, s, ok[s]) for s in sorted(ok) if os.path.exists(f"{path}/k_{s}.json")])), open(path + "/sig8.pkl", "wb"))


def ffill(a):
    ix = np.maximum.accumulate(np.where(np.isnan(a), 0, np.arange(a.shape[1])), 1)
    return np.take_along_axis(a, ix, 1)


def play(p):
    """一段历史：五仓账户、数王策略、三个测试账户一起往前走。返回 ([五仓, 数王, 测试账户…] 的日收益, 数王每天几笔, 每天的年份)。"""
    d, sig, paper.BAR = Data(p), pickle.load(open(f"{HERE}/data/{p}/sig8.pkl", "rb")), H4
    C, name = ffill(d.C), lambda s: s[:-4]
    LS = {s: {(t - d.t0) // H4: l for t, _, l in json.load(open(f)) if l} for s in d.syms for f in [f"{HERE}/data/{p}/m_{s}.json"] if os.path.exists(f)}
    ix, full = {name(s): i for s, i in d.ix.items()}, {name(s): s for s in d.syms}
    total = lambda it, keys: (sum(v), len(v)) if (v := [it[k] for k in keys if k in it]) else (0, 0)
    S5 = S3 = None
    SM, E, n, books = {a[0]: None for a in mix.ACCOUNTS}, [], 0, {}

    def bars(s, since):
        i, lo = ix[s], k * 2 - 1 if since is None else int((since - d.t0) // H4)
        flat = np.isnan(d.C[i])                              # 交易所停机、币下架时没有 K 线：按最后价格补成平线，不然正式代码会一直当作“K 线不连续”不处理
        return [dict(t=d.t0 + q * H4, done=True, **{n: float(C[i, q] if flat[q] else a[i, q]) for n, a in (("o", d.O), ("h", d.H), ("l", d.L), ("c", d.C))}) for q in range(lo, k * 2)]
    fund = lambda s, since: [(d.t0 + q * H4, float(d.F[ix[s], q])) for q in range(int((since - d.t0) // H4) + 1, k * 2 + 1) if d.F[ix[s], q]]

    def day(j):
        """第 j 天 0 点的强弱差目标和日波动。C 段没有资金费率，只看强弱。"""
        cl, fu = {}, {}
        for s in order:
            i = ix[s]
            c = d.close[i, j - 99:j + 1]
            c = c[~np.isnan(c)]
            fu[s] = float(d.F[i, (j - 7) * 6 + 1:j * 6 + 1].sum()) if p != "C" else 0.
            if len(c) > max(hedge.LOOKS) and not np.isnan(d.close[i, j]):
                cl[s] = list(c)
        return live.spread_weights(cl, fu, order), {s: hedge.strength(c)[1] for s, c in cl.items()}

    for k in range(d.k0 * 3, d.k1 * 3 + 1):
        j, T, month = k // 3, d.t0 + k * 2 * H4, d.top.get(d.months[d.mon[k // 3]], [])
        order = [name(s) for s in month[:30] if s in d.ix]
        if k % 3 == 0:
            for q in range(6, 0, -1) if not books else ():
                books[j - q] = day(j - q)[0]
            books[j], vol = day(j)
            books.pop(j - 7, None)
        got = {s: sig.get(full[s], {}).get(T, {}) for s in order[:15]}
        coins = lambda keys, least: [dict(sym=s, tier="core" if r < 10 else "watch", atr=float(a) if (a := d.atr[ix[s], j]) == a else None, total=t, n=12 if c >= least else 0, rank=r + 1, trend=got[s].get("trend"))
                                     for r, s in enumerate(order[:15]) for t, c in [total(got[s], keys)]]
        S5, _ = paper.run(S5, coins(SUPER, 7), T, bars, fund, 5, 10, **paper.OPTS[paper.MAIN])
        sg = {}
        for s in order[:max(live.CROWD)]:
            v = LS.get(full[s], {})
            x = live.crowd([v.get(q) for q in range(k * 2 - 359, k * 2 + 1)])
            if x is not None:
                sg[s] = x
        goal = live.pick(live.blend({"trend": live.trend_weights(S5), "crowd": live.crowd_weights(sg, vol, order), "spread": live.mean(list(books.values()))}))
        S3, v = live.run(S3, goal, T, bars, fund)
        n += len(v["orders"])
        now, c5 = [paper._equity(S5), v["equity"]], coins(paper.COMBO, 4)
        for key, _, _, m, share in mix.ACCOUNTS:
            SM[key], v = mix.step(SM[key], m, share, goal, T, bars, fund, lambda x: paper.run(x, c5, T, bars, fund, paper.COMBO_ENTRY, paper.COMBO_MIN, **paper.OPTS[mix.C5]))
            now.append(v["equity"])
        for st in [S5, S3] + [y for x in SM.values() for y in ([x["king"], x["c5"], x] if "c5" in x else [x])]:
            for q in ("log", "closed", "curve"):
                if q in st:
                    st[q] = st[q][-1:] if q != "log" else []
        if k % 3 == 0:
            E.append(now)
    E = np.array(E)
    return list((np.diff(E, axis=0) / E[:-1]).T), n / (d.k1 - d.k0), [d.date(j)[:4] for j in range(d.k0, d.k1)]


def flat(x):
    """最久多少天没创新高。"""
    v = np.r_[1, np.cumprod(1 + x)]
    new = np.r_[np.flatnonzero(v >= np.maximum.accumulate(v)), len(v)]
    return int(np.diff(new).max() - 1)


if __name__ == "__main__":
    if sys.argv[1:]:
        scores(sys.argv[1])
        print(sys.argv[1], "完成")
        sys.exit()
    P = [p for p in "CABD" if os.path.exists(f"{HERE}/data/{p}/sig8.pkl")]
    with ProcessPoolExecutor(3) as ex:
        R = dict(zip(P, ex.map(play, P)))
    Y = np.array(sum((R[p][2] for p in P), []))
    for i, name in enumerate(["五仓策略", "数王策略"] + [a[2] for a in mix.ACCOUNTS]):
        x = np.concatenate([R[p][0][i] for p in P])
        if i < 2:
            print(name, "｜".join(f"{p} {a * 100:+.0f}% / 回撤 {b * 100:.0f}% / 夏普 {c:.2f}" for p in P for a, b, c in [stat(R[p][0][i])]), f"｜接起来 回撤 {drawdown(x) * 100:.0f}% 夏普 {stat(x)[2]:.2f}，最久 {flat(x)} 天没创新高")
        z = x[Y >= "2022"]                                   # 组合评分要用的持仓量、多空比 2021-12 才有，测试账户只看 2022 年起
        print(name if i > 1 else "  ", f"2022 年起 每年 {(np.prod(1 + z) ** (365 / len(z)) - 1) * 100:.0f}% 回撤 {drawdown(z) * 100:.1f}% 夏普 {stat(z)[2]:.2f}，最久 {flat(z)} 天没创新高")
        print("   逐年", "，".join(f"{y} {stat(x[Y == y])[0] * 100:+.0f}%" for y in sorted(set(Y)) if i < 2 or y >= "2022"))
    print("数王策略每天几笔", {p: round(R[p][1], 1) for p in P})
