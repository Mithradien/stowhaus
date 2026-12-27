// Översikten. Använder h(), api(), run(), show(), scanButton() och today()/inDays()/worth().
let dashTimers = [];
let dashRun = 0;
function stopDashboard() {
  dashRun++;
  dashTimers.forEach(clearInterval);
  dashTimers = [];
}

const SEASONS = ['vinter', 'vår', 'sommar', 'höst'];
const COLORS = ['#b8f26b', '#ff9852', '#62c8ff', '#c9a2ff', '#93a89c'];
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

async function dashboardView(animate = true) {
  const mine = dashRun;
  const [boxes, inv, feed, {out: lent}, todos] = await Promise.all([api('/boxes'), api('/assets'), api('/feed'), api('/loans'), api('/todos')]);
  const smart = await api('/smart');
  const stock = await api('/stock');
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
      askButton.textContent = '✨ Fråga AI';
    }
  };
  const askButton = h('button', {type: 'button', class: 'askai', onclick: () => askAi()}, '✨ Fråga AI');

  // ----- nyckeltal -----
  const stat = (href, label, value, text, sub, warn) => {
    const big = h('div', {class: text(value).length > 7 ? 'big long' : 'big'});
    countUp(big, value, text, animate);
    return h('a', {class: 'dcard stat', href, style: `animation-delay:${order++ * 70}ms`}, h('div', {class: 'dim'}, label), big,
      h('div', {class: warn ? 'note warn' : 'note'}, sub));
  };
  const items = boxes.reduce((s, b) => s + b.count, 0);
  const out = boxes.reduce((s, b) => s + b.missing, 0);
  const noPhoto = assets.filter(a => !a.photo).length;
  const valued = valuation(assets);
  const total = valued.total, unpriced = valued.unpriced.length;
  const stats = h('div', {class: 'stats'},
    stat('#/boxes', 'Lådor', boxes.length, whole, `${boxes.filter(b => b.out).length} framme`),
    stat('#/boxes', 'Saker i lådor', items, whole, `${out} utplockade`, out),
    stat('#/inventory', 'Inventarier', assets.length, whole, noPhoto ? `${noPhoto} utan foto` : assets.length ? 'alla har foto' : 'lägg in den första', noPhoto),
    stat('#/report', 'Inventariers värde, kr', total, whole, unpriced ? `${unpriced} saknar belopp` : 'försäkringsrapport', unpriced));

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
      })}, '✓') : h('span', {class: 'check info', 'aria-hidden': 'true'}, '!'),
      h('a', {class: 'grow', href: t.href}, h('b', {}, t.title), h('span', {class: t.late ? 'late' : 'dim'}, t.detail + (t.at ? when(t.at) : ''))));
    return row;
  });
  const todoCard = card('', h('h2', {}, h('span', {class: todos.length ? 'bell ring' : 'bell'}, '🔔'), 'Att göra',
      h('small', {}, todos.length ? `${todos.length} st` : '')),
    rows.length ? rows : h('p', {class: 'dim'}, 'Allt är klart. Snyggt jobbat!'),
    todos.length > 8 ? h('p', {class: 'dim'}, `och ${todos.length - 8} till`) : null,
    h('p', {}, h('a', {href: '#/packing'}, '🎒 Packlistor'), ' · ', h('a', {href: '#/stock'}, '🧴 Förbrukningsvaror'), ' · ', h('a', {href: '#/loans'}, lent.length ? `🤝 Utlånat just nu: ${lent.length}` : '🤝 Utlåning'), adult() && [' · ', h('a', {href: '#/clear'}, '🧹 Rensa ut')]));

  // ----- värde per rum -----
  const rooms = perRoom(assets);
  let start = 0;
  const arcs = rooms.map(([, sum], i) => {
    const share = sum / total * 100;
    const arc = svg('circle', {cx: 21, cy: 21, r: 17, class: 'arc', stroke: COLORS[i], pathLength: 100,
      'stroke-dasharray': `${Math.max(share - 1, .5)} 100`, 'stroke-dashoffset': -start});
    arc.style.animationDelay = `${500 + i * 250}ms`;
    start += share;
    return arc;
  });
  const sumText = h('b', {});
  countUp(sumText, total, whole, animate);
  const roomCard = card('', h('h2', {}, 'Värde per rum'), rooms.length ? h('div', {class: 'donutwrap'},
    h('div', {class: 'donut'}, svg('svg', {viewBox: '0 0 42 42', 'aria-hidden': 'true'}, svg('circle', {cx: 21, cy: 21, r: 17, class: 'track'}), ...arcs),
      h('div', {class: 'mid'}, sumText, h('span', {class: 'dim'}, 'kr totalt'))),
    h('div', {class: 'legend'}, rooms.map(([room, sum], i) => h('div', {}, h('span', {}, h('i', {style: 'background:' + COLORS[i]}), room), h('b', {}, whole(sum) + ' kr')))))
    : h('p', {class: 'dim'}, 'Fyll i pris eller värde på era inventarier, så ritas ringen här.'));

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
    hits, stats,
    h('div', {class: 'columns'}, todoCard, roomCard),
    h('div', {class: 'columns rev'}, seasonCard, feedCard),
    moduleCards.length ? h('div', {class: 'columns'}, moduleCards.map(c => { const body = c.draw(c.data); return body && card('', body); })) : null));

  dashTimers.push(setInterval(tick, 5000));
  // Uppdatera själv, t.ex. på en surfplatta på väggen, men stör inte någon som söker.
  dashTimers.push(setInterval(() => {
    if (!document.hidden && !q.value && !document.querySelector('.scanner')) redraw().catch(() => {});
  }, 60000));
}
