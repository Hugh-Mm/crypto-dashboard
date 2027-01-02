// node test_page.js [网页文件]：检查“每日单子”的三个选项。模拟连续几次更新，核对记录、之后的单子、盈亏、撤销、改仓位、备份和 claude.ai 数据库。先运行 python3 render.py
const { chromium } = require('playwright'), http = require('http'), fs = require('fs');
const FILE = process.argv[2] || __dirname + '/site/index.html', html = fs.readFileSync(FILE, 'utf8'), fails = []; let n = 0;
const ok = (c, m) => { n++; if (!c) fails.push(m); }, near = (a, b, m, e = 1e-6) => ok(Math.abs(a - b) <= e * Math.max(1, Math.abs(b)), `${m}：得 ${a}，应为 ${b}`);
const RE = /(<script type="application\/json" id="data">)([\s\S]*?)(<\/script>)/, D0 = JSON.parse(RE.exec(html)[2]), copy = x => JSON.parse(JSON.stringify(x));
const LOT = { XRP: .1, DOGE: 1, SOL: .01, LINK: .01, ADA: 1, HYPE: .01 }, fit = (s, q) => LOT[s] ? +(Math.floor(q / LOT[s] + 1e-7) * LOT[s]).toFixed(8) : +q.toPrecision(3);
const stamp = h => new Date(Date.now() - h * 36e5).toISOString().slice(0, 16).replace('T', ' ');
// 造一次更新。pos：{币: [占比, 现价, 均价]}；ord：[[币, 叫法, 从, 到, 价格]]；shut：{币: 均价}
const make = (g, pos, ord, shut = {}, px = {}) => { const d = copy(D0), P = d.paper_trio, t = P.positions[0]; d.generated_utc = g; P.updated = g; P.px = px;
  P.positions = Object.entries(pos).map(([s, [w, last, entry]]) => ({ ...t, sym: s, dir: Math.sign(w), w, last, entry, notional: Math.abs(w) * 20000, net: 1, notes: [] })); P.orders = ord.map(([sym, act, from, to, price]) => ({ sym, act, from, to, price, why: '测试' }));
  P.closed = Object.entries(shut).map(([s, e]) => ({ sym: s, dir: -1, closed: g, opened: g, entry: e, exit: e, pnl: 0, pct: 0, days: 1, why: 'x', fees: 0, funding: 0, notional: 1, notes: [] }));
  return html.replace(RE, (m, a, x, z) => a + JSON.stringify(d).replace(/<\//g, '<\\/') + z); };
const U1 = { XRP: [-.2, .7196, .7196], DOGE: [-.1711, .04384, .04384], SOL: [-.1213, 57.66, 57.66], PEPE: [.1177, 3.4393e-6, 3.4393e-6], LINK: [-.1022, 7.099, 7.099], WLD: [.0942, .2185, .2185] }, O1 = Object.entries(U1).map(([s, [w, p]]) => [s, w > 0 ? '开多' : '开空', 0, w, p]);

(async () => {
  const b = await chromium.launch(); let port = +(process.env.PORT || 8200);
  const world = async (o = {}) => { let page = ''; const me = port++, srv = http.createServer((q, r) => { r.setHeader('content-type', 'text/html; charset=utf-8'); r.end(page); }).listen(me);
    const c = await b.newContext({ timezoneId: 'Asia/Shanghai', locale: 'zh-CN', viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, ...(o.ctx || {}) }), p = await c.newPage(); p.on('pageerror', e => fails.push('页面报错：' + e.message)); await p.route(/^https:/, r => r.abort()); if (o.init) await p.addInitScript(o.init);
    const w = { p, async load(x, hash = '#trio') { page = x; await p.goto(`http://localhost:${me}/?${Math.random()}${hash}`); await p.waitForTimeout(40); }, go: (s, a) => p.click(`#tr-list [data-tr="${s}"][data-go3="${a}"]`), li: s => p.evaluate(s => { const x = [...document.querySelectorAll('#tr-list li')].find(x => x.textContent.includes(s)); return x ? x.innerText.replace(/\s+/g, ' ') : ''; }, s),
      my: s => p.evaluate(s => { const x = [...document.querySelectorAll('#tr-my li')].find(x => x.textContent.includes(s)); return x ? x.innerText.replace(/\s+/g, ' ') : ''; }, s), rec: () => p.evaluate(() => (JSON.parse(localStorage.getItem('cd-tbook') || '{"r":[]}')).r), sum: () => p.innerText('#tr-my'), brief: () => p.evaluate(() => document.getElementById('ov-trio').textContent),
      fill: async (px, q) => { if (px !== null) await p.fill('#tr-list [data-f=px]', String(px)); if (q !== null) await p.fill('#tr-list [data-f=q]', String(q)); await p.click('#tr-list [data-go3=save]'); }, end: async () => { await c.close(); srv.close(); } }; return w; };
  const cap = 320, q1 = s => fit(s, Math.abs(U1[s][0]) * cap / U1[s][1]);
  const jobs = {
    async 连续几次更新() {
      const w = await world(), g1 = stamp(9), g2 = stamp(1); await w.load(make(stamp(0.2), U1, O1)); await w.p.fill('#tr-cap', '320');
      // —— 第一次：六笔开仓，四种处理
      ok((await w.li('XRP')).includes(`约 $64`) && (await w.li('XRP')).includes('88.9 个'), 'XRP 数量不对：' + await w.li('XRP')); ok((await w.li('PEPE')).includes('1000PEPE') && (await w.li('PEPE')).includes('$0.003439'), 'PEPE 没按币安代号显示：' + await w.li('PEPE'));
      await w.go('XRP', 'done'); await w.go('DOGE', 'fix'); await w.fill('0.0436', '1240'); await w.go('SOL', 'done'); await w.go('PEPE', 'no'); await w.go('LINK', 'done');
      const R = Object.fromEntries((await w.rec()).map(r => [r.s, r])); near(R.XRP.q, -q1('XRP'), 'XRP 记录的数量'); near(R.DOGE.q, -1240, 'DOGE 记录的数量'); near(R.DOGE.p, .0436, 'DOGE 成交价'); ok(R.PEPE.k === 'no' && R.PEPE.q === null, 'PEPE 应记为没开成');
      ok((await w.li('开空 DOGE')).includes('比单子差 0.55%'), 'DOGE 差价不对：' + await w.li('开空 DOGE')); ok((await w.brief()).includes('还剩 1 笔：开多 WLD'), '总览剩余不对：' + await w.brief()); ok((await w.my('PEPE')).includes('没开成') && (await w.my('WLD')).includes('还没记录'), '我的仓位状态不对');
      near(parseFloat((await w.my('DOGE')).match(/[+−]\$([\d.]+)/)[1]), 1240 * (.04384 - .0436), 'DOGE 浮亏', .01);
      // —— 第二次：价格变了。XRP 平、PEPE 减、SOL 加、DOGE 减、WLD 平（没记录过）、LINK 反手、ADA 新开
      const px = { XRP: .70, DOGE: .0420, SOL: 55, PEPE: 3.2e-6, WLD: .23, LINK: 7.3, ADA: .115 };
      await w.load(make(stamp(0.1), { SOL: [-.18, 55, 56.8], DOGE: [-.10, .042, .04384], PEPE: [.05, 3.2e-6, 3.4393e-6], LINK: [.08, 7.3, 7.3], ADA: [-.09, .115, .115] }, [['XRP', '平空', -.195, 0, px.XRP], ['WLD', '平多', .099, 0, px.WLD], ['PEPE', '减多', .1095, .05, px.PEPE], ['DOGE', '减空', -.164, -.10, px.DOGE], ['LINK', '反手做多', -.105, .08, px.LINK], ['SOL', '加空', -.1157, -.18, px.SOL], ['ADA', '开空', 0, -.09, px.ADA]], { XRP: .7196, WLD: .2185, LINK: 7.099 }));
      let t = await w.li('XRP'); ok(t.includes('平掉全部 XRP 空单') && t.includes('88.9 个'), 'XRP 应平掉我有的 88.9 个：' + t); t = await w.li('PEPE'); ok(t.includes('这次不用动') && t.includes('你之前没开成，没有仓位可减') && !t.includes('下好了'), '没开成的 PEPE 不该再叫人减：' + t);
      const cutD = fit('DOGE', 1240 - .10 * cap / px.DOGE), addS = fit('SOL', .18 * cap / px.SOL - q1('SOL')), newL = fit('LINK', .08 * cap / px.LINK);
      t = await w.li('DOGE'); ok(t.includes(`${cutD} 个`) && t.includes('减空'), `DOGE 应减 ${cutD}：` + t); t = await w.li('SOL'); ok(t.includes(`${addS} 个`) && t.includes('加空'), `SOL 应加 ${addS}：` + t); t = await w.li('LINK'); ok(t.includes('先平掉空单，再开多') && t.includes(`${newL} 个`), `LINK 应反手到 ${newL}：` + t); t = await w.li('WLD'); ok(t.includes('平掉全部 WLD 多单'), 'WLD 没记录过，应照策略平：' + t);
      ok((await w.brief()).includes('这次 6 笔：'), '第二次总览笔数不对（自动跳过的不算）：' + await w.brief());
      for (const s of ['XRP', 'WLD', 'DOGE', 'LINK', 'ADA']) await w.go(s, 'done'); await w.go('SOL', 'fix'); await w.fill('55.2', null);
      ok((await w.brief()).includes('这次 6 笔都处理完了'), '第二次处理完：' + await w.brief());
      // —— 独立算一遍：每个币的数量、均价、已实现
      const fee = .0005, H = {}, tr = (s, q, p) => { const h = H[s] = H[s] || { q: 0, e: 0 }; real -= Math.abs(q) * p * fee; if (h.q * q >= 0) { h.e = (h.e * Math.abs(h.q) + p * Math.abs(q)) / (Math.abs(h.q) + Math.abs(q)); h.q += q; } else { const c = Math.min(Math.abs(h.q), Math.abs(q)); real += (p - h.e) * c * Math.sign(h.q); if (Math.abs(q) > Math.abs(h.q)) h.e = p; h.q += q; } }; let real = 0;
      tr('XRP', -q1('XRP'), .7196); tr('DOGE', -1240, .0436); tr('SOL', -q1('SOL'), 57.66); tr('LINK', -q1('LINK'), 7.099); H.WLD = { q: fit('WLD', .099 * cap / px.WLD), e: .2185 };
      tr('XRP', q1('XRP'), px.XRP); tr('WLD', -H.WLD.q, px.WLD); tr('DOGE', cutD, px.DOGE); tr('LINK', q1('LINK') + newL, px.LINK); tr('ADA', -fit('ADA', .09 * cap / px.ADA), px.ADA); tr('SOL', -addS, 55.2);
      let un = 0; for (const s in H) if (Math.abs(H[s].q) > 1e-9) un += (px[s] - H[s].e) * H[s].q; const T = await w.sum(), m = T.match(/浮动盈亏 ([+−]?)\$([\d.]+)，已实现和手续费 ([+−]?)\$([\d.]+)/), sg = (a, b) => (a === '−' ? -1 : 1) * b;
      ok(!!m, '盈亏没显示：' + T.slice(0, 80)); if (m) { ok(Math.abs(sg(m[1], +m[2]) - un) < .011, `浮动盈亏 ${m[1]}${m[2]}，独立算 ${un.toFixed(3)}`); ok(Math.abs(sg(m[3], +m[4]) - real) < .011, `已实现 ${m[3]}${m[4]}，独立算 ${real.toFixed(3)}`); }
      ok((await w.my('SOL')).includes(`${+H.SOL.q.toFixed(2) * -1} 个`) && (await w.my('LINK')).includes('做多'), 'SOL/LINK 仓位不对：' + await w.my('SOL') + await w.my('LINK')); ok(!(await w.my('XRP')) && !(await w.my('WLD')), '平掉的还列着');
      // —— 第三次：策略加 PEPE（之前没开成），其余不动
      await w.load(make(stamp(0.05), { SOL: [-.18, 55, 56], DOGE: [-.10, .042, .04384], PEPE: [.12, 3.2e-6, 3.3e-6], LINK: [.08, 7.3, 7.3], ADA: [-.09, .115, .115] }, [['PEPE', '加多', .05, .12, 3.2e-6]]));
      t = await w.li('PEPE'); ok(t.includes('开多 PEPE，约 $38') && t.includes('之前没开成，这次能开就一起补上') && t.includes('12,000 个'), '没开成的币加仓时应按全部目标开：' + t);
      await w.go('PEPE', 'no'); ok((await w.brief()).includes('这次 1 笔都处理完了，1 笔没下成'), '没开成的总览：' + await w.brief());
      // —— 策略平掉 PEPE：我一直没开成，绝不能叫我去平
      await w.load(make(stamp(0.03), { SOL: [-.18, 55, 56], DOGE: [-.10, .042, .04384], LINK: [.08, 7.3, 7.3], ADA: [-.09, .115, .115] }, [['PEPE', '平多', .12, 0, 3e-6]], { PEPE: 3.3e-6 }));
      t = await w.li('PEPE'); ok(t.includes('PEPE 这次不用动') && t.includes('你之前没开成，没有仓位可平') && !t.includes('下好了') && !t.includes('平掉全部'), '没开成的币，策略平仓时还叫人去平：' + t); ok((await w.brief()).includes('这次不用下单'), '只有自动跳过的，总览应说不用下单：' + await w.brief());
      // —— 第四次：漏了一次更新，策略已经平掉 SOL、ADA
      await w.load(make(stamp(0.02), { DOGE: [-.10, .042, .04384], LINK: [.08, 7.3, 7.3] }, [], {}, { SOL: 50, ADA: .12 }));
      ok((await w.my('SOL')).includes('策略已经没有这个仓位，应该平掉') && (await w.my('SOL')).includes('现价 $50.00'), '漏平没提醒：' + await w.my('SOL')); ok((await w.brief()).includes('你还拿着 SOL、ADA，策略已经平掉了') || (await w.brief()).includes('你还拿着 ADA、SOL'), '总览没提醒漏平：' + await w.brief());
      await w.p.click('#tr-my [data-my=edit][data-s="SOL"]'); await w.p.click('#tr-my [data-my=zero]'); ok(!(await w.my('SOL')), '点“没有这个仓位”后还在'); ok((await w.brief()).includes('你还拿着 ADA，'), '处理 SOL 后总览不对'); await w.end();
    },
    async 撤销和改() {
      const w = await world(); await w.load(make(stamp(.1), U1, O1)); await w.p.fill('#tr-cap', '320'); await w.go('XRP', 'done'); await w.go('XRP', 'undo'); ok(!(await w.rec()).length && (await w.li('XRP')).includes('不能开单'), '点“改”没退回三个选项');
      await w.go('XRP', 'no'); await w.go('XRP', 'undo'); await w.go('XRP', 'fix'); await w.fill('0.73', '40'); near((await w.rec())[0].q, -40, '改成部分成交'); ok((await w.li('XRP')).includes('比单子好 1.45%'), '卖得更高应算好：' + await w.li('XRP')); ok((await w.my('XRP')).includes('现在约 $29，应有约 $64'), '比应有的少没提示：' + await w.my('XRP'));
      await w.p.reload(); await w.p.waitForTimeout(40); ok((await w.rec()).length === 1 && (await w.li('XRP')).includes('已下好'), '刷新后丢了');
      await w.p.click('#tr-my [data-my=edit][data-s="XRP"]'); await w.p.fill('#tr-my [data-f=q]', '60'); await w.p.fill('#tr-my [data-f=px]', '0.725'); await w.p.click('#tr-my [data-my=save]'); ok((await w.my('XRP')).includes('60 个，均价 $0.7250'), '改仓位没生效：' + await w.my('XRP'));
      await w.p.click('#tr-my [data-my=wipe]'); ok((await w.rec()).length === 2, '清空应要点两次'); await w.p.click('#tr-my [data-my=wipe]'); ok(!(await w.rec()).length && (await w.sum()).includes('在上面的单子里点'), '没清空'); await w.end();
    },
    async 防填错() {
      const w = await world(); await w.load(make(stamp(.1), U1, O1)); await w.p.fill('#tr-cap', '320'); const err = () => w.p.innerText('#tr-list .cf3');
      await w.go('XRP', 'fix'); await w.fill('7.2', '88.9'); ok((await err()).includes('价格和单子差了 901%') && !(await w.rec()).length, '小数点填错没拦住：' + await err()); await w.fill('0.72', '88.9'); ok((await w.rec()).length === 1, '改对后没存上');
      await w.go('DOGE', 'fix'); await w.fill(null, '55'); ok((await err()).includes('是不是填成了金额') && (await w.rec()).length === 1, '数量填成金额没拦住：' + await err()); await w.p.click('#tr-list [data-go3=save]'); ok((await w.rec()).length === 2, '确认后应能存');
      await w.go('SOL', 'fix'); for (const [a, c] of [['', '1'], ['0', '1'], ['-5', '1'], ['abc', '1'], ['57', '0']]) { await w.fill(a, c); ok((await err()).includes('都要填大于 0') && (await w.rec()).length === 2, `“${a}/${c}”没拦住`); } await w.p.click('#tr-list [data-go3=back]'); ok((await w.li('SOL')).includes('成交价不同'), '取消没退回');
      await w.go('PEPE', 'fix'); ok(await w.p.inputValue('#tr-list [data-f=px]') === '0.0034393', 'PEPE 应预填 1000PEPE 的价格：' + await w.p.inputValue('#tr-list [data-f=px]')); await w.fill('0.0035', '10,900'); const r = (await w.rec()).find(x => x.s === 'PEPE'); near(r.p, 3.5e-6, 'PEPE 单价换算'); near(r.q, 10900000, 'PEPE 数量换算'); ok((await w.my('PEPE')).includes('10,900 个 1000PEPE，均价 $0.003500'), 'PEPE 显示不对：' + await w.my('PEPE'));
      await w.go('LINK', 'fix'); await w.p.fill('#tr-list [data-f=px]', '7.11'); await w.p.press('#tr-list [data-f=px]', 'Enter'); ok((await w.rec()).length === 4, '回车没保存');
      await w.load(make(stamp(.05), { DOGE: U1.DOGE }, [['XRP', '平空', -.2, 0, .7]], { XRP: .7196 })); await w.go('XRP', 'fix'); await w.fill('0.7', '100'); ok((await err()).includes('记录里你只有 88.9 个') && (await err()).includes('反方向'), '平多了没拦住：' + await err()); await w.fill('0.7', '50'); near(parseFloat((await w.my('XRP')).match(/([\d.]+) 个/)[1]), 38.9, '只平了一部分'); ok((await w.my('XRP')).includes('策略已经没有这个仓位'), '剩下的没提醒'); await w.end();
    },
    async 没填本金() {
      const w = await world(); await w.load(make(stamp(.1), U1, O1)); ok((await w.li('XRP')).includes('开空 XRP，本金的 20.0%'), '没本金时的写法：' + await w.li('XRP')); await w.go('XRP', 'done'); ok((await w.li('XRP')).includes('没填本金，没有记下数量') && (await w.my('XRP')).includes('还没记录'), '没本金时：' + await w.li('XRP'));
      await w.go('DOGE', 'fix'); ok(await w.p.inputValue('#tr-list [data-f=q]') === '', '没本金时数量应留空'); await w.fill('0.0438', '1200'); near((await w.rec()).find(r => r.s === 'DOGE').q, -1200, '没本金也能手填');
      await w.load(make(stamp(.05), {}, [['XRP', '平空', -.2, 0, .7], ['DOGE', '平空', -.17, 0, .043]], { XRP: .7196, DOGE: .04384 })); ok((await w.li('DOGE')).includes('1,200 个'), '手填过的应知道平多少：' + await w.li('DOGE')); await w.go('XRP', 'done'); await w.go('DOGE', 'done'); ok(!(await w.my('XRP')) && !(await w.my('DOGE')), '平完应清空'); await w.end();
    },
    async 旧记录转过来() {
      const g = stamp(.1), w = await world(); await w.load(make(g, U1, O1)); await w.p.evaluate(g => { localStorage.setItem('cd-tcap', '320'); localStorage.setItem('cd-tdone', JSON.stringify({ g, s: ['XRP', 'SOL'] })); }, g); await w.p.reload(); await w.p.waitForTimeout(40);
      const r = await w.rec(); ok(r.length === 2 && r.every(x => x.k === 'done') && (await w.li('XRP')).includes('已下好'), '以前点过的“下好了”没转过来：' + JSON.stringify(r)); await w.p.reload(); await w.p.waitForTimeout(40); ok((await w.rec()).length === 2, '转了两遍'); await w.end();
    },
    async 备份恢复() {
      const a = await world(), c = await world(), pg = make(stamp(.1), U1, O1); await a.load(pg); await a.p.fill('#tr-cap', '320'); await a.go('XRP', 'done'); await a.go('PEPE', 'no'); await a.load(pg, '#calc'); await a.p.click('#v-calc details:has(#hp-bk) summary'); await a.p.click('#hp-ex'); const txt = await a.p.inputValue('#hp-bk'); ok((await a.p.innerText('#hp-bkm')).includes('2 条成交记录'), '备份没带成交记录');
      await c.load(pg, '#trio'); await c.p.fill('#tr-cap', '320'); await c.go('XRP', 'done'); await c.load(pg, '#calc'); await c.p.click('#v-calc details:has(#hp-bk) summary'); await c.p.fill('#hp-bk', txt); await c.p.click('#hp-im'); ok((await c.p.innerText('#hp-bkm')).includes('成交记录恢复了 1 条'), '同一笔不该重复恢复：' + await c.p.innerText('#hp-bkm')); ok((await c.rec()).length === 2, '恢复后条数不对'); await a.end(); await c.end();
    },
    async 数据库() {
      const init = `(() => { const K = 'fakedb', get = () => JSON.parse(localStorage.getItem(K) || '{}'); let cb; const snap = () => ({ metadata: { fromCache: false, hasPendingWrites: false }, docs: Object.values(get()).map(d => ({ data: () => d })) }); window.claude = { use: async k => k === 'user' ? { id: async () => 'u1' } : { collection: () => ({ onSnapshot: f => { cb = f; setTimeout(() => f(snap()), 20); }, doc: id => ({ set: async x => { if (JSON.stringify(x).includes('undefined')) throw 1; const d = get(); d[id] = x; localStorage.setItem(K, JSON.stringify(d)); setTimeout(() => cb(snap()), 5); }, delete: async () => {} }) }) } }; })()`;
      const w = await world({ init }); await w.load(make(stamp(.1), U1, O1)); await w.p.waitForTimeout(80); await w.p.fill('#tr-cap', '320'); await w.go('XRP', 'done'); await w.p.waitForTimeout(60); let d = await w.p.evaluate(() => JSON.parse(localStorage.getItem('fakedb'))); ok(d.trio && d.trio.r.length === 1 && d.trio.kind === 'trio', '没存进数据库'); ok((await w.sum()).includes('XRP') && (await w.p.innerText('#tr-myh')).includes('claude.ai'), '没写明存在哪');
      await w.p.evaluate(() => localStorage.removeItem('cd-tbook')); await w.p.reload(); await w.p.waitForTimeout(120); ok((await w.li('XRP')).includes('已下好'), '换设备（本地没有）时没从数据库取回'); await w.go('SOL', 'done'); await w.p.waitForTimeout(60); d = await w.p.evaluate(() => JSON.parse(localStorage.getItem('fakedb'))); ok(d.trio.r.length === 2, '取回后再记没存上'); await w.end();
    },
    async 各种宽度() {
      for (const width of [320, 360, 390, 768, 1280]) { const w = await world({ ctx: { viewport: { width, height: 800 }, isMobile: width < 700 } }); await w.load(make(stamp(.1), U1, O1)); await w.p.fill('#tr-cap', '320'); await w.go('XRP', 'done'); await w.go('PEPE', 'no'); await w.go('DOGE', 'fix');
        const z = await w.p.evaluate(() => { const D = document.documentElement, B = [...document.querySelectorAll('#tr-list .bts')].filter(x => x.children.length === 3); return { o: D.scrollWidth - D.clientWidth, low: [...document.querySelectorAll('#tr-list button')].filter(x => x.offsetHeight < 44).length, row: B.every(x => new Set([...x.children].map(c => c.offsetTop)).size === 1), cut: [...document.querySelectorAll('#tr-list button')].filter(x => x.scrollWidth > x.clientWidth + 1).length }; });
        ok(z.o <= 0 && !z.low && z.row && !z.cut, `${width}px 版面：${JSON.stringify(z)}`); await w.p.click('#tr-my [data-my=edit][data-s="XRP"]'); ok(await w.p.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), width + 'px 改仓位的表超宽'); await w.end(); }
    },
    async 兜底和低于最低() {
      const w = await world(), pg = make(stamp(.1), { LINK: [-.05, 7.1, 7.1] }, [['SOL', '平多', .12, 0, 50], ['LINK', '开空', 0, -.05, 7.1], ['BTC', '开空', 0, -.05, 47000]], { SOL: 60 }).replace('"sym":"SOL","act":"平多","from":0.12', '"lost":0.053,"sym":"SOL","act":"平多","from":0.12'); await w.load(pg); await w.p.fill('#tr-cap', '320');
      ok((await w.li('SOL')).includes('触发兜底') && (await w.li('SOL')).includes('累计亏了本金的 5.3%'), '兜底的单子：' + await w.li('SOL')); ok((await w.li('LINK')).includes('低于最低下单额（约 $20）'), '低于最低下单额没提示：' + await w.li('LINK')); ok(await w.p.isDisabled('#tr-list [data-tr="BTC"][data-go3="done"]'), '数量取整后为 0 时不该能点“下好了”'); await w.end();
    },
  };
  await Promise.all(Object.entries(jobs).map(([k, f]) => f().catch(e => fails.push(`${k} 中断：${e.message.split('\n').slice(0, 2).join(' ')}`)))); await b.close();
  console.log(`检查 ${n} 项，${fails.length ? '不对 ' + fails.length + ' 项：\n  ' + fails.join('\n  ') : '全部正确'}`); process.exit(fails.length ? 1 : 0);
})();
