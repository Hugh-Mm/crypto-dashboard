"""python3 test_overview.py：检查总览的汇总、变化、重点币和事件。"""
import copy, datetime as dt, unittest
import overview as O


def coin(sym, total, view=0, tier="core", dist=5.0, brk=0):
    v = {"total": view, "dir": 1 if view >= 2 else -1 if view <= -2 else 0, "verdict": "", "items": {"brk": brk}, "why": {"brk": "x"}}
    return {"sym": sym, "tier": tier, "score": {"total": total, "items": {"oi": total}},
            "levels": {"price": 100, "atr1d": 10, "view": v, "support": [], "resistance": [{"lo": 100 + dist, "hi": 120, "label": "强", "strength": 3}]}}


def data(coins, **m):
    return {"generated_utc": "2026-12-22 08:09", "coins": coins, "events": [], "paper": None, "tracking": {}, "market": m}


NOW = dt.datetime(2026, 12, 22, 8, 9, tzinfo=dt.timezone.utc)


class T(unittest.TestCase):
    def test_boards_with_nothing_else(self):
        b = O.boards(data([coin(f"C{i}", -4 if i < 5 else 0) for i in range(10)]))
        self.assertEqual([x["dir"] for x in b], [-1, 0, None, None, None, None])
        self.assertEqual(O.headline(b)["text"], "1 个偏空，1 个中性，没有偏多")

    def test_whales_need_both_lists(self):
        w = lambda a, b: O.boards(data([coin("A", 0)], hl_whales={"allTime": {"long_total": a, "short_total": 100 - a}, "month": {"long_total": b, "short_total": 100 - b}}))[4]["dir"]
        self.assertEqual([w(20, 10), w(20, 50), w(80, 70)], [-1, 0, 1])

    def test_changes(self):
        a = data([coin("A", -3), coin("B", 0), coin("C", -3), coin("W", 0, tier="watch")])
        b = data([coin("A", -2), coin("B", -1), coin("C", -5), coin("W", -6, tier="watch")])
        self.assertEqual([(c["title"], c["dir"]) for c in O.changes(a, b, O.boards(b)) if c["tab"] == "matrix" and "板块" not in c["title"]], [("A：偏空 → 观望", 1), ("C：多空变化较大", -1)])
        self.assertEqual(O.changes(a, copy.deepcopy(a), O.boards(a)), [])
        self.assertEqual(O.changes(None, a, O.boards(a)), [])
        c = data([coin("A", -3, brk=-1), coin("B", 0), coin("C", -3)])
        self.assertEqual([x["title"] for x in O.changes(a, c, O.boards(c))], ["A跌破支撑"])

    def test_tally(self):
        self.assertEqual([O.tally({"a": -1, "b": 1, "c": -1, "d": None}), O.tally({"a": 0}), O.tally({"a": 1})], ["空 2、多 1", "无信号", "多 1"])

    def test_paper_opens_grouped(self):
        l = lambda s, act, pnl=None: {"t": "2026-12-22 09:00", "sym": s, "act": act, "price": 1.5, "pnl": pnl}
        a, b = data([coin("A", 0)]), data([coin("A", 0)])
        a["paper_five"], b["paper_five"] = {"updated": "2026-12-22 08:00", "log": []}, {"log": [l("X", "开空"), l("Y", "开空"), l("Z", "止损", -9.0)]}
        self.assertEqual([(c["title"], c["text"]) for c in O.changes(a, b, O.boards(b))], [("五仓策略：开空 2 笔", "Y 1.5，X 1.5"), ("五仓策略：Z 止损", "价格 1.5，盈亏 −$9.00")])

    def test_paper_stop_in_last_bar(self):
        """止损记的是 K 线开始时间 07:55，早于上次更新 07:58，也要列出来；上次已经有的不重复列。"""
        l = lambda s, t: {"t": t, "sym": s, "act": "止损", "price": 1.5, "pnl": -1.0}
        a, b = data([coin("A", 0)]), data([coin("A", 0)])
        a["paper_five"], b["paper_five"] = {"updated": "2026-12-22 07:58", "log": [l("Y", "2026-12-22 07:50")]}, {"log": [l("X", "2026-12-22 07:55"), l("Y", "2026-12-22 07:50")]}
        self.assertEqual([c["title"] for c in O.changes(a, b, O.boards(b))], ["五仓策略：X 止损"])

    def test_focus(self):
        f = O.focus(data([coin("A", -6, -4), coin("B", 4, -3), coin("C", 0, 0, dist=0.5), coin("D", 3, 1)]))
        self.assertEqual([(x["sym"], x["tag"]) for x in f], [("A", "信号最强"), ("B", "信号打架"), ("C", "靠近压力")])
        self.assertEqual(O.focus(data([coin("A", 0)])), [])
        d = data([coin("A", -6), coin("B", 0)])                          # 有超级评分时以它为准
        d["super"] = {"rows": [{"sym": "A", "total": -1, "items": {"trend": -1}}, {"sym": "B", "total": -4, "items": {"trend": -1, "ma": -1, "rsi": -1, "oi": -1}}]}
        f = O.focus(d)
        self.assertEqual((f[0]["sym"], f[0]["tag"], f[0]["text"][:4]), ("B", "信号最强", "超级 空"))

    def test_events(self):
        e = O.events(data([], fed={"odds": {"meetings": [{"utc": "2027-01-27 18:59", "hike": 80, "hold": 19, "cut": 1}]}}), NOW)
        self.assertEqual([x["utc"] for x in e], ["2026-12-28 00:00", "2027-01-27 19:00"])
        self.assertEqual(O.events(data([]), NOW.replace(day=28, hour=0, minute=5))[0]["utc"], "2027-01-04 00:00")


if __name__ == "__main__":
    unittest.main()
