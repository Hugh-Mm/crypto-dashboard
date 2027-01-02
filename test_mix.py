"""python3 test_mix.py：检查数王策略的三个测试账户：放大、分钱、两份互不影响、每一笔的原因。"""
import copy, datetime as dt, json, unittest
from unittest import mock
import mix as M, paper as P, trio as T

DAY, H8 = T.DAY, T.DAY // 3
NOW = int(dt.datetime(2027, 1, 4, 8, 5, tzinfo=dt.timezone.utc).timestamp() * 1000)
WHY = {"ma": "MA20 在 MA60 下方", "oi": "变化不明显", "funding": "中性", "ls": "散户偏多，反着看"}
quiet = lambda *a: None


class World:
    """px：现价。bar(s)：两次更新之间的那根 K 线（默认平着走）。score：组合评分（均线 + 多空比，其余为 0）。"""

    def __init__(self, **px):
        self.px, self.now, self.hl, self.score, self.goal, self.said = dict(px), NOW, {}, {}, {}, []
        self.st, self.atr = {k: None for k, *_ in M.ACCOUNTS}, 0.05

    def feed(self):
        now = self.now
        def bars(s, since):
            x, (h, l) = self.px[s], self.hl.get(s, (self.px[s], self.px[s]))
            t = now // P.BAR * P.BAR - P.BAR if since is None else since
            return [{"t": t, "o": x, "h": max(h, x), "l": min(l, x), "c": x, "done": since is not None}]
        return bars, lambda s, since: []

    def coins(self):
        return [{"sym": s, "tier": "core", "atr": x * self.atr, "total": self.score.get(s, 0), "n": 4, "rank": i + 1} for i, (s, x) in enumerate(self.px.items())]

    def c5(self, st):
        return P.run(st, self.coins(), self.now, *self.feed(), P.COMBO_ENTRY, P.COMBO_MIN, **P.OPTS[M.C5])

    def go(self, key, step=H8, look=None):
        _, _, _, m, share = next(a for a in M.ACCOUNTS if a[0] == key)
        scores = {s: {"items": {"ma": v // 2, "ls": v - v // 2, "oi": 0, "funding": 0}, "why": WHY} for s, v in self.score.items()}
        self.st[key], v = M.step(self.st[key], m, share, self.goal, self.now, *self.feed(), self.c5, scores, look, self.said.append)
        self.now += step
        return v


class Bigger(unittest.TestCase):
    def test_one_times_is_trio(self):
        """放大 1 倍时和数王策略分毫不差。"""
        a = b = None
        w = World(A=100.0, B=10.0)
        for g, x in (({"A": 0.2, "B": -0.1}, 100), ({"A": 0.2, "B": -0.1}, 90), ({"A": 0.05}, 120), ({}, 80), (None, 70)):
            w.px["A"] = float(x)
            a, u = T.run(a, g and dict(g), w.now, *w.feed())
            b, v = M.king(b, g, 1.0, w.now, *w.feed())
            w.now += H8
            self.assertEqual(a, b)
            self.assertEqual(u["equity"], v["equity"])

    def test_scaled(self):
        w = World(A=100.0, B=10.0)
        w.goal = {"A": 0.2, "B": -0.1}
        v = w.go("paper_king15")
        self.assertAlmostEqual({p["sym"]: p["w"] for p in v["positions"]}["A"], 0.3, 3)
        self.assertAlmostEqual({p["sym"]: p["w"] for p in v["positions"]}["B"], -0.15, 3)
        self.assertEqual((v["rules"]["cap"], v["rules"]["scale"]), (T.CAP * 1.5, 1.5))
        self.assertAlmostEqual(v["rules"]["loss"], 0.075)
        self.assertEqual(w.goal, {"A": 0.2, "B": -0.1})                      # 不改传进来的目标，别的账户还要用

    def test_loss_line_scales(self):
        w = World(A=100.0)
        w.goal = {"A": 0.2}
        w.go("paper_king15")
        w.px["A"] = 79.0                                                     # 亏约 6.3% 本金：1 倍账户的线是 5%，这里是 7.5%，不平
        w.goal = None
        self.assertEqual(len(w.go("paper_king15")["positions"]), 1)
        w.px["A"] = 74.0                                                     # 亏约 7.8%
        v = w.go("paper_king15")
        self.assertEqual((v["positions"], v["closed"][0]["why"]), ([], "兜底"))

    def test_no_goal(self):
        w = World(A=100.0)
        w.goal = {"A": 0.2}
        w.go("paper_king15")
        w.goal = None
        v = w.go("paper_king15")
        self.assertEqual(len(v["positions"]), 1)
        self.assertIn("没算全", v["warn"][0])
        self.assertFalse(v["fresh"])


class Split(unittest.TestCase):
    def test_money(self):
        w = World(A=100.0, B=10.0)
        w.goal, w.score = {"A": 0.2}, {"B": -3}
        v = w.go("paper_mix10")
        self.assertEqual([(round(x["start"]), k) for k, x in v["parts"].items()], [(18000, "king"), (2000, "c5")])
        k, c = (next(p for p in v["positions"] if p["sleeve"] == s) for s in ("king", "c5"))
        self.assertAlmostEqual(k["notional"], 0.2 * 18000, -1)               # 各按自己那份钱算
        self.assertAlmostEqual(c["risk"], 0.05 * 2000, 0)
        self.assertAlmostEqual(c["w"], -c["notional"] / v["parts"]["c5"]["equity"])
        self.assertAlmostEqual(v["equity"], sum(x["equity"] for x in v["parts"].values()))
        self.assertAlmostEqual(v["lev"], (k["notional"] + c["notional"]) / v["equity"])
        self.assertAlmostEqual(v["longs"] + v["shorts"], v["lev"])
        v = w.go("paper_mix20")
        self.assertEqual([round(x["start"]) for x in v["parts"].values()], [16000, 4000])

    def test_sleeves_are_independent(self):
        """两份各自和单独一个同样本金的账户一模一样。"""
        w = World(A=100.0, B=10.0, C=5.0)
        a, b = P.new_state(w.now, 16000.0), P.new_state(w.now, 4000.0)
        R = __import__("random").Random(3)
        for i in range(60):                                                  # 20 天，还没到重新分钱
            w.goal = {"A": R.uniform(-.2, .2), "B": R.uniform(-.2, .2)}
            w.score = {s: R.choice((-3, -2, -1, 0, 1, 2, 3)) for s in "ABC"}
            for s in "ABC":
                w.px[s] *= 1 + R.gauss(0, .04)
                w.hl[s] = (w.px[s] * (1 + abs(R.gauss(0, .05))), w.px[s] * (1 - abs(R.gauss(0, .05))))
            a, _ = T.run(a, dict(w.goal), w.now, *w.feed())
            b, _ = w.c5(b)
            v = w.go("paper_mix20")
            self.assertAlmostEqual(v["parts"]["king"]["equity"], P._equity(a), 6)
            self.assertAlmostEqual(v["parts"]["c5"]["equity"], P._equity(b), 6)
        self.assertEqual(v["n_closed"], len(a["closed"]) + len(b["closed"]))
        self.assertGreater(len(b["closed"]), 10)
        self.assertEqual(w.st["paper_mix20"]["cuts"], [])
        self.assertEqual(w.said, [])

    def test_resplit(self):
        w = World(A=100.0, B=10.0)
        w.goal, w.score = {"A": 0.2}, {"B": 3}
        w.go("paper_mix10", step=29 * DAY)
        w.px["B"] = 10.9                                                     # 组合加码那份赚了
        v = w.go("paper_mix10", step=DAY)
        self.assertEqual(w.st["paper_mix10"]["cuts"], [])                    # 第 29 天还不分
        before, qty = v["equity"], {p["sym"]: p["notional"] for p in v["positions"]}
        v = w.go("paper_mix10")
        cut = w.st["paper_mix10"]["cuts"]
        self.assertEqual(len(cut), 1)
        self.assertLess(cut[0]["move"], 0)                                   # 组合加码分给数王
        self.assertAlmostEqual(v["equity"], before, 6)                       # 总额不变
        self.assertAlmostEqual(sum(P._equity(w.st["paper_mix10"][k]) for k in ("king", "c5")), before, 6)      # 存下来的两份也对得上
        self.assertAlmostEqual(v["parts"]["c5"]["equity"], v["equity"] * 0.1, 6)
        self.assertEqual({p["sym"]: p["notional"] for p in v["positions"]}, qty)      # 仓位没动
        self.assertGreater(v["parts"]["c5"]["pnl"], 0)                       # 挪走的钱不算亏
        self.assertAlmostEqual(sum(x["pnl"] for x in v["parts"].values()), v["pnl"], 6)
        w.go("paper_mix10", step=29 * DAY)
        self.assertEqual(len(w.st["paper_mix10"]["cuts"]), 1)                # 从上次分钱重新数 30 天
        self.assertEqual(v["next"], "2027-03-05")
        w.now = NOW + 60 * DAY
        w.px["B"] = 8.0
        v = w.go("paper_mix10")
        self.assertGreater(w.st["paper_mix10"]["cuts"][1]["move"], 0)        # 亏了就从数王那份补
        self.assertAlmostEqual(v["parts"]["c5"]["equity"], v["equity"] * 0.1, 6)

    def test_wiped_out_sleeve(self):
        """组合加码那份亏光也不会出错，不再开仓，数王那份照常；到日子再重新分。"""
        w = World(A=100.0, B=10.0)
        w.goal = {"A": 0.1}
        w.go("paper_mix10")
        w.st["paper_mix10"]["c5"]["balance"] = -50.0
        w.score = {"B": 3}
        v = w.go("paper_mix10")
        self.assertEqual([p["sleeve"] for p in v["positions"]], ["king"])
        w.now = NOW + 30 * DAY
        v = w.go("paper_mix10")
        self.assertAlmostEqual(v["parts"]["c5"]["equity"], v["equity"] * 0.1, 6)

    def test_drawdown_and_curve(self):
        w = World(A=100.0)
        w.goal = {"A": 0.2}
        w.go("paper_mix10")
        w.px["A"] = 90.0
        v = w.go("paper_mix10")
        self.assertEqual(len(v["curve"]), 2)
        self.assertAlmostEqual(v["max_dd"], (1 - v["equity"] / 20000) * 100, 6)
        w.px["A"] = 130.0
        top = w.go("paper_mix10")["equity"]
        w.px["A"] = 100.0
        v = w.go("paper_mix10")
        self.assertAlmostEqual(v["max_dd"], (1 - v["equity"] / top) * 100, 6)      # 从最高点算
        self.assertEqual(w.st["paper_mix10"]["king"]["curve"], [])

    def test_saves_and_loads(self):
        w = World(A=100.0, B=10.0)
        w.goal, w.score = {"A": 0.2}, {"B": -2}
        w.go("paper_mix10")
        w.st["paper_mix10"] = json.loads(json.dumps(w.st["paper_mix10"], ensure_ascii=False))
        w.score = {"B": 0}
        self.assertEqual(w.go("paper_mix10")["n_closed"], 1)


class Reasons(unittest.TestCase):
    def notes(self, w, **kw):
        v = w.go("paper_mix10", **kw)
        return v, [n for x in v["closed"] + v["positions"] if x["sleeve"] == "c5" for n in x["notes"]]

    def test_open_and_score_exit(self):
        w = World(B=10.0)
        w.score = {"B": -2}
        _, n = self.notes(w)
        self.assertEqual((n[0]["act"], len(n[0]["list"])), ("开空", 4))
        for t in ("组合评分 −2", "到了 −2 的开仓线", "止损放在 2 倍日线 ATR 外的 11.00", "约亏 $100.00（这份钱的 5.0%）", "到 8.00 先平一半"):
            self.assertIn(t, n[0]["head"])
        self.assertTrue(n[0]["list"][0].startswith("均线 −1：MA20 在 MA60 下方。"), n[0]["list"])
        w.score = {"B": 0}
        v, n = self.notes(w)
        self.assertEqual([x["act"] for x in n], ["开空", "平空"])
        self.assertIn("组合评分从开仓时的 −2 变成 0", n[1]["head"])
        self.assertTrue(n[1]["list"][0].startswith("均线 −1 → 0："), n[1]["list"])
        self.assertEqual(v["closed"][0]["why"], "分数退出")

    def test_stop(self):
        w = World(B=10.0)
        w.score = {"B": 2}
        self.notes(w)
        w.px["B"], w.hl["B"] = 9.2, (10.0, 8.5)
        _, n = self.notes(w)
        self.assertIn("碰到止损，全部平掉", n[1]["head"])
        self.assertIn("亏", n[1]["head"])
        self.assertIn("，是止损金额的 1.01 倍。", n[1]["head"])
        self.assertEqual(n[1]["list"], [])

    def test_half_then_breakeven(self):
        w = World(B=10.0)
        w.score = {"B": 2}
        self.notes(w)
        w.px["B"], w.hl["B"] = 12.0, (12.1, 10.5)
        v, n = self.notes(w)
        self.assertEqual([x["act"] for x in n], ["开多", "平一半"])
        v, n = self.notes(w)
        self.assertEqual(len(n), 2)                                          # 只写一次
        w.px["B"], w.hl["B"] = 9.9, (11.0, 9.8)
        v, n = self.notes(w)
        self.assertEqual([x["act"] for x in n], ["开多", "平一半", "平多"])
        self.assertIn("剩下的回到保本价", n[2]["head"])
        self.assertTrue(v["closed"][0]["tp1"])

    def test_half_and_exit_between_updates(self):
        w = World(B=10.0)
        w.score = {"B": 2}
        self.notes(w)
        w.px["B"], w.hl["B"], w.score = 12.0, (12.1, 10.5), {"B": 0}         # 同一次更新里先到 2R，又因为分数回到 0 平掉
        _, n = self.notes(w)
        self.assertIn("先赚到 2R 平了一半", n[1]["head"])

    def test_wild_coin(self):
        """波动特别大的币做空：2R 的价格低于 0，说明照样写得出来，别的币也不受影响。"""
        w = World(B=10.0, C=3.0)
        w.atr, w.score = 0.3, {"B": -2, "C": 2}
        v, n = self.notes(w)
        self.assertEqual((len(n), w.said), (2, []))
        self.assertIn("碰不到，不会先平一半", next(p for p in v["positions"] if p["sym"] == "B")["notes"][0]["head"])
        self.assertIn("到 6.60 先平一半", next(p for p in v["positions"] if p["sym"] == "C")["notes"][0]["head"])

    def test_sleeve_wording(self):
        w = World(A=100.0)
        w.goal = {"A": 0.2}
        st = P.new_state(w.now)
        look = ({"syms": ["A"], "vol": {}, "books": {"2027-01-04": {"A": 0.25}}}, {"OKX": {}}, st)
        v = w.go("paper_mix10", look=look)
        n = v["positions"][0]["notes"][0]
        self.assertIn("这份钱", n["head"])
        self.assertNotIn("本金", json.dumps([v["positions"], v["log"]], ensure_ascii=False))
        v = w.go("paper_king15", look=look)
        self.assertIn("这个账户再乘 1.5 倍，所以开多到本金的 30.0%", v["positions"][0]["notes"][0]["head"])
        self.assertEqual(w.said, [])

    def test_broken_reasons_never_hurt(self):
        a, b = World(A=100.0, B=10.0), World(A=100.0, B=10.0)
        for w in (a, b):
            w.goal, w.score = {"A": 0.2}, {"B": -2}
        x = a.go("paper_mix10")
        with mock.patch.object(M, "tell", mock.Mock(side_effect=KeyError("x"))), mock.patch.object(M.why, "attach", mock.Mock(side_effect=KeyError("y"))):
            y = b.go("paper_mix10", look=(1, 2, 3))
        self.assertEqual((x["equity"], len(x["positions"])), (y["equity"], len(y["positions"])))
        self.assertEqual(len(b.said), 2)

    def test_old_details_are_dropped(self):
        w = World(B=10.0)
        with mock.patch.object(M, "KEEP", 3):
            for i in range(14):
                w.score = {"B": 2 if i % 2 == 0 else 0}
                w.go("paper_mix10")
        self.assertEqual(["notes" in c for c in w.st["paper_mix10"]["c5"]["closed"]], [False] * 4 + [True] * 3)


class Config(unittest.TestCase):
    def test_accounts(self):
        self.assertEqual([(a[3], a[4]) for a in M.ACCOUNTS], [(1.5, 0.0), (1.0, 0.1), (1.0, 0.2)])
        self.assertFalse({a[0] for a in M.ACCOUNTS} & {a[0] for a in P.ACCOUNTS} | {a[1] for a in M.ACCOUNTS} & {a[1] for a in P.ACCOUNTS})
        self.assertEqual(M.EVERY, 30)

    def test_on_page(self):
        with open("dashboard.html") as f:
            html = f.read()
        for k, *_ in M.ACCOUNTS:
            self.assertIn(f"k: '{k}'", html)


if __name__ == "__main__":
    unittest.main()
