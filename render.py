#!/usr/bin/env python3
"""把 data/latest.json 渲染成 site/index.html（数据内嵌，单文件网页）。"""
import json, os

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
os.makedirs(SITE, exist_ok=True)

with open(os.path.join(ROOT, "data", "latest.json")) as f:
    data = json.load(f)

# 只保留页面用到的字段，避免页面过大
payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>加密货币指标面板</title>
<meta name="claude:search" content="市值前十加密货币的每日指标面板，按趋势、均线交叉、RSI、现货与合约 CVD、持仓量、资金费率和多空比给每个币打分，并给出支撑压力区、大资金足迹、FVG、BTC 与 ETH 期权分析、多交易所对比、CME 机构持仓和命中率跟踪。页面顶部是天蓝色的结论区，下面是打分表、逐币小图、期权宏观和稳定币等补充数据。类似交易所数据看板或每日市场简报。">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Outfit:wght@600;700&family=Inter:wght@400;500;600&display=swap">
<style>
:root{color-scheme:light dark;--bg:light-dark(#ffffff,#0b1726);--ink:light-dark(#10223a,#e8eef6);--mute:light-dark(#4a5a70,#9fb0c6);--line:light-dark(#dbe3ec,#22344d);--sky:#4fb3e8;--skyink:#06263f;--org:#ff7a1a;--up:light-dark(#0b7a4b,#4cd39a);--dn:light-dark(#c8341c,#ff8a70);--card:light-dark(#f5f8fb,#112238)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,"PingFang SC","Microsoft YaHei",system-ui,sans-serif;overflow-x:clip}
h1,h2,h3{font-family:Outfit,Inter,"PingFang SC",sans-serif;font-weight:700;line-height:1.1;margin:0}
h1{font-size:clamp(28px,4.4vw,48px);max-width:22ch}
h2{font-size:clamp(22px,2.6vw,30px);margin-bottom:6px}
h3{font-size:18px}
p{margin:0}
.band{padding-block:clamp(28px,4vw,56px);padding-left:max(5vw,16px);padding-right:max(5vw,16px)}
.wrap{max-width:1240px;margin:0 auto}
.top{background:var(--sky);color:var(--skyink)}
.top .sub{margin-top:12px;font-size:17px;max-width:62ch}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:2px;margin-top:28px;background:rgba(6,38,63,.18);border-radius:10px;overflow:hidden}
.fig{background:rgba(255,255,255,.55);padding:14px 16px}
.fig b{display:block;font:700 26px/1.1 Outfit,Inter,sans-serif}
.fig span{font-size:13px}
.fig .hot{color:#b84300}
.meta{margin-top:14px;font-size:13px}
.lede{color:var(--mute);margin-bottom:18px;max-width:70ch}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:15px}
th{font-weight:600;font-size:13px;color:var(--mute);text-align:right;padding:8px 10px;border-bottom:2px solid var(--line);white-space:nowrap}
td{padding:10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
td.l,th.l{text-align:left}
.sym{font:700 17px Outfit,Inter,sans-serif}
.nm{color:var(--mute);font-size:13px;margin-left:6px}
.up{color:var(--up)}.dn{color:var(--dn)}
.chips{display:inline-flex;gap:3px}
.chip{width:26px;height:26px;border-radius:6px;display:inline-grid;place-items:center;font-size:13px;font-weight:600;background:var(--card);color:var(--mute)}
.chip.p{background:var(--up);color:#fff}.chip.n{background:var(--dn);color:#fff}
.tot{display:inline-flex;align-items:center;gap:8px}
.meter{width:90px;height:8px;background:var(--card);border-radius:4px;position:relative}
.meter i{position:absolute;top:0;bottom:0;border-radius:4px}
.v{font-weight:600}
.v.b{color:var(--up)}.v.s{color:var(--dn)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,360px),1fr));gap:16px}
.card{background:var(--card);border-radius:12px;padding:18px}
.card header{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}
.card .big{font:700 22px Outfit,Inter,sans-serif}
.kv{display:grid;grid-template-columns:minmax(0,1fr);gap:5px;margin-top:12px;font-size:14px}
.kv div{display:flex;justify-content:space-between;gap:8px;border-bottom:1px dashed var(--line);padding-bottom:3px}
.kv em{font-style:normal;color:var(--mute)}
.spark{width:100%;height:56px;display:block;margin-top:10px}
.lg{font-size:12px;color:var(--mute);display:flex;gap:14px;flex-wrap:wrap;margin-top:2px}
.lg i{display:inline-block;width:10px;height:3px;margin-right:4px;vertical-align:middle}
.why{margin:12px 0 0;padding:0;list-style:none;font-size:14px}
.why li{display:flex;gap:8px;padding:2px 0}
.why b{min-width:44px;color:var(--mute);font-weight:500}
.tag{display:inline-block;font-size:12px;padding:2px 8px;border-radius:20px;background:var(--line);color:var(--ink)}
.tag.o{background:var(--org);color:#fff}
.mkt{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,270px),1fr));gap:16px}
.mkt .card p{font-size:14px;color:var(--mute);margin-top:8px}
.rank{display:grid;gap:5px;margin-top:10px}
.rk{display:grid;grid-template-columns:28px 64px minmax(0,1fr) 92px;gap:10px;align-items:center;font-size:14px}
.rk .bar{height:14px;border-radius:3px;background:var(--line)}
.rk .bar.c{background:var(--sky)}.rk .bar.f{background:var(--skyink)}.rk .bar.w{background:var(--org)}
:root[data-theme=dark] .rk .bar.f{background:#cfe9f8}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]) .rk .bar.f{background:#cfe9f8}}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--mute);margin-top:8px}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.na{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:12px}
.na a{display:block;padding:14px 16px;border:1px solid var(--line);border-radius:10px;color:var(--ink);text-decoration:none}
.na a:hover,.na a:focus-visible{border-color:var(--sky);outline:none}
.na small{display:block;color:var(--mute);font-size:13px;margin-top:4px}
.notes{font-size:14px;color:var(--mute);max-width:80ch}
.notes li{margin:4px 0}
.ev{font-size:14px;margin-top:10px}
footer{font-size:13px;color:var(--mute)}
section+section{border-top:1px solid var(--line)}
.lv{display:grid;gap:4px;margin-top:12px;font-size:14px}
.lr{display:grid;grid-template-columns:64px minmax(0,1fr) 58px;gap:8px;align-items:baseline;padding:5px 8px;border-radius:6px}
.lr.r{background:light-dark(#fdebe7,#3a1d1a)}.lr.s{background:light-dark(#e3f4ec,#123326)}.lr.c{background:var(--line)}
.lr.p{background:none;border-top:2px solid var(--ink);border-radius:0;font-weight:600}
.lr small{display:block;color:var(--mute);font-size:12px;line-height:1.35}
.lr .d{text-align:right;font-variant-numeric:tabular-nums}
.st{font-size:12px;padding:1px 6px;border-radius:10px;margin-left:6px;background:var(--card);border:1px solid var(--line)}
.st.强{background:var(--org);color:#fff;border-color:var(--org)}
.scale{position:relative;height:30px;margin-top:12px;background:var(--card);border-radius:6px;overflow:hidden}
.scale i{position:absolute;top:0;bottom:0}
.scale .rg{background:light-dark(rgba(79,179,232,.25),rgba(79,179,232,.22));top:8px;bottom:8px}
.scale .zr{background:var(--dn);opacity:.75}.scale .zs{background:var(--up);opacity:.75}
.scale .px{width:2px;background:var(--ink)}
.fp{margin:12px 0 0;padding:0;list-style:none;font-size:14px}
.fp li{padding:3px 0;border-bottom:1px dashed var(--line)}
.fp b{font-weight:600}
h4{font:600 15px Outfit,Inter,sans-serif;margin:16px 0 4px}
.wall{display:grid;grid-template-columns:72px minmax(0,1fr) 70px;gap:8px;align-items:center;font-size:13px;margin:3px 0}
.wall span.b{height:12px;border-radius:3px}
.cal td,.cal th{padding:6px 8px}
.trk{font-size:15px}
.xt{table-layout:fixed}.xt td,.xt th{font-size:12.5px;padding:5px 4px;white-space:normal;overflow-wrap:anywhere}.xt th:first-child,.xt td:first-child{width:34%}
.cf{display:grid;grid-template-columns:110px minmax(0,1fr) 90px;gap:8px;align-items:center;font-size:13px;margin:3px 0}
.cf .b{height:12px;border-radius:3px}

@media(max-width:600px){table{font-size:13px}.kv{grid-template-columns:minmax(0,1fr)}.rk{grid-template-columns:24px 52px minmax(0,1fr) 72px}}
</style>
</head>
<body>
<section class="band top"><div class="wrap">
  <h1 id="headline">加密货币指标面板</h1>
  <p class="sub" id="sub"></p>
  <div class="figs" id="figs"></div>
  <p class="meta" id="meta"></p>
</div></section>

<section class="band"><div class="wrap">
  <h2>核心 10 币打分</h2>
  <p class="lede">七项指标各打 +1 / 0 / −1：趋势、均线、RSI、现货 CVD、OI 结构、资金费率、散户多空比（OKX 与币安分位数取平均）。总分 ≥ +3 偏多关注，≤ −3 偏空或回避，其余观望。</p>
  <div class="scroll"><table id="score"></table></div>
  <div class="legend"><span>列顺序：</span><span>趋势</span><span>均线</span><span>RSI</span><span>CVD</span><span>OI</span><span>费率</span><span>多空</span></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>逐币明细</h2>
  <p class="lede">折线为近 30 天：价格、现货 CVD（币安）、合约 CVD（OKX），各自归一化，只看方向。</p>
  <div class="grid" id="cards"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>支撑压力与大资金足迹</h2>
  <p class="lede">候选价位来自前高前低、成交量分布、主动买卖集中区、合约多空建仓区、锚定均价、均线、周月高低点、整数关口、未回补的 FVG、CME 缺口和期权墙。几种方法重合的区域更强。只做参考，不计入打分。</p>
  <div class="grid" id="lvls"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>期权：BTC 与 ETH</h2>
  <p class="lede">数据来自 Deribit。偏度为 25-delta 看跌减看涨的隐含波动率，正值越大说明下跌保护越贵、情绪越防守。不含美国 ETF 期权。</p>
  <div class="grid" id="opts"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>机构持仓：CME（CFTC 报告）</h2>
  <p class="lede">CFTC 每周公布 CME 比特币和以太坊期货的持仓，按交易者类型拆分（标准合约和微型合约已合并，按币数计）。资产管理机构偏长线配置，杠杆基金常做现货与期货的基差套利，所以空头多并不一定是看空。</p>
  <div class="grid" id="cftc"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>命中率跟踪</h2>
  <p class="lede">每天记录给出的支撑压力区，7 天后检查价格是否碰到、碰到后是守住还是被突破；FVG 回补率直接用历史 K 线统计。积累几周后再决定是否计入打分。</p>
  <div id="trk" class="trk"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>候补 5 币</h2>
  <p class="lede" id="watchlede"></p>
  <div class="scroll"><table id="watch"></table></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>市场层面</h2>
  <p class="lede">机构资金、期权、宏观和场外资金，作为打分的背景。</p>
  <div class="mkt" id="mkt"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>选币排名与换币规则</h2>
  <p class="lede" id="rulelede"></p>
  <div class="rank" id="rank"></div>
  <div class="legend"><span><i style="background:var(--skyink)"></i>固定层</span><span><i style="background:var(--sky)"></i>核心层</span><span><i style="background:var(--org)"></i>候补层</span><span><i style="background:var(--line)"></i>未入选</span></div>
  <div class="ev" id="events"></div>
</div></section>

<section class="band"><div class="wrap">
  <h2>免费数据源拿不到的四项</h2>
  <p class="lede">这几项只有付费或网页端才有，点开 CoinGlass 对应页面查看。</p>
  <div class="na">
    <a href="https://www.coinglass.com/etf/bitcoin">现货 ETF 资金流<small>BTC / ETH 每日净流入流出</small></a>
    <a href="https://www.coinglass.com/Balance">交易所 BTC 余额<small>币被提走还是充进交易所</small></a>
    <a href="https://www.coinglass.com/liquidations">爆仓热力图<small>多空爆仓密集的价位</small></a>
    <a href="https://www.coinglass.com/">代币解锁日历<small>首页 Token Unlock 分类</small></a>
  </div>
</div></section>

<section class="band"><div class="wrap">
  <h2>口径说明</h2>
  <ul class="notes">
    <li>市值与 30 天平均市值：CoinGecko。现货 K 线、RSI、EMA、现货 CVD：币安现货（data-api.binance.vision），币安没有的币改用 OKX 现货，此时没有现货 CVD。</li>
    <li>合约数据来自 OKX USDT 永续：合约 CVD（主动买入 − 主动卖出）、持仓量（按币本位算变化，排除价格影响）、资金费率（统一换算为 8 小时费率，分位数取近 30 天）、多空比（全体账户代表散户，大户为持仓前 5% 账户）。OI/市值 只合计了 OKX 与 Hyperliquid 两家，会比全网低。</li>
    <li>因所在服务器地区受限，币安合约接口无法访问，所以合约侧用 OKX 一家代表，和 CoinGlass 的全网聚合数据会有差异。</li>
    <li>爆仓只统计 OKX 接口返回的最近一批强平单，是样本，不是全网总额。</li>
    <li>Coinbase 溢价 = Coinbase BTC-USD 价格相对币安 BTC-USDT 的偏离。期权数据来自 Deribit。宏观来自美联储 FRED（美元为广义美元指数，不是 DXY，有 1~3 天延迟）。恐惧贪婪指数来自 alternative.me。</li>
    <li>背离用的是简单规则：最近 5 根日线与之前 25 根比较，价格创新低而指标没有创新低为底背离，反之为顶背离。</li>
    <li>这是数据整理和规则打分，不构成投资建议。</li>
  </ul>
</div></section>

<section class="band"><div class="wrap"><footer id="foot"></footer></div></section>

<script type="application/json" id="data">__DATA__</script>
<script>
{
const D = JSON.parse(document.getElementById('data').textContent);
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num = v => typeof v === 'number' && isFinite(v);
const usd = v => !num(v) ? '—' : Math.abs(v) >= 1e12 ? '$' + (v/1e12).toFixed(2) + 'T' : Math.abs(v) >= 1e9 ? '$' + (v/1e9).toFixed(2) + 'B' : Math.abs(v) >= 1e6 ? '$' + (v/1e6).toFixed(1) + 'M' : Math.abs(v) >= 1e3 ? '$' + (v/1e3).toFixed(1) + 'K' : '$' + v.toFixed(0);
const susd = v => !num(v) ? '—' : (v >= 0 ? '+' : '−') + usd(Math.abs(v));
const price = v => !num(v) ? '—' : '$' + (v >= 1000 ? v.toLocaleString('en-US', {maximumFractionDigits: 0}) : v >= 1 ? v.toFixed(2) : v.toPrecision(4));
const pc = (v, d = 1) => !num(v) ? '—' : (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(d) + '%';
const cls = v => !num(v) ? '' : v > 0 ? 'up' : v < 0 ? 'dn' : '';
const fr = v => !num(v) ? '—' : (v * 100).toFixed(4) + '%';
const f2 = v => !num(v) ? '—' : v.toFixed(2);
const coins = D.coins || [];
const core = coins.filter(c => c.tier !== 'watch');
const watch = coins.filter(c => c.tier === 'watch');
const M = D.market || {};
const op = M.options || {};
const KEYS = [['trend','趋势'],['ma','均线'],['rsi','RSI'],['cvd','CVD'],['oi','OI'],['funding','费率'],['ls','多空']];

// ---- 顶部结论 ----
const cnt = {b: 0, s: 0, w: 0};
core.forEach(c => { const t = c.score.total; t >= 3 ? cnt.b++ : t <= -3 ? cnt.s++ : cnt.w++; });
const avg = core.reduce((a, c) => a + c.score.total, 0) / (core.length || 1);
const tone = avg >= 1.5 ? '整体偏多' : avg <= -1.5 ? '整体偏空' : '多空分歧，整体观望';
$('headline').textContent = `核心 10 币${tone}：${cnt.b} 个偏多，${cnt.w} 个观望，${cnt.s} 个偏空`;
const best = [...core].sort((a, b) => b.score.total - a.score.total)[0];
const worst = [...core].sort((a, b) => a.score.total - b.score.total)[0];
const fg = M.fear_greed;
$('sub').textContent = `平均得分 ${avg >= 0 ? '+' : ''}${avg.toFixed(1)}。得分最高 ${best ? best.sym + '（' + best.score.total + '）' : '—'}，最低 ${worst ? worst.sym + '（' + worst.score.total + '）' : '—'}。` + (fg ? `恐惧贪婪指数 ${fg.value}（${fg.label}），一周前 ${fg.value_7d_ago}。` : '');
const btc = coins.find(c => c.sym === 'BTC') || {};
const st = M.stablecoins;
const prem = M.coinbase_premium && M.coinbase_premium.BTC;
const figs = [
  ['BTC', price(btc.price), pc(btc.chg24) + ' 24h'],
  ['恐惧贪婪', fg ? fg.value : '—', fg ? fg.label : ''],
  ['BTC 资金费率', fr(btc.funding_8h), '8 小时，OKX'],
  ['Coinbase 溢价', prem ? pc(prem.premium_pct, 3) : '—', 'BTC，正值为美国买盘强'],
  ['稳定币（USDT+USDC）', st ? usd(st.total) : '—', st && st.parts.tether ? 'USDT 30 天 ' + pc(st.parts.tether.chg30d, 2) : ''],
];
$('figs').innerHTML = figs.map(f => `<div class="fig"><span>${esc(f[0])}</span><b>${esc(f[1])}</b><span>${esc(f[2])}</span></div>`).join('');
$('meta').textContent = `数据时间 ${D.generated_utc} UTC · 每次运行采集脚本后更新`;

// ---- 打分表 ----
const chip = v => `<span class="chip ${v > 0 ? 'p' : v < 0 ? 'n' : ''}">${v === undefined ? '·' : v > 0 ? '+1' : v < 0 ? '−1' : '0'}</span>`;
const meter = t => { const w = Math.abs(t) / 7 * 50; return `<span class="meter"><i style="left:${t >= 0 ? 50 : 50 - w}%;width:${w}%;background:${t >= 0 ? 'var(--up)' : 'var(--dn)'}"></i></span>`; };
const vcls = t => t >= 3 ? 'b' : t <= -3 ? 's' : '';
$('score').innerHTML = `<thead><tr><th>币种</th><th>价格</th><th>24h</th><th>7 天</th><th>30 天</th><th class="l">七项得分</th><th class="l">总分</th><th class="l">结论</th></tr></thead><tbody>` +
  core.map(c => `<tr><td><span class="sym">${esc(c.sym)}</span>${c.tier === 'fixed' ? ' <span class="tag">固定</span>' : ''}</td><td>${price(c.price)}</td><td class="${cls(c.chg24)}">${pc(c.chg24)}</td><td class="${cls(c.chg7d)}">${pc(c.chg7d)}</td><td class="${cls(c.chg30d)}">${pc(c.chg30d)}</td><td class="l"><span class="chips">${KEYS.map(k => chip(c.score.items[k[0]])).join('')}</span></td><td class="l"><span class="tot">${meter(c.score.total)}<b>${c.score.total > 0 ? '+' : ''}${c.score.total}</b></span></td><td class="l"><span class="v ${vcls(c.score.total)}">${esc(c.score.verdict)}</span></td></tr>`).join('') + '</tbody>';

// ---- 逐币卡片 ----
const xTable = c => {
  const g = c.gate || {}, b = c.binance || {};
  const okxTk = num(c.taker_buy_ratio_24h) ? c.taker_buy_ratio_24h / (1 - c.taker_buy_ratio_24h) : null;
  const rows = [
    ['持仓量', usd(c.oi_okx_usd), usd(g.oi_usd), usd(b.oi_usd)],
    ['持仓变化 24h', pc(c.oi_chg24_coin), pc(g.oi_chg24_coin), pc(b.oi_chg1d_coin)],
    ['持仓变化 7 天', pc(c.oi_chg7d_coin), pc(g.oi_chg7d_coin), pc(b.oi_chg7d_coin)],
    ['散户多空比', f2(c.ls_acct), f2(g.ls_acct), f2(b.ls_acct)],
    ['大户持仓多空比', f2(c.ls_top_pos), f2(g.ls_top_pos), f2(b.top_pos)],
    ['主动买/卖比 24h', f2(okxTk), f2(g.taker_ratio_24h), f2(b.taker)],
    ['资金费率（8h）', fr(c.funding_8h), fr(g.funding_8h), '—'],
    ['合约 CVD 7 天', susd(c.fut_cvd_7d), '—', susd(b.fut_cvd_7d)],
    ['爆仓多单 24h', usd(c.liq_okx_long_usd), usd(g.liq_long_24h), '—'],
    ['爆仓空单 24h', usd(c.liq_okx_short_usd), usd(g.liq_short_24h), '—'],
  ];
  const bh = b.as_of ? `币安 ${esc(b.as_of.slice(5))}` : '币安';
  return `<h4>多交易所对比</h4><div><table class="cal xt"><thead><tr><th>指标</th><th>OKX</th><th>Gate</th><th>${bh}</th></tr></thead><tbody>${rows.map(r => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td><td>${esc(r[2])}</td><td>${esc(r[3])}</td></tr>`).join('')}</tbody></table></div>
  <p class="lg">持仓变化按币本位计算。OKX 爆仓只是最近一批强平单（覆盖近 ${num(c.liq_okx_window_h) ? c.liq_okx_window_h.toFixed(1) : '—'} 小时），Gate 是完整的 24 小时统计。币安来自公开数据仓库，截至 ${esc(b.as_of || '—')}${b.cvd_as_of && b.cvd_as_of !== b.as_of ? '，合约 CVD 截至 ' + esc(b.cvd_as_of) : ''}。</p>`;
};
const card = c => {
  const why = KEYS.filter(k => c.score.why[k[0]]).map(k => `<li><b>${k[1]}</b><span>${esc(c.score.why[k[0]])}</span></li>`).join('');
  const kv = [
    ['涨跌 24h / 7 天 / 30 天', `${pc(c.chg24)} / ${pc(c.chg7d)} / ${pc(c.chg30d)}`],
    ['RSI 日线 / 4H', `${f2(c.rsi1d)} / ${f2(c.rsi4h)}`],
    ['MA20 / MA60', `${price(c.ma20)} / ${price(c.ma60)}`],
    ['长期均线 MA50/MA200', c.regime_50_200 ? (c.regime_50_200 === 'golden' ? '金叉' : '死叉') + (num(c.cross_50_200_days) ? `（${c.cross_50_200_days} 天）` : num(c.cross_50_200_min) ? `（至少 ${c.cross_50_200_min} 天）` : '') : '—'],
    ['距 EMA50 / EMA200', `${pc(c.close && c.ema50 ? (c.close / c.ema50 - 1) * 100 : null)} / ${pc(c.close && c.ema200 ? (c.close / c.ema200 - 1) * 100 : null)}`],
    ['现货 CVD 24h / 7 天', `${susd(c.spot_cvd_24h)} / ${susd(c.spot_cvd_7d)}`],
    ['合约 CVD 24h / 7 天', `${susd(c.fut_cvd_24h)} / ${susd(c.fut_cvd_7d)}`],
    ['主动买入占比 24h', num(c.taker_buy_ratio_24h) ? (c.taker_buy_ratio_24h * 100).toFixed(1) + '%' : '—'],
    ['OI / 市值（OKX + Hyperliquid）', num(c.oi_mcap_pct) ? c.oi_mcap_pct.toFixed(2) + '%' : '—'],
    ['资金费率 30 天分位（OKX）', num(c.funding_pctile) ? c.funding_pctile.toFixed(0) : '—'],
    ['Hyperliquid 费率', fr(c.funding_hl_8h)],
    ['散户多空比分位 OKX / 币安', `${num(c.ls_acct_pctile) ? c.ls_acct_pctile.toFixed(0) : '—'} / ${c.binance && num(c.binance.ls_acct_pctile) ? c.binance.ls_acct_pctile.toFixed(0) : '—'}`],
    ['合约/现货成交比（OKX）', num(c.fut_spot_ratio) ? c.fut_spot_ratio.toFixed(1) + ' 倍' : '—'],
  ];
  return `<article class="card"><header><span><span class="sym">${esc(c.sym)}</span><span class="nm">${esc(c.name)}</span></span><span class="big ${cls(c.chg24)}">${price(c.price)}</span></header>
  <div class="lg"><span><i style="background:var(--ink)"></i>价格</span><span><i style="background:var(--sky)"></i>现货 CVD</span><span><i style="background:var(--org)"></i>合约 CVD</span><span>总分 <b class="v ${vcls(c.score.total)}">${c.score.total > 0 ? '+' : ''}${c.score.total} ${esc(c.score.verdict)}</b></span></div>
  <svg class="spark" data-sym="${esc(c.sym)}"></svg>
  <ul class="why">${why}</ul>
  <div class="kv">${kv.map(x => `<div><em>${esc(x[0])}</em><span>${esc(x[1])}</span></div>`).join('')}</div>
  ${xTable(c)}
  <p class="lg" style="margin-top:10px">现货：${esc(c.src.spot || '—')} · 合约：${esc(c.src.futures || '—')}</p></article>`;
};
$('cards').innerHTML = core.map(card).join('');

const line = (vals, w, h, pad) => {
  const v = (vals || []).filter(num);
  if (v.length < 2) return '';
  const lo = Math.min(...v), hi = Math.max(...v), r = hi - lo || 1;
  return v.map((x, i) => `${i ? 'L' : 'M'}${(pad + i / (v.length - 1) * (w - 2 * pad)).toFixed(1)},${(pad + (1 - (x - lo) / r) * (h - 2 * pad)).toFixed(1)}`).join('');
};
const drawSparks = () => {
  document.querySelectorAll('svg.spark').forEach(svg => {
    const c = coins.find(x => x.sym === svg.dataset.sym); if (!c) return;
    const w = svg.clientWidth || 300, h = 56;
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.innerHTML = [[c.price_series, 'var(--ink)', 2], [c.spot_cvd_series, 'var(--sky)', 1.6], [c.fut_cvd_series, 'var(--org)', 1.6]]
      .map(s => { const d = line(s[0], w, h, 3); return d ? `<path d="${d}" fill="none" stroke="${s[1]}" stroke-width="${s[2]}" stroke-linejoin="round"/>` : ''; }).join('');
  });
};
const sparkRO = new ResizeObserver(drawSparks);
sparkRO.observe($('cards'));

// ---- 支撑压力 ----
const zr = z => `${price(z.lo)}–${price(z.hi)}`;
const dist = (z, p) => pc(((z.lo + z.hi) / 2 / p - 1) * 100);
const lvCard = c => {
  const L = c.levels; if (!L) return '';
  const p = L.price, R = L.range7 || {}, rg = R.implied || R.realized;
  const res = (L.resistance || []).slice().reverse(), sup = L.support || [];
  const row = (cls, name, z) => `<div class="lr ${cls}"><span>${name}</span><span>${zr(z)}<span class="st ${esc(z.label)}">${esc(z.label)}</span><small>${esc(z.sources.join(' + '))}</small></span><span class="d">${dist(z, p)}</span></div>`;
  const rows = res.map((z, i) => row('r', '压力 ' + (res.length - i), z)).join('') +
    (L.current ? row('c', '所在区域', L.current) : '') +
    `<div class="lr p"><span>现价</span><span>${price(p)}</span><span class="d"></span></div>` +
    sup.map((z, i) => row('s', '支撑 ' + (i + 1), z)).join('');
  const all = [...res, ...sup, ...(L.current ? [L.current] : [])];
  let lo = Math.min(p, ...all.map(z => z.lo)), hi = Math.max(p, ...all.map(z => z.hi));
  if (rg) { lo = Math.min(lo, rg.lo); hi = Math.max(hi, rg.hi); }
  const pad = (hi - lo) * 0.04; lo -= pad; hi += pad;
  const X = v => ((v - lo) / (hi - lo) * 100).toFixed(2);
  const seg = (z, k) => `<i class="${k}" style="left:${X(z.lo)}%;width:${Math.max(0.8, X(z.hi) - X(z.lo))}%"></i>`;
  const scale = `<div class="scale" title="浅蓝为 7 天预期范围">${rg ? `<i class="rg" style="left:${X(rg.lo)}%;width:${X(rg.hi) - X(rg.lo)}%"></i>` : ''}${res.map(z => seg(z, 'zr')).join('')}${sup.map(z => seg(z, 'zs')).join('')}<i class="px" style="left:${X(p)}%"></i></div>`;
  const fp = L.footprint || {}, oi = fp.oi, dl = fp.delta, av = fp.avwap || {};
  const items = [];
  if (rg) items.push(`<b>7 天预期范围</b>（约 68% 概率）：${price(rg.lo)}–${price(rg.hi)}，±${rg.sigma_pct.toFixed(1)}%，按${R.implied ? '期权隐含波动率' : '近 30 天实际波动率'}`);
  if (dl && dl.buy.length) items.push(`<b>主动买入集中</b>（近 30 天现货）：${zr(dl.buy[0])}，净买入 ${usd(dl.buy[0].usd)}`);
  if (dl && dl.sell.length) items.push(`<b>主动卖出集中</b>：${zr(dl.sell[0])}，净卖出 ${usd(-dl.sell[0].usd)}`);
  if (oi && oi.long) items.push(`<b>多单成本区</b>（近 ${oi.days} 天 OKX 新增多单最多）：${zr(oi.long)}，现价${p < oi.long.lo ? '低于该区域，这批多单处于亏损' : p > oi.long.hi ? '高于该区域，这批多单处于盈利' : '正在该区域内'}`);
  if (oi && oi.short) items.push(`<b>空单成本区</b>：${zr(oi.short)}，现价${p > oi.short.hi ? '高于该区域，这批空单处于亏损' : p < oi.short.lo ? '低于该区域，这批空单处于盈利' : '正在该区域内'}`);
  if (av.from_high) items.push(`<b>锚定均价</b>：从 ${esc(av.high_date)} 高点算起 ${price(av.from_high)}（现价${p < av.from_high ? '低于，这段时间的买家整体被套' : '高于'}）；从 ${esc(av.low_date)} 低点算起 ${price(av.from_low)}`);
  const fv = (L.fvg_active || []).slice(0, 3).map(g => `${g.tf}${g.kind === 'bull' ? '看涨' : '看跌'} ${price(g.lo)}–${price(g.hi)}（${esc(g.date)}）`);
  if (fv.length) items.push(`<b>未回补 FVG</b>：${fv.join('；')}`);
  const fs = L.fvg_stats || {};
  if (fs['1d'] || fs['4h']) items.push(`<b>FVG 回补率</b>：日线 14 天内 ${fs['1d'] ? (fs['1d'].filled_rate * 100).toFixed(0) + '%（' + fs['1d'].n + ' 个）' : '—'}；4H 7 天内 ${fs['4h'] ? (fs['4h'].filled_rate * 100).toFixed(0) + '%（' + fs['4h'].n + ' 个）' : '—'}`);
  if (L.cme && L.cme.length) { const open = L.cme.filter(g => !g.filled); items.push(`<b>CME 缺口</b>（近似）：${open.length ? open.map(g => `${esc(g.date)} 周 ${price(g.lo)}–${price(g.hi)} 未回补`).join('；') : `近 ${L.cme.length} 个缺口都已回补`}`); }
  return `<article class="card"><header><span class="sym">${esc(c.sym)}</span><span class="big">${price(p)}</span></header>${scale}<div class="lv">${rows}</div><ul class="fp">${items.map(x => `<li>${x}</li>`).join('')}</ul></article>`;
};
$('lvls').innerHTML = core.map(lvCard).join('') || '<p>今天没有算出支撑压力数据。</p>';

// ---- 期权 ----
const optCard = (cur, o) => {
  if (!o) return `<article class="card"><h3>${cur}</h3><p>今天的期权数据获取失败。</p></article>`;
  const w = o.week_ago || {}, sk = o.skew || {}, iv = o.atm_iv || {};
  const chg = (a, b, d = 2) => num(a) && num(b) ? `（一周前 ${b.toFixed(d)}）` : '';
  const mood = sk['30d'] ? (sk['30d'].skew >= 5 ? '防守：下跌保护明显更贵' : sk['30d'].skew <= -2 ? '进攻：看涨期权更贵' : '中性') : '—';
  const mx = Math.max(...o.top_call_strikes.map(x => x.oi), ...o.top_put_strikes.map(x => x.oi)) || 1;
  const bar = (x, col) => `<div class="wall"><span>${price(x.k)}</span><span class="b" style="width:${(x.oi / mx * 100).toFixed(1)}%;background:${col}"></span><span style="text-align:right">${usd(x.usd)}</span></div>`;
  const cal = (o.calendar || []).filter(c => c.usd >= 1e7 || c.big);
  const un = (o.unusual || []).slice(0, 5);
  return `<article class="card"><header><h3>${cur}</h3><span class="big">${price(o.spot)}</span></header>
  <ul class="fp">
   <li><b>情绪</b>：${mood}</li>
   <li><b>25-delta 偏度</b>：30 天 ${sk['30d'] ? sk['30d'].skew.toFixed(2) : '—'}${chg(sk['30d'] && sk['30d'].skew, w.skew30)}；7 天 ${sk['7d'] ? sk['7d'].skew.toFixed(2) : '—'}</li>
   <li><b>Put/Call</b>：持仓 ${f2(o.pc_oi)}${chg(o.pc_oi, w.pc_oi)}；24h 成交 ${f2(o.pc_vol)}${chg(o.pc_vol, w.pc_vol)}</li>
   <li><b>平值隐含波动率</b>：约 7 天 ${iv['7d'] ? iv['7d'].atm_iv.toFixed(1) : '—'}，30 天 ${iv['30d'] ? iv['30d'].atm_iv.toFixed(1) : '—'}，90 天 ${iv['90d'] ? iv['90d'].atm_iv.toFixed(1) : '—'}${o.term_inverted ? '。<b style="color:var(--dn)">近月高于远月（倒挂）</b>，市场预期短期波动大' : ''}</li>
   <li><b>DVOL</b>：${f2(o.dvol)}${chg(o.dvol, o.dvol_7d_ago)}；持仓 ${usd(o.oi_total_usd)}，24h 成交 ${usd(o.vol_24h_usd)}</li>
   <li><b>期权墙</b>（60 天内到期）：近处看涨墙 ${price(o.near_call_wall)}，近处看跌墙 ${price(o.near_put_wall)}；最大看涨持仓 ${price(o.call_wall)}，最大看跌持仓 ${price(o.put_wall)}</li>
  </ul>
  <h4>看涨持仓最多的行权价</h4>${o.top_call_strikes.map(x => bar(x, 'var(--up)')).join('')}
  <h4>看跌持仓最多的行权价</h4>${o.top_put_strikes.map(x => bar(x, 'var(--dn)')).join('')}
  <h4>未来 4 周到期日历</h4>
  <div class="scroll"><table class="cal"><thead><tr><th>到期日</th><th>持仓</th><th>P/C</th><th>最大痛点</th></tr></thead><tbody>${cal.map(c => `<tr><td>${esc(c.exp.slice(5))}${c.monthly ? ' <span class="tag o">月度</span>' : c.big ? ' <span class="tag">大额</span>' : ''}</td><td>${usd(c.usd)}</td><td>${f2(c.pc)}</td><td>${price(c.max_pain)}</td></tr>`).join('')}</tbody></table></div>
  <h4>异常交易量</h4>
  ${un.length ? `<ul class="fp">${un.map(u => `<li><b>${esc(u.name)}</b> 成交 ${usd(u.usd)}，${esc(u.action)}${num(u.doi) ? `（持仓 ${u.doi >= 0 ? '+' : ''}${u.doi.toFixed(0)} 张）` : ''}。${esc(u.basis)}</li>`).join('')}</ul>` : '<p class="lg">今天没有异常交易量。</p>'}
  ${o.history_days < 3 ? `<p class="lg">期权历史记录才 ${o.history_days} 天：异常交易量暂时按"成交量占持仓比例"判断，"一周前"的对比要 7 天后才有。</p>` : ''}
  </article>`;
};
$('opts').innerHTML = optCard('BTC', op.BTC) + optCard('ETH', op.ETH);

// ---- CFTC ----
{
  const C = M.cftc || {};
  const unit = s => s === 'BTC' ? ' BTC' : ' ETH';
  const n0 = v => num(v) ? (v >= 0 ? '+' : '−') + Math.abs(v).toLocaleString('en-US', {maximumFractionDigits: 0}) : '—';
  const cc = (sym) => {
    const x = C[sym]; if (!x) return `<article class="card"><h3>${sym}</h3><p>今天没有取到 CFTC 数据。</p></article>`;
    const L = x.latest, P = x.prev || {};
    const rows = [['资产管理机构', 'am_net'], ['杠杆基金', 'lm_net'], ['交易商', 'dl_net']];
    const hist = x.history.slice(-8);
    const mx = Math.max(...hist.map(h => Math.abs(h.am_net)), ...hist.map(h => Math.abs(h.lm_net))) || 1;
    const bars = hist.map(h => `<div class="cf"><span>${esc(h.date.slice(5))}</span><span style="display:flex;gap:4px"><span class="b" style="width:${(Math.abs(h.am_net) / mx * 50).toFixed(1)}%;background:${h.am_net >= 0 ? 'var(--up)' : 'var(--dn)'}"></span><span class="b" style="width:${(Math.abs(h.lm_net) / mx * 50).toFixed(1)}%;background:${h.lm_net >= 0 ? 'var(--sky)' : 'var(--org)'}"></span></span><span style="text-align:right">${n0(h.am_net)} / ${n0(h.lm_net)}</span></div>`).join('');
    return `<article class="card"><header><h3>${sym}</h3><span class="lg">报告日期 ${esc(L.date)}</span></header>
    <ul class="fp">${rows.map(r => `<li><b>${r[0]}净持仓</b>：${n0(L[r[1]])}${unit(sym)}（较上期 ${n0(num(P[r[1]]) ? L[r[1]] - P[r[1]] : null)}）</li>`).join('')}
    <li><b>总持仓</b>：${n0(L.oi).replace('+', '')}${unit(sym)}（较上期 ${pc(num(P.oi) ? (L.oi / P.oi - 1) * 100 : null)}）</li>
    <li><b>资产管理机构</b>：多 ${n0(L.am_long).replace('+', '')}，空 ${n0(L.am_short).replace('+', '')}；<b>杠杆基金</b>：多 ${n0(L.lm_long).replace('+', '')}，空 ${n0(L.lm_short).replace('+', '')}</li></ul>
    <h4>近 8 期净持仓：资产管理机构 / 杠杆基金</h4>${bars}
    <p class="lg">绿/红：资产管理机构净多/净空；蓝/橙：杠杆基金净多/净空。</p></article>`;
  };
  $('cftc').innerHTML = cc('BTC') + cc('ETH');
}

// ---- 命中率 ----
{
  const T = D.tracking || {}, B = T.by_label || {};
  const fvg = {d: [0, 0], h: [0, 0]};
  coins.forEach(c => { const f = (c.levels || {}).fvg_stats || {}; if (f['1d']) { fvg.d[0] += f['1d'].n; fvg.d[1] += f['1d'].filled_rate * f['1d'].n; } if (f['4h']) { fvg.h[0] += f['4h'].n; fvg.h[1] += f['4h'].filled_rate * f['4h'].n; } });
  const fr2 = a => a[0] ? `${(a[1] / a[0] * 100).toFixed(0)}%（${a[0]} 个缺口）` : '—';
  let h = `<p><b>FVG 回补率（15 个币合计）</b>：日线缺口 14 天内完全回补 ${fr2(fvg.d)}；4H 缺口 7 天内完全回补 ${fr2(fvg.h)}。</p>`;
  if (T.evaluated) {
    h += `<div class="scroll"><table style="margin-top:10px"><thead><tr><th>强度</th><th>样本</th><th>7 天内触及</th><th>触及后守住</th><th>被突破</th></tr></thead><tbody>` +
      ['强', '中', '弱'].filter(k => B[k]).map(k => { const b = B[k]; return `<tr><td>${k}</td><td>${b.n}</td><td>${(b.touched / b.n * 100).toFixed(0)}%</td><td>${b.touched ? (b.held / b.touched * 100).toFixed(0) + '%' : '—'}</td><td>${(b.broken / b.n * 100).toFixed(0)}%</td></tr>`; }).join('') + '</tbody></table></div>';
  } else {
    h += `<p style="margin-top:8px">支撑压力区从 ${esc(T.first_log || '—')} 开始记录（已 ${T.log_days || 0} 天），${esc(T.first_eval_date || '—')} 起有第一批 7 天检查结果。</p>`;
  }
  $('trk').innerHTML = h;
}

// ---- 候补 ----
const R = D.rules || {};
$('watchlede').textContent = `候补币同样每天采集和打分。连续 ${R.streak_days} 天 30 天平均市值排名进入前 ${R.promote_rank}，在每周一的检查中升入核心。`;
$('watch').innerHTML = `<thead><tr><th>币种</th><th>均值排名</th><th>价格</th><th>24h</th><th>7 天</th><th>30 天</th><th class="l">七项得分</th><th>总分</th><th>升级计数</th></tr></thead><tbody>` +
  watch.map(c => `<tr><td><span class="sym">${esc(c.sym)}</span><span class="nm">${esc(c.name)}</span></td><td>${c.rank30 ?? '—'}</td><td>${price(c.price)}</td><td class="${cls(c.chg24)}">${pc(c.chg24)}</td><td class="${cls(c.chg7d)}">${pc(c.chg7d)}</td><td class="${cls(c.chg30d)}">${pc(c.chg30d)}</td><td class="l"><span class="chips">${KEYS.map(k => chip(c.score.items[k[0]])).join('')}</span></td><td><b class="v ${vcls(c.score.total)}">${c.score.total > 0 ? '+' : ''}${c.score.total}</b></td><td>${c.streak_promote || 0} / ${R.streak_days}</td></tr>`).join('') + '</tbody>';

// ---- 市场层面 ----
const mac = M.macro || {};
const cards2 = [];
const cb = M.coinbase_premium || {};
cards2.push(['Coinbase 溢价', ['BTC', 'ETH'].map(s => cb[s] ? `${s} ${pc(cb[s].premium_pct, 3)}` : `${s} —`).join(' · '), '正值说明美国现货买盘强于离岸市场，持续为负说明美国资金在卖。']);
if (mac.usd_broad) cards2.push(['美元（广义指数）', f2(mac.usd_broad.value), `5 日 ${pc(mac.usd_broad.chg5, 2)}，20 日 ${pc(mac.usd_broad.chg20, 2)}，截至 ${mac.usd_broad.date}${mac.usd_broad.stale ? '（今天获取失败，沿用上次数据）' : ''}。美元走强通常压制加密资产。`]);
if (mac.nasdaq) cards2.push(['纳斯达克综合指数', mac.nasdaq.value.toLocaleString('en-US', {maximumFractionDigits: 0}), `5 日 ${pc(mac.nasdaq.chg5)}，20 日 ${pc(mac.nasdaq.chg20)}，截至 ${mac.nasdaq.date}${mac.nasdaq.stale ? '（今天获取失败，沿用上次数据）' : ''}。`]);
if (mac.us10y) cards2.push(['美国 10 年期国债', mac.us10y.value.toFixed(2) + '%', `5 日 ${pc(mac.us10y.chg5)}，20 日 ${pc(mac.us10y.chg20)}（收益率的相对变化），截至 ${mac.us10y.date}${mac.us10y.stale ? '（今天获取失败，沿用上次数据）' : ''}。`]);
if (st) cards2.push(['稳定币供应', usd(st.total), Object.entries(st.parts).map(([k, v]) => `${k === 'tether' ? 'USDT' : 'USDC'} ${usd(v.now)}，7 天 ${pc(v.chg7d, 2)}，30 天 ${pc(v.chg30d, 2)}`).join('；') + '。持续增长代表场外资金在进场。']);
if (fg) cards2.push(['恐惧贪婪指数', `${fg.value} · ${fg.label}`, `一周前 ${fg.value_7d_ago}。低于 20 为极度恐慌，往往出现在阶段性低点附近，但不能单独作为买入信号。`]);
$('mkt').innerHTML = cards2.map(c => `<div class="card"><h3>${esc(c[0])}</h3><div class="big" style="margin-top:6px">${esc(c[1])}</div><p>${esc(c[2])}</p></div>`).join('');

// ---- 选币排名 ----
$('rulelede').textContent = `剔除${R.excluded}，并要求有 OKX USDT 永续合约、OKX 与 Hyperliquid 合约持仓合计不低于 ${usd(R.min_perp_oi_usd)}。按 30 天平均市值排名：BTC、ETH 固定；核心币连续 ${R.streak_days} 天排在第 ${R.demote_rank} 名之后才降级，候补币连续 ${R.streak_days} 天进入前 ${R.promote_rank} 才升级，${R.review}检查一次。`;
const tierOf = s => (coins.find(c => c.sym === s) || {}).tier;
const rk = (D.ranking || []).slice(0, 20);
const mx = Math.max(...rk.map(r => r.mcap30 || 0)) || 1;
$('rank').innerHTML = rk.map(r => { const t = tierOf(r.sym); const k = t === 'fixed' ? 'f' : t === 'core' ? 'c' : t === 'watch' ? 'w' : ''; return `<div class="rk"><span>${r.rank30}</span><b>${esc(r.sym)}</b><span class="bar ${k}" style="width:${Math.max(1, Math.sqrt((r.mcap30 || 0) / mx) * 100).toFixed(1)}%"></span><span style="text-align:right">${usd(r.mcap30)}</span></div>`; }).join('');
const hist = (D.universe_history || []).slice().reverse();
$('events').innerHTML = (D.events && D.events.length ? `<p><span class="tag o">本次</span> ${esc(D.events.join('；'))}</p>` : '<p>本次运行没有调整名单。</p>') +
  (hist.length ? '<p style="margin-top:6px;color:var(--mute)">名单变动记录：' + hist.map(h => `${esc(h.date)} ${esc(h.event)}`).join('；') + '</p>' : '') +
  '<p style="margin-top:6px;color:var(--mute)">条形长度按市值的平方根缩放，便于同时看清头部和尾部。</p>';

$('foot').textContent = `生成于 ${D.generated_utc} UTC，采集用时 ${D.elapsed_s} 秒。数据来自 CoinGecko、币安现货、OKX、Hyperliquid、Coinbase、Deribit、FRED、alternative.me 的公开接口。`;

addEventListener('claude:export', e => e.detail.setRows('#score', core.map(c => ({币种: c.sym, 价格: price(c.price), '24h': pc(c.chg24), '7 天': pc(c.chg7d), '30 天': pc(c.chg30d), 总分: c.score.total, 结论: c.score.verdict, ...Object.fromEntries(KEYS.map(k => [k[1], c.score.why[k[0]] || '—']))}))));
}
</script>
</body>
</html>
"""

out = HTML.replace("__DATA__", payload)
with open(os.path.join(SITE, "index.html"), "w") as f:
    f.write(out)
print(os.path.join(SITE, "index.html"), len(out), "bytes")
