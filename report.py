"""打印定时汇报的要点（时间为北京时间）。python3 report.py full 为每天一次的完整版，和一天前比；不加 full 和上一次更新比。旧数据取自 git 历史里的 data/latest.json。"""
import datetime as dt, json, re, subprocess, sys

import mix, paper

bj = lambda t: (dt.datetime.strptime(t, "%Y-%m-%d %H:%M") + dt.timedelta(hours=8)).strftime("%m-%d %H:%M")
sh = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout
side = lambda d: "多" if d > 0 else "空"


def previous(gen, hours=0):
    """比 gen 早至少 hours 小时的最近一份；没有那么早的就用找到的最早一份。"""
    ms = lambda t: dt.datetime.strptime(t, "%Y-%m-%d %H:%M")
    d = None
    for h in sh("git", "log", "-20", "--format=%h", "--", "data/latest.json").split():
        x = json.loads(sh("git", "show", f"{h}:data/latest.json"))
        if x["generated_utc"] < gen:
            d = x
            if ms(gen) - ms(x["generated_utc"]) >= dt.timedelta(hours=hours):
                break
    return d


def mine(sup, o):
    """用户最近一次同步的持仓里，哪些要处理。"""
    try:
        x = json.loads(sh("gh", "api", "repos/Hugh-Mm/crypto-dashboard/issues?state=all&creator=Hugh-Mm&per_page=5"))
        i = next(q for q in x if q["title"] == "同步我的持仓")
        rows = json.loads(re.search(r"```\w*\s*(\[.*?\])\s*```", i["body"], re.S)[1])
        said = "".join(c["body"] for c in json.loads(sh("gh", "api", f"repos/Hugh-Mm/crypto-dashboard/issues/1/comments?per_page=100&since={i['created_at']}")) if c["user"]["login"] == "github-actions[bot]")   # 仓库是公开的，别人的评论不算
    except Exception as e:
        return print("用户持仓没读到：", type(e).__name__)
    print(f"用户持仓（同步于 {bj(i['created_at'][:16].replace('T', ' '))}）")
    for p in rows:
        s, px = sup.get(p["sym"], {}), o.get(p["sym"])
        f = [n for n in ("止损", "2R", "保本止损", "分数退出") if f"mine:{p['id']}:{n}" in said]
        if s.get("n", 0) >= 10 and p["dir"] * s["total"] <= 0 and "分数退出" not in f:
            f.append("分数退出")
        now = f"现{px:g}" if px else "已不在 15 币名单，没有现价"
        gain = f" 约{p['dir'] * (px - p['entry']) * p['qty']:+.2f}" if px else ""
        print(f"  {p['sym']} {side(p['dir'])} {p['qty']:g} 开{p['entry']:g} {now} 止损{p['stop']:g} 超级分{s.get('total')}{gain}" + (f"  ← 要处理：{'、'.join(f)}" if f else ""))


def main(full):
    d = json.load(open("data/latest.json"))
    o = previous(d["generated_utc"], 20 if full else 0) or d       # 每天的更新早晚差几分钟，按 20 小时找昨天同一档
    new = lambda k: [l for l in d[k]["log"][::-1] if l not in (o.get(k) or d[k])["log"]]
    C, P = ({c["sym"]: c for c in x["coins"]} for x in (d, o))
    S, S0 = ({r["sym"]: r for r in (x.get("super") or {}).get("rows", [])} for x in (d, o))
    print(f"更新于 {bj(d['generated_utc'])}，上一份 {bj(o['generated_utc'])}，采集 {d['elapsed_s']} 秒")
    T, T0 = (x["BTC"]["score"]["items"].get("trend") for x in (C, P))
    print(f"BTC {C['BTC']['price']:g}，趋势 {T}" + ("" if T == T0 else f"（原来 {T0}，方向变了）"), "| 名单", "无调整" if {(s, c['tier']) for s, c in C.items()} == {(s, c['tier']) for s, c in P.items()} else f"有调整 {d['events']}")
    try:
        import test_freeze
        bad = test_freeze.changed()
    except Exception as e:
        bad = [f"没核对成（{type(e).__name__}）"]
    print("规则冻结：", "和冻结时一致" if not bad else "规则被改动 " + "、".join(bad))
    x = d.get("paper_trio")
    if x:
        put = lambda q: f"{q['act']} {q['sym']}" + (f" 到本金 {abs(q['to']) * 100:.1f}%" if q["to"] else " 全部") + ("（触发兜底）" if q.get("lost") else "")
        print(f"数王策略（每日单子）：${x['equity']:.2f}（{x['pnl_pct']:+.2f}%），最大回撤 {x['max_dd']:.2f}%，总仓位 {x['lev'] or 0:.2f} 倍（多 {x['longs'] * 100:.0f}%｜空 {x['shorts'] * 100:.0f}%）", *x["warn"])
        print("  这次要下的单：" + ("；".join(map(put, x["orders"])) or ("不用下单" if x["fresh"] else "数据没取全，仓位不动")))
        print("  做完后的仓位：" + ("，".join(f"{p['sym']} {side(p['dir'])} {abs(p['w']) * 100:.1f}%" for p in sorted(x["positions"], key=lambda p: -abs(p["w"]))) or "空仓"))
        past = [l for l in new("paper_trio") if l["t"] != x["updated"]]
        if past:
            print("  上一份汇报之后、这次之前的单：" + "；".join(f"{bj(l['t'])} {l['sym']} {l['act']} {l['note']}" for l in past))
    if any(d.get(k) for k, *_ in mix.ACCOUNTS):
        print("数王的测试账户：" + "，".join(f"{n} {v['pnl_pct']:+.2f}%/回撤{v['max_dd']:.1f}%" if (v := d.get(k)) else f"{n} 这次没算出来" for k, _, n, *_ in mix.ACCOUNTS))
    mine(S, {s: c["price"] for s, c in C.items()})
    for k, n in (("paper_five", "五仓策略"), ("paper_c5", "组合加码")):
        x = d.get(k)
        if not x:
            print(f"{n}：这次没有算出来")
            continue
        print(f"{n}：${x['equity']:.2f}（{x['pnl_pct']:+.2f}%），最大回撤 {x['max_dd']:.2f}%，持仓 {len(x['positions'])}，平仓 {x['n_closed']}（冻结后 {x['n_frozen']}），平均R {x['avg_r'] or 0:+.2f}", *x["warn"])
        for l in new(k):
            print(f"  新 {bj(l['t'])} {l['sym']} {l['act']} {l['price']:.6g} {l['note']}" + ("" if l["pnl"] is None else f" 盈亏{l['pnl']:+.2f}"))
        for p in x["positions"]:
            print(f"  持 {p['sym']} {side(p['dir'])} {p['entry']:.6g}→{p['last']:.6g} 止损{p['stop']:.6g} {p['net']:+.2f}（{p['r']:+.2f}R）分{p['score']}" + (" 已平一半" if p["tp1_done"] else ""))
    print("  满仓没开：", "、".join(q["sym"] for q in (d.get("paper_five") or {}).get("signals", []) if "已满" in q["state"]) or "无")
    R = {r["key"]: r for r in (d.get("paper_cmp") or {}).get("rows", [])}
    x, w = d.get("paper_hedge"), d.get("paper_pair")
    if x:
        side_ = lambda v: "、".join(p["sym"] for p in x["positions"] if p["dir"] == v) or "无"
        print(f"对冲策略：${x['equity']:.2f}（{x['pnl_pct']:+.2f}%），最大回撤 {x['max_dd']:.2f}%，多 {side_(1)}｜空 {side_(-1)}，调仓于 {bj(x['book_at']) if x['book_at'] else '无'}", *x["warn"])
        ops = new("paper_hedge")
        if ops:
            print("  新 " + "；".join(f"{l['sym']} {l['act']}" + ("" if l["pnl"] is None else f" {l['pnl']:+.2f}") for l in ops))
        if w and w["runs"] > 1:
            print("  从对冲策略开始算：" + "，".join(f"{n}{w[k]['ret']:+.2f}%/回撤{w[k]['dd']:.1f}%" for k, n in (("five", "五仓"), ("hedge", "对冲"), ("half", "各一半"), ("both", "都全额")) if k in w))
    if any(d.get(k) for k in paper.ZONE2):
        print("测试区2（五仓只改风险）：" + "，".join(f"{r * 100:.0f}% {d[k]['pnl_pct']:+.2f}%/回撤{d[k]['max_dd']:.1f}%/杠杆{d[k]['lev'] or 0:.1f}/平仓{d[k]['n_closed']}" for k, r in paper.ZONE2.items() if d.get(k)))
    y = d.get(paper.BOTH)
    if y:
        print(f"合并账户（五仓+对冲都按全额）：{y['pnl_pct']:+.2f}%，回撤 {y['max_dd']:.1f}%，杠杆 {y['lev'] or 0:.1f}，五仓 {y['parts']['five']:+.0f}、对冲 {y['parts']['hedge']:+.0f}", *y["warn"])
    y, q = d.get(paper.HEDGE2), d.get("paper_hedges")
    if y:
        s2 = lambda v: "、".join(p["sym"] for p in y["positions"] if p["dir"] == v) or "无"
        print(f"新对冲：{y['pnl_pct']:+.2f}%，回撤 {y['max_dd']:.1f}%，多 {s2(1)}｜空 {s2(-1)}" + (f"，同期旧对冲 {q['hedge']['ret']:+.2f}%" if q else ""), *y["warn"])
    ref = [(k, r) for k, r in R.items() if k not in ("paper_five", "paper_c5", "paper_hedge", paper.HEDGE2, paper.BOTH, *paper.ZONE2)]
    print("参考：" + "，".join(f"{r['name']}{r['ret']:+.2f}%" + (f"(${d[k]['equity']:.0f}/{len(d[k]['positions'])}笔/回撤{r['dd']:.1f}%)" if full and d.get(k) else "") for k, r in ref))
    bad = [f"{c['sym']} 只有 {c['score']['n']} 项" for c in d["coins"] if c["score"]["n"] < 9] + [k for k in ("macro_view", "hl_whales", "cftc") if not d["market"].get(k)] + [f"{k} 无结果" for k, *_ in paper.ACCOUNTS if not d.get(k)] + ([] if d.get("super") else ["超级评分"]) + ([] if d.get("paper_trio") else ["数王策略"])
    print("数据缺失：", bad or "无")
    if full:
        core = [r for r in S.values() if r["tier"] != "watch"]
        print("超级分", {r["sym"]: f"{S0.get(r['sym'], {}).get('total')}→{r['total']}" for r in core}, f"≥5:{sum(r['total'] >= 5 for r in core)} ≤-5:{sum(r['total'] <= -5 for r in core)}")
        for g, n in (("allTime", "总盈利榜"), ("month", "本月榜")):
            w = [(x["market"].get("hl_whales") or {}).get(g) for x in (o, d)]
            print(f"大户{n} 净方向（亿美元）", " → ".join(f"{(v['long_total'] - v['short_total']) / 1e8:+.2f}" if v else "没取到" for v in w))


if __name__ == "__main__":
    main("full" in sys.argv[1:])
