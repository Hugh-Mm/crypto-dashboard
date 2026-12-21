# 加密货币指标面板

每次运行会采集市值前十加密货币的数据，按规则打分，并生成一个单文件网页。

```bash
python3 collect.py   # 采集数据 -> data/latest.json，更新 state/universe.json（约 3~7 分钟）
python3 render.py    # 用 dashboard.html 模板生成仪表盘 -> site/index.html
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

## 多交易所与机构数据（`exchanges.py`）
- **Gate**（实时）：持仓量、散户和大户多空比、主动买卖比、资金费率、按小时的真实爆仓金额
- **币安公开数据仓库**（data.binance.vision，约晚 1 天；合约 K 线晚 1～2 天）：持仓量、散户/大户多空比、主动买卖比、合约 CVD。每天的汇总值缓存在 `state/binance/`，只下载缺少的日期
- **Hyperliquid**（实时）：持仓量、资金费率及 30 天分位、24h 成交额；接口没有历史持仓，持仓变化靠 `state/hyperliquid_oi.json` 每天自己记录；没有多空比、主动买卖和爆仓汇总
- **CFTC 持仓报告**（每周）：CME 比特币/以太坊期货（含微型合约）按资产管理机构、杠杆基金、交易商拆分的持仓
- 散户多空比的打分使用 OKX 与币安 30 天分位数的平均
- Bybit 和币安实时接口对美国地区屏蔽，无法使用

## Hyperliquid 盈利榜大户仓位（`whales.py`）
- 榜单来自 stats-data.hyperliquid.xyz（官网排行榜用的数据，非官方文档接口），分别按累计总盈利和本月盈利取前 10 个账户（页面上可切换），同时在两个榜单里的账户会标出
- 每个账户按仓位价值从大到小，只取主市场的加密货币仓位，跳过股票、黄金等往下顺延，取满 5 个；HIP-3 子市场不计入
- 10 个账户的仓位按"币种 + 方向"合并，同币种多空分开；每天的合并结果存在 `state/hl_whales.json`（累计）和 `state/hl_whales_month.json`（本月），用来对比"较上次"

## 网页（GitHub Pages）
`render.py` 同时输出 `docs/index.html`，每日更新会一起提交。在仓库 Settings → Pages 里选择 Deploy from a branch、分支 main、文件夹 /docs 即可发布。

## 更新频率
定时任务每 12 小时运行一次 `./update.sh`：UTC 00:05、12:05（即北京时间 08:05、20:05）。
换币计数仍按 UTC 日累计（一天只计一次），每周一检查一次；"较上次"类对比（链上大户、持仓快照）按天对比。
