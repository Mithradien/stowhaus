// Förråd → Översikt. Läser bara befintliga API:er, ändrar inget.
// Använder h(), api(), show(), adult(), kpiCard() (kpicard.js) och storageValuation() (value.js).
const STALE_BOX_DAYS = 365;  // samma gräns som Bortglömda visar från början

const isStale = (b, now) => now - b.touched > STALE_BOX_DAYS * 86400;

// Lådans tillstånd som [ton, text], ett per oberoende faktum så att inget döljer något annat.
// info: var lådan och sakerna är just nu, warn: något att ta tag i.
const boxStates = (b, now) => [
  b.out ? ['info', 'framme'] : null,
  b.missing ? ['info', b.missing === 1 ? '1 uttagen' : b.missing + ' uttagna'] : null,
  isStale(b, now) ? ['warn', 'bortglömd'] : null,
].filter(Boolean);

// Ren uträkning utan DOM, så att den går att testa. now: sekunder, move: svaret från /move.
// Värdet gäller bara det som ligger i förrådet. Saknat inköpspris gäller alla inventarier, lådornas saker har inget sådant.
function boxOverview({boxes = [], assets = [], packlists = [], move = null}, now) {
  const prices = typeof require === 'function' ? require('./value.js') : {storageValuation, missingPrice};
  const stored = prices.storageValuation(assets, boxes);
  const moving = move && move.active
    ? move.boxes.filter(b => (b.stage || b.dest) && b.stage !== 'uppackad').length : 0;
  return {
    boxes: boxes.length,
    items: boxes.reduce((sum, b) => sum + b.count, 0),
    value: stored.total,
    valuable: stored.count,
    unvalued: stored.unvalued,
    stale: boxes.filter(b => isStale(b, now)).length,
    packlists: packlists.filter(l => l.done < l.total).length,
    moving,
    noPrice: assets.filter(prices.missingPrice).map(a => ({id: a.id, name: a.name})),
  };
}

async function boxOverviewView() {
  const [boxes, {assets}, packlists, move] = await Promise.all([api('/boxes'), api('/assets'), api('/packing'), api('/move')]);
  const o = boxOverview({boxes, assets, packlists, move}, Date.now() / 1000);
  const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const link = (href, icon, label) => h('a', {class: 'dcard', href}, ico(icon), label);
  const missing = o.noPrice.length;

  show(h('div', {class: 'fov'},
    h('h1', {}, 'Förråd · Översikt'),
    h('div', {class: 'stats'},
      kpiCard({icon: 'package', tone: 'info', href: '#/boxes', label: 'Prylar / enheter', value: `${o.items} / ${o.boxes}`, note: 'i förrådet'}),
      kpiCard({icon: 'coins', href: '#/inventory', label: 'Uppskattat värde', value: Math.round(o.value).toLocaleString('sv-SE') + ' kr',
        note: 'i förrådet och enheterna' + (o.unvalued ? `, ${o.unvalued} utan belopp` : ''),
        progress: {value: o.valuable - o.unvalued, max: o.valuable, label: 'Saker i förrådet med belopp'}}),
      kpiCard({icon: 'history', tone: 'warn', href: adult() ? '#/stale' : null, label: 'Bortglömda', value: o.stale,
        note: 'enheter orörda i över ett år', warn: o.stale > 0, progress: {value: o.stale, max: o.boxes, label: 'Andel bortglömda enheter'}}),
      kpiCard({icon: 'backpack', tone: 'violet', href: '#/packing', label: 'Packlistor / flytt', value: `${o.packlists} / ${o.moving}`,
        note: `${count(o.packlists, 'aktiv lista', 'aktiva listor')} · ${count(o.moving, 'flyttlåda', 'flyttlådor')}`})),
    liquidCard(boxes),
    // bara vuxna får ändra inventarier
    adult() && missing ? h('section', {class: 'card noprice', 'aria-label': 'Saknar inköpspris'},
      h('b', {}, ico('triangle-alert'), `${count(missing, 'inventarium saknar', 'inventarier saknar')} inköpspris`),
      h('div', {class: 'chips'}, o.noPrice.slice(0, 5).map(a => h('a', {class: 'btn chip', href: '#/thing/' + a.id}, a.name)),
        missing > 5 ? h('a', {class: 'btn chip', href: '#/inventory'}, `och ${missing - 5} till`) : null)) : null,
    h('nav', {class: 'quick', 'aria-label': 'Genvägar'},
      adult() ? [link('#/stale', 'clock', 'Bortglömda'), link('#/move', 'truck', 'Flytta')] : null,
      link('#/packing', 'backpack', 'Packlistor'), link('#/season', 'leaf', 'Säsong'), link('#/labels', 'tag', 'Etiketter'))));
}

if (typeof module !== 'undefined') module.exports = {boxOverview, boxStates, STALE_BOX_DAYS};
