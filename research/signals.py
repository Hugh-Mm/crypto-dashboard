"""逐日还原评分条目：python3 signals.py A|B|C|D  -> data/<段>/sig.pkl（每天 0 点各条评分、ATR）和 lev.pkl（支撑压力的条目）。

规则和正式代码一致：支撑压力直接调用 ../levels.py；其余条目按 collect.score 重写。宏观、链上大户没有历史数据。
只用当天 0 点（UTC）以前的数据；成交按 0 点的收盘价。
"""
import bisect, datetime as dt, glob, json, os, pickle, sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import levels as L

D, H4 = 86_400_000, 14_400_000


def ema(c, n):
    e = sum(c[:n]) / n
    for v in c[n:]:
        e = v * 2 / (n + 1) + e * (1 - 2 / (n + 1))
    return e


def rsis(c, n=14):
    g = l = 0
    o = [None] * len(c)
    for i in range(1, len(c)):
        u, v = max(c[i] - c[i - 1], 0), max(c[i - 1] - c[i], 0)
        if i <= n:
            g, l = g + u / n, l + v / n
        else:
            g, l = (g * 13 + u) / 14, (l * 13 + v) / 14
        if i >= n:
            o[i] = 100 - 100 / (1 + g / l) if l else 100
    return o


def pct(v, x):
    return 100 * (sum(y < x for y in v) + .5 * sum(y == x for y in v)) / len(v)


def one(a):
    path, s, ok = a
    x = json.load(open(f"{path}/k_{s}.json"))
    b, FU = [y for y in x["b"] if y[4] > 0], [(t - t % 60000, r) for t, r in x["f"]]
    FT = [t for t, _ in FU]
    try:
        M = {t: (o, l) for t, o, l in json.load(open(f"{path}/m_{s}.json"))}
    except FileNotFoundError:
        M = {}
    days = {}
    for y in b:
        days.setdefault(y[0] // D, []).append(y)
    # 只用 6 根齐全的日子；[天, 高, 低, 收, 成交额, 主动买入额, 开]
    d1 = [(k, max(y[2] for y in g), min(y[3] for y in g), g[-1][4], sum(y[5] for y in g), sum(y[6] for y in g), g[0][1]) for k in sorted(days) if len(days[k]) == 6 for g in [days[k]]]
    C, close = [y[3] for y in d1], {y[0]: y[4] for y in b}
    rs, start, sig, lev, log = rsis(C), 0, {}, {}, {}
    kb = [dict(t=y[0], o=y[1], h=y[2], l=y[3], c=y[4], qv=y[5], v=y[5] / y[4], tbq=y[6]) for y in b]
    pos = {y["t"]: i for i, y in enumerate(kb)}
    kd = [dict(t=k * D, o=o, h=h, l=lo, c=c, qv=q, v=sum(y[5] / y[4] for y in days[k]), tbq=tb) for k, h, lo, c, q, tb, o in d1]
    for i in range(1, len(d1)):
        if d1[i][0] - d1[i - 1][0] > 3:                       # 停牌、换合约后重新积累
            start = i
        T, p = (d1[i][0] + 1) * D, C[i]
        m = lambda n, k=i: sum(C[k - n + 1:k + 1]) / n
        if i - start >= 69:
            it, e = {}, ema(C[max(start, i - 299):i + 1], 50)
            it["trend"] = 1 if p > e * 1.01 else -1 if p < e * .99 else 0
            z, q = [m(20, k) > m(60, k) for k in range(max(start + 59, i - 10), i + 1)], 0
            for u, v in zip(z, z[1:]):
                if u != v:
                    q = 1 if v else -1
            it["ma"] = q or (1 if m(20) > m(60) > m(60, i - 5) else -1 if m(20) < m(60) < m(60, i - 5) else 0)
            w, W = (T // D + 3) // 7, {}
            for y in d1[max(start, i - 35):i + 1]:
                W.setdefault((y[0] + 3) // 7, []).append(y)
            it["week"] = 0
            if all(w - k in W for k in (1, 2, 3)):
                a1, a2, a3 = [(max(y[1] for y in W[w - k]), min(y[2] for y in W[w - k]), W[w - k][-1][3]) for k in (1, 2, 3)]
                it["week"] = 1 if a1[2] > max(a2[0], a3[0]) else -1 if a1[2] < min(a2[1], a3[1]) else 0
            it["rsi"] = 1 if rs[i] > 50 else -1
            w7 = d1[i - 6:i + 1]
            q, c = sum(y[4] for y in w7), sum(2 * y[5] - y[4] for y in w7)
            it["cvd"] = 1 if c > .02 * q else -1 if c < -.02 * q else 0
            j, f8 = bisect.bisect_right(FT, T), None
            if j > 60 and T - FT[j - 1] < 9 * 3_600_000:
                n = [FU[k][1] for k in range(max(0, j - 720), j) if FT[k] > T - 30 * D]
                f8, fp = FU[j - 1][1] * 8 / max(1, round(720 / len(n))), pct(n, FU[j - 1][1])
                it["funding"] = 1 if f8 < 0 and fp <= 20 else -1 if fp >= 90 and f8 > 1e-4 else 0
            k, q = M.get(T), M.get(T - D)
            if k and q and k[0] and q[0] and T - H4 in close and T - D - H4 in close and f8 is not None:
                o, c = (k[0] / q[0] - 1) * 100, (close[T - H4] / close[T - D - H4] - 1) * 100
                it["oi"] = (-1 if fp >= 90 else 1) if c > 1 and o > 2 else (-1 if f8 > 3e-5 else 0) if c < -1 and o > 2 else 1 if c < -1 and o < -5 else 0
            h = [M[t][1] for t in range(T - 30 * D, T + 1, H4) if t in M and M[t][1]]
            if len(h) > 150 and T in M and M[T][1]:
                r = pct(h, M[T][1])
                it["ls"] = -1 if r >= 75 else 1 if r <= 25 else 0
            tr = [max(d1[n][1] - d1[n][2], abs(d1[n][1] - C[n - 1]), abs(d1[n][2] - C[n - 1])) for n in range(i - 13, i + 1)]
            sig[T] = (it, sum(tr) / 14, sum(y[4] for y in d1[i - 29:i + 1]) / 30)
        if i >= 69 and T in ok and T - H4 in pos:              # 支撑压力：只算进过名单的月份
            dd = kd[max(0, i - 299):i + 1] + [dict(t=T, o=p, h=p, l=p, c=p, qv=p * 1e-6, v=1e-6, tbq=p * 5e-7)]
            j = pos[T - H4]
            h4, day = kb[max(0, j - 299):j + 1], str(dt.datetime.fromtimestamp(T / 1000, dt.timezone.utc).date())
            ma = {"MA20": m(20), "MA60": m(60), "EMA50": ema(C[max(0, i - 299):i + 1], 50), **({"MA200": m(200)} if i >= 199 else {})}
            lv = L.build(dd, h4, ma=ma)
            log[day] = {s: [dict(side=k, lo=z["lo"], hi=z["hi"], label=z["label"]) for k in ("support", "resistance") for z in lv[k]]}
            v = L.view(lv, dd, {k: log[k] for k in list(log)[-6:]}, s)["items"]
            it, h = {k: v.get(k, 0) for k in ("space", "power", "brk", "avwap")}, h4[-100:]
            ob = L.oi_buildup(h, {"币安": {"oi4h": [(y["t"], M[y["t"] + H4][0]) for y in h if M.get(y["t"] + H4, (0,))[0]], "side4h": {y["t"]: 2 * y["tbq"] - y["qv"] for y in h}}})
            if ob:
                it["cost"] = int("short" in ob and p > ob["short"]["hi"]) - int("long" in ob and p < ob["long"]["lo"])
            lev[T] = it
    return s, sig, lev


if __name__ == "__main__":
    path = f"{HERE}/data/{sys.argv[1]}"
    top, ok = json.load(open(path + "/uni.json"))["top"], {}
    for m, t in top.items():
        a = int(dt.datetime.fromisoformat(m + "-01T00:00+00:00").timestamp() * 1000)
        for s in t[:30 if sys.argv[1] in "BD" else 15]:
            ok.setdefault(s, set()).update(a + i * D for i in range(-6, 32))
    syms = [os.path.basename(f)[2:-5] for f in glob.glob(path + "/k_*.json")]
    with ProcessPoolExecutor() as ex:
        R = list(ex.map(one, [(path, s, ok.get(s, set())) for s in syms]))
    pickle.dump({s: g for s, g, _ in R}, open(path + "/sig.pkl", "wb"))
    pickle.dump({s: v for s, _, v in R}, open(path + "/lev.pkl", "wb"))
    print(sys.argv[1], len(R), "个币", sum(len(g) for _, g, _ in R), "个币日")
