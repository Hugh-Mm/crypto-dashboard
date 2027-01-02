"""python3 test_paper.py：用人造 K 线检查纸上交易的规则和记账。"""
import copy, unittest
import paper as P

T0 = 1_800_000_000_000 // P.BAR * P.BAR
H = 3_600_000
HALF = ((7, False, 0.5, "满 7 天平一半"), (14, False, 1.0, "满 14 天没到 2R"))      # 分两次平的到期规则，现在没有账户在用（原“限时止盈”）


def bars(t, rows, last=None):
    out = [{"t": t + i * P.BAR, "o": o, "h": h, "l": l, "c": c, "done": True} for i, (o, h, l, c) in enumerate(rows)]
    px = last if last is not None else out[-1]["c"] if out else 100
    out.append({"t": t + len(rows) * P.BAR, "o": px, "h": px, "l": px, "c": px, "done": False})
    return out


def coin(sym="BTC", total=-4, atr=5.0, tier="core", n=9):
    return {"sym": sym, "tier": tier, "atr": atr, "total": total, "n": n}


def okx_api(n, high={}, lost=(), hide=lambda kind, i: False):
    """假的 OKX K 线接口，翻页方式和真的一样。第 i 根从 T0 + i × 5 分钟开始，价格都是 100，最新的第 n 根还没收盘。
    high：{i: 最高价}；lost：交易所没有的；hide(接口, i)：交易所有、但这次没返回的。"""
    def get(path):
        kind, q = path.split("?")[0].split("/")[-1], dict(x.split("=") for x in path.split("?")[1].split("&"))
        rows = [[str(T0 + i * P.BAR), "100", str(high.get(i, 100)), "100", "100", "0", "0", "0", "0" if i == n else "1"]
                for i in range(n, -400, -1) if i not in lost and not hide(kind, i) and T0 + i * P.BAR < int(q.get("after", 1 << 60))]
        return rows[:int(q["limit"])]
    return get


def step(st, coins, now, rows=(), last=100.0, funding=()):
    st = copy.deepcopy(st)
    gb = lambda s, since: bars(since if since is not None else now // P.BAR * P.BAR, rows, last)
    return P.run(st, coins, now, gb, lambda s, since: [f for f in funding if f[0] > since])


class T(unittest.TestCase):
    def audit(self, st, v):
        """权益 = 起始资金 + 已平仓净盈亏 + 持仓净盈亏"""
        self.assertAlmostEqual(v["equity"], 20000 + v["realized"] + v["open_net"], 6)

    def open(self, **k):
        st, v = step(None, [coin(**k)], T0)
        self.audit(st, v)
        return st, v

    def test_open_short(self):
        st, v = self.open()
        p = v["positions"][0]
        self.assertEqual((p["dir"], p["stop"], p["tp1"]), (-1, 110, 80))
        self.assertAlmostEqual(p["notional"], 2000)          # 200 美元风险 / 10% 止损
        self.assertAlmostEqual(v["equity"], 20000 - 2000 * P.COST)

    def test_open_long_and_threshold(self):
        _, v = self.open(total=4)
        self.assertEqual((v["positions"][0]["dir"], v["positions"][0]["stop"]), (1, 90))
        for t in (-3, 3, 0):
            self.assertEqual(self.open(total=t)[1]["positions"], [])
        self.assertEqual(self.open(tier="watch")[1]["positions"], [])
        self.assertEqual(self.open(n=6)[1]["positions"], [])

    def test_stop_and_cooldown(self):
        st, _ = self.open()
        st, v = step(st, [coin()], T0 + 12 * H, [(100, 105, 99, 104), (104, 111, 103, 108)], 108)
        c = v["closed"][0]
        self.assertEqual((c["why"], c["exit"]), ("止损", 110))
        self.assertAlmostEqual(c["pnl"], -200 - 2000 * P.COST - 2200 * P.COST)
        self.assertIn("冷却", v["signals"][0]["state"])
        self.audit(st, v)
        _, v2 = step(st, [coin(total=4)], T0 + 12 * H, (), 108)     # 反方向不受冷却限制
        self.assertEqual(v2["positions"][0]["dir"], 1)
        _, v3 = step(st, [coin()], T0 + 25 * H, (), 108)
        self.assertEqual(len(v3["positions"]), 1)

    def test_gap_fills_at_open(self):
        st, _ = self.open()
        _, v = step(st, [coin()], T0 + 12 * H, [(115, 116, 114, 115)], 115)
        self.assertEqual(v["closed"][0]["exit"], 115)

    def test_same_bar_counts_as_stop(self):
        st, _ = self.open()
        _, v = step(st, [coin()], T0 + 12 * H, [(100, 111, 79, 100)])
        self.assertEqual(v["closed"][0]["why"], "止损")

    def test_half_then_breakeven(self):
        st, _ = self.open()
        st, v = step(st, [coin()], T0 + 12 * H, [(100, 100, 79, 82)], 82)
        p = v["positions"][0]
        self.assertTrue(p["tp1_done"])
        self.assertAlmostEqual(p["notional"], 10 * 82)
        self.assertAlmostEqual(p["stop"], 100 * (1 - 2 * P.COST))
        self.assertEqual(v["heat"], 0)
        self.audit(st, v)
        st, v = step(st, [coin()], T0 + 24 * H, [(82, 101, 82, 100)])
        c = v["closed"][0]
        self.assertEqual((c["why"], c["tp1"]), ("保本止损", True))
        self.assertTrue(0.97 < c["r"] < 1.0)
        self.audit(st, v)

    def test_score_exit(self):
        st, _ = self.open()
        _, v = step(st, [coin(total=-1)], T0 + 12 * H, [(100, 101, 95, 96)], 96)
        self.assertEqual(len(v["positions"]), 1)
        _, v = step(st, [coin(total=0, n=5)], T0 + 12 * H, [(100, 101, 95, 96)], 96)   # 数据缺太多，不按分数平
        self.assertEqual(len(v["positions"]), 1)
        st, v = step(st, [coin(total=0)], T0 + 12 * H, [(100, 101, 95, 96)], 96)
        self.assertEqual((v["closed"][0]["why"], v["closed"][0]["exit"]), ("分数退出", 96))
        self.audit(st, v)

    def test_reverse_same_run(self):
        st, _ = self.open()
        _, v = step(st, [coin(total=5)], T0 + 12 * H, [(100, 101, 95, 96)], 96)
        self.assertEqual((v["closed"][0]["dir"], v["positions"][0]["dir"]), (-1, 1))

    def test_funding(self):
        st, _ = self.open()
        f = [(T0 + P.BAR, 0.001), (T0 + 2 * P.BAR, -0.0005)]          # 第二次结算对应的 K 线还没收盘
        st, v = step(st, [coin()], T0 + 2 * P.BAR + 1, [(100, 100, 100, 100)] * 2, 100, f)
        self.assertAlmostEqual(v["positions"][0]["funding"], -2 + 1)  # 空头收 2、付 1
        self.audit(st, v)
        st, v = step(st, [coin()], T0 + 12 * H, [(100, 100, 100, 100)], 100, f)
        self.assertAlmostEqual(v["positions"][0]["funding"], -1)      # 不重复计

    def test_heat_cap(self):
        cs = [coin(f"C{i}") for i in range(10)]
        st, v = step(None, cs, T0)
        self.assertEqual(len(v["positions"]), 8)
        self.assertLessEqual(v["heat_pct"], 8.0001 * 1.001)
        self.assertIn("8% 上限", v["signals"][9]["state"])
        self.audit(st, v)

    def test_leverage_cap(self):
        st, v = step(None, [coin(f"C{i}", atr=0.05) for i in range(6)], T0)
        self.assertLessEqual(v["lev"], 5.001)
        self.audit(st, v)

    def test_fetch_failure_keeps_position(self):
        st, _ = self.open()
        def bad(s, t): raise RuntimeError("x")
        s2, v = P.run(copy.deepcopy(st), [coin(total=3)], T0 + 12 * H, bad, lambda s, t: [])
        self.assertEqual(s2["positions"]["BTC"]["checked"], st["positions"]["BTC"]["checked"])
        self.assertTrue(v["warn"])

    def live(self, f, st, n, **k):
        """取数也用正式代码：第 n 根 K 线时更新一次。f：P.run 或 P.run_whale。"""
        return f(copy.deepcopy(st), [coin()], T0 + n * P.BAR, lambda s, t: P.okx_bars(okx_api(n, **k), s, t), lambda s, t: [])

    HIT = ((P.run, "止损"), (P.run_whale, "反弹补满"))       # 空单遇到最高价 111 时各自会发生的事

    def test_missing_bar_keeps_checking(self):
        """交易所正好缺 checked 那一根（停机、维护）：当作没有成交，后面的照样查。"""
        for f, act in self.HIT:
            for lost in ({0}, set(range(-3, 40)), {0, 20, 21}):
                with self.subTest(f.__name__, lost=lost):
                    st, _ = self.live(f, None, 0)
                    self.assertEqual(st["positions"]["BTC"]["checked"], T0)
                    hit, v = self.live(f, st, 96, high={50: 111}, lost=lost)
                    self.assertEqual((hit["log"][-1]["act"], hit["log"][-1]["t"]), (act, P.iso(T0 + 50 * P.BAR)))
                    self.assertIn("没有 K 线", v["warn"][0])         # 跳过了哪一段要说出来
                    st, _ = self.live(f, st, 96, lost=lost)          # 没碰到时进度往前走，下次不再停在缺口上
                    self.assertEqual(st["positions"]["BTC"]["checked"], T0 + 96 * P.BAR)
                    self.assertEqual(self.live(f, st, 192, lost=lost)[1]["warn"], [])

    def test_partial_response_is_not_a_gap(self):
        """接口只返回了一部分：不处理，恢复后从原来的地方补查，没返回的那段里的止损照样算。"""
        old = lambda kind: kind == "history-candles"
        part = {"第一页很短，往前翻是空的": lambda kind, i: old(kind) or i < 90,
                "历史接口没跟上：checked 前后都有 K 线，但两页接不上": lambda kind, i: i >= 0 if old(kind) else i < 90,
                "第一页漏了 checked 起的一段，历史接口没跟上": lambda kind, i: i >= 0 if old(kind) else 0 <= i < 60,
                "checked 那根在，后面漏了一段，历史接口没跟上": lambda kind, i: i >= 40 if old(kind) else 40 <= i < 60}
        for f, act in self.HIT:
            st, _ = self.live(f, None, 0)
            for name, hide in part.items():
                with self.subTest(f.__name__, name=name):
                    same, v = self.live(f, st, 96, high={50: 111}, hide=hide)
                    self.assertEqual(same["positions"], st["positions"])
                    self.assertIn("本次不处理", v["warn"][0])
                    hit, _ = self.live(f, same, 97, high={50: 111})
                    self.assertEqual((hit["log"][-1]["act"], hit["log"][-1]["t"]), (act, P.iso(T0 + 50 * P.BAR)))
            hit, v = self.live(f, st, 96, high={50: 111}, hide=lambda kind, i: not old(kind) and 0 <= i < 60)      # 第一页漏了、历史接口有：补上再查
            self.assertEqual((hit["log"][-1]["act"], hit["log"][-1]["t"], v["warn"]), (act, P.iso(T0 + 50 * P.BAR), []))

    def test_dropped_from_list(self):
        st, _ = self.open()
        _, v = step(st, [coin("ETH", 0)], T0 + 12 * H, [(100, 100, 100, 100)])
        self.assertEqual(v["closed"][0]["why"], "移出 15 币名单")

    def test_combo_account(self):
        self.assertEqual(P.combo({"ma": -1, "oi": 0, "funding": 0, "ls": -1, "trend": -1}), (-2, 4))
        self.assertEqual(P.combo({"ma": 1, "ls": None}), (1, 1))
        gb = lambda s, since: bars(T0, (), 100.0)
        st, v = P.run(None, [coin(total=-2, n=4), coin("ETH", -1, n=4), coin("SOL", 2, n=3)], T0, gb, lambda s, t: [], entry=2, min_items=4)
        self.assertEqual([(p["sym"], p["dir"]) for p in v["positions"]], [("BTC", -1)])
        self.assertEqual((v["rules"]["entry"], v["signals"][1]["state"]), (2, "分数未到 ±2"))

    def test_compare_same_start(self):
        s = lambda cv, cl=(): {"curve": [{"t": t, "equity": e} for t, e in cv], "closed": [{"closed": t, "pnl": p} for t, p in cl], "positions": {}}
        a = s([("2026-12-22 07:00", 20000), ("2026-12-22 16:09", 19000), ("2026-12-23 00:09", 19950)], [("2026-12-22 10:00", 5), ("2026-12-22 20:00", 9)])
        b = s([("2026-12-22 16:10", 20000), ("2026-12-23 00:10", 20200)])
        r = P.compare({"paper": a, "paper_super": b})
        self.assertEqual((r["since"], r["runs"]), ("2026-12-22 16:10", 2))
        self.assertEqual([(x["name"], round(x["ret"], 6), x["n"]) for x in r["rows"]], [("矩阵账户", 5.0, 1), ("超级账户", 1.0, 0)])
        self.assertIsNone(P.compare({"paper": a}))

    # ---------- 到期规则 ----------
    def lim(self, st, key, total, day, rows=(), last=100.0):
        st = copy.deepcopy(st)
        gb = lambda s, since: bars(since if since is not None else T0, rows, last)
        st, v = P.run(st, [coin(total=total)], T0 + day * 24 * H, gb, lambda s, t: [], limits=P.LIMITS.get(key, HALF))
        self.audit(st, v)
        return st, v

    def test_10d_closes_only_losers(self):
        st, v = self.lim(None, "paper_10d", -4, 0)
        self.assertEqual(v["positions"][0]["due"], {"at": P.iso(T0 + 240 * H), "losing": True, "frac": 1.0})
        same, v = self.lim(st, "paper_10d", -4, 9.9, last=104)
        self.assertEqual(len(v["positions"]), 1)                        # 没满 10 天
        win, v = self.lim(st, "paper_10d", -4, 10, last=95)
        self.assertEqual(len(v["positions"]), 1)                        # 满 10 天但在赚
        _, v = self.lim(win, "paper_10d", -4, 12, last=103)
        self.assertEqual(v["closed"][0]["why"], "满 10 天还亏")           # 之后转亏也平
        st, v = self.lim(st, "paper_10d", -4, 10, last=104)
        self.assertEqual((v["closed"][0]["why"], v["signals"][0]["state"]), ("满 10 天还亏", "到期平过仓，等信号消失一次再开"))
        st, v = self.lim(st, "paper_10d", -5, 11, last=104)
        self.assertEqual(v["positions"], [])
        st, v = self.lim(st, "paper_10d", -3, 12, last=104)             # 信号消失
        _, v = self.lim(st, "paper_10d", -4, 13, last=104)
        self.assertEqual(len(v["positions"]), 1)
        _, v = self.lim(st, "paper_10d", 4, 13, last=104)
        self.assertEqual(v["positions"][0]["dir"], 1)

    def test_half_then_all(self):
        st, _ = self.lim(None, "half", -5, 0)
        q = st["positions"]["BTC"]["qty"]
        st, v = self.lim(st, "half", -5, 7, last=95)
        self.assertAlmostEqual(st["positions"]["BTC"]["qty"], q / 2)
        self.assertEqual((v["positions"][0]["cut"], v["positions"][0]["due"]["at"], len(v["closed"])), (True, P.iso(T0 + 336 * H), 0))
        again, _ = self.lim(st, "half", -5, 8, last=95)
        self.assertAlmostEqual(again["positions"]["BTC"]["qty"], q / 2)   # 只平一次
        _, v = self.lim(st, "half", -5, 14, last=95)
        self.assertEqual(v["closed"][0]["why"], "满 14 天没到 2R")
        s2, v = self.lim(st, "half", -5, 9, [(95, 96, 79, 82), (82, 120, 81, 118)], 100)   # 平过一半后到 2R：剩下的全平
        self.assertEqual((v["closed"][0]["why"], len(v["closed"])), ("2R 止盈", 1))
        self.assertIn("2R 全平", [l["act"] for l in s2["log"]])

    def test_limits_skip_after_2r(self):
        st, _ = self.lim(None, "half", -5, 0)
        st, v = self.lim(st, "half", -5, 3, [(100, 100, 79, 85)], 85)
        self.assertTrue(v["positions"][0]["tp1_done"])
        st, v = self.lim(st, "half", -5, 15, [(85, 90, 84, 88)], 88)
        self.assertEqual((len(v["positions"]), v["positions"][0]["due"], v["closed"]), (1, None, []))

    def test_strong_weak_account(self):
        cs = [{**coin(f"C{i}", -4 if i % 2 else 4), "rank": 10 - i} for i in range(10)]     # C9 排第 1，C0 排第 10
        gb = lambda s, since: bars(T0, (), 100.0)
        st, v = P.run(None, cs, T0, gb, lambda s, t: [], **P.OPTS["paper_sw"])
        self.assertEqual({p["sym"]: p["dir"] for p in v["positions"]}, {"C8": 1, "C6": 1, "C3": -1, "C1": -1})   # 多：排名 2、4；空：排名 7、9
        self.assertAlmostEqual(v["positions"][0]["risk"], 300, 0)
        self.assertEqual((v["rules"]["risk"], v["rules"]["side"]), (0.015, 5))
        self.assertEqual({s["sym"]: s["state"] for s in v["signals"]}["C9"], "排名第 1，只做空后 5 名")
        self.assertEqual({s["sym"]: s["state"] for s in v["signals"]}["C0"], "排名第 10，只做多前 5 名")
        for c in cs:                                                    # 排名互换后，已有仓位不受影响
            c["rank"] = 11 - c["rank"]
        _, v = P.run(st, cs, T0 + 8 * H, lambda s, t: bars(t if t is not None else T0, [(100, 100, 100, 100)], 100.0), lambda s, t: [], **P.OPTS["paper_sw"])
        self.assertTrue({"C8", "C6", "C3", "C1"} <= {p["sym"] for p in v["positions"]})

    def test_five_account(self):
        cs = [{**coin(f"C{i}", -9 if i == 0 else -5, n=15), "rank": 10 - i} for i in range(10)]     # C9 市值第 1；C0 分数最强但市值最小
        cs.append({**coin("BTC", 0, n=15), "rank": 11, "trend": -1})
        gb = lambda s, since: bars(T0, (), 100.0)
        st, v = P.run(None, cs, T0, gb, lambda s, t: [], 5, 12, **P.OPTS["paper_five"])
        self.assertEqual({p["sym"] for p in v["positions"]}, {"C9", "C8", "C7", "C6", "C5"})
        self.assertEqual(v["start_equity"], 20000)
        self.assertAlmostEqual(v["positions"][0]["risk"], 300, 0)
        self.assertEqual({s["sym"]: s["state"] for s in v["signals"]}["C0"], "已满 5 仓，不开仓")
        self.assertEqual((v["rules"]["max_pos"], v["rules"]["risk"], v["rules"]["entry"]), (5, 0.015, 5))
        next(c for c in cs if c["sym"] == "C9")["total"] = 0                                        # 平掉一仓，补上排名下一个
        _, v = P.run(st, cs, T0 + 8 * H, lambda s, t: bars(t if t is not None else T0, [(100, 100, 100, 100)], 100.0), lambda s, t: [], 5, 12, **P.OPTS["paper_five"])
        self.assertEqual({p["sym"] for p in v["positions"]}, {"C8", "C7", "C6", "C5", "C4"})

    def test_zone2_only_changes_risk(self):
        """测试区 2：同样的币、价位、仓数，只有数量按风险放大。"""
        cs = [{**coin(f"C{i}", -5, n=15), "rank": 10 - i} for i in range(10)] + [{**coin("BTC", 0, n=15), "rank": 11, "trend": -1}]
        f = lambda k: P.run(None, cs, T0, lambda s, x: bars(T0, (), 100.0), lambda s, t: [], 5, 12, **P.OPTS[k])[1]
        base = f("paper_five")
        for k, r in P.ZONE2.items():
            v = f(k)
            self.assertEqual([(p["sym"], p["dir"], p["entry"], p["stop"], p["tp1"]) for p in v["positions"]], [(p["sym"], p["dir"], p["entry"], p["stop"], p["tp1"]) for p in base["positions"]])
            self.assertEqual(len(v["positions"]), 5)
            self.assertAlmostEqual(v["positions"][0]["risk"], 20000 * r, 0)
            self.assertEqual({a: b for a, b in P.OPTS[k].items() if a not in ("risk", "max_heat")}, {a: b for a, b in P.OPTS["paper_five"].items() if a != "risk"})

    def test_boosted_combo_account(self):
        cs = [coin(f"C{i}", -2, n=4) for i in range(10)]
        _, v = P.run(None, cs, T0, lambda s, since: bars(T0, (), 100.0), lambda s, t: [], P.COMBO_ENTRY, P.COMBO_MIN, **P.OPTS["paper_c5"])
        self.assertEqual((len(v["positions"]), v["start_equity"], v["rules"]["risk"]), (10, 20000, 0.05))       # 不限仓数、不受 8% 合计上限
        self.assertGreater(v["heat_pct"], 45)
        self.assertLessEqual(v["lev"], P.MAX_LEV + 0.01)

    def test_compare_late_account(self):
        c = lambda *p: {"curve": [{"t": t, "equity": e} for t, e in p], "closed": [], "positions": {}}
        r = P.compare({"paper_five": c(("2026-12-22 16:36", 100), ("2026-12-23 00:05", 110)), "paper": c(("2026-12-22 08:00", 50), ("2026-12-22 16:36", 100), ("2026-12-23 00:05", 90)), "paper_c5": c(("2026-12-23 00:05", 313))})
        x = {q["key"]: q for q in r["rows"]}
        self.assertEqual((r["since"], r["runs"]), ("2026-12-22 16:36", 2))
        self.assertEqual((round(x["paper_five"]["ret"]), round(x["paper"]["ret"]), x["paper_c5"]["ret"], x["paper_c5"]["since"]), (10, -10, 0, "2026-12-23 00:05"))
        self.assertNotIn("since", x["paper"])

    def test_restart(self):
        """清零重来：各账户同一起点，编号接着旧的排（手机提醒按编号去重）。"""
        import restart as R
        old, _ = self.open()
        new = R.fresh(old, T0 + 8 * H)
        self.assertEqual((new["positions"], new["closed"], new["seq"], new["balance"], new["curve"][0]["equity"]), ({}, [], 1, 20000, 20000))
        a, v = step(new, [coin()], T0 + 8 * H)
        self.audit(a, v)
        self.assertEqual(a["positions"]["BTC"]["id"], 2)
        c = P.compare({"paper_five": a, "paper": R.fresh(None, T0 + 8 * H)})
        self.assertEqual([round(r["ret"], 6) for r in c["rows"]], [0, round(v["pnl_pct"], 6)])                  # 从起始资金算，开仓手续费也算进去

    def test_with_btc(self):
        gb, go = lambda s, since: bars(T0, (), 100.0), lambda t: [{**coin("BTC", -6, n=15), "rank": 1, "trend": t}, {**coin("ETH", 6, n=15), "rank": 2, "trend": 1}]
        f = lambda t: P.run(None, go(t), T0, gb, lambda s, x: [], 5, 12, **P.OPTS["paper_five"])[1]
        self.assertEqual([p["sym"] for p in f(-1)["positions"]], ["BTC"])
        self.assertEqual([p["sym"] for p in f(1)["positions"]], ["ETH"])
        self.assertEqual((f(0)["positions"], f(None)["positions"]), ([], []))
        self.assertEqual({s["sym"]: s["state"] for s in f(-1)["signals"]}["ETH"], "BTC 趋势向下，不开多")

    # ---------- 鲸鱼策略 ----------
    def whale(self, st, coins, now, rows=(), last=100.0, funding=()):
        st = copy.deepcopy(st)
        gb = lambda s, since: bars(since if since is not None else now // P.BAR * P.BAR, rows, last)
        st, v = P.run_whale(st, coins, now, gb, lambda s, since: [f for f in funding if f[0] > since])
        self.assertAlmostEqual(v["equity"], 20000 + v["realized"] + v["open_net"], 6)
        return st, v

    CORE = [("BTC", -4), ("ETH", -5), ("SOL", 4), ("XRP", 0)]

    def test_whale_sizes(self):
        st, v = self.whale(None, [coin(s, t) for s, t in self.CORE] + [coin("LTC", -9, tier="watch")], T0)
        n = {p["sym"]: (p["dir"], round(p["notional"], -1)) for p in v["positions"]}
        self.assertEqual(n, {"ETH": (-1, 10000), "BTC": (-1, 10000), "SOL": (1, 5000)})   # 目标 3 倍的一半；SOL、XRP 平分 1/3
        self.assertIsNone(v["heat"])
        self.assertAlmostEqual(v["positions"][0]["add_px"], 105)

    def test_whale_adds_on_bounce(self):
        st, _ = self.whale(None, [coin()], T0)
        q = st["positions"]["BTC"]["qty"]
        rows = [(100, 101, 90, 91), (91, 94, 90, 93), (93, 96, 92, 95)]          # 最低 90，反弹到 95 补满
        st, v = self.whale(st, [coin()], T0 + 8 * H, rows, 95)
        p = st["positions"]["BTC"]
        self.assertEqual((p["full"], round(p["qty"] / q, 9), round(p["entry"], 6)), (True, 2, 97.5))
        self.assertEqual([l["act"] for l in st["log"]], ["开空", "反弹补满"])
        st, _ = self.whale(st, [coin()], T0 + 16 * H, [(95, 99, 80, 98)], 98)     # 只补一次，也没有止损
        self.assertAlmostEqual(st["positions"]["BTC"]["qty"], 2 * q)
        st, v = self.whale(st, [coin(total=0)], T0 + 24 * H, [(98, 98, 98, 98)], 98)
        self.assertEqual((v["closed"][0]["why"], v["closed"][0]["r"], v["avg_r"]), ("分数退出", None, None))

    def test_whale_no_add_when_signal_gone(self):
        st, _ = self.whale(None, [coin()], T0)
        st["positions"]["BTC"]["score"] = 0
        st, _ = self.whale(st, [coin(total=-1)], T0 + 8 * H, [(100, 106, 99, 105)], 105)
        self.assertFalse(st["positions"]["BTC"]["full"])

    def test_whale_liquidation(self):
        cs = [coin("BTC", -4), coin("ETH", -4)]
        st, _ = self.whale(None, cs, T0)
        st, v = self.whale(st, cs, T0 + 8 * H, [(100, 106, 100, 105), (105, 160, 105, 150)], 100)
        self.assertEqual([c["why"] for c in v["closed"]], ["爆仓", "爆仓"])
        self.assertTrue(v["dead"])
        st, v = self.whale(st, cs, T0 + 16 * H, [(100, 100, 100, 100)], 100)
        self.assertEqual((v["positions"], v["signals"][0]["state"]), ([], "账户已爆仓，不再开仓"))

    def test_whale_replay_for_alerts(self):
        st, _ = self.whale(None, [coin()], T0)
        P.replay(st, st["positions"]["BTC"], bars(T0, [(100, 106, 99, 105)]), [])
        self.assertEqual(st["log"][-1]["act"], "反弹补满")

    def test_frozen_closed_keeps_all(self):
        c = {"id": 1, "sym": "X", "dir": -1, "entry": 10.0, "r": 1.0, "why": "止损", "pnl": 1.0, "risk": 5.0, "notional": 100.0, "closed": "2027-02-01 00:00"}
        st = {"closed": [{**c, "opened": "2027-01-01 00:00"}] * 120 + [{**c, "opened": "2026-12-01 00:00"}]}
        x = P.frozen_closed(st)
        self.assertEqual((len(x), x[0]["w"]), (120, 0.05))

    def test_atr_ignores_today(self):
        d = 86_400_000
        k = [{"t": i * d, "h": 102, "l": 98, "c": 100} for i in range(20)] + [{"t": 20 * d, "h": 100, "l": 100, "c": 100}]
        self.assertAlmostEqual(P.atr_closed(k, 20 * d + 300_000), 4)


if __name__ == "__main__":
    unittest.main()
