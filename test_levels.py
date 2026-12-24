"""python3 test_levels.py：检查支撑压力方向分。"""
import datetime as dt, unittest
import levels as L

DAY = 86_400_000
T0 = int(dt.datetime(2026, 12, 18, tzinfo=dt.timezone.utc).timestamp() * 1000)


def d1(closes):
    return [{"t": T0 + i * DAY, "o": c, "h": c, "l": c, "c": c} for i, c in enumerate(closes)]


def z(lo, hi, strength=2.0, label="中"):
    return {"lo": lo, "hi": hi, "strength": strength, "label": label}


def lv(price, S=(), R=(), oi=None, av=None):
    return {"price": price, "atr1d": 10.0, "support": list(S), "resistance": list(R), "footprint": {"oi": oi, "avwap": av or {}}}


def run(x, bars=None, log=None):
    return L.view(x, bars or d1([100] * 5), log or {}, "BTC")


class T(unittest.TestCase):
    def test_space_and_power(self):
        r = run(lv(100, [z(95, 98, 6)], [z(110, 112, 2)]))
        self.assertEqual((r["items"]["space"], r["items"]["power"], r["verdict"]), (1, 1, "偏多"))
        r = run(lv(100, [z(85, 90, 2)], [z(101, 103, 6)]))
        self.assertEqual((r["items"]["space"], r["items"]["power"], r["verdict"]), (-1, -1, "偏空"))
        r = run(lv(100, [z(90, 95)], [z(105, 110)]))
        self.assertEqual((r["items"]["space"], r["items"]["power"], r["verdict"]), (0, 0, "中性"))

    def test_one_side_missing(self):
        self.assertEqual(run(lv(100, [z(90, 95)]))["items"]["space"], 1)
        self.assertEqual(run(lv(100, [], [z(105, 110)]))["items"]["space"], -1)

    def test_breakout(self):
        log = {"2026-12-19": {"BTC": [{"side": "resistance", "lo": 104, "hi": 106, "label": "强"}, {"side": "support", "lo": 94, "hi": 96, "label": "弱"}]}}
        f = lambda closes, price: run(lv(price), d1(closes), log)["items"]["brk"]
        self.assertEqual(f([100, 100, 108, 109, 109], 109), 1)      # 12-20 收盘站上 12-19 的压力
        self.assertEqual(f([100, 100, 108, 103, 103], 103), 0)      # 又跌回来
        self.assertEqual(f([100, 100, 105, 105, 105], 105), 0)      # 只进到区内
        self.assertEqual(f([100, 100, 92, 92, 92], 92), 0)          # 弱区不算
        self.assertEqual(f([100, 100, 100, 100, 120], 120), 0)      # 今天还没收盘

    def test_cost(self):
        f = lambda p, a, b: run(lv(p, oi={"long": {"lo": a, "hi": a + 1}, "short": {"lo": b, "hi": b + 1}}))["items"]["cost"]
        self.assertEqual([f(100, 90, 95), f(100, 105, 110), f(100, 90, 110), f(100, 105, 95)], [1, -1, 0, 0])

    def test_avwap(self):
        f = lambda p: run(lv(p, av={"from_high": 110, "from_low": 90}))["items"]["avwap"]
        self.assertEqual([f(120), f(100), f(80)], [1, 0, -1])


class Fill(unittest.TestCase):
    def test_fill_log(self):
        import math
        D, H4, t0 = 86_400_000, 14_400_000, 1_797_897_600_000        # 2026-12-22 0 点
        bar = lambda t, p: {"t": t, "o": p, "h": p * 1.01, "l": p * 0.99, "c": p, "v": 10.0, "qv": 10.0 * p, "tbq": 5.0 * p}
        px = lambda t: 100 + 8 * math.sin(t / D / 5)
        d1, h4 = [bar(t0 - i * D, px(t0 - i * D)) for i in range(150, -1, -1)], [bar(t0 - i * H4, px(t0 - i * H4)) for i in range(360, -1, -1)]
        old = {"2026-12-20": {"ETH": [{"side": "support", "lo": 1, "hi": 2, "label": "强"}]}}
        new = L.fill_log(old, "BTC", d1, h4)
        self.assertEqual(sorted(k for k in new if "BTC" in new[k]), ["2026-12-18", "2026-12-19", "2026-12-20"])
        self.assertTrue(new["2026-12-20"]["BTC"] and new["2026-12-20"]["ETH"])
        self.assertNotIn("BTC", old["2026-12-20"])                    # 不改传入的记录
        kept = {"2026-12-20": {"BTC": [{"side": "support", "lo": 1, "hi": 2, "label": "强"}]}}
        self.assertEqual(L.fill_log(kept, "BTC", d1, h4)["2026-12-20"]["BTC"], new["2026-12-20"]["BTC"])       # 有记录也重算：记录会被当天后来的更新覆盖，和回测口径不同
        self.assertEqual(L.fill_log(kept, "BTC", d1[-20:], h4)["2026-12-20"], kept["2026-12-20"])  # K 线不够时才用记录
        fut = [dict(b) for b in d1]
        for b in fut[-2:]:
            b["c"] = b["h"] = 999
        self.assertEqual(L.fill_log({}, "BTC", fut, h4)["2026-12-19"], new["2026-12-19"])          # 不会用到之后的价格
        self.assertEqual(L.fill_log({}, "BTC", None, None), {})


if __name__ == "__main__":
    unittest.main()
