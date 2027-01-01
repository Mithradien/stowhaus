// Översikten. Använder h(), api(), run(), show(), scanButton() och today()/inDays()/worth().
let dashTimers = [];
let dashRun = 0;
function stopDashboard() {
  dashRun++;
  dashTimers.forEach(clearInterval);
  dashTimers = [];
}

const SEASONS = ['vinter', 'vår', 'sommar', 'höst'];
const COLORS = ['#7fd69a', '#ff9852', '#62c8ff', '#c9a2ff', '#a89f94'];
const seasonNow = () => SEASONS[Math.floor(((new Date().getMonth() + 1) % 12) / 3)];  // dec–feb är vinter
const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const whole = n => Math.round(n).toLocaleString('sv-SE');

function svg(tag, attrs, ...kids) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}

function countUp(el, target, text, animate) {
  if (!animate || calm() || !target) { el.textContent = text(target); return; }
  const start = performance.now();
  (function step(t) {
    const x = Math.min(1, Math.max(0, (t - start) / 1400));
    el.textContent = text(target * (1 - (1 - x) ** 3));
    if (x < 1) requestAnimationFrame(step);
  })(start);
}

function ago(at) {
  const min = Math.floor((Date.now() / 1000 - at) / 60);
  if (min < 1) return 'nyss';
  if (min < 60) return `${min} min`;
  if (min < 1440) return `${Math.floor(min / 60)} tim`;
  return min < 2880 ? 'i går' : `${Math.floor(min / 1440)} dagar`;
}

// Värde per rum: underplatser räknas in i sitt rum, de fyra största visas för sig.
function perRoom(assets) {
  const all = valuePerRoom(assets);
  const rest = all.slice(4).reduce((s, r) => s + r[1], 0);
  return rest ? [...all.slice(0, 4), ['Övrigt', rest]] : all;
}

// De fyra kostnadstyperna i samma ordning och färger som i Husbudget, med sidan där posterna finns.
const COST_PARTS = [['fixed', 'Löpande fasta', '#7fd69a', '#/budgetrunning'], ['subscription', 'Abonnemang', '#62c8ff', '#/budgetsubs'],
  ['credit', 'Lån & krediter', '#c9a2ff', '#/budgetloans'], ['entries', 'Räkningar & inköp', '#ffc46b', '#/budgetbills']];
const money = n => whole(n) + ' kr';
const dayMonth = d => new Date(d + 'T12:00').toLocaleDateString('sv-SE', {day: 'numeric', month: 'short'});

// Ring med en båge per del. parts: [belopp, färg]. mid: det som står i mitten.
function donut(parts, ...mid) {
  const total = parts.reduce((s, p) => s + p[0], 0);
  let start = 0;
  const arcs = parts.filter(p => p[0] > 0).map(([sum, color], i) => {
    const share = sum / total * 100;
    const arc = svg('circle', {cx: 21, cy: 21, r: 17, class: 'arc', stroke: color, pathLength: 100,
      'stroke-dasharray': `${Math.max(share - 1, .5)} 100`, 'stroke-dashoffset': -start});
    arc.style.animationDelay = `${300 + i * 200}ms`;
    start += share;
    return arc;
  });
  return h('div', {class: 'donut'}, svg('svg', {viewBox: '0 0 42 42', 'aria-hidden': 'true'}, svg('circle', {cx: 21, cy: 21, r: 17, class: 'track'}), ...arcs),
    h('div', {class: 'mid'}, ...mid));
}

// Vad som sticker ut just nu. Tom lista = sektionen visas inte alls.
function attentionItems(eco, trashed) {
  const out = [];
  const add = (href, tone, icon, title, detail) => out.push({href, tone, icon, title, detail});
  if (eco) {
    const {upcoming: {late}, incomplete_credits: missing, price_rises: rises, autogiro} = eco;
    if (late.count) add('#/budget', 'bad', 'alarm-clock', late.count === 1 ? '1 förfallen betalning' : `${late.count} förfallna betalningar`, money(late.total));
    if (missing.length) add('#/budgetloans', 'warn', 'triangle-alert', missing.length === 1 ? '1 kredit saknar underlag' : `${missing.length} krediter saknar underlag`,
      missing.map(c => c.name).join(', '));
    autogiro.forEach(w => w.type === 'expected'
      ? add('#/budgetfixed', 'warn', 'file-text', `Väntad räkning saknas: ${w.name}`, `Väntades omkring ${w.due_date}`)
      : w.type === 'amount'
      ? add('#/budgetrunning', 'warn', 'refresh-cw', `Avvikande autogiro: ${w.name}`, `${money(w.new)} i stället för ${money(w.old)}`)
      : add('#/budgetrunning', 'warn', 'file-text', `Faktura saknas: ${w.name}`, `Autogiro ${w.due_date}, ingen PDF inskannad`));
    rises.slice(0, 3).forEach(r => add(r.kind === 'subscription' ? '#/budgetsubs' : '#/budgetrunning', 'warn', 'trending-up', `Dyrare: ${r.name}`,
      `+${kr(r.diff)}${r.percent == null ? '' : ` (${budgetInput(r.percent)} %)`}`));
    if (rises.length > 3) add('#/budgetrunning', 'warn', 'trending-up', `${rises.length - 3} prishöjningar till`, 'Se prishistoriken på kostnaderna');
  }
  if (trashed) add('#/trash', 'calm', 'trash-2', `${trashed} i Papperskorgen`, 'Raderas efter 30 dagar');
  return out;
}

async function dashboardView(animate = true) {
  const mine = dashRun;
  const [boxes, inv, feed, {out: lent}, todos] = await Promise.all([api('/boxes'), api('/assets'), api('/feed'), api('/loans'), api('/todos')]);
  const smart = await api('/smart');
  const stock = await api('/stock');
  // Husbudget och papperskorgen finns bara för vuxna. Ett fel där får inte stoppa översikten.
  const [budget, trashed] = adult() ? await Promise.all([budgetApi('/budget/dashboard').catch(() => null),
    api('/trash').then(rows => rows.length).catch(() => 0)]) : [null, 0];
  const extra = {};  // det moduler vill söka i. Fel i en modul får inte stoppa översikten.
  await Promise.all(SEARCH_GROUPS.filter(g => g.load).map(async g => { extra[g.key] = await g.load().catch(() => []); }));
  const moduleCards = await Promise.all(CARDS.filter(c => adult() || !c.adults)
    .map(async c => ({draw: c.draw, data: await c.load().catch(() => null)})));
  if (mine !== dashRun) return;  // användaren har gått vidare under tiden
  const {assets} = inv;
  let order = 0;
  const card = (cls, ...kids) => h('div', {class: 'dcard ' + cls, style: `animation-delay:${order++ * 70}ms`}, ...kids);
  const redraw = async () => { stopDashboard(); await dashboardView(false); };

  // ----- hälsning och klocka -----
  const hour = new Date().getHours();
  const hello = hour < 5 ? 'God natt' : hour < 10 ? 'God morgon' : hour < 18 ? 'God dag' : 'God kväll';
  const clock = h('div', {class: 'clock'});
  const tick = () => { clock.textContent = new Date().toLocaleTimeString('sv-SE', {hour: '2-digit', minute: '2-digit'}); };
  tick();

  // ----- sök i allt -----
  const hits = h('div', {class: 'dhits', hidden: true});
  const q = h('input', {type: 'search', 'aria-label': 'Sök', placeholder: 'Var är julbelysningen?', oninput: () => {
    const s = q.value.trim().toLowerCase();
    hits.hidden = !s;
    if (!s) return;
    const groups = searchAll(s, {...extra, boxes, assets, stock, loans: lent, devices: smart.devices});
    hits.replaceChildren(...(groups.length ? groups.flatMap(({type, hits: found}) => [h('h3', {}, `${type} (${found.length})`),
      ...found.slice(0, 6).map(([href, title, sub]) => h('a', {href}, h('b', {}, title), h('span', {}, sub))),
      ...(found.length > 6 ? [h('p', {}, `och ${found.length - 6} till`)] : [])]) : [h('p', {}, 'Ingen träff.')]));
    if (me.ai !== 'none' && s.length > 1) hits.append(askButton);
  }, onkeydown: e => { if (e.key === 'Enter' && me.ai !== 'none' && q.value.trim().length > 1) askAi(); }});

  // ----- fråga AI:n när orden inte stämmer -----
  const askAi = async () => {
    const asked = q.value.trim();
    askButton.disabled = true;
    askButton.textContent = 'AI:n letar…';
    try {
      const r = await api('/ask', 'POST', {q: asked});
      if (q.value.trim() !== asked) return;
      hits.replaceChildren(...(r.hits.length ? r.hits.map(x => h('a', {href: x.href}, h('b', {}, x.title), h('span', {}, [x.sub, x.why].filter(Boolean).join(' · '))))
        : [h('p', {}, 'AI:n hittade inget som passar.')]),
        r.searched < r.total ? h('p', {}, `Sökte bara bland ${r.searched} av ${r.total}.`) : '');
    } catch (e) {
      if (q.value.trim() === asked) hits.replaceChildren(h('p', {}, e.message));
    } finally {
      askButton.disabled = false;
      askButton.replaceChildren(ico('sparkles'), 'Fråga AI');
    }
  };
  const askButton = h('button', {type: 'button', class: 'askai', onclick: () => askAi()}, ico('sparkles'), 'Fråga AI');

  // ----- nyckeltal -----
  const stat = ({href, tone, icon, label, value, text = whole, sub, warn, onclick}) => {
    const big = h('span', {});
    if (value == null) big.textContent = '–';
    else countUp(big, value, text, animate);
    const node = kpiCard({href, tone, icon, label, value: big, note: sub, warn: !!warn, onclick});
    node.style.animationDelay = `${order++ * 70}ms`;
    return node;
  };
  const items = boxes.reduce((s, b) => s + b.count, 0);
  const out = boxes.reduce((s, b) => s + b.missing, 0);
  const noPhoto = assets.filter(a => !a.photo).length;
  const valued = valuation(assets);
  const total = valued.total, unpriced = valued.unpriced.length;

  // Husbudgetens kort öppnar innevarande månad, även om en annan månad var vald sist.
  const thisMonth = () => { budgetMonth = today().slice(0, 7); };
  const unread = {value: null, sub: 'Kunde inte läsas', warn: true};
  const upcoming = budget?.upcoming;
  const stats = h('div', {class: 'stats'}, adult() ? [
    stat({href: '#/budget', onclick: thisMonth, tone: 'ok', icon: 'wallet', label: `Utgifter i ${new Date().toLocaleDateString('sv-SE', {month: 'long'})}`,
      ...(budget ? {value: budget.total, text: money, warn: budget.income > 0 && budget.left < 0,
        sub: budget.income ? `${money(budget.left)} kvar` : 'Ingen inkomst inlagd'} : unread)}),
    stat({href: '#/budgetloans', tone: 'violet', icon: 'credit-card', label: 'Lån & krediter / mån',
      ...(budget ? {value: budget.loans.monthly, text: money, sub: budget.loans.active === 1 ? '1 aktiv' : `${budget.loans.active} aktiva`} : unread)}),
    stat({href: '#/budget', onclick: thisMonth, tone: 'warn', icon: 'calendar', label: 'Att betala, 30 dagar',
      ...(budget ? {value: upcoming.total, text: money, warn: upcoming.late.count,
        sub: upcoming.late.count ? `${upcoming.late.count} förfallna` : upcoming.next ? `${dayMonth(upcoming.next.date)} · ${upcoming.next.title}` : 'Inget att betala'} : unread)}),
    stat({href: '#/boxes', tone: 'info', icon: 'package', label: 'Förråd, lådor', value: boxes.length, warn: out,
      sub: `${items} ${items === 1 ? 'sak' : 'saker'} · ${out ? `${out} utplockade` : `${boxes.filter(b => b.out).length} framme`}`})
  ] : [
    stat({href: '#/boxes', tone: 'info', icon: 'package', label: 'Lådor', value: boxes.length, sub: `${boxes.filter(b => b.out).length} framme`}),
    stat({href: '#/boxes', tone: 'ok', icon: 'shopping-basket', label: 'Saker i lådor', value: items, sub: `${out} utplockade`, warn: out}),
    stat({href: '#/inventory', tone: 'violet', icon: 'armchair', label: 'Inventarier', value: assets.length, sub: noPhoto ? `${noPhoto} utan foto` : assets.length ? 'alla har foto' : 'inga än', warn: noPhoto}),
    stat({href: '#/report', tone: 'warn', icon: 'tag', label: 'Inventariers värde, kr', value: total, sub: unpriced ? `${unpriced} saknar belopp` : 'försäkringsrapport', warn: unpriced})]);

  // ----- att uppmärksamma och snabbåtgärder -----
  const notable = attentionItems(budget, trashed);
  const attention = notable.length ? h('section', {class: 'attention', 'aria-label': 'Att uppmärksamma'},
    notable.map(x => h('a', {class: 'dcard alert ' + x.tone, href: x.href, onclick: x.href === '#/budget' ? thisMonth : null},
      h('span', {class: 'kpiicon', 'aria-hidden': 'true'}, ico(x.icon, 'solo')), h('span', {class: 'grow'}, h('b', {}, x.title), h('span', {class: 'dim'}, x.detail))))) : null;
  const quick = (href, icon, label, onclick) => h('a', {class: 'dcard', href, onclick, style: `animation-delay:${order++ * 40}ms`},
    ico(icon), label);
  const actions = h('nav', {class: 'quick', 'aria-label': 'Snabbåtgärder'},
    adult() ? [quick('#/budgetbills', 'camera', 'Fota räkning'), quick('#/budgetloans', 'scan-line', 'Skanna avtal'),
      quick('#/budgetbills', 'plus', 'Lägg till utgift', () => { budgetAddOpen = true; }), quick('#/new', 'package-plus', 'Ny låda')] : null,
    quick('#/boxes', 'package', 'Till förrådet'), quick('#/shopping', 'shopping-cart', 'Inköpslista'));

  // ----- ekonomin i bild -----
  const view = (key, label) => h('button', {type: 'button', class: 'chip', 'aria-pressed': String(budgetView_ === key),
    onclick: run(async () => { budgetView_ = key; await redraw(); })}, label);
  const used = budget?.income ? budget.total / budget.income * 100 : 0;
  const moneyCard = !adult() ? null : card('money', h('h2', {}, 'Ekonomin ', h('small', {}, budgetTitle(budget?.month || today().slice(0, 7)))),
    h('div', {class: 'chips', role: 'group', 'aria-label': 'Vy'}, view('shared', 'Gemensam'), view('mine', 'Min budget')),
    !budget ? h('p', {class: 'dim'}, 'Husbudgeten kunde inte läsas just nu.') : [
      h('div', {class: 'donutwrap'},
        donut(COST_PARTS.map(([key, , color]) => [budget.parts[key], color]), h('b', {class: money(budget.total).length > 10 ? 'long' : ''}, money(budget.total)), h('span', {class: 'dim'}, 'i månaden')),
        h('div', {class: 'legend'}, COST_PARTS.map(([key, label, color, href]) => h('a', {href},
          h('span', {}, h('i', {style: 'background:' + color}), label), h('b', {}, money(budget.parts[key])))))),
      budget.total ? null : h('p', {class: 'dim'}, 'Inga kostnader den här månaden än. ', h('a', {class: 'link', href: '#/budgetrunning'}, 'Lägg in löpande räkningar')),
      budget.income ? h('div', {class: 'usage'},
        h('div', {class: 'fact'}, h('span', {}, 'Av inkomsten går åt'), h('b', {}, `${Math.round(used)} %`)),
        h('div', {class: 'bar', role: 'progressbar', 'aria-label': 'Budgetutnyttjande', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.min(100, Math.round(used))},
          h('div', {class: used > 100 ? 'over' : used > 90 ? 'tight' : '', style: `width:${Math.min(100, used)}%`})),
        h('div', {class: 'dim'}, budget.left < 0 ? `${money(-budget.left)} mer än inkomsten` : `${money(budget.left)} kvar att leva på`))
        : h('p', {class: 'dim'}, h('a', {class: 'link', href: '#/budgetincome'}, 'Lägg in inkomster'), ' för att se hur mycket av budgeten som går åt.')]);

  // ----- att göra -----
  const season = seasonNow();
  // Raderna kommer färdiga från servern (app/todos.py), redan anpassade efter rollen.
  const perform = ({path, body, confirm: question}) => async () => {
    if (question && !confirm(question)) return false;
    await api(path, 'POST', body ?? undefined);
    return true;
  };
  const rows = todos.slice(0, 8).map(t => {
    const done = t.action && perform(t.action);
    const row = h('div', {class: 'todo'},
      done ? h('button', {type: 'button', class: 'check', 'aria-label': 'Klart: ' + t.title, onclick: run(async e => {
        const button = e.currentTarget;
        button.disabled = true;
        try {
          if (!await done()) { button.disabled = false; return; }
        } catch (x) { button.disabled = false; throw x; }
        row.classList.add('done');
        setTimeout(() => { if (mine === dashRun) redraw().catch(() => {}); }, 900);
      })}, ico('check', 'solo')) : h('span', {class: 'check info', 'aria-hidden': 'true'}, '!'),
      h('a', {class: 'grow', href: t.href}, h('b', {}, t.title), h('span', {class: t.late ? 'late' : 'dim'}, t.detail + (t.at ? when(t.at) : ''))));
    return row;
  });
  const todoCard = card('', h('h2', {}, h('span', {class: todos.length ? 'bell ring' : 'bell'}, ico('bell', 'solo')), 'Att göra',
      h('small', {}, todos.length ? `${todos.length} st` : '')),
    rows.length ? rows : h('p', {class: 'dim'}, 'Allt är klart. Snyggt jobbat!'),
    todos.length > 8 ? h('p', {class: 'dim'}, `och ${todos.length - 8} till`) : null,
    h('p', {class: 'links'}, h('a', {href: '#/packing'}, ico('backpack'), 'Packlistor'), h('a', {href: '#/stock'}, ico('spray-can'), 'Förbrukningsvaror'), h('a', {href: '#/loans'}, ico('handshake'), lent.length ? `Utlånat just nu: ${lent.length}` : 'Utlåning'), adult() && h('a', {href: '#/clear'}, ico('brush'), 'Rensa ut')));

  // ----- värde per rum -----
  const rooms = perRoom(assets);
  const sumText = h('b', {});
  countUp(sumText, total, whole, animate);
  const roomCard = card('', h('h2', {}, 'Värde per rum', h('small', {}, h('a', {href: '#/inventory'}, assets.length === 1 ? '1 inventarium' : `${assets.length} inventarier`))),
    rooms.length ? h('div', {class: 'donutwrap'},
      donut(rooms.map(([, sum], i) => [sum, COLORS[i]]), sumText, h('span', {class: 'dim'}, 'kr totalt')),
      h('div', {class: 'legend'}, rooms.map(([room, sum], i) => h('div', {}, h('span', {}, h('i', {style: 'background:' + COLORS[i]}), room), h('b', {}, money(sum))))))
      : h('p', {class: 'dim'}, 'Fyll i pris eller värde på era inventarier, så ritas ringen här.'),
    adult() && (unpriced || noPhoto) ? h('p', {class: 'dim'}, [unpriced && `${unpriced} saknar belopp`, noPhoto && `${noPhoto} utan foto`].filter(Boolean).join(' · '),
      ' · ', h('a', {class: 'link', href: '#/report'}, 'Försäkringsrapport')) : null);

  // ----- säsong -----
  const inSeason = boxes.filter(b => b.season === season);
  const outNow = inSeason.filter(b => b.out).length;
  const seasonCard = card('season ' + season,
    season === 'vinter' ? h('div', {class: 'snow', 'aria-hidden': 'true'}, [0, 1, 2, 3, 4, 5].map(i => h('i', {style: `left:${52 + i * 8}%;animation-delay:${i * -1.3}s;animation-duration:${5 + i % 3}s`}))) : null,
    h('h2', {}, 'Säsong: ' + season),
    inSeason.length ? [h('p', {class: 'dim'}, `${outNow} av ${inSeason.length} ${season === 'vinter' ? 'vinterlådor' : 'lådor för säsongen'} är framme`),
      h('div', {class: 'bar'}, h('div', {style: `width:${outNow / inSeason.length * 100}%`})),
      h('div', {class: 'pills'}, inSeason.slice(0, 8).map(b => h('a', {href: '#/box/' + b.id}, `${b.id} · ${b.name}`)))]
      : h('p', {class: 'dim'}, `Inga lådor är märkta ${season} än. Välj säsong under "Ändra lådan".`));

  // ----- senast hänt -----
  const who = name => [...name].reduce((s, c) => s + c.charCodeAt(0), 0) % 4;
  const feedCard = card('', h('h2', {}, 'Senast hänt'), feed.length ? feed.map((e, i) => h('a', {class: 'feed', href: e.href || '#/', style: `animation-delay:${600 + i * 90}ms`},
    h('span', {class: 'avatar', style: 'background:' + COLORS[who(e.who)]}, e.who.slice(0, 1).toUpperCase()),
    h('span', {class: 'grow'}, `${e.who}: ${e.what}`, h('span', {class: 'dim'}, e.where)),
    h('span', {class: 'dim ago'}, ago(e.at)))) : h('p', {class: 'dim'}, 'Inget har hänt än.'));

  show(h('div', {class: animate && !calm() ? 'dash enter' : 'dash'},
    h('div', {class: 'blob one'}), h('div', {class: 'blob two'}),
    h('div', {class: 'hello'}, h('div', {}, h('div', {class: 'dim'}, h('span', {class: 'dot'}), 'Stowhaus'), h('h1', {}, `${hello}, ${me.name}`)), clock),
    h('div', {class: 'topbar'}, h('div', {class: 'search'}, q), h('div', {class: 'scan'}, scanButton())),
    hits, stats, attention, actions,
    h('div', {class: 'columns'}, moneyCard, todoCard, roomCard, seasonCard, feedCard,
      moduleCards.map(c => { const body = c.draw(c.data); return body && card('', body); }))));

  dashTimers.push(setInterval(tick, 5000));
  // Uppdatera själv, t.ex. på en surfplatta på väggen, men stör inte någon som söker.
  dashTimers.push(setInterval(() => {
    if (!document.hidden && !q.value && !document.querySelector('.scanner')) redraw().catch(() => {});
  }, 60000));
}
