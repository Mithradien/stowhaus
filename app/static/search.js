// Vanlig sökning på översikten: letar efter orden i allt, grupperat per typ. Ren funktion, så att den går att testa.
// Grupper anmäls med registerSearch. En ny modul anger även load(), som hämtar det den söker i:
//   registerSearch({type: 'Skafferi', key: 'pantry', load: () => api('/pantry'),
//     find: (rows, has) => rows.filter(r => has(r.name)).map(r => ['#/pantry', r.name, r.place])});
const SEARCH_GROUPS = [];
const registerSearch = group => SEARCH_GROUPS.push(group);

registerSearch({type: 'Lådor', key: 'boxes', find: (boxes, has) => {
  const found = [];
  for (const b of boxes) {
    const items = b.items.filter(i => has(i.name, i.tags, i.note)).map(i => i.name);
    if (items.length || has(b.id, b.name, b.location, b.category, b.grp))
      found.push(['#/box/' + b.id, `${b.id}. ${b.name}`, [b.location || 'Ingen plats', items.join(', ')].filter(Boolean).join(' · ')]);
  }
  return found;
}});
registerSearch({type: 'Inventarier', key: 'assets', find: (assets, has) =>
  assets.filter(a => has(a.name, a.maker, a.model, a.serial, a.place, a.category, a.tags, a.note, a.purchase_title))
    .map(a => ['#/thing/' + a.id, a.name, a.place || 'Ingen plats'])});
registerSearch({type: 'Förbrukningsvaror', key: 'stock', find: (stock, has) =>
  stock.filter(v => has(v.name, v.note, v.place, v.asset))
    .map(v => ['#/stock', v.name, `${v.qty} hemma · ${v.place || 'Ingen plats'}`])});
registerSearch({type: 'Utlånat', key: 'loans', find: (loans, has) =>
  loans.filter(l => has(l.what, l.borrower)).map(l => ['#/loans', l.what, `Hos ${l.borrower} sedan ${l.lent}`])});
registerSearch({type: 'Smart hem', key: 'devices', find: (devices, has) =>
  devices.filter(d => has(d.name, d.area, d.maker, d.model))
    .map(d => [d.linked ? '#/thing/' + d.linked : '#/smart', d.name, d.area || 'Inget rum'])});

function searchAll(text, data) {
  const s = text.trim().toLowerCase();
  if (!s) return [];
  const has = (...parts) => parts.filter(p => p != null).join(' ').toLowerCase().includes(s);
  return SEARCH_GROUPS.map(g => ({type: g.type, hits: g.find(data[g.key] || [], has)})).filter(g => g.hits.length);
}

if (typeof module !== 'undefined') module.exports = {searchAll, registerSearch};
