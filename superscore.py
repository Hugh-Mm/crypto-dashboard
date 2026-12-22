"""超级评分：15 条所有币共用的标准，5 组每组 3 条，直接相加，满分 ±15。只展示，不影响评分矩阵和纸上交易。

期权、机构持仓只有 BTC、ETH 有，不计分，只作附加参考。每次更新把超级分、矩阵总分和价格记入
data/super_log.json，3 天和 7 天后和实际涨跌对照。
"""
import math, time
import paper
from overview import tally

GROUPS = [("trend", "趋势", ["trend", "ma", "week"]), ("flow", "资金动能", ["rsi", "cvd", "oi"]), ("mood", "情绪环境", ["funding", "ls", "macro"]),
          ("place", "位置", ["space", "power", "brk"]), ("big", "大资金", ["whale", "cost", "avwap"])]
NAMES = {"trend": "价格与 EMA50", "ma": "均线", "week": "周线突破", "rsi": "RSI", "cvd": "现货 CVD", "oi": "持仓量", "funding": "资金费率", "ls": "散户多空比",
         "macro": "宏观", "space": "空间", "power": "强度", "brk": "突破", "whale": "链上大户", "cost": "多空成本", "avwap": "锚定均价"}
LEAN, STRONG, MIN_ITEMS = 5, 8, 12       # 少于 12 条有数据时不给结论
SPLIT = 3                                # 多空两边都至少 3 分、合计又没到 ±5 时标为“分歧”
# 历史检验（2023-10 至 2026-12，9 个币）：key 关键，help 有帮助但靠少数大行情或不够显著，weak 没有判断力，pair 单独没用、和均线搭配有用，none 没有历史数据
PROOF = {"trend": "key", "ma": "key", "rsi": "key", "ls": "key", "power": "help", "avwap": "help", "week": "help", "oi": "help", "cost": "help", "brk": "help",
         "cvd": "help", "space": "weak", "funding": "pair", "macro": "none", "whale": "none"}
HORIZONS = (3, 7)
KEEP_DAYS = 200


def verdict(t):
    return ("强偏多" if t >= STRONG else "偏多" if t >= LEAN else "强偏空" if t <= -STRONG else "偏空" if t <= -LEAN else "中性")


def row(c, m):
    v = (c.get("levels") or {}).get("view") or {"items": {}, "why": {}}
    mv = m.get("macro_view") or {}
    it, why = {**c["score"]["items"], **v["items"]}, {**c["score"]["why"], **v["why"]}
    if mv.get("n"):
        it["macro"], why["macro"] = mv["dir"], f"宏观 {mv['n']} 项：{tally(mv['items'])}，{mv['verdict']}（所有币相同）"
    keys = [k for _, _, ks in GROUPS for k in ks]
    it = {k: it[k] for k in keys if it.get(k) is not None}
    t = sum(it.values())
    extra = {n: s["total"] for n, src in (("期权", "options"), ("机构", "cftc")) if (s := ((m.get(src) or {}).get(c["sym"]) or {}).get("score")) and s.get("total") is not None}
    ok = len(it) >= MIN_ITEMS
    bull, bear = sum(v > 0 for v in it.values()), sum(v < 0 for v in it.values())
    split = ok and min(bull, bear) >= SPLIT and abs(t) < LEAN
    td = it.get("trend", 0) + it.get("ma", 0)          # 分歧时看趋势和均线
    lean = (td > 0) - (td < 0)
    cb, cn = paper.combo(c["score"]["items"])
    return {"combo": cb if cn >= paper.COMBO_MIN else None, "sym": c["sym"], "tier": c["tier"], "price": c["price"], "total": t, "n": len(it), "verdict": ("分歧" if split else verdict(t)) if ok else "数据不全",
            "bull": bull, "bear": bear, "split": split, "lean": lean,
            "dir": (1 if t >= LEAN else -1 if t <= -LEAN else 0) if ok else 0, "items": it, "why": {k: why.get(k, "") for k in it},
            "groups": {g: sum(it.get(k, 0) for k in ks) for g, _, ks in GROUPS}, "matrix": c["score"]["total"], "extra": extra}


def corr(x, y):
    n = len(x)
    if n < 3:
        return None
    mx, my = sum(x) / n, sum(y) / n
    d = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / d if d else None


def evaluate(log):
    """用后来的记录当作 3 天 / 7 天后的价格（±6 小时），比较超级分和矩阵总分。"""
    out = {}
    for h in HORIZONS:
        S, M, F = [], [], []
        for i, r in enumerate(log):
            goal = r["ts"] + h * 86400
            c = [q for q in log[i + 1:] if abs(q["ts"] - goal) <= 6 * 3600]
            if not c:
                continue
            q = min(c, key=lambda q: abs(q["ts"] - goal))
            for s, (a, b, p) in r["r"].items():
                if s in q["r"] and p and q["r"][s][2]:
                    S.append(a); M.append(b); F.append((q["r"][s][2] / p - 1) * 100)
        def side(v, th):
            u, d = [f for a, f in zip(v, F) if a >= th], [f for a, f in zip(v, F) if a <= -th]
            avg = lambda z: sum(z) / len(z) if z else None
            return {"corr": corr(v, F), "bull_n": len(u), "bull_avg": avg(u), "bear_n": len(d), "bear_avg": avg(d),
                    "hit": (sum(f > 0 for f in u) + sum(f < 0 for f in d)) / (len(u) + len(d)) * 100 if u or d else None}
        out[str(h)] = {"n": len(F), "avg": sum(F) / len(F) if F else None, "super": side(S, LEAN), "matrix": side(M, 3)}
    return out


def build(d, log, now=None):
    """返回 (页面数据, 新的记录)。"""
    now = int(now or time.time())
    rows = sorted((row(c, d["market"]) for c in d["coins"]), key=lambda r: (-r["total"], -r["matrix"]))
    log = [r for r in log or [] if r["ts"] > now - KEEP_DAYS * 86400]
    log.append({"ts": now, "r": {r["sym"]: [r["total"], r["matrix"], r["price"]] for r in rows if r["n"] >= MIN_ITEMS}})
    return {"rows": rows, "groups": [{"key": k, "name": n, "items": [{"key": x, "name": NAMES[x], "proof": PROOF[x]} for x in ks]} for k, n, ks in GROUPS],
            "lean": LEAN, "strong": STRONG, "combo_entry": paper.COMBO_ENTRY, "since": log[0]["ts"], "runs": len(log), "eval": evaluate(log)}, log
