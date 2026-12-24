"""python3 test_freeze.py：规则冻结期（到 paper.FREEZE["until"]）内，核对五仓策略的规则没有被改动。

失败时不要改这里的数字让它通过：先告诉用户改了什么、为什么；用户同意提前解冻，才更新下面的值，
同时把 paper.FREEZE 的 since 改成新的开始时间（之前的平仓记录不再计入 200 笔）。修错（数据源、显示、记账）不受限制。
"""
import re, unittest
import levels, paper, superscore

RULES = {
    "account": ("paper_five", "paper_five.json", "五仓策略", 5, 10),
    "opts": {"max_pos": 5, "risk": 0.015, "with_btc": True},      # 起始资金不算规则：2026-12-24 用户要求改回 $20,000，和其他账户一起重新开始
    "exit": (0, 2.0, 2.0, 0.5, 0.08, 5.0, 24),
    "items": ["trend", "ma", "week", "rsi", "oi", "ls", "macro", "power", "brk", "whale", "cost", "avwap"],
    "levels": (1.5, 2.0, 3),
}


class Freeze(unittest.TestCase):
    def test_rules(self):
        self.assertEqual(paper.MAIN, "paper_five")
        self.assertEqual(paper.SIGNAL[paper.MAIN], "paper_super")
        self.assertEqual(next(a for a in paper.ACCOUNTS if a[0] == paper.MAIN), RULES["account"])
        self.assertEqual(paper.OPTS[paper.MAIN], RULES["opts"])
        self.assertEqual((paper.EXIT, paper.STOP_ATR, paper.TP1_R, paper.TP1_FRAC, paper.MAX_HEAT, paper.MAX_LEV, paper.COOL_H), RULES["exit"])
        self.assertEqual([k for _, _, ks in superscore.GROUPS for k in ks], RULES["items"])
        self.assertEqual((levels.STRONG_X, levels.NEAR_ATR, levels.BREAK_DAYS), RULES["levels"])

    def test_page_matches(self):
        """网页计算器里手写的两个数要和账户一致。"""
        m = re.search(r"risk: ([\d.]+), max_pos: (\d+)\}", open("dashboard.html").read())
        self.assertEqual((float(m[1]), int(m[2])), (RULES["opts"]["risk"], RULES["opts"]["max_pos"]))


if __name__ == "__main__":
    unittest.main()
