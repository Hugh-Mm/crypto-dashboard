"""python3 test_notify.py：离线检查提醒的触发和去重。"""
import copy, datetime as dt, unittest
from unittest import mock

import notify as N
import paper as P
from test_paper import T0, H, bars, coin


def account(total=-4):
    st, _ = P.run(None, [coin(total=total)], T0, lambda s, since: bars(T0, (), 100.0), lambda s, t: [])
    return st


class T(unittest.TestCase):
    def ev(self, st, rows=(), now=T0 + H, last=100.0):
        return N.events([("paper", "矩阵账户", st)], lambda s, since: (bars(since, rows, last), "OKX"), now)[0]

    def test_open(self):
        e = self.ev(account())
        self.assertEqual([k for k, _ in e], ["paper:1:开空"])
        self.assertIn("矩阵账户：BTC 开空，价格 100.00", e[0][1])

    def test_stop_seen_before_update_has_same_key_after(self):
        st, hit = account(), [(100, 111, 99, 110)]
        before = copy.deepcopy(st)
        early = self.ev(st, hit)
        self.assertEqual(st, before)                      # 只在副本上算，不改账户
        self.assertEqual([k for k, _ in early], ["paper:1:开空", "paper:1:止损"])
        self.assertIn("盈亏 −$203", early[1][1])
        done, _ = P.run(st, [coin()], T0 + H, lambda s, since: bars(since or T0, hit, 110.0), lambda s, t: [])
        self.assertEqual([k for k, _ in self.ev(done)], [k for k, _ in early])   # 正式更新后编号不变，不会重发

    def test_half(self):
        self.assertEqual([k for k, _ in self.ev(account(), [(100, 100, 79, 82)], last=82.0)], ["paper:1:开空", "paper:1:2R 平一半"])

    def test_old_events_and_old_format_skipped(self):
        self.assertEqual(self.ev(account(), now=T0 + 30 * H), [])
        st = account()
        del st["log"][0]["pid"]
        self.assertEqual(self.ev(st), [])

    def test_no_price(self):
        def bad(s, since):
            raise OSError("x")
        self.assertEqual([k for k, _ in N.events([("paper", "矩阵账户", account())], bad, T0 + H)[0]], ["paper:1:开空"])

    def test_dedupe_trusts_only_bot(self):
        text = N.body("me", [("paper:1:开空", "甲"), ("paper:2:止损", "乙")])
        self.assertTrue(text.startswith("@me 甲"))
        self.assertEqual(N.sent_keys([{"user": {"login": N.BOT}, "body": text}]), {"paper:1:开空", "paper:2:止损"})
        self.assertEqual(N.sent_keys([{"user": {"login": "someone"}, "body": text}]), set())


class Trio(unittest.TestCase):
    """每日单子：有单才发。"""
    O = [{"sym": "XRP", "act": "减空", "from": -0.2, "to": -0.1, "price": 0.7}, {"sym": "WLD", "act": "开多", "from": 0.0, "to": 0.094, "price": 0.2},
         {"sym": "ADA", "act": "平空", "from": -0.05, "to": 0.0, "price": 0.1}, {"sym": "SOL", "act": "平空", "from": -0.12, "to": 0.0, "price": 82.0, "lost": 0.053}]

    def ev(self, orders, hours=0.1):
        t = int(dt.datetime(2027, 1, 2, 16, 8, tzinfo=dt.timezone.utc).timestamp() * 1000)
        return N.trio_events({"updated": "2027-01-02 16:08", "orders": orders}, int(t + hours * H))

    def test_only_with_orders(self):
        self.assertEqual(self.ev([]), [])
        self.assertEqual(N.trio_events(None, T0), [])
        k, t = self.ev(self.O)[0]
        self.assertEqual((k, len(self.ev(self.O))), ("trio:2027-01-02T16:08", 1))      # 几笔单也只发一条
        self.assertTrue(t.startswith("每日单子 4 笔：平空 SOL（触发兜底，全部平掉）、减空 XRP 到本金的 10.0%、开多 WLD 到本金的 9.4%、平空 ADA 全部"), t)
        self.assertIn("#trio", t)

    def test_sent_once(self):
        e = self.ev(self.O)
        sent = N.sent_keys([{"user": {"login": N.BOT}, "body": N.body("me", e)}])
        self.assertEqual([x for x in self.ev(self.O, 3) if x[0] not in sent], [])      # 同一次更新，3 小时后再查也不重发

    def test_old_list_not_sent(self):
        self.assertEqual(len(self.ev(self.O, 5.9)), 1)
        self.assertEqual(self.ev(self.O, 6.1), [])

    def test_switch(self):
        with mock.patch.object(N, "TRIO", False):
            self.assertEqual(self.ev(self.O), [])


def issue(rows):
    import json
    return "说明\n```json\n" + json.dumps(rows) + "\n```"


ROW = {"id": "pabc123", "sym": "NEAR", "dir": -1, "entry": 100, "qty": 10, "stop": 110, "tp1": 80, "be": 99.8, "half": False, "checked": T0}


class Mine(unittest.TestCase):
    def run_(self, rows, sent=None, total=-3, row=ROW, now=T0 + H):
        e = N.mine_events(N.parse_mine(issue([row])), sent or {}, {"NEAR": total}, lambda s, since: (bars(T0, rows, 100.0), "OKX"), now)
        return [k.split(":", 2)[2] for k, _ in e], [t for _, t in e]

    def test_parse(self):
        self.assertEqual(N.parse_mine(issue([])), [])
        self.assertEqual(N.parse_mine(issue([ROW]))[0]["sym"], "NEAR")
        for bad in ({"dir": 2}, {"entry": "x"}, {"sym": "<b>"}, {"qty": 0}, {"stop": float("inf")}, {"id": "a:b c d"}):
            self.assertIsNone(N.parse_mine(issue([{**ROW, **bad}])))
        self.assertIsNone(N.parse_mine("随便写的"))

    def test_quiet(self):
        self.assertEqual(self.run_([(100, 105, 95, 100)])[0], [])

    def test_stop(self):
        k, t = self.run_([(100, 111, 99, 110)])
        self.assertEqual(k, ["止损"])
        self.assertIn("约亏 $100", t[0])
        self.assertEqual(self.run_([(100, 111, 99, 110)], {"mine:pabc123:止损": T0})[0], [])

    def test_half_then_breakeven_across_runs(self):
        k, t = self.run_([(100, 100, 79, 82)])
        self.assertEqual(k, ["2R"])
        self.assertIn("5 NEAR，约赚 $100", t[0])
        sent = {"mine:pabc123:2R": T0 + P.BAR}
        self.assertEqual(self.run_([(100, 100, 79, 82), (82, 90, 81, 85)], sent)[0], [])
        self.assertEqual(self.run_([(100, 100, 79, 82), (82, 100, 81, 99)], sent)[0], ["保本止损"])

    def test_same_bar_is_stop(self):
        self.assertEqual(self.run_([(100, 111, 79, 100)])[0], ["止损"])

    def test_half_of(self):
        self.assertEqual([N.half_of(0.13, 0.01), N.half_of(5, 1), N.half_of(0.001, 0.001), N.half_of(3, None)], [0.06, 2, 0.001, 1.5])

    def test_stale(self):
        t = lambda s: int(__import__("datetime").datetime.fromisoformat(s + "+00:00").timestamp() * 1000)
        self.assertEqual(N.stale_events("2026-12-22 16:09", t("2026-12-23T02:00:00")), [])
        e = N.stale_events("2026-12-22 16:09", t("2026-12-23T02:20:00"))
        self.assertEqual((len(e), e[0][0]), (1, "stale:2026-12-22T16:09"))

    def test_super_totals(self):
        self.assertEqual(N.super_totals({"super": {"rows": [{"sym": "BNB", "total": -5, "n": 15}, {"sym": "ADA", "total": 1, "n": 9}]}}), {"BNB": -5})
        self.assertEqual(N.super_totals({}), {})

    def test_score_exit_once(self):
        self.assertEqual(self.run_([], total=0)[0], ["分数退出"])
        self.assertEqual(self.run_([], {"mine:pabc123:分数退出": T0}, total=1)[0], [])
        self.assertEqual(self.run_([(100, 111, 99, 110)], total=0)[0], ["止损"])


if __name__ == "__main__":
    unittest.main()
