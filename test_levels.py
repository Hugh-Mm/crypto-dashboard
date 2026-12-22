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


if __name__ == "__main__":
    unittest.main()
