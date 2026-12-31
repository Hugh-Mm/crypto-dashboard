"""python3 test_report.py：数据不全时汇报也要能打印完（不联网）。"""
import contextlib, copy, io, json, unittest
import report as R

ISSUE = [{"title": "同步我的持仓", "created_at": "2026-12-22T17:56:15Z", "body": "```json\n" + json.dumps([{"id": "p1abc", "sym": "GONE", "dir": -1, "qty": 2, "entry": 10, "stop": 12}]) + "\n```"}]


class T(unittest.TestCase):
    def setUp(self):
        self.sh = R.sh

    def tearDown(self):
        R.sh = self.sh

    def mine(self, login, sup, px):
        com = [{"user": {"login": login}, "body": "<!-- keys mine:p1abc:止损 -->"}]
        R.sh = lambda *a: json.dumps(com if "comments" in a[-1] else ISSUE)
        with contextlib.redirect_stdout(io.StringIO()) as f:
            R.mine(sup, px)
        return f.getvalue()

    def test_coin_left_list(self):
        self.assertIn("已不在 15 币名单", self.mine("x", {}, {}))

    def test_only_bot_comments_count(self):
        self.assertIn("要处理：止损", self.mine("github-actions[bot]", {}, {"GONE": 11}))
        self.assertNotIn("要处理", self.mine("stranger", {}, {"GONE": 11}))

    def test_missing_blocks(self):
        d = json.load(open("data/latest.json"))
        for k in ("super", "paper_five", "paper_c5", "paper_cmp"):
            d[k] = None
        d["market"]["hl_whales"] = None
        prev, mine, load = R.previous, R.mine, R.json.load
        R.previous, R.mine, R.json.load = lambda *a: copy.deepcopy(d), lambda *a: None, lambda f: d
        try:
            with contextlib.redirect_stdout(io.StringIO()) as f:
                R.main(True)
        finally:
            R.previous, R.mine, R.json.load = prev, mine, load
        self.assertIn("没取到", f.getvalue())
        self.assertIn("超级评分", f.getvalue())


if __name__ == "__main__":
    unittest.main()
