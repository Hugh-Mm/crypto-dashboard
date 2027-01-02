"""python3 test_why.py：检查数王策略的开平仓原因：写得对不对、有没有漏写，以及写原因不会改变任何交易。"""
import copy, datetime as dt, json, unittest
from unittest import mock

import hedge, paper as P, trio as T, why as W
from test_trio import DAY, H4, HI, NOW, SYMS, closes, feed

H8 = 8 * 3_600_000
UP = [1 + i / 400 for i in range(400)]                                      # 多空比一路走高，处在最高位


class World:
    """一个能往前走的小世界：价格、三个来源的目标都可以随时改。"""

    def __init__(self, n=30):
        self.t, self.px, self.st, self.data = NOW, {s: 100.0 for s in SYMS}, None, None
        self.five, self.ls = P.new_state(NOW, 1000.0), {"OKX": {s: {"i": HI - 399, "v": [1.0] * 400} for s in SYMS[:20]}}
        self.spread, self.bad = {}, ()
        self.view = self.old = None

    def hold(self, **w):
        """五仓策略的持仓，占它权益的比例。"""
        self.five["positions"] = {s: {"dir": 1 if x > 0 else -1, "qty": abs(x) * 10, "last": 100.0, "entry": 100.0, "opened": P.iso(NOW - 2 * DAY), "score": 7 if x > 0 else -7} for s, x in w.items()}

    def go(self, hours=8, fail=False):
        self.t += hours * 3_600_000 if self.st else 0
        for b in self.ls["OKX"].values():
            b["i"] = self.t // H4 - 400
        day = P.iso(self.t)[:10]
        data = {"month": day[:7], "syms": SYMS, "day": day, "books": {day: dict(self.spread)}, "vol": {s: 0.05 for s in SYMS}, "facts": {"day": day, "v": {}}}
        if fail:
            data = {"syms": SYMS}
        with mock.patch.object(T, "universe", lambda okx, syms, cached, now: {"month": day[:7], "syms": SYMS}), mock.patch.object(T, "refresh", lambda *a: None), mock.patch.object(T, "daily", mock.Mock(side_effect=TimeoutError)):
            self.old = copy.deepcopy(self.st)
            self.st, self.view, self.data = W.step(self.st, self.five, data, self.ls, None, lambda: SYMS, self.t, *feed(self.px, bad=self.bad), log=self.err)
        return self.view

    def err(self, m):
        if "说明" in m:
            raise AssertionError(m)

    def last(self, s):
        """这个币最新的一条说明，以及它所在的平仓记录（还拿着时为 None）。"""
        if s in self.st["positions"]:
            return self.st["positions"][s]["notes"][-1], None
        c = [c for c in self.st["closed"] if c["sym"] == s][-1]
        return c["notes"][-1], c


class Words(unittest.TestCase):
    def test_open(self):
        w = World(); w.hold(C0=-0.3); w.spread = {"C0": -0.1, "C5": 0.15}; w.ls["OKX"]["C0"]["v"] = UP
        v = w.go()
        n, _ = w.last("C0")
        self.assertEqual((n["act"], n["from"], n["to"]), ("开空", 0.0, -0.2))
        total = W.sg(sum(v["parts"]["C0"].values()))
        self.assertIn(f"三部分合计 {total}，在 2 个有信号的币里排第 1，超过单个币 20% 的上限，所以开空到本金的 20.0%。", n["head"])
        self.assertEqual([x.split("：")[0] for x in n["list"]], ["趋势 −14.1%", f"逆散户 {W.sg(v['parts']['C0']['crowd'])}", "强弱差 −6.6%"])
        self.assertIn("开的空单还拿着，它的超级分现在是 −7", n["list"][0])
        self.assertIn("OKX 100（现在 2.00）；散户明显偏多，反着做空", n["list"][1])
        self.assertIn("最近 1 天有 1 天排进最弱的 3 个", n["list"][2])
        n, _ = w.last("C5")
        self.assertEqual(n["act"], "开多")
        self.assertIn("五仓策略没有这个币的仓位", n["list"][0])
        o = {o["sym"]: o for o in v["orders"]}
        self.assertTrue(o["C0"]["why"].startswith(f"合计 {total}（趋势 −14.1%、"), o["C0"]["why"])      # 每日单子上的短原因
        self.assertTrue(all("排第" in l["note"] for l in w.st["log"]))                                     # 操作记录也带上

    def test_scaled_when_more_than_top(self):
        w = World(); w.spread = {f"C{i}": 0.05 + i / 1000 for i in range(14)}
        v = w.go()
        n, _ = w.last("C13")
        self.assertRegex(n["head"], r"在 14 个有信号的币里排第 1。只做最大的 10 个，后面那些的份额分给它们，放大 1\.3\d 倍是")
        row = {r["sym"]: r["state"] for r in v["signals"]}
        self.assertEqual(row["C0"], "排第 14，只做前 10")
        self.assertIn("这次开多到", row["C13"])

    def test_add_and_reduce_name_the_source(self):
        small = {f"C{i}": 0.03 for i in range(2, 9)}                         # 一些小目标，让“要动的门槛”低一点
        w = World(); w.hold(C0=-0.1); w.spread = {"C0": -0.1, "C1": 0.15, **small}
        w.go()
        w.hold(C0=-0.25); w.go()
        n, _ = w.last("C0")
        self.assertEqual(n["act"], "加空")
        self.assertIn("信号变强，目标从 11.3% 升到 18.4%", n["head"])
        self.assertIn("主要是趋势 −4.7% → −11.8%", n["head"])
        self.assertTrue(n["list"][0].startswith("趋势 −4.7% → −11.8%："))
        w.spread["C0"] = -0.01; w.go()
        n, _ = w.last("C0")
        self.assertEqual(n["act"], "减空")
        self.assertIn("信号变弱，目标从 18.4% 降到 12.4%", n["head"])
        self.assertIn("主要是强弱差 −6.6% → −0.7%", n["head"])
        self.assertRegex(n["head"], r"减掉的部分亏 \$\d")
        self.assertEqual([x["act"] for x in w.st["positions"]["C0"]["notes"]], ["开空", "加空", "减空"])      # 每次都留着

    def test_drift(self):
        w = World(); w.spread = {"C0": 0.15, "C1": -0.15}
        w.go()
        w.px["C0"] = 190.0
        w.go()
        n, _ = w.last("C0")
        self.assertEqual(n["act"], "减多")
        self.assertIn("目标变化不大（9.9% → 9.9%），是涨跌让实际占比涨到了", n["head"])
        self.assertEqual(w.view["orders"][0]["why"], "涨跌让占比偏离目标，调回来")

    def test_close_reversed(self):
        w = World(); w.spread = {**{f"C{i}": 0.1 for i in range(2, 12)}, "C0": 0.15}
        w.go()
        w.px["C0"] = 110.0; w.spread["C0"] = -0.02
        v = w.go()
        n, c = w.last("C0")
        self.assertEqual((c["why"], n["act"], n["to"]), ("信号反过来", "平多", 0.0))
        self.assertIn("信号反过来了：开仓时三部分合计 +9.9%，现在 −1.3%，但排第 11，没进前 10，所以只平不反手。主要是强弱差 +9.9% → −1.3%。", n["head"])
        self.assertRegex(n["head"], r"拿了 0\.3 天，均价 100\.00 → 110\.00（价格 \+10\.0%），扣掉手续费和资金费后赚 \$[\d,.]+，是开仓时本金的 [\d.]+%。$")
        self.assertEqual([x["act"] for x in c["notes"]], ["开多", "平多"])
        self.assertIs(next(x for x in v["closed"] if x["id"] == c["id"]), c)                                 # 页面拿到的就是同一条

    def test_close_weaker_and_pushed_out(self):
        w = World(); w.spread = {**{f"C{i}": 0.1 for i in range(2, 11)}, "C0": 0.15}
        w.go()
        w.spread.update(C0=0.09, C20=0.12)
        w.go()
        n, c = w.last("C0")
        self.assertEqual(c["why"], "被挤出前 10")
        self.assertIn("现在还有 +5.9%，但排第 11，第 10 名是 6.6%", n["head"])
        w.spread["C2"] = 0.01
        w.go()
        n, c = w.last("C2")
        self.assertEqual(c["why"], "信号变弱")
        self.assertIn("信号变弱了：开仓时三部分合计 +6.6%，现在只有 +0.7%，排第", n["head"])

    def test_close_when_signal_is_gone(self):
        w = World(); w.hold(C25=-0.2); w.spread = {"C1": 0.15}
        w.go()
        w.five["positions"] = {}; w.five["closed"] = [{"sym": "C25", "dir": -1, "closed": P.iso(w.t + H8), "why": "分数退出"}]
        w.go()
        n, c = w.last("C25")
        self.assertEqual(c["why"], "信号变弱")
        self.assertIn("现在只有 0，已经没有信号", n["head"])
        self.assertIn("已经把空单平掉（分数退出），现在没有仓位", n["list"][0])
        self.assertIn("成交额排第 26，只看前 20 名的散户多空比", n["list"][1])

    def test_flip(self):
        w = World(); w.spread = {"C0": 0.15, "C1": -0.15}
        w.go()
        w.spread = {"C0": -0.15, "C1": -0.15}
        v = w.go()
        c = w.st["closed"][-1]
        self.assertEqual((c["sym"], c["why"], c["notes"][-1]["act"]), ("C0", "信号反过来，反手", "平多"))
        self.assertIn("够格做空，所以先平掉再反手", c["notes"][-1]["head"])
        p = w.st["positions"]["C0"]
        self.assertEqual([(n["act"], n["from"], n["to"]) for n in p["notes"]], [("反手开空", 0.0, -0.099)])
        self.assertEqual(len([o for o in v["orders"] if o["sym"] == "C0"]), 1)

    def test_loss_limit(self):
        w = World(); w.spread = {"C0": 0.3, "C1": -0.1}
        w.go()
        w.px["C0"] = 70.0
        v = w.go()
        n, c = w.last("C0")
        self.assertEqual(c["why"], "兜底")
        self.assertRegex(n["head"], r"^触发兜底：从开仓算起累计亏了现有本金的 6\.\d%（含减掉的部分、手续费和资金费），超过 5% 的线，不管信号直接平掉。01-19 00:05 以前不再做多。")
        self.assertEqual(next(r["state"] for r in v["signals"] if r["sym"] == "C0"), "这次平多，触发兜底")
        w.go()
        self.assertEqual(next(r["state"] for r in w.view["signals"] if r["sym"] == "C0"), "兜底平过，01-19 00:05 以前不做多")
        w.spread["C0"] = -0.3; w.go(); w.spread["C0"] = 0.3; w.go()                                         # 反方向可以开；信号再转回来时只平不反手
        n, c = w.last("C0")
        self.assertIn("但做多要等到 01-19 00:05（兜底平过），所以只平不反手", n["head"])

    def test_loss_limit_without_data(self):
        w = World(); w.spread = {"C0": 0.3, "C1": -0.1}
        w.go()
        w.px["C0"] = 70.0
        v = w.go(fail=True)
        n, c = w.last("C0")
        self.assertFalse(v["fresh"])
        self.assertEqual((c["why"], n["list"], v["signals"]), ("兜底", [], []))
        self.assertIn("触发兜底", n["head"])

    def test_delisted(self):
        w = World(); w.spread = {"C0": 0.1, "C1": -0.1}
        w.go()
        w.bad = ("C0",)
        for _ in range(11):
            w.go()
        n, c = w.last("C0")
        self.assertEqual(c["why"], "下架")
        self.assertIn("连续 3 天没有行情", n["head"])

    def test_too_small_to_open(self):
        w = World(); w.spread = {"C0": 0.2, "C1": -0.2, "C2": 0.03}
        v = w.go()
        self.assertNotIn("C2", w.st["positions"])
        self.assertRegex(next(r["state"] for r in v["signals"] if r["sym"] == "C2"), r"^目标 2\.0%，不到要动的门槛 \d\.\d%，先不开$")
        v = w.go()
        self.assertRegex(next(r["state"] for r in v["signals"] if r["sym"] == "C0"), r"^拿着 13\.2%，目标 13\.2%，差得不多，不动$")

    def test_venues_disagree(self):
        w = World(); ls = {"OKX": {"C0": {"i": HI - 399, "v": UP}}, "Gate": {"C0": {"i": HI - 399, "v": UP[::-1]}}}
        self.assertIn("OKX 100（现在 2.00）、Gate 0（现在 1.00）；几家相反，抵掉一部分，合起来没有方向", W.crowd_line("C0", 0.0, ls, SYMS, NOW))
        self.assertIn("反着做多", W.crowd_line("C0", 0.03, {"Gate": ls["Gate"]}, SYMS, NOW))
        self.assertEqual(W.crowd_line("C0", 0.0, {}, SYMS, NOW), "这次没有取到散户多空比")
        half = UP[:200] + UP[200:][::-1]                                    # 先升后降：只有看最近 15、30、60 天才对
        z = sum(T.pctile(half[-d * 6:]) for d in T.WINDOWS) / len(T.WINDOWS)
        self.assertIn(f"OKX {z:.0f}（现在 {half[-1]:.2f}）", W.crowd_line("C0", 0.03, {"OKX": {"C0": {"i": HI - 399, "v": half}}}, SYMS, NOW))


class Facts(unittest.TestCase):
    def test_facts_use_only_closed_days(self):
        today, calls = NOW // DAY, []
        px = {s: closes(i / 10 - 1.5, 90) for i, s in enumerate(SYMS)}

        def okx(path):
            calls.append(path)
            s = path.split("instId=")[1].split("-")[0]
            if "funding" in path:
                return [{"fundingTime": str((today - k) * DAY), "realizedRate": str(0.0001 * int(s[1:])), "fundingRate": "9"} for k in range(10)]
            return [[str((today - k) * DAY), "", "", "", str(px[s][-1 - k] if k else 1e9), "", "", "", "1"] for k in range(80)]      # 今天那根故意给离谱的价格
        f = W.facts(okx, SYMS, today)
        self.assertEqual((len(f), f["C29"]["z"], f["C0"]["z"], f["C29"]["f"], f["C0"]["f"]), (30, 1, 30, 1, 30))
        self.assertAlmostEqual(f["C29"]["r"][0], (px["C29"][-2] / px["C29"][-9] - 1) * 100, 1)
        self.assertAlmostEqual(f["C10"]["fund"], 0.0001 * 10 * 7 * 100)
        b = T.spread_weights({s: px[s][-80:-1] for s in SYMS}, {s: 0.0007 * i for i, s in enumerate(SYMS)}, SYMS)
        for s in SYMS:                                                      # 说明里的“几种名单”和真正的目标方向对得上
            up, dn = f[s]["hit"]
            self.assertEqual((up > 0 or dn > 0), abs(b.get(s, 0)) > 1e-12 or (up > 0 and dn > 0), s)
            if up and not dn:
                self.assertGreater(b[s], 0)
        line = W.spread_line("C0", -0.05, {"books": {"d": {"C0": -0.1}}, "facts": {"v": f}})
        self.assertIn("按波动折算后在 30 个币里第 1 弱", line)
        self.assertIn("主要因为走势比别的币弱", line)

    def test_no_extra_requests(self):
        """强弱差那天已经取过的日线和资金费率，写说明时不再取第二遍；多空比不缓存。"""
        n = {}

        def okx(path):
            n[path] = n.get(path, 0) + 1
            s = path.split("instId=")[1].split("-")[0]
            if "rubik" in path:
                return []
            if "funding" in path:
                return [{"fundingTime": str((NOW // DAY - k) * DAY), "realizedRate": "0.0001", "fundingRate": "0"} for k in range(20)]
            c = closes(int(s[1:]) / 10 - 1.5, 99)
            return [[str((NOW // DAY - k) * DAY), "", "", "", str(c[-1 - k]), "", "", "1", "1" if k else "0"] for k in range(100)]
        with mock.patch.object(T, "ls_gate", lambda *a: {}), mock.patch.object(T, "bn_prefix", lambda *a: None):
            _, _, data = W.step(None, None, {"month": P.iso(NOW)[:7], "syms": SYMS}, {}, okx, lambda: SYMS, NOW, *feed({s: 1.0 for s in SYMS}), log=lambda *a: None)
        self.assertEqual(data["facts"]["day"], data["day"])
        self.assertEqual(len(data["facts"]["v"]), 30)
        self.assertEqual({k for k, v in n.items() if v > 1}, set())


def bare(st):
    """去掉说明，只留账户本身。"""
    st = json.loads(json.dumps(st))
    for p in [*st["positions"].values(), *st["closed"]]:
        p.pop("notes", None); p.pop("why", None)
    for l in st["log"]:
        l["note"] = l["note"].split("。")[0]
    return st


class Safe(unittest.TestCase):
    def walk(self, step):
        """随便走 40 次，涨跌和三个来源都乱变；两种走法用同样的随机数。"""
        import random
        R, w, seen = random.Random(7), World(), []
        with mock.patch.object(W, "step", step), mock.patch.object(W, "KEEP", 10 ** 6):
            for i in range(40):
                w.px = {s: x * (1 + R.gauss(0, 0.06)) * (R.choice((0.5, 1.7)) if R.random() < 0.05 else 1) for s, x in w.px.items()}      # 偶尔暴跌暴涨，触发兜底
                w.hold(**{s: R.choice((-1, 1)) * R.random() * 0.3 for s in R.sample(SYMS, R.randint(0, 5))})
                w.spread = {s: R.gauss(0, 0.08) for s in R.sample(SYMS, 14)}
                for s in SYMS[:20]:
                    w.ls["OKX"][s]["v"] = [R.random() + 1 for _ in range(400)]
                w.bad = tuple(R.sample(SYMS, 2)) if R.random() < 0.2 else ()
                v = w.go(fail=R.random() < 0.1)
                seen.append([[o[k] for k in ("sym", "act", "from", "to", "price")] for o in v["orders"]] + [v["equity"]])
        return bare(w.st), seen, w

    def test_trading_is_identical(self):
        real = W.step
        a, x, w = self.walk(real)
        b, y, _ = self.walk(lambda *args, **kw: T.step(*args, **kw))
        self.assertEqual(x, y)                                              # 每一次的单子、成交价、权益
        self.assertEqual(a, b)                                              # 最后的账户
        self.assertGreater(len(a["closed"]), 60)
        kinds = {c["why"] for c in w.st["closed"]}
        self.assertTrue({"信号反过来", "信号变弱", "被挤出前 10", "信号反过来，反手", "兜底"} <= kinds, kinds)
        for c in w.st["closed"]:                                            # 每一笔都从开仓写到平仓
            self.assertTrue(c["notes"][0]["act"].lstrip("反手").startswith("开") and c["notes"][-1]["act"].startswith("平"), c["sym"])
            self.assertTrue(all(len(n["head"]) > 15 for n in c["notes"]))
        for p in w.st["positions"].values():
            self.assertTrue(p["notes"] and p["why"]["open"]["sum"])
        text = json.dumps(w.st, ensure_ascii=False)
        for bad in ("nan", "None", "e-0", "+-", "--", "。。", "，，", "，。"):
            self.assertNotIn(bad, text.replace('"why": null', ""), bad)

    def test_broken_explanation_never_hurts(self):
        w, said = World(), []
        w.spread = {"C0": 0.15, "C1": -0.15}; w.err = said.append
        with mock.patch.object(W, "attach", mock.Mock(side_effect=KeyError("x"))):
            v = w.go()
        self.assertEqual((set(w.st["positions"]), len(v["orders"])), ({"C0", "C1"}, 2))
        self.assertTrue(any("开平仓说明" in m for m in said))
        w.err = World().err; w.spread["C0"] = -0.15; w.go()                 # 开仓时没写成的，平仓时照样能写
        c = w.st["closed"][-1]
        self.assertIn("信号反过来了：现在 −9.9%", c["notes"][-1]["head"])

    def test_old_details_are_dropped(self):
        w = World()
        with mock.patch.object(W, "KEEP", 3):
            for i in range(8):
                w.spread = {"C0": 0.15 * (-1) ** i, "C1": 0.1}
                w.go()
        n = [("notes" in c, c["why"]) for c in w.st["closed"]]
        self.assertEqual(n, [(False, "信号反过来，反手")] * 4 + [(True, "信号反过来，反手")] * 3)


if __name__ == "__main__":
    unittest.main()
