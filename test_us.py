"""us_collect.py 的规则测试：python3 test_us.py（不联网）"""
import datetime as dt
import us_collect as u

near = lambda a, b, e=1e-9: abs(a - b) < e
U = lambda s: dt.datetime.fromisoformat(s + "+00:00")

# 当天日线：美东 16:15 前不算收盘（冬令时 UTC 21:15）
rows = [["2026-12-21"], ["2026-12-22"]]
assert u.closed(rows, U("2026-12-22T21:00:00")) == rows[:1]
assert u.closed(rows, U("2026-12-22T21:20:00")) == rows
assert u.closed(rows, U("2026-12-23T03:00:00")) == rows

# 每周最后一个交易日：周四后面接下周一，说明周五休市；最新一天只有周五才算
days = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29"]
assert [u.week_end(days, i) for i in range(6)] == [False, False, False, True, False, False]
assert u.week_end(["2026-12-18"], 0) and not u.week_end(["2026-12-17"], 0)

# 反应日：美东 16 点后发布算下一个交易日，盘前算当天，周末算下周一
D = ["2026-10-29", "2026-10-30", "2026-11-02"]
assert u.react_index(D, "2026-10-29T20:08:53.000Z") == 1      # 夏令时 16:08
assert u.react_index(D, "2026-10-29T11:00:00.000Z") == 0
assert u.react_index(D, "2026-10-31T12:00:00.000Z") == 2
assert u.react_index(D, "2026-11-02T21:30:00.000Z") == 3      # 还没有反应日

# 业绩公告：取季报提交前最后一份，交付量公告不算；最新一季 10-Q 没提交时单独补
ev = ["2026-01-02T13:00:00.000Z", "2026-01-28T21:00:00.000Z", "2026-04-02T13:00:00.000Z", "2026-04-22T20:00:00.000Z"]
assert u.releases(ev, ["2026-01-29", "2026-04-23"]) == [ev[1], ev[3]]
assert u.releases(ev, ["2026-01-29"]) == [ev[1], ev[3]]
assert u.releases(ev[:3], ["2026-01-29"]) == [ev[1]]          # 只有交付量公告，离上次不到 80 天

# 盈利同比：同一份报告里的两个数；第四季 = 全年 − 前三季
q = lambda a, b, v, acc, f: {"start": a, "end": b, "val": v, "accn": acc, "filed": f}
eps = [q("2026-01-01", "2026-03-31", 2.0, "A", "2026-04-23"), q("2025-01-01", "2025-03-31", 1.0, "A", "2026-04-23")]
assert near(u.growth(eps, "2026-04-22"), 1 / 3)
eps = [q("2025-01-01", "2025-12-31", 10.0, "K", "2026-02-10"), q("2024-01-01", "2024-12-31", 8.0, "K", "2026-02-10"),
       q("2025-01-01", "2025-09-30", 7.0, "Q", "2025-10-30"), q("2024-01-01", "2024-09-30", 6.0, "Q", "2025-10-30")]
assert near(u.growth(eps, "2026-02-05"), (3 - 2) / 5)
assert u.growth(eps, "2026-08-01") is None

# 净值：收盘决定、次日开盘成交；隔夜涨跌归旧仓位，日内归新仓位
d3, O, C = ["a", "b", "c"], {"X": [100, 110, 121]}, {"X": [100, 121, 121]}
eq = u.equity(d3, O, C, [{"X": 1.0}, {}, {}], 0)
assert near(eq[1], 100 * (1 - u.COST) * (1.1 - u.FUND), 1e-3)  # 第一晚跳空 +10% 没有吃到，只吃到日内 +10%
assert near(eq[2], eq[1] * (1 - u.COST), 2e-3)                 # 次日开盘卖出，之后空仓

# 规则：QQQ 跌破均线时全部空仓；上方时按动量取前 5，仓位合计 1
n = 260
up = [100 * 1.001 ** i for i in range(n)]
dn = [100 * .999 ** i for i in range(n)]
dd = [str(dt.date(2025, 1, 1) + dt.timedelta(days=i)) for i in range(n)]
jig = lambda k: [v * (1 + (.002 + k * .0005) * (-1) ** i) for i, v in enumerate(100 * (1.0005 + k * .0002) ** i for i in range(n))]
C = {"QQQ": up, "DOWN": dn, **{f"S{k}": jig(k) for k in range(7)}}
w = u.rule_weights(dd, C)[-1]
assert len(w) == 5 and near(sum(w.values()), 1) and "DOWN" not in w and "S6" in w and "S0" not in w
assert u.rule_weights(dd, {**C, "QQQ": dn})[-1] == {}
print("全部通过")
