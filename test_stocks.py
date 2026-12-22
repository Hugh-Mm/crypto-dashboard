"""stocks.py 的规则测试：python3 test_stocks.py（不联网）"""
import stocks

NOW = 1_800_000_000
near = lambda a, b: abs(a - b) < 1e-9

# 持仓：张数 × 乘数 × 标记价，单边
assert near(stocks.oi_usd({"position_size": 1000, "quanto_multiplier": "0.01", "mark_price": "150"}), 1500)
assert stocks.oi_usd({"position_size": 1000, "quanto_multiplier": None, "mark_price": "150"}) is None

# 资金费：30 天内每 8 小时 0.01% -> 年化 0.01 × 3 × 365；30 天以前的不计入
rows = [{"t": NOW - 3600 - i * 28800, "r": "0.0001" if i < 90 else "0.05"} for i in range(120)]
assert near(stocks.funding_annual(rows, now=NOW), 0.01 * 3 * 365)
# 上市 10 天：按实际天数折算；不足 7 天和没有数据时不给结果
rows = [{"t": NOW - i * 28800, "r": "0.0001"} for i in range(1, 31)]
assert near(stocks.funding_annual(rows, now=NOW), 30 * 0.01 / 10 * 365)
assert stocks.funding_annual(rows[:10], now=NOW) is None
assert stocks.funding_annual([], now=NOW) is None

# 不是股票合约、正在下架、不存在的，都跳过（不发请求）
t = {"X_USDT": {"last": "1"}}
assert stocks.stock("X", {"X_USDT": {"contract_type": ""}}, t) is None
assert stocks.stock("X", {"X_USDT": {"contract_type": "stocks", "in_delisting": True}}, t) is None
assert stocks.stock("Y", {}, t) is None

# 单个品种报错时保留其他品种
stocks.gate_contracts, stocks._json = (lambda: {}), (lambda u: [])
def fake(s, c, k):
    if s == "B":
        raise OSError("x")
    return {"price": 1}
stocks.stock = fake
d = stocks.collect(["A", "B"])
assert list(d["stocks"]) == ["A"] and "B" in d["errors"]
print("全部通过")
