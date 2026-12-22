"""python3 test_superscore.py：检查超级评分的汇总和事后对照。"""
import unittest
import superscore as S

M1 = ["trend", "ma", "week", "rsi", "cvd", "oi", "funding", "ls", "whale"]
L1 = ["space", "power", "brk", "cost", "avwap"]


def coin(sym="A", v=1, price=100, drop=()):
    f = lambda ks: {k: v for k in ks if k not in drop}
    return {"sym": sym, "tier": "core", "price": price, "score": {"items": f(M1), "why": {}, "total": v * 9}, "levels": {"view": {"items": f(L1), "why": {}}}}


MK = {"macro_view": {"n": 9, "dir": 1, "total": 4, "verdict": "偏多", "items": {}}, "options": {"BTC": {"score": {"total": 5}}}, "cftc": {"BTC": {"score": {"total": 0}}}}


class T(unittest.TestCase):
    def test_shape(self):
        self.assertEqual([len(k) for _, _, k in S.GROUPS], [3, 2, 2, 2, 3])
        self.assertEqual(len({k for _, _, g in S.GROUPS for k in g}), 12)

    def test_total_and_extra(self):
        r = S.row(coin("BTC"), MK)
        self.assertEqual((r["total"], r["n"], r["verdict"], r["extra"]), (12, 12, "强偏多", {"期权": 5, "机构": 0}))   # 附加项不计分
        self.assertEqual(S.row(coin("X"), MK)["extra"], {})
        self.assertEqual(sorted(r["groups"].values()), [2, 2, 2, 3, 3])
        self.assertEqual(set(r["items"]) & {"cvd", "funding", "space"}, set())

    def test_missing(self):
        self.assertEqual(S.row(coin(drop=M1[:2]), MK)["verdict"], "强偏多")
        self.assertEqual(S.row(coin(drop=M1[:3]), MK)["verdict"], "数据不全")

    def test_thresholds(self):
        self.assertEqual([S.verdict(t) for t in (8, 7, 5, 4, -4, -5, -8)], ["强偏多", "偏多", "偏多", "中性", "中性", "偏空", "强偏空"])

    def test_split(self):
        c = coin(v=1)
        for k in ("trend", "ma", "week", "rsi"):
            c["score"]["items"][k] = -1
        c["levels"]["view"]["items"].update(space=-1)
        r = S.row(c, MK)
        self.assertEqual((r["bull"], r["bear"], r["total"], r["verdict"], r["lean"]), (8, 4, 4, "分歧", -1))
        self.assertEqual(set(S.PROOF), {k for _, _, g in S.GROUPS for k in g})

    def test_old_formula_dropped(self):
        _, log = S.build({"coins": [coin()], "market": MK}, [{"ts": 10**9 - 60, "r": {"A": [15, 9, 100]}}], now=10**9)
        self.assertEqual(len(log), 1)

    def test_evaluate(self):
        D = 86400
        log = [{"ts": 0, "r": {"A": [6, 3, 100], "B": [-6, -3, 100], "C": [0, 0, 100]}}, {"ts": 3 * D + 3600, "r": {"A": [0, 0, 110], "B": [0, 0, 95], "C": [0, 0, 100]}}]
        e = S.evaluate(log)
        self.assertEqual((e["3"]["n"], e["7"]["n"], e["3"]["super"]["hit"]), (3, 0, 100))
        self.assertAlmostEqual(e["3"]["super"]["bull_avg"], 10)
        self.assertGreater(e["3"]["super"]["corr"], 0.9)

    def test_log_grows(self):
        d = {"coins": [coin()], "market": MK}
        v, log = S.build(d, [], 1000)
        v, log = S.build(d, log, 2000)
        self.assertEqual((v["runs"], log[-1]["r"]["A"]), (2, [12, 9, 100]))


if __name__ == "__main__":
    unittest.main()
