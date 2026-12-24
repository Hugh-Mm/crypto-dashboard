"""python3 test_hedge.py：检查对冲策略的名单、打分、调仓和记账。"""
import datetime as dt, math, unittest
import hedge as H, paper as P

DAY = 86_400_000
MON = int(dt.datetime(2027, 1, 4, 0, 5, tzinfo=dt.timezone.utc).timestamp() * 1000)     # 周一 00:05
SYMS = [f"C{i}" for i in range(8)]


def closes(g, n=70):
    """每天涨跌 g% ± 1%，g 越大越强。"""
    c = [100.0]
    for i in range(n):
        c.append(c[-1] * (1 + g / 100 + (0.01 if i % 2 else -0.01)))
    return c


class T(unittest.TestCase):
    def rows(self, fund=None):
        return H.book({s: closes(i - 3.5) for i, s in enumerate(SYMS)}, fund or {s: 0.001 * -i for i, s in enumerate(SYMS)})

    def feed(self, px, funding=()):
        gb = lambda s, since: [{"t": MON - P.BAR if since is None else since, "o": px[s], "h": px[s], "l": px[s], "c": px[s], "done": True}]
        return gb, lambda s, since: [f for f in funding if f[0] > since]

    def audit(self, st, v):
        self.assertAlmostEqual(v["equity"], v["start_equity"] + v["realized"] + v["open_net"], 6)

    def test_week(self):
        self.assertEqual([H.week(MON - 6 * 60_000), H.week(MON), H.week(MON + 6 * DAY)], ["2026-W53", "2027-W01", "2027-W01"])

    def test_universe(self):
        v = {f"X{i}": [float(i)] * 90 for i in range(20)}
        v["NEW"] = [1e9] * 74                                             # 只有 74 天数据
        v["SPIKE"] = [0.5] * 80 + [1e9] * 10                              # 只热了几天，中位数很低
        self.assertEqual(H.universe(v), [f"X{i}" for i in range(19, 4, -1)])

    def test_strength(self):
        z, v = H.strength(closes(1))
        self.assertAlmostEqual(v, 0.01, 3)
        self.assertGreater(z, 0)
        self.assertEqual(H.strength(closes(1, 20)), (None, None))

    def test_rank_and_book(self):
        self.assertEqual(H._rank({"a": 3, "b": 1, "c": 2}), {"a": 1.0, "b": -1.0, "c": 0.0})
        self.assertEqual(H._rank({"a": 5, "b": 5, "c": 5, "d": 9, "e": 1}), {"a": 0.0, "b": 0.0, "c": 0.0, "d": 1.0, "e": -1.0})    # 并列取平均
        r = self.rows()
        self.assertEqual([(x["sym"], x["side"]) for x in r], [("C7", 1), ("C6", 1), ("C5", 1), ("C4", 0), ("C3", 0), ("C2", -1), ("C1", -1), ("C0", -1)])
        self.assertEqual((r[0]["score"], r[-1]["score"]), (2.0, -2.0))
        high = self.rows({s: 0.001 * i for i, s in enumerate(SYMS)})      # 越强的费率越高，两项抵消
        self.assertTrue(all(abs(x["score"]) < 1e-9 for x in high))
        self.assertIsNone(H.book({s: closes(1) for s in SYMS[:5]}, {s: 0 for s in SYMS}))

    def test_targets_balanced(self):
        t = H.targets(self.rows())
        self.assertAlmostEqual(sum(w for d, w in t.values() if d > 0), 0.5)
        self.assertAlmostEqual(sum(w for d, w in t.values() if d < 0), 0.5)

    def test_open_then_hold_then_rebalance(self):
        px = {s: 100.0 for s in SYMS}
        st, v = H.run(None, self.rows(), MON, *self.feed(px), start=1000)
        self.audit(st, v)
        self.assertEqual(sorted((p["sym"], p["dir"]) for p in v["positions"]), [("C0", -1), ("C1", -1), ("C2", -1), ("C5", 1), ("C6", 1), ("C7", 1)])
        self.assertAlmostEqual(v["gross"], 1000, 6)
        self.assertAlmostEqual(v["equity"], 1000 - 1000 * P.COST, 6)
        st, v = H.run(st, None, MON + 3 * DAY, *self.feed({s: 200.0 for s in SYMS}), start=1000)   # 全部翻倍：多空抵消；周中不调仓
        self.audit(st, v)
        self.assertAlmostEqual(v["equity"], 1000 - 1000 * P.COST, 6)
        self.assertEqual((len(st["log"]), v["warn"]), (6, []))
        flip = H.book({s: closes(3.5 - i) for i, s in enumerate(SYMS)}, {s: 0.001 * i for i, s in enumerate(SYMS)})     # 强弱反过来
        st, v = H.run(st, flip, MON + 7 * DAY, *self.feed({s: 200.0 for s in SYMS}), start=1000)
        self.audit(st, v)
        self.assertEqual({p["sym"]: p["dir"] for p in v["positions"]}, {"C0": 1, "C1": 1, "C2": 1, "C5": -1, "C6": -1, "C7": -1})
        self.assertEqual(v["n_closed"], 6)
        self.assertAlmostEqual(v["gross"], v["equity"] + sum(p["fees"] for p in st["positions"].values()), 4)

    def test_resize_only_when_far_off(self):
        px = {s: 100.0 for s in SYMS}
        st, _ = H.run(None, self.rows(), MON, *self.feed(px), start=1000)
        q = st["positions"]["C7"]["qty"]
        px["C7"] = 110.0
        st, v = H.run(st, self.rows(), MON + 7 * DAY, *self.feed(px), start=1000)
        self.assertEqual((st["positions"]["C7"]["qty"], len(st["log"])), (q, 6))              # 只偏了约一成，不动
        px["C7"] = 250.0
        st, v = H.run(st, self.rows(), MON + 14 * DAY, *self.feed(px), start=1000)
        self.audit(st, v)
        self.assertLess(st["positions"]["C7"]["qty"], q)
        self.assertIn(("C7", "减仓"), [(l["sym"], l["act"]) for l in st["log"]])

    def test_missing_data_keeps_positions(self):
        st, _ = H.run(None, self.rows(), MON, *self.feed({s: 100.0 for s in SYMS}), start=1000)
        st, v = H.run(st, None, MON + 7 * DAY, *self.feed({s: 100.0 for s in SYMS}), start=1000)
        self.assertEqual((len(v["positions"]), st["week"]), (6, H.week(MON)))
        self.assertIn("下次更新再试", v["warn"][0])

    def test_missing_price_waits(self):
        """要调入的币没价格：整个调仓留到下次，不会只开一边。"""
        def go(st, now, bad=()):
            gb, gf = self.feed({s: 100.0 for s in SYMS if s not in bad})
            return H.run(st, self.rows(), now, gb, gf, start=1000)
        st, v = go(None, MON, ["C7"])
        self.assertEqual((len(v["positions"]), st.get("week")), (0, None))
        self.assertTrue(any("留到下次" in w for w in v["warn"]))
        st, v = go(st, MON + 8 * 3_600_000)                               # 8 小时后取到了
        self.assertEqual((len(v["positions"]), st["week"]), (6, H.week(MON)))
        self.assertTrue(H.enough(range(12), range(15)) and not H.enough(range(11), range(15)))

    def test_funding(self):
        st, _ = H.run(None, self.rows(), MON, *self.feed({s: 100.0 for s in SYMS}), start=1000)
        a = st["balance"]
        n = {s: p["qty"] * 100 for s, p in st["positions"].items()}
        st, v = H.run(st, None, MON + DAY, *self.feed({s: 100.0 for s in SYMS}, [(MON + 8 * 3_600_000, 0.001)]), start=1000)
        self.audit(st, v)
        self.assertAlmostEqual(st["balance"] - a, -0.001 * sum(n[s] * (1 if i > 4 else -1) for i, s in enumerate(SYMS) if s in n), 8)   # 多头付、空头收

    def test_pair(self):
        c = lambda v: {"curve": [{"t": f"2027-01-04 0{i}:05", "equity": x} for i, x in enumerate(v)]}
        x = H.race(five=c([100, 80, 100]), hedge=c([50, 60, 50]))
        self.assertEqual((x["runs"], round(x["five"]["dd"], 6), round(x["half"]["ret"], 6), round(x["half"]["dd"], 6)), (3, 20, 0, 0))
        self.assertIsNone(H.race(five=None, hedge=c([1])))

    def test_book_with_other_score(self):
        """新对冲：第一项换成别的分数；没有分数的币不参与。"""
        cl, z = {s: closes(i - 3.5) for i, s in enumerate(SYMS)}, {s: 0 for s in SYMS}
        r = H.book(cl, z, {s: -i for i, s in enumerate(SYMS)})
        self.assertEqual([x["sym"] for x in r], SYMS)
        self.assertEqual(len(H.book(cl, z, {s: 1 for s in SYMS[:6]})), 6)
        self.assertIsNone(H.book(cl, z, {s: 1 for s in SYMS[:5]}))

    def test_both(self):
        """合并账户：两套都按合并后的权益开仓，盈亏相加，各自的余额不会串。"""
        import test_paper as TP
        px, base = {s: 100.0 for s in SYMS}, P.START_EQUITY
        cs = [{**TP.coin("C0", -6, n=15), "rank": 1}, {**TP.coin("BTC", 0, n=15), "rank": 2, "trend": -1}]
        def go(st, now, rows, px):
            gb, gf = self.feed(px)
            f = lambda x: P.run(x, cs, now, lambda s, t: gb(s, t) if s in px else TP.bars(now, (), 100.0), gf, 5, 10, **P.OPTS["paper_five"])
            return H.run_both(st, now, f, lambda x: H.run(x, rows, now, gb, gf))
        st, v = go(None, MON, self.rows(), px)
        self.assertEqual((len(v["positions"]), sum(p["sym"] == "C0" for p in v["positions"])), (7, 2))      # 同一个币两边都有，分开记
        self.audit(st, v)
        px = {s: 100.0 * (1.2 if i > 4 else 0.8 if i < 3 else 1) for i, s in enumerate(SYMS)}              # 对冲大赚
        st, v = go(st, MON + 3 * DAY, None, px)
        self.audit(st, v)
        self.assertAlmostEqual(v["equity"], base + sum(v["parts"].values()), 6)
        self.assertGreater(v["parts"]["hedge"], 0.15 * base)
        cs.append({**TP.coin("NEW", -6, n=15), "rank": 3})
        st, v = go(st, MON + 4 * DAY, None, px)
        self.audit(st, v)
        self.assertAlmostEqual(next(p["risk"] for p in v["positions"] if p["sym"] == "NEW") / v["equity"], 0.015, 4)   # 新仓按合并后的权益算


if __name__ == "__main__":
    unittest.main()
