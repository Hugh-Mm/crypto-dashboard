"""python3 test_freeze.py：规则冻结期（到 paper.FREEZE["until"]）内，核对五仓策略的规则没有被改动。

另外核对 freeze.json：所有账户用到的规则函数和常量的指纹（2026-12-24 起 13 个账户全部冻结；2027-01-02 加入的数王策略和它的三个测试账户从加入起冻结）。
修错后运行 python3 test_freeze.py update "原因"，会更新指纹并记下日期和原因。

失败时不要改这里的数字让它通过：先告诉用户改了什么、为什么；用户同意提前解冻，才更新下面的值，
同时把 paper.FREEZE 的 since 改成新的开始时间（之前的平仓记录不再计入 200 笔）。修错（数据源、显示、记账）不受限制。
"""
import ast, datetime as dt, hashlib, json, os, re, sys, unittest
import levels, paper, superscore

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "freeze.json")
# 每个文件里和规则有关的函数（包括 collect.main 里面的小函数）；None 表示全部。取数和显示用的不算
FUNCS = {
    "paper.py": ["atr_closed", "new_state", "_reduce", "_fund", "replay", "_gross", "_equity", "_whale_bar", "heat", "combo", "time_limits", "run", "run_whale"],
    "hedge.py": ["week", "universe", "strength", "_rank", "book", "targets", "enough", "due", "run", "run_both", "fetch"],
    "superscore.py": ["row", "tested"],
    "trio.py": ["pctile", "crowd", "crowd_weights", "spread_weights", "mean", "trend_weights", "blend", "pick", "plan", "run", "candidates", "universe", "daily", "signals", "step"],
    "mix.py": ["king", "split", "step"],
    "levels.py": None,
    "macro.py": ["sign", "verdict", "corr", "rates", "fund_position", "commodity", "kalshi", "tone", "fed_view", "crypto_view"],
    "whales.py": ["is_crypto", "_window", "aggregate", "coin_view"],
    "collect.py": ["ema", "rsi_series", "sma_series", "last_cross", "percentile", "weekly_breakout", "score", "looks_excluded", "select_universe", "signal", "hedge_data", "tested_scores", "run_hedge", "go", "run_mix"],
}
SKIP = {"UA", "ROOT", "DATA", "STATE", "FREEZE", "NAMES", "PROOF", "LOG_V", "HORIZONS", "KEEP_DAYS", "SPLIT", "LB", "INFO", "SHOW", "ITEMS"}      # 不是交易规则的常量


def fingerprint():
    """{文件:名字: 指纹}。只看源码文字，空行、缩进和整行注释不算。"""
    out = {}
    for f, names in FUNCS.items():
        src = open(os.path.join(HERE, f)).read()
        tree = ast.parse(src)
        text = lambda n: "\n".join(l.strip() for l in ast.get_source_segment(src, n).splitlines() if l.strip() and not l.strip().startswith("#"))
        sha = lambda t: hashlib.sha1(t.encode()).hexdigest()[:12]
        top = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
        found = {n.name: sha(text(n)) for n in (top if names is None else [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names])}
        for x in names or []:
            found.setdefault(x, "没有了")
        for n in tree.body:
            if isinstance(n, ast.Assign):
                k = ast.unparse(n.targets[0]).strip("()")
                if k.isupper() and not set(re.findall(r"\w+", k)) & SKIP:
                    found[k] = t if len(t := text(n.value)) <= 120 else sha(t)
        out.update({f"{f}:{k}": v for k, v in found.items()})
    out["paper.OPTS 实际值"] = repr(paper.OPTS)
    return out


def changed():
    """和冻结时不一样的规则名字；没有就是空列表。"""
    a, b = json.load(open(FILE))["rules"], fingerprint()
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def update(why):
    old = json.load(open(FILE)) if os.path.exists(FILE) else {"rules": {}, "changes": []}
    diff = changed() if old["rules"] else ["全部"]
    old["changes"].append({"date": f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M}", "why": why, "what": diff})
    json.dump({"rules": fingerprint(), "changes": old["changes"]}, open(FILE, "w"), ensure_ascii=False, indent=1)
    print("已更新：", "、".join(diff) or "没有变化")

RULES = {
    "account": ("paper_five", "paper_five.json", "五仓策略", 5, 10),
    "opts": {"max_pos": 5, "risk": 0.015, "with_btc": True},      # 起始资金不算规则：2026-12-24 用户要求改回 $20,000，和其他账户一起重新开始
    "exit": (0, 2.0, 2.0, 0.5, 0.08, 5.0, 24),
    "items": ["trend", "ma", "week", "rsi", "oi", "ls", "macro", "power", "brk", "whale", "cost", "avwap"],
    "levels": (1.5, 2.0, 3),
}


class Freeze(unittest.TestCase):
    def test_all_accounts(self):
        self.assertEqual(changed(), [], "冻结的规则被改动了")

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
    if sys.argv[1:2] == ["update"]:
        update(sys.argv[2])
    else:
        unittest.main()
