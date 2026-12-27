// Vanlig sökning på översikten: letar efter orden i allt, grupperat per typ. Ren funktion, så att den går att testa.
function searchAll(text, {boxes = [], assets = [], stock = [], loans = [], devices = []}) {
  const s = text.trim().toLowerCase();
  if (!s) return [];
  const has = (...parts) => parts.filter(p => p != null).join(' ').toLowerCase().includes(s);
  const inBoxes = [];
  for (const b of boxes) {
    const items = b.items.filter(i => has(i.name, i.tags, i.note)).map(i => i.name);
    if (items.length || has(b.id, b.name, b.location, b.category, b.grp))
      inBoxes.push(['#/box/' + b.id, `${b.id}. ${b.name}`, [b.location || 'Ingen plats', items.join(', ')].filter(Boolean).join(' · ')]);
  }
  const groups = [
    ['Lådor', inBoxes],
    ['Inventarier', assets.filter(a => has(a.name, a.maker, a.model, a.serial, a.place, a.category, a.tags, a.note))
      .map(a => ['#/thing/' + a.id, a.name, a.place || 'Ingen plats'])],
    ['Förbrukningsvaror', stock.filter(v => has(v.name, v.note, v.place, v.asset))
      .map(v => ['#/stock', v.name, `${v.qty} hemma · ${v.place || 'Ingen plats'}`])],
    ['Utlånat', loans.filter(l => has(l.what, l.borrower))
      .map(l => ['#/loans', l.what, `Hos ${l.borrower} sedan ${l.lent}`])],
    ['Smart hem', devices.filter(d => has(d.name, d.area, d.maker, d.model))
      .map(d => [d.linked ? '#/thing/' + d.linked : '#/smart', d.name, d.area || 'Inget rum'])],
  ];
  return groups.filter(([, hits]) => hits.length).map(([type, hits]) => ({type, hits}));
}

if (typeof module !== 'undefined') module.exports = {searchAll};
