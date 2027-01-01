// Flyttläget. Använder h(), api(), run(), show(), scanButton() och adult() från app.js.
const STAGES = [['packad', 'Packad', 'package'], ['lastad', 'Lastad', 'truck'], ['framme', 'Framme', 'map-pin'], ['uppackad', 'Uppackad', 'package-open']];
let stageFilter = 'alla';

// Knappar för status och fält för vart lådan ska. Används både i listan och på lådans sida.
function moveControls(box, places, again) {
  const save = body => api('/move/boxes/' + box.id, 'POST', body).then(again);
  const dest = h('input', {maxlength: 80, value: box.dest, list: 'rooms', placeholder: 'Till vilket rum?', 'aria-label': `Rum för låda ${box.id}`,
    onchange: run(() => save({dest: dest.value}))});
  return [dest, h('datalist', {id: 'rooms'}, places.map(p => h('option', {value: p}))),
    h('div', {class: 'chips'}, STAGES.map(([value, label, icon]) => h('button', {type: 'button', class: 'chip', 'aria-pressed': String(box.stage === value),
      onclick: run(() => save({stage: box.stage === value ? '' : value}))}, ico(icon), label)))];
}

async function moveView() {
  const [{active, boxes}, places] = await Promise.all([api('/move'), api('/lists/places')]);
  const title = h('h1', {}, 'Flytt');
  if (!active) {
    show(title, h('p', {}, 'Håll reda på vilka lådor som är packade, lastade och framme, och vilket rum de ska till.'),
      h('button', {type: 'button', class: 'primary wide', onclick: run(async () => { await api('/move/start', 'POST'); await moveView(); })}, ico('truck'), 'Starta flyttläget'));
    return;
  }
  const rooms = [...new Set([...places, ...boxes.map(b => b.dest).filter(Boolean)])];
  const count = stage => boxes.filter(b => b.stage === stage).length;
  const pick = h('select', {'aria-label': 'Visa', onchange: () => { stageFilter = pick.value; moveView(); }},
    [['alla', `Alla lådor (${boxes.length})`], ['', `Inte packade (${count('')})`], ...STAGES.map(([v, t]) => [v, `${t} (${count(v)})`])]
      .map(([v, t]) => h('option', {value: v, selected: v === stageFilter}, t)));
  const hits = boxes.filter(b => stageFilter === 'alla' || b.stage === stageFilter);
  const groups = [...new Set(hits.map(b => b.dest))];
  const finish = places_ => run(async () => {
    const left = boxes.length - count('framme') - count('uppackad');
    if (!confirm(`${left ? left + ' lådor är inte framme än. ' : ''}Avsluta flytten${places_ ? ' och byt plats på lådorna till de nya rummen' : ' utan att ändra platserna'}?`)) return;
    await api('/move/finish', 'POST', {move_places: places_}); location.hash = '#/boxes';
  });
  show(title,
    h('p', {class: 'mut'}, `${count('packad')} packade · ${count('lastad')} lastade · ${count('framme')} framme · ${count('uppackad')} uppackade av ${boxes.length}`),
    scanButton(), h('p', {class: 'mut'}, 'Skanna en etikett och tryck på rätt status.'), filterbar(pick),
    hits.length ? groups.map(g => [h('h2', {}, g || 'Inget rum valt'), hits.filter(b => b.dest === g).map(b => h('div', {class: 'card'},
      h('a', {href: '#/box/' + b.id}, h('b', {}, `${b.id}. ${b.name}`)), h('div', {class: 'mut'}, `${b.count} saker · nu: ${b.location || 'ingen plats'}`),
      moveControls(b, rooms, moveView)))]) : emptyState('truck', 'Inga lådor här.'),
    h('details', {}, h('summary', {}, 'Avsluta flytten'),
      h('button', {type: 'button', class: 'primary wide', onclick: finish(true)}, 'Klart, lådorna står i sina nya rum'),
      h('button', {type: 'button', class: 'wide', onclick: finish(false)}, 'Avbryt flytten utan att ändra platser')));
}
