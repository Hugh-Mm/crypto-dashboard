"""python3 test_notify.py：离线检查提醒的触发和去重。"""
import copy, unittest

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


if __name__ == "__main__":
    unittest.main()
