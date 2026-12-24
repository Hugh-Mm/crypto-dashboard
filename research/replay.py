"""回放：python3 replay.py five|hedge|pair|zone2

five：冻结的五仓策略，48 个种子的中位数。hedge：把历史数据喂给正式代码 ../hedge.py，7 种调仓日。pair：两套各放一半资金，每 30 天重新分一次。
zone2：测试区 2 的合并账户（五仓、对冲都按全额）和新对冲（强弱换成超级评分）。
"""
import sys
from concurrent.futures import ProcessPoolExecutor

from lib import *

sys.path.insert(0, os.path.dirname(HERE))
import hedge, paper

DS = periods()
SC = {p: d.score(SUPER, 7) for p, d in DS.items()}


def hedge_live(a):
    """off：调仓日往后挪几天。C 段没有资金费率，只用强弱排名。"""
    p, off, new = (*a, False)[:3]
    d, fd, st, eq = DS[p], None, None, []
    fd, paper.BAR = d.F.reshape(d.S, d.ND, 6).sum(2), H4
    wk = lambda t: _week(t - off * D)
    hedge.week = wk
    for k in range(d.k0, d.k1 + 1):
        now, rows = d.t0 + k * D, None
        if st is None or st["week"] != wk(now):
            cl, fu = {}, {}
            for s in d.top.get(d.months[d.mon[k]], [])[:hedge.N]:
                i = d.ix[s]
                c = d.close[i, k - 99:k + 1]
                c = c[~np.isnan(c)]
                if len(c) >= 61 and not np.isnan(d.close[i, k]):
                    cl[s], fu[s] = list(c), float(fd[i, k - 7:k].sum())
            z = {s: SC[p][d.ix[s], k] for s in cl if SC[p][d.ix[s], k] == SC[p][d.ix[s], k]} if new else None
            if p == "C":
                fu = {s: -(z.get(s, 0) if new else hedge.strength(c)[0]) for s, c in cl.items()}
            rows = hedge.book(cl, fu, z)

        def bars(s, since):
            i, lo = d.ix[s], k * 6 - 1 if since is None else int((since - d.t0) // H4)
            return [dict(t=d.t0 + q * H4, o=d.O[i, q], c=d.C[i, q], done=True) for q in range(lo, k * 6) if not np.isnan(d.O[i, q])]
        fund = lambda s, since: [(d.t0 + q * H4, d.F[d.ix[s], q]) for q in range(int((since - d.t0) // H4) + 1, k * 6 + 1) if d.F[d.ix[s], q]]
        st, v = hedge.run(st, rows, now, bars, fund, 313.42)
        eq.append(v["equity"])
    e = np.array(eq)
    return e[1:] / e[:-1] - 1


_week = hedge.week


def show(name, f, n=24):
    out, X = [], {p: [f(p, i) for i in range(n)] for p in DS}
    for p in DS:
        m = np.median([stat(x) for x in X[p]], 0)
        out.append(f"{p} {m[0] * 100:+.0f}% / 回撤 {m[1] * 100:.0f}% / 夏普 {m[2]:.2f}")
    J = [np.concatenate([X[p][i] for p in DS]) for i in range(n)]
    y = np.median([np.expm1(np.log1p(x).mean() * 365.25) for x in J])
    print(f"{name:8s}", " | ".join(out), f"| 接起来：年化 {y * 100:.0f}%，回撤 {np.median([drawdown(x) for x in J]) * 100:.0f}%，夏普 {np.median([stat(x)[2] for x in J]):.2f}")


def half(a, b, step=30):
    n, e, out = min(len(a), len(b)), 1., [1.]
    for i in range(0, n, step):
        x = (np.cumprod(1 + a[i:min(n, i + step)]) + np.cumprod(1 + b[i:min(n, i + step)])) / 2
        out += list(e * x)
        e *= x[-1]
    v = np.array(out)
    return v[1:] / v[:-1] - 1


if __name__ == "__main__":
    w = sys.argv[1]
    F = {p: [five(d, s)["ret"] for s in range(1, 49)] for p, d in DS.items()} if w != "hedge" else None
    if w in ("hedge", "pair", "zone2"):
        with ProcessPoolExecutor() as ex:
            J = [(p, o) for p in DS for o in range(7)]
            G = dict(zip(J, ex.map(hedge_live, J)))
    if w in ("five", "pair"):
        show("五仓", lambda p, i: F[p][i], 48)
    if w in ("hedge", "pair"):
        show("对冲", lambda p, i: G[p, i], 7)
        for p in DS:
            print("  ", p, "7 种调仓日的夏普", [round(stat(G[p, o])[2], 2) for o in range(7)])
    if w == "zone2":
        with ProcessPoolExecutor() as ex:
            J = [(p, o, True) for p in DS for o in range(7)]
            N = dict(zip([j[:2] for j in J], ex.map(hedge_live, J)))
        both = lambda a, b: a[:len(b)] + b[:len(a)]
        show("新对冲", lambda p, i: N[p, i], 7)
        show("现在的对冲", lambda p, i: G[p, i], 7)
        for p in DS:
            print("  ", p, "7 种调仓日的夏普：新", [round(stat(N[p, o])[2], 2) for o in range(7)], "现在", [round(stat(G[p, o])[2], 2) for o in range(7)])
        show("五仓", lambda p, i: F[p][i], 48)
        show("合并账户", lambda p, i: both(F[p][i], G[p, i % 7]))
        show("合并(新对冲)", lambda p, i: both(F[p][i], N[p, i % 7]))
    if w == "pair":
        show("各一半", lambda p, i: half(F[p][i], G[p, i % 7]))
