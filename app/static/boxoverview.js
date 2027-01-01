// Förråd → Översikt. Läser bara befintliga API:er, ändrar inget.
// Använder h(), api(), show(), adult() och valuation() (value.js).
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
// Lådornas saker har inget prisfält, så värde och saknat inköpspris räknas på inventarierna.
function boxOverview({boxes = [], assets = [], packlists = [], move = null}, now) {
  const prices = typeof require === 'function' ? require('./value.js') : {valuation, missingPrice};
  const {total, unpriced} = prices.valuation(assets);
  const moving = move && move.active
    ? move.boxes.filter(b => (b.stage || b.dest) && b.stage !== 'uppackad').length : 0;
  return {
    boxes: boxes.length,
    items: boxes.reduce((sum, b) => sum + b.count, 0),
    value: total,
    unvalued: unpriced.length,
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
  const kpi = (href, tone, label, big, sub, warn) => h(href ? 'a' : 'div', {class: 'dcard stat ' + tone, href},
    h('div', {class: 'dim'}, label), h('div', {class: 'big'}, big), h('div', {class: warn ? 'note warn' : 'note'}, sub));
  const link = (href, icon, label) => h('a', {class: 'dcard', href}, h('span', {'aria-hidden': 'true'}, icon), label);
  const missing = o.noPrice.length;

  show(h('div', {class: 'fov'},
    h('h1', {}, 'Förråd · Översikt'),
    h('div', {class: 'stats'},
      kpi('#/boxes', 'sky', 'Prylar / lådor', `${o.items} / ${o.boxes}`, 'i förrådet'),
      kpi('#/inventory', 'lime', 'Uppskattat värde', Math.round(o.value).toLocaleString('sv-SE') + ' kr',
        o.unvalued ? `inventarier, ${o.unvalued} utan belopp` : 'från inventarierna', o.unvalued),
      kpi(adult() ? '#/stale' : null, 'amber', 'Bortglömda', o.stale, 'lådor orörda i över ett år', o.stale),
      kpi('#/packing', 'violet', 'Packlistor / flytt', `${o.packlists} / ${o.moving}`,
        `${count(o.packlists, 'aktiv lista', 'aktiva listor')} · ${count(o.moving, 'flyttlåda', 'flyttlådor')}`)),
    // bara vuxna får ändra inventarier
    adult() && missing ? h('section', {class: 'card noprice', 'aria-label': 'Saknar inköpspris'},
      h('b', {}, `⚠️ ${count(missing, 'inventarium saknar', 'inventarier saknar')} inköpspris`),
      h('div', {class: 'chips'}, o.noPrice.slice(0, 5).map(a => h('a', {class: 'btn chip', href: '#/thing/' + a.id}, a.name)),
        missing > 5 ? h('a', {class: 'btn chip', href: '#/inventory'}, `och ${missing - 5} till`) : null)) : null,
    h('nav', {class: 'quick', 'aria-label': 'Genvägar'},
      adult() ? [link('#/stale', '🕰️', 'Bortglömda'), link('#/move', '🚚', 'Flytta')] : null,
      link('#/packing', '🎒', 'Packlistor'), link('#/season', '🍂', 'Säsong'), link('#/labels', '🏷️', 'Etiketter'))));
}

if (typeof module !== 'undefined') module.exports = {boxOverview, boxStates, STALE_BOX_DAYS};
