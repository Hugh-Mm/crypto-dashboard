"""回测公用：装载数据、调用 eng.c、统计。用法见 README.md。"""
import calendar, ctypes as ct, glob, json, os, pickle, random, subprocess, time
import numpy as np

HERE, D, H4 = os.path.dirname(os.path.abspath(__file__)), 86_400_000, 14_400_000
SPAN = {"C": ("2018-07-01", "2020-10-12"), "A": ("2020-10-12", "2023-10-12"), "B": ("2023-10-12", "2026-12-21"), "D": ("2026-12-22", "2027-06-22")}
ITEMS = ["trend", "ma", "week", "rsi", "cvd", "oi", "funding", "ls", "space", "power", "brk", "avwap", "cost"]
SUPER = [k for k in ITEMS if k not in ("cvd", "funding", "space")]       # 超级评分 12 条里有历史数据的 10 条
MATRIX, COMBO = ITEMS[:8], ["ma", "oi", "funding", "ls"]
FIVE = dict(eq0=304., risk=.015, maxheat=.0751, slots=5)                  # 五仓策略

_src, _so = os.path.join(HERE, "eng.c"), os.path.join(HERE, "eng.so")
if not os.path.exists(_so) or os.path.getmtime(_so) < os.path.getmtime(_src):
    subprocess.run(["gcc", "-O3", "-march=native", "-shared", "-fPIC", "-o", _so, _src, "-lm"], check=True)
_run = ct.CDLL(_so).run
_run.restype = ct.c_int


class Par(ct.Structure):
    _fields_ = [(k, ct.c_double) for k in "eq0 risk maxheat cap fee kstop ktp tpfrac exit_th trail trail_from ddthr ddmult".split()] + \
               [(k, ct.c_int) for k in "slots side be cool_days nrules".split()] + [("rn", ct.c_double * 4), ("rl", ct.c_int * 4), ("rf", ct.c_double * 4)]


TRADE = np.dtype([("s", "i4"), ("d", "i4"), ("why", "i4"), ("pad", "i4"), ("R", "f8"), ("pnl", "f8"), ("t0", "f8"), ("t1", "f8")])
ts = lambda d: calendar.timegm(time.strptime(d, "%Y-%m-%d")) * 1000
arr = lambda x: np.ascontiguousarray(x, float)
ptr = lambda a: None if a is None else a.ctypes.data_as(ct.c_void_p)


class Data:
    """一段历史。数组都是 [币, 4 小时] 或 [币, 天]；第 k 天的分数只用那天 0 点以前的数据。"""

    def __init__(s, p, warm=400):
        path, (a, b) = f"{HERE}/data/{p}", SPAN[p]
        u, sig, lev = json.load(open(path + "/uni.json")), pickle.load(open(path + "/sig.pkl", "rb")), pickle.load(open(path + "/lev.pkl", "rb"))
        s.p, s.top, s.syms = p, u["top"], sorted(sig)
        s.ix, s.S, s.t0 = {x: i for i, x in enumerate(s.syms)}, len(s.syms), ts(a) - warm * D
        s.ND = (ts(b) + 2 * D - s.t0) // D
        s.N, s.k0, s.k1 = s.ND * 6, warm, (ts(b) - s.t0) // D
        P, s.F = np.full((4, s.S, s.N), np.nan), np.zeros((s.S, s.N))
        s.X, s.atr = np.full((len(ITEMS), s.S, s.ND), np.nan), np.full((s.S, s.ND), np.nan)
        for x, i in s.ix.items():
            k = json.load(open(f"{path}/k_{x}.json"))
            z = np.array([y[:5] for y in k["b"]], float)
            j = ((z[:, 0] - s.t0) // H4).astype(int)
            ok = (j >= 0) & (j < s.N)
            P[:, i, j[ok]] = z[ok, 1:].T
            for t, r in k["f"]:
                q = (t - t % 60000 - s.t0) // H4
                if 0 <= q < s.N:
                    s.F[i, q] += r
            for T, v in sig[x].items():
                k = (T - s.t0) // D
                if 0 <= k < s.ND:
                    s.atr[i, k] = v[1]
                    for q, w in {**v[0], **lev.get(x, {}).get(T, {})}.items():
                        s.X[ITEMS.index(q), i, k] = w
        s.O, s.H, s.L, s.C = map(arr, P)
        s.close = np.full((s.S, s.ND), np.nan)
        s.close[:, 1:] = s.C[:, 5::6][:, :s.ND - 1]                        # 第 k 天 0 点能看到的收盘价
        ym = [time.strftime("%Y-%m", time.gmtime((s.t0 + k * D) / 1000)) for k in range(s.ND)]
        s.months = sorted(set(ym))
        s.mon, s.btc, s._u = np.array([s.months.index(m) for m in ym], np.int32), s.ix["BTCUSDT"], {}
        s.minn = np.array([100. if x == "BTCUSDT" else 20. if x == "ETHUSDT" else 5. for x in s.syms])

    def date(s, k):
        return time.strftime("%Y-%m-%d", time.gmtime((s.t0 + k * D) / 1000))

    def uni(s, seed, n=10, keep=15):
        """每月的名单（随机少一个第 3 名以后的币，看结果是不是靠某一个币）和开仓先后（单数种子按排名，双数种子随机）。"""
        if (seed, n, keep) not in s._u:
            rg, U, K, pr, ls = random.Random(seed), np.full((len(s.months), 24), -1, np.int32), np.zeros((len(s.months), s.S), np.uint8), np.full((s.S, s.ND), 9.), {}
            for m in range(s.mon[s.k0 + 1], len(s.months)):
                t = s.top.get(s.months[m], [])
                l = list(t[:n])
                if len(l) > 3:
                    l.remove(rg.choice(l[2:]))
                ls[m], g = l, [s.ix[x] for x in l if x in s.ix]
                U[m, :len(g)] = g
                K[m, [s.ix[x] for x in t[:keep] if x in s.ix]] = 1
            for k in range(s.k0, s.ND):
                for r, x in enumerate(ls.get(s.mon[k], [])):
                    if x in s.ix:
                        pr[s.ix[x], k] = r if seed % 2 else random.Random(f"{seed}{s.t0 + k * D}{x}").random()
            s._u[seed, n, keep] = U, K, pr
        return s._u[seed, n, keep]

    def score(s, keys, least):
        """合计分；有数据的条数不到 least 时为 NaN。"""
        x = s.X[[ITEMS.index(k) for k in keys]]
        z = np.nansum(x, 0)
        z[(~np.isnan(x)).sum(0) < least] = np.nan
        return z

    def with_btc(s):
        x = s.X[0, s.btc]
        return np.c_[x > 0, x < 0].astype(float)

    def run(s, score, seed=1, allow=None, rmul=None, flip=None, prio=None, minn=None, rules=(), n=10, keep=15, trades=False, **kw):
        q = dict(eq0=20000., risk=.01, maxheat=.08, cap=5., fee=.0007, kstop=2., ktp=2., tpfrac=.5, exit_th=0., trail=0., trail_from=0., ddthr=0., ddmult=1., slots=99, side=0, be=1, cool_days=1)
        par = Par(**{**q, **kw})
        par.nrules = len(rules)
        for i, (a, b, c) in enumerate(rules):                              # (满几天, 只平亏损的, 平多少)
            par.rn[i], par.rl[i], par.rf[i] = a, int(b), c
        U, K, pr = s.uni(seed, n, keep)
        a = [arr(np.ones((s.ND, 2)) if allow is None else allow), None if rmul is None else arr(np.broadcast_to(rmul, (s.S, s.ND))), None if flip is None else arr(flip),
             arr(s.minn if minn is None else minn), arr(score), arr(pr if prio is None else prio)]
        cv, tr = np.zeros(s.k1 - s.k0 + 2), np.zeros(6000, TRADE)
        m = _run(s.S, s.N, s.ND, ptr(s.O), ptr(s.H), ptr(s.L), ptr(s.C), ptr(s.F), ptr(a[4]), ptr(s.atr), len(s.months), ptr(s.mon), ptr(U), 24, ptr(K), ptr(a[5]),
                 ptr(a[0]), ptr(a[1]), ptr(a[2]), ptr(a[3]), ct.byref(par), int(s.k0), int(s.k1), ptr(cv), ptr(tr), 6000)
        x = np.r_[par.eq0, cv[:-2]]
        return dict(ret=x[1:] / x[:-1] - 1, n=abs(m) if m >= 0 else -m - 1, dead=m < 0, **({"tr": tr[:max(0, m)]} if trades else {}))


def five(d, seed, **kw):
    """冻结的五仓策略。"""
    return d.run(d.score(SUPER, 7) / 5, seed, allow=kw.pop("allow", d.with_btc()), **{**FIVE, **kw})


def drawdown(x):
    v = np.r_[1, np.cumprod(1 + x)]
    return float((1 - v / np.maximum.accumulate(v)).max())


def stat(x):
    """日收益 -> (总收益, 最大回撤, 夏普)。"""
    l = np.log1p(np.maximum(x, -.999999))
    return float(np.expm1(l.sum())), drawdown(x), float(l.mean() / l.std() * 365 ** .5) if l.std() > 0 else 0.


def periods():
    return {p: Data(p) for p in "CABD" if glob.glob(f"{HERE}/data/{p}/lev.pkl")}
