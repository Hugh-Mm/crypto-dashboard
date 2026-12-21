# 加密货币指标面板

每次运行会采集市值前十加密货币的数据，按规则打分，并生成一个单文件网页。

```bash
python3 collect.py   # 采集数据 -> data/latest.json，更新 state/universe.json（约 3~7 分钟）
python3 render.py    # 生成网页 -> site/index.html
```

只用 Python 标准库，不需要安装依赖。

## 选币规则
- 剔除：稳定币、波场 TRX、包装/桥接币、质押衍生币、代币化黄金和股票
- 入选条件：有 OKX USDT 永续合约，且 OKX 与 Hyperliquid 合约持仓合计 ≥ $2000 万
- 排名：按 CoinGecko 30 天平均市值
- 固定层 BTC、ETH；核心层 8 个；候补层 5 个
- 升级：候补币连续 7 天排名进入前 8；降级：核心币连续 7 天排名在第 12 名之后
- 每周一（UTC）执行调整；计数每个 UTC 日累计一次（`state/universe.json`）

## 打分（每项 +1 / 0 / −1）
趋势（EMA50）、均线（MA20/MA60 金叉死叉与排列，10 天内交叉优先；MA50/MA200 长期金叉死叉只显示不计分）、RSI（日线，含背离）、现货 CVD（7 天）、OI 结构（价格 × 币本位 OI × 费率）、资金费率（30 天分位）、散户多空比（30 天分位）。
总分 ≥ +3 偏多关注，≤ −3 偏空或回避，其余观望。

## 数据源
CoinGecko、币安现货镜像（data-api.binance.vision）、OKX、Hyperliquid、Coinbase、Deribit、FRED、alternative.me。
币安合约接口在美国地区不可用，所以合约侧数据用 OKX。

## 每日更新
`./update.sh` 依次运行采集和渲染，并把 `data/`、`state/`、`site/` 的变化提交回仓库。
换币用的连续天数计数保存在 `state/universe.json`，所以必须提交，否则每天都会从零开始计数。
面板网页（Claude artifact）由每日定时任务用 `site/index.html` 刷新。

## 支撑压力与大资金足迹（`levels.py`，只显示不打分）
候选价位：日线/4H 前高前低、成交量分布（POC、筹码峰）、现货主动买卖集中区、OKX 多单/空单建仓区（持仓增加 × 主动买卖方向）、高点/低点锚定均价、MA20/MA60/EMA50/MA200、上周/上月高低点、本周/本月开盘、整数关口、未回补的日线/4H FVG、BTC 的 CME 缺口（用现货近似）、BTC/ETH 近处期权墙（现价 ±15%）。
距离很近的候选价位按日线 ATR 合并成区域，按来源权重之和分为强/中/弱，每个币显示上下各 2 个区域和 7 天预期波动范围（BTC/ETH 用期权隐含波动率，其他用近 30 天实际波动率）。

## 期权（`options_mod.py`，BTC/ETH，Deribit）
Put/Call（持仓和 24h 成交）、25-delta 偏度、期限结构、期权墙、未来 4 周到期日历和最大痛点、异常交易量（对比自己保存的前几天成交量，并看持仓变化判断新建仓还是平仓）。历史记录在 `state/options_*.json`。

## 命中率跟踪
`data/levels_log.json` 记录每天给出的支撑压力区，7 天后检查是否触及、守住或被突破，按强度统计。FVG 回补率直接用历史 K 线统计。
