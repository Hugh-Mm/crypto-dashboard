"""python3 test_trio.py：检查三合一账户的三个来源、合成、下单、记账和取数。"""
import datetime as dt, json, unittest
from unittest import mock
import exchanges, hedge, paper as P, trio as T

DAY, H4 = T.DAY, T.H4
NOW = int(dt.datetime(2027, 1, 4, 8, 5, tzinfo=dt.timezone.utc).timestamp() * 1000)
HI = NOW // H4 - 1                                                          # 最近一个走完的 4 小时
SYMS = [f"C{i}" for i in range(30)]


def closes(g, n=90):
    """每天涨跌 g% ± 1%，g 越大越强。"""
    c = [100.0]
    for i in range(n):
        c.append(c[-1] * (1 + g / 100 + (0.01 if i % 2 else -0.01)))
    return c


def feed(px, funding=(), bad=()):
    def bars(s, since):
        if s in bad:
            raise TimeoutError
        return [{"t": NOW - P.BAR if since is None else since, "o": px[s], "h": px[s], "l": px[s], "c": px[s], "done": True}]
    return bars, lambda s, since: [f for f in funding if f[0] > since]


class Sources(unittest.TestCase):
    def test_crowd_direction(self):
        up = [1 + i / 400 for i in range(400)]
        self.assertEqual(T.crowd(up), -1.0)                                 # 散户越来越偏多，处在最高位 -> 做空
        self.assertEqual(T.crowd(up[::-1]), 1.0)                            # 处在最低位 -> 做多
        self.assertAlmostEqual(T.crowd([1.0] * 400), 0.0)                   # 一直没变，正好 50 分位
        half = up[:200] + up[200:][::-1]                                    # 只看各窗口：15、30 天里最低，60 天里不是最低
        self.assertGreater(T.crowd(half), 0)

    def test_crowd_needs_data(self):
        self.assertIsNone(T.crowd([]))
        self.assertIsNone(T.crowd([1.0] * 399 + [None]))                    # 最新一格没有
        self.assertIsNone(T.crowd([1.0] * 44))                              # 15 天窗口也不到一半
        self.assertIsNotNone(T.crowd([1.0] * 45))
        self.assertEqual(T.crowd([None] * 200 + [1 + i / 100 for i in range(100)]), -1.0)     # 新币：只用够一半的窗口

    def test_crowd_weights(self):
        vol = {s: 0.05 for s in SYMS}
        w = T.crowd_weights({s: 1.0 for s in SYMS}, vol, SYMS)
        self.assertEqual(set(w), set(SYMS[:20]))
        self.assertAlmostEqual(w["C0"], (0.06 / 10 + 0.06 / 15 + 0.06 / 20) / 3 / 0.05)
        self.assertAlmostEqual(w["C12"], (0.06 / 15 + 0.06 / 20) / 3 / 0.05)
        self.assertAlmostEqual(w["C19"], 0.06 / 20 / 3 / 0.05)
        w = T.crowd_weights({"C0": -1.0, "C1": 1.0}, {**vol, "C1": 0.10}, SYMS)
        self.assertAlmostEqual(w["C0"], -2 * w["C1"])                        # 波动大一倍，仓位小一半
        self.assertEqual(w["C2"], 0.0)                                      # 没有信号就不拿

    def test_spread(self):
        c, f = {s: closes(i / 10 - 1.5) for i, s in enumerate(SYMS)}, {s: -0.001 * i for i, s in enumerate(SYMS)}
        w = T.spread_weights(c, f, SYMS)
        self.assertAlmostEqual(sum(w.values()), 0.0)
        self.assertAlmostEqual(sum(x for x in w.values() if x > 0), 0.5, 1)  # 不同名单里同一个币可能一多一空，会抵掉一点
        self.assertGreater(w["C29"], 0)
        self.assertLess(w["C0"], 0)
        one = hedge.targets(hedge.book({s: c[s] for s in SYMS[:10]}, f))
        with mock.patch.object(T, "LISTS", (10,)):
            self.assertEqual(T.spread_weights(c, f, SYMS), {s: d * x for s, (d, x) in one.items()})      # 只有一种名单时就是对冲策略

    def test_trend_follows_five(self):
        st = P.new_state(NOW, 1000.0)
        st["positions"] = {"A": {"dir": -1, "qty": 2.0, "last": 50.0, "entry": 50.0}, "B": {"dir": 1, "qty": 1.0, "last": 100.0, "entry": 100.0}}
        self.assertEqual(T.trend_weights(st), {"A": -0.1, "B": 0.1})
        self.assertEqual(T.trend_weights(None), {})

    def test_mean(self):
        w = T.mean([{"A": 0.2}, {"A": 0.1, "B": -0.3}])
        self.assertAlmostEqual(w["A"], 0.15)
        self.assertAlmostEqual(w["B"], -0.15)


class Orders(unittest.TestCase):
    def test_blend_nets(self):
        w = T.blend({"trend": {"A": 0.2}, "crowd": {"A": -0.1}, "spread": {"B": 0.1}})
        self.assertAlmostEqual(w["A"], 0.47 * 0.2 - 0.31 * 0.1)
        self.assertAlmostEqual(w["B"], 0.066)

    def test_pick(self):
        w = {f"X{i}": (-1) ** i * (20 - i) / 1000 for i in range(20)}
        g = T.pick(w)
        self.assertEqual(set(g), {f"X{i}" for i in range(10)})
        self.assertAlmostEqual(sum(map(abs, g.values())), sum(map(abs, w.values())))      # 总仓位不变
        self.assertLess(g["X1"], 0)
        self.assertEqual(T.pick({"A": 0.5, "B": -0.3, "C": 0.1}), {"A": 0.2, "B": -0.2, "C": 0.1})     # 单币上限
        flat = {f"X{i:02}": 0.01 for i in range(40)}
        self.assertAlmostEqual(sum(T.pick(flat).values()), 0.16)             # 最多放大 1.6 倍
        self.assertEqual(T.pick({}), {})
        self.assertEqual(T.pick({"A": 0.0}), {})

    def test_plan(self):
        goal = {"A": 0.10, "B": -0.10, "C": 0.10}                           # 平均 10%，偏差要超过 6%
        self.assertEqual(T.plan({}, goal), goal)
        self.assertEqual(T.plan({"A": 0.05, "B": -0.15, "C": 0.10}, goal), {})
        self.assertEqual(T.plan({"A": 0.03, "B": -0.17, "C": 0.10}, goal), {"A": 0.10, "B": -0.10})
        self.assertEqual(T.plan({"A": 0.10, "B": -0.10, "C": 0.10, "D": 0.01}, goal), {"D": 0.0})      # 不在目标里的，再小也平掉
        self.assertEqual(T.plan({"A": 0.10}, {}), {"A": 0.0})

    def test_act(self):
        self.assertEqual([T.act(*x) for x in ((0, .1), (0, -.1), (.1, .2), (.2, .1), (-.1, -.2), (-.2, -.1), (.1, 0), (-.1, 0), (.1, -.1), (-.1, .1))],
                         ["开多", "开空", "加多", "减多", "加空", "减空", "平多", "平空", "反手做空", "反手做多"])


class Account(unittest.TestCase):
    def audit(self, st, v):
        self.assertAlmostEqual(v["equity"], v["start_equity"] + v["realized"] + v["open_net"], 6)
        self.assertAlmostEqual(v["longs"] - v["shorts"], sum(q["w"] for q in v["positions"]), 9)

    def test_life(self):
        px = {"A": 100.0, "B": 10.0}
        st, v = T.run(None, {"A": 0.10, "B": -0.10}, NOW, *feed(px))
        self.assertEqual([(o["sym"], o["act"], o["from"], o["to"]) for o in v["orders"]], [("A", "开多", 0.0, 0.10), ("B", "开空", 0.0, -0.10)])
        self.assertAlmostEqual(v["equity"], 20000 * (1 - 0.2 * P.COST))
        self.assertAlmostEqual(st["positions"]["B"]["qty"], 200.0)
        self.audit(st, v)

        px.update(A=110.0, B=9.0)                                           # 两边都赚；偏差不够大，不动
        st, v = T.run(st, {"A": 0.10, "B": -0.10}, NOW + 8 * 3_600_000, *feed(px))
        self.assertEqual(v["orders"], [])
        self.assertAlmostEqual(v["open_net"], 200 + 200 - 2 * 2000 * P.COST)
        self.audit(st, v)

        st, v = T.run(st, {"A": 0.20, "B": -0.02}, NOW + 16 * 3_600_000, *feed(px))      # 加多、减空：先减后加
        self.assertEqual([(o["sym"], o["act"]) for o in v["orders"]], [("B", "减空"), ("A", "加多")])
        w = {q["sym"]: q["w"] for q in v["positions"]}
        self.assertAlmostEqual(w["A"], 0.20, 3)
        self.assertAlmostEqual(w["B"], -0.02, 3)
        self.assertTrue(100 < st["positions"]["A"]["entry"] < 110)
        self.audit(st, v)

        st, v = T.run(st, {"A": -0.10}, NOW + 24 * 3_600_000, *feed(px))     # A 反手，B 平掉
        self.assertEqual({(o["sym"], o["act"]) for o in v["orders"]}, {("A", "反手做空"), ("B", "平空")})
        self.assertEqual(st["positions"]["A"]["dir"], -1)
        self.assertAlmostEqual(v["positions"][0]["w"], -0.10, 3)
        self.assertEqual([c["sym"] for c in st["closed"]], ["B", "A"] if st["closed"][0]["sym"] == "B" else ["A", "B"])
        self.assertTrue(all(c["pnl"] > 0 for c in st["closed"]))
        self.assertEqual(len({x["pid"] for x in st["log"] if x["sym"] == "A"}), 2)       # 反手后是新的仓位编号
        self.audit(st, v)

        st, v = T.run(st, {}, NOW + 32 * 3_600_000, *feed(px))
        self.assertEqual((st["positions"], v["longs"], v["shorts"]), ({}, 0, 0))
        self.assertAlmostEqual(v["equity"], st["balance"])
        self.audit(st, v)

    def test_funding(self):
        st, _ = T.run(None, {"A": -0.10}, NOW, *feed({"A": 100.0}))
        before = st["balance"]
        st, v = T.run(st, {"A": -0.10}, NOW + 8 * 3_600_000, *feed({"A": 100.0}, [(NOW - 1, 0.5), (NOW + 3_600_000, 0.001)]))
        self.assertAlmostEqual(st["balance"] - before, 2000 * 0.001)        # 费率为正，空单收钱；开仓前的那次不算
        self.audit(st, v)

    def test_no_goal_keeps_positions(self):
        st, _ = T.run(None, {"A": 0.10}, NOW, *feed({"A": 100.0}))
        st, v = T.run(st, None, NOW + 1, *feed({"A": 120.0}))
        self.assertEqual((v["orders"], v["fresh"], len(st["positions"])), ([], False, 1))
        self.assertGreater(v["equity"], 20000)                              # 盈亏照样更新
        self.assertEqual(v["made"], P.iso(NOW))

    def test_missing_price_is_left_alone(self):
        st, _ = T.run(None, {"A": 0.10, "B": 0.10}, NOW, *feed({"A": 100.0, "B": 10.0}))
        st, v = T.run(st, {"C": 0.10, "D": 0.10}, NOW + 1, *feed({"A": 100.0, "B": 10.0, "C": 1.0, "D": 1.0}, bad=("A", "D")))
        self.assertEqual(set(st["positions"]), {"A", "C"})                  # A 没取到价格，先不平；D 没取到，先不开
        self.assertEqual({o["sym"] for o in v["orders"]}, {"B", "C"})
        self.assertEqual(len(v["warn"]), 2)


    def crash(self, steps, goal=None):
        """目标一直要 5% 的 A 多单，A 每次更新都跌四成：按比例补仓的话会越跌越买。返回每一步的 (状态, 页面数据, 时间)。"""
        px, t, goal = {"A": 100.0, "B": 10.0}, NOW, goal or {"A": 0.05, "B": -0.05}
        st, v = T.run(None, goal, t, *feed(px))
        for _ in range(steps):
            t, px["A"] = t + 8 * 3_600_000, px["A"] * 0.6
            st, v = T.run(st, goal, t, *feed(px))
            self.audit(st, v)
            yield st, v, t

    def test_loss_limit_stops_averaging_down(self):
        with mock.patch.object(T, "LOSS", 9.0):                              # 没有兜底
            acts, worst = [], 0.0
            for st, v, _ in self.crash(12):
                acts += [o["act"] for o in v["orders"]]
                worst = min([worst] + [q["net"] / v["equity"] for q in v["positions"]])
        self.assertGreater(acts.count("加多"), 2)
        self.assertLess(worst, -0.12)                                       # 单币仓位从没超过 5%，累计却亏了 12% 以上
        *_, (st, v, _) = self.crash(12)
        a = [c for c in st["closed"] if c["sym"] == "A"]
        self.assertEqual([c["why"] for c in a], ["兜底"])
        self.assertTrue(0.05 < -a[0]["pnl"] / 20000 < 0.055)
        self.assertEqual(set(st["positions"]), {"B"})                       # 目标还在要，也不再开；别的币照旧

    def test_loss_limit_order_and_ban(self):
        *_, (st, v, t) = self.crash(3)
        self.assertEqual([(o["sym"], o["act"], o["to"]) for o in v["orders"]], [("A", "平多", 0.0)])
        self.assertTrue(0.05 < v["orders"][0]["lost"] < 0.055)
        self.assertIn("14 天内不再做多", st["log"][-1]["note"])
        px = feed({"A": 20.0, "B": 10.0})
        days = lambda n: t + int(n * DAY)
        st, v = T.run(st, {"A": 0.05, "B": -0.05}, days(13.9), *px)
        self.assertNotIn("A", st["positions"])
        st2, v = T.run(json.loads(json.dumps(st)), {"A": 0.05, "B": -0.05}, days(14), *px)
        self.assertEqual(st2["positions"]["A"]["dir"], 1)                   # 满 14 天可以再开
        st, v = T.run(st, {"A": -0.05, "B": -0.05}, days(1), *px)
        self.assertEqual(st["positions"]["A"]["dir"], -1)                   # 反方向不受限制

    def test_loss_limit_edge(self):
        for px, hit in ((77.0, False), (76.0, True)):                       # 20% 仓位跌 23% 亏掉现有本金的 4.84%，跌 24% 亏 5.06%
            st, _ = T.run(None, {"A": 0.20}, NOW, *feed({"A": 100.0}))
            st, v = T.run(st, {"A": 0.20}, NOW + 1, *feed({"A": px}))
            self.assertEqual("A" not in st["positions"], hit, px)
        st, _ = T.run(None, {"A": -0.20}, NOW, *feed({"A": 100.0}))
        st, v = T.run(st, {"A": -0.20}, NOW + 1, *feed({"A": 130.0}))
        self.assertEqual([o["act"] for o in v["orders"]], ["平空"])          # 空单被拉爆也一样

    def test_loss_limit_counts_realized(self):
        """先减仓认亏约 2%，剩下的又亏约 3.6%：单看哪一段都不到 5%，合起来要触发。"""
        st, _ = T.run(None, {"A": 0.20}, NOW, *feed({"A": 100.0}))
        st, v = T.run(st, {"A": 0.05}, NOW + 1, *feed({"A": 85.0}))
        self.assertEqual([o["act"] for o in v["orders"]], ["减多"])
        st, v = T.run(st, {"A": 0.05}, NOW + 2, *feed({"A": 40.0}))
        self.assertEqual(st["closed"][-1]["why"], "兜底")
        self.assertTrue(0.05 < v["orders"][0]["lost"] < 0.065)

    def test_loss_limit_works_without_goal(self):
        st, _ = T.run(None, {"A": 0.20, "B": 0.20}, NOW, *feed({"A": 100.0, "B": 10.0}))
        st, v = T.run(st, None, NOW + 1, *feed({"A": 60.0, "B": 10.0}))
        self.assertEqual((v["fresh"], [o["sym"] for o in v["orders"]], set(st["positions"])), (False, ["A"], {"B"}))     # 数据没取全，兜底照样执行

    def test_delisted_coin_is_closed(self):
        st, _ = T.run(None, {"A": 0.10, "B": -0.10}, NOW, *feed({"A": 100.0, "B": 10.0}))
        st, v = T.run(st, {"A": 0.10, "B": -0.10}, NOW + 2 * DAY, *feed({"A": 110.0}, bad=("B",)))
        self.assertEqual(set(st["positions"]), {"A", "B"})                  # 两天没行情，先等着
        st, v = T.run(st, {"A": 0.10}, NOW + 4 * DAY, *feed({"A": 110.0}, bad=("B",)))
        self.assertEqual(set(st["positions"]), {"A"})
        self.assertEqual((st["closed"][0]["sym"], st["closed"][0]["why"], st["closed"][0]["exit"]), ("B", "下架", 10.0))
        self.audit(st, v)


class Data(unittest.TestCase):
    def test_put(self):
        b = T.put(None, {10: "1.5", 12: 2.0, 13: None})
        self.assertEqual(b, {"i": 10, "v": [1.5, None, 2.0]})
        self.assertEqual(T.put(b, {12: 3.0, 14: 4.0}), {"i": 10, "v": [1.5, None, 3.0, None, 4.0]})
        self.assertEqual(T.put(b, {}), b)
        self.assertIsNone(T.put(None, {}))
        self.assertEqual(len(T.put({"i": 0, "v": [1.0] * T.KEEP}, {T.KEEP: 2.0})["v"]), T.KEEP)

    def test_okx_pages(self):
        rows = [[str(i * H4), str(i)] for i in range(HI + 1, HI - 250, -1)]   # 新→旧，第一行还没走完
        def okx(path):
            end = int(path.split("end=")[1]) if "end=" in path else 1 << 62
            return [r for r in rows if int(r[0]) < end][:100]
        got = T.ls_okx(okx, "BTC", HI - 219, HI)
        self.assertEqual((min(got), max(got), len(got)), (HI - 219, HI, 220))
        self.assertEqual(got[HI], str(HI))

    def test_binance_index(self):
        day = dt.date(2027, 1, 2)
        i = int(dt.datetime(2027, 1, 2, tzinfo=dt.timezone.utc).timestamp() * 1000) // H4
        rows = [[f"{day} {h:02}:{m:02}:00", str(h + m / 100)] for h in range(24) for m in (0, 55)][::-1]      # 官方文件可能乱序
        with mock.patch.object(exchanges, "_zip_csv", lambda url: (["create_time", "count_long_short_ratio"], rows) if "2027-01-02" in url else None):
            got = T.ls_binance("BTC", i - 1, i + 11, "")
        self.assertEqual(got, {i - 1: "0.0", i: "4.0", i + 1: "8.0", i + 2: "12.0", i + 3: "16.0", i + 4: "20.0", i + 5: "23.55"})      # 0 点的值 = 前一格结束时的值

    def test_refresh_only_fetches_new(self):
        calls = []
        def fake(v):
            def f(*a):
                lo, hi = a[-2:] if v != "币安" else a[1:3]
                calls.append((v, lo, hi))
                return {i: 1.0 for i in range(lo, hi + 1)}
            return f
        cache = {}
        with mock.patch.object(T, "ls_okx", fake("OKX")), mock.patch.object(T, "ls_gate", fake("Gate")), mock.patch.object(T, "ls_binance", fake("币安")), mock.patch.object(T, "bn_prefix", lambda s, hi: ""):
            T.refresh(cache, None, ["BTC"], NOW)
            self.assertEqual({v: hi - lo + 1 for v, lo, hi in calls}, {"OKX": 367, "Gate": 367, "币安": 367})        # 第一次补 61 天
            calls.clear()
            T.refresh(cache, None, ["BTC"], NOW)
            self.assertEqual(calls, [])                                     # 没有新的 4 小时就不取
            T.refresh(cache, None, ["BTC"], NOW + 2 * H4)
            self.assertEqual(sorted(calls), [("Gate", HI + 1, HI + 2), ("OKX", HI + 1, HI + 2)])       # 同一天里币安没有新文件
        self.assertEqual(len(cache["OKX"]["BTC"]["v"]), 369)

    def test_refresh_survives_errors(self):
        def boom(*a):
            raise TimeoutError
        cache, logs = {"OKX": {"BTC": {"i": HI - 50, "v": [1.0] * 49}}}, []
        with mock.patch.object(T, "ls_okx", boom), mock.patch.object(T, "ls_gate", boom), mock.patch.object(T, "bn_prefix", boom):
            T.refresh(cache, None, ["BTC"], NOW, logs.append)
        self.assertEqual(len(cache["OKX"]["BTC"]["v"]), 49)                 # 旧数据还在
        self.assertEqual(len(logs), 3)

    def test_signals_drop_stale(self):
        up = [1 + i / 400 for i in range(400)]
        box = lambda late: {"i": HI - late - 399, "v": up}
        sig, src = T.signals({"OKX": {"A": box(3), "B": box(4)}, "Gate": {"A": {"i": HI - 399, "v": up[::-1]}}, "币安": {"B": box(9), "C": box(10)}}, ["A", "B", "C"], NOW)
        self.assertEqual(src, {"A": ["OKX", "Gate"], "B": ["币安"]})
        self.assertEqual(sig, {"A": 0.0, "B": -1.0})                        # A 两家相反，平均为 0

    def test_candidates(self):
        m = [{"symbol": s, "id": s} for s in ("btc", "usdt", "pepe", "btc", "none")]
        t = {"BTC-USDT-SWAP": {"volCcy24h": "10", "last": "5"}, "USDT-USDT-SWAP": {"volCcy24h": "999", "last": "1"}, "PEPE-USDT-SWAP": {"volCcy24h": "100", "last": "1"}}
        self.assertEqual(T.candidates(m, t, lambda r: r["id"] == "usdt"), ["PEPE", "BTC"])

    def test_universe(self):
        okx = lambda path: [[0, 0, 0, 0, 0, 0, 0, str(int(path.split("instId=C")[1].split("-")[0]) + 1), "1"]] * (74 if "C39" in path else 99)
        u = T.universe(okx, [f"C{i}" for i in range(40)], {"month": "2026-12"}, NOW)
        self.assertEqual((u["month"], u["syms"][0], len(u["syms"])), ("2027-01", "C38", 30))        # C39 天数不够
        self.assertIs(T.universe(None, [], u, NOW), u)                      # 当月不重选
        with self.assertRaises(RuntimeError):
            T.universe(okx, ["C1"], None, NOW)

    def test_daily_backfills_then_appends(self):
        today = NOW // DAY
        def okx(path):
            i = int(path.split("instId=C")[1].split("-")[0])
            if "candles" in path:
                c = closes(i / 10 - 1.5, 99)
                return [[str((today - k) * DAY), 0, 0, 0, str(c[99 - k]), 0, 0, 0, "0" if k == 0 else "1"] for k in range(100)]
            return [{"fundingTime": str((today - k) * DAY), "fundingRate": str(-0.0001 * i)} for k in range(30)]
        books, vol = T.daily(okx, SYMS, {}, NOW)
        self.assertEqual(list(books), [P.iso((today - k) * DAY)[:10] for k in range(6, -1, -1)])
        self.assertTrue(all(abs(sum(b.values())) < 1e-9 and b["C29"] > 0 > b["C0"] for b in books.values()))
        self.assertEqual(len(vol), 30)
        kept = {list(books)[1]: {"X": 1.0}}
        self.assertEqual(list(T.daily(okx, SYMS, kept, NOW)[0].values())[1], {"X": 1.0})     # 已经算过的日子不重算

    def test_daily_tolerates_a_few_missing(self):
        def okx(path, dead):
            i, today = int(path.split("instId=C")[1].split("-")[0]), NOW // DAY
            if i in dead:
                raise RuntimeError("Instrument ID doesn't exist")
            if "candles" in path:
                return [[str((today - k) * DAY), 0, 0, 0, str(c), 0, 0, 0, "1"] for k, c in zip(range(1, 100), closes(i / 10 - 1.5, 99)[::-1])]
            return [{"fundingTime": str((today - k) * DAY), "fundingRate": "0"} for k in range(30)]
        books, vol = T.daily(lambda q: okx(q, (1, 2, 3)), SYMS, {}, NOW)
        self.assertEqual((len(vol), len(books)), (27, 7))
        self.assertFalse({"C1", "C2", "C3"} & {s for b in books.values() for s in b})
        with self.assertRaises(RuntimeError):
            T.daily(lambda q: okx(q, (1, 2, 3, 4)), SYMS, {}, NOW)

    def test_daily_never_looks_ahead(self):
        """补算某一天，要和当天现场算的一模一样；没收盘的日线不能用。"""
        import random
        rg, day0 = random.Random(1), NOW // DAY
        px = {s: [100.0] for s in SYMS}
        for s in SYMS:
            for _ in range(120):
                px[s].append(px[s][-1] * (1 + rg.gauss(0, 0.05)))
        fr = {(s, k): rg.gauss(0, 1e-4) for s in SYMS for k in range(121)}
        def okx(now):
            t = now // DAY
            def f(path):
                s = path.split("instId=")[1].split("-")[0]
                if "candles" in path:
                    return [[str(d * DAY), 0, 0, 0, str(px[s][120 - (day0 - d)] if d < t else 1e6), 0, 0, 0, "1" if d < t else "0"] for d in range(t, t - 100, -1)]
                return [{"fundingTime": str(d * DAY), "fundingRate": str(fr[s, 120 - (day0 - d)])} for d in range(t, t - 20, -1)]
            return f
        now_books, vol = T.daily(okx(NOW), SYMS, {}, NOW)
        past_books, _ = T.daily(okx(NOW - 3 * DAY), SYMS, {}, NOW - 3 * DAY)
        for d in set(now_books) & set(past_books):
            self.assertEqual(now_books[d], past_books[d], d)
        self.assertEqual(len(set(now_books) & set(past_books)), 4)
        self.assertAlmostEqual(vol["C0"], hedge.strength(px["C0"][:120])[1])


class Step(unittest.TestCase):
    """整个流程，取数全部换成假的。"""
    def go(self, st=None, data=None, daily=None, sig=20, five=True):
        f = P.new_state(NOW, 1000.0)
        f["positions"] = {"C0": {"dir": -1, "qty": 2.0, "last": 100.0, "entry": 100.0}} if five else {}
        ls = {"代号": {"C29": "1000"}}
        px = {s: 1.0 for s in SYMS}
        ok = ({"2027-01-04": {"C29": 0.2, "C1": -0.2}}, {s: 0.05 for s in SYMS})
        with mock.patch.object(T, "universe", lambda okx, syms, cached, now: {"month": "2027-01", "syms": SYMS}), \
             mock.patch.object(T, "daily", daily or (lambda *a: ok)), mock.patch.object(T, "refresh", lambda *a: None), \
             mock.patch.object(T, "signals", lambda ls, syms, now: ({s: 1.0 for s in syms[:sig]}, {s: ["OKX"] for s in syms[:sig]})):
            return T.step(st, f if five is not None else None, data, ls, None, lambda: SYMS, NOW, *feed(px), lambda *a: None)

    def test_all_parts(self):
        st, v, data = self.go()
        self.assertTrue(v["fresh"])
        self.assertEqual(v["warn"], [])
        self.assertAlmostEqual(v["parts"]["C0"]["trend"], -0.2 * 0.47, 4)
        self.assertAlmostEqual(v["parts"]["C29"]["spread"], 0.2 * 0.66, 4)
        self.assertGreater(v["parts"]["C0"]["crowd"], 0)
        self.assertEqual(len(v["goal"]), 10)
        self.assertLessEqual(max(map(abs, v["goal"].values())), 0.20)
        self.assertEqual((data["day"], v["alias"], v["venues"]), ("2027-01-04", {"C29": "1000C29"}, {"OKX": 20, "Gate": 0, "币安": 0}))

    def test_bad_data_never_trades(self):
        def boom(*a):
            raise TimeoutError
        st, _, data = self.go()
        for kw in (dict(sig=15), dict(five=None), dict(data={"day": "2027-01-01", "books": data["books"], "vol": data["vol"]}, daily=boom), dict(data={}, daily=boom)):
            n = len(st["log"])
            st, v, _ = self.go(st, **{"data": data, **kw})
            self.assertEqual((v["fresh"], v["orders"], len(st["log"])), (False, [], n), kw)
            self.assertTrue(v["warn"])

    def test_yesterday_spread_still_works(self):
        def boom(*a):
            raise TimeoutError
        _, _, data = self.go()
        _, v, d2 = self.go(data={**data, "day": "2027-01-03"}, daily=boom)
        self.assertTrue(v["fresh"])
        self.assertEqual(d2["day"], "2027-01-03")                           # 下次更新再试


if __name__ == "__main__":
    unittest.main()
