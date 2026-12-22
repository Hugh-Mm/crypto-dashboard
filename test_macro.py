"""python3 test_macro.py：离线检查宏观板块的方向判断。"""
import unittest
import macro as M

HIKE = ("The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point. Economic activity is expanding "
        "at a strong pace. Inflation remains elevated. The Committee will deliver price stability.")
CUT = ("Job gains have slowed, and the unemployment rate has edged up. Downside risks to employment have risen. "
       "The Committee decided to lower the target range for the federal funds rate by 1/4 percentage point.")


def rates(**k):
    return {"moves": [], "y2": 4.0, "y2_bp20": 0, "effr": 4.0, "core_pce": {"date": "2026-10", "yoy": 2.3}, "cpi": None,
            "unrate": {"date": "2026-11", "value": 4.0, "chg3": 0.0}, **k}


def odds(h, k, c, path):
    return {"meetings": [{"date": "2027-01-27", "hike": h, "hold": k, "cut": c}], "path_bp": path}


class T(unittest.TestCase):
    def test_tone(self):
        self.assertEqual((M.tone(HIKE)["dir"], M.tone(CUT)["dir"], M.tone("Bank supervision and payments.")["dir"]), (-1, 1, 0))

    def test_fed_direction(self):
        hawk = M.fed_view(rates(y2_bp20=20, core_pce={"date": "x", "yoy": 3.3}), odds(84, 15, 1, 44), None)
        dove = M.fed_view(rates(y2_bp20=-20, core_pce={"date": "x", "yoy": 2.0}), odds(1, 19, 80, -40), None)
        self.assertEqual((hawk["verdict"], hawk["total"], dove["verdict"], dove["total"]), ("偏鹰", -4, "偏鸽", 4))
        self.assertEqual(M.fed_view(rates(), odds(10, 80, 10, 0), None)["total"], 0)

    def test_fed_missing_sources(self):
        self.assertEqual(M.fed_view(None, None, None)["n"], 0)
        self.assertEqual(M.fed_view(rates(y2=4.8), None, None)["items"]["path"], -1)   # 用 2 年期国债代替

    def test_crypto_view(self):
        g = lambda d, r: {"name": "黄金", "dir": d, "verdict": "", "corr_btc": r}
        v = lambda c: M.crypto_view({"commodities": {"gold": c}})["items"]["gold"]
        self.assertEqual([v(g(1, 0.5)), v(g(1, -0.5)), v(g(1, 0.1)), v(g(-1, 0.5)), v(g(1, None))], [1, -1, 0, -1, 0])
        self.assertEqual(M.crypto_view({})["n"], 0)
        s = {"parts": {"a": {"now": 95, "chg30d": -5}, "b": {"now": 100, "chg30d": 0}}, "total": 195}
        r = M.crypto_view({"stablecoins": s, "fear_greed": {"value": 12}, "coinbase_premium": {"BTC": {"premium_pct": -0.2}}})
        self.assertEqual(r["items"], {"stable": -1, "premium": -1, "fng": 1})

    def test_corr(self):
        a = {i: 100 + (i * 7) % 13 for i in range(70)}
        self.assertAlmostEqual(M.corr(a, a), 1)
        self.assertAlmostEqual(M.corr(a, {k: 1 / v for k, v in a.items()}), -1)
        self.assertIsNone(M.corr(a, {1: 2}))


if __name__ == "__main__":
    unittest.main()
