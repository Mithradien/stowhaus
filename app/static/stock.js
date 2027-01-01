// Förbrukningsvaror. Använder h(), api(), run(), show() och adult() från app.js.
function stockForm(item, assets, places, done) {
  const name = h('input', {required: true, maxlength: 120, value: item.name ?? '', placeholder: 'T.ex. Filter till värmepumpen'});
  const qty = h('input', {type: 'number', min: 0, max: 9999, required: true, value: item.qty ?? 1});
  const minimum = h('input', {type: 'number', min: 0, max: 9999, required: true, value: item.minimum ?? 1});
  const all = item.place && !places.includes(item.place) ? [...places, item.place] : places;
  const place = h('select', {}, h('option', {value: ''}, 'Välj plats…'), all.map(p => h('option', {value: p, selected: p === item.place}, p)));
  const asset = h('select', {}, h('option', {value: ''}, 'Ingen'), assets.map(a => h('option', {value: a.id, selected: a.id === item.asset_id}, a.name)));
  const note = h('input', {maxlength: 500, value: item.note ?? '', placeholder: 'T.ex. artikelnummer eller var man köper'});
  return h('form', {class: 'card', onsubmit: run(async () => {
    await api(item.id ? '/stock/' + item.id : '/stock', item.id ? 'PUT' : 'POST',
      {name: name.value, qty: +qty.value, minimum: +minimum.value, place: place.value, note: note.value, asset_id: +asset.value || null});
    await done();
  })}, h('label', {}, 'Vad?'), name,
    h('div', {class: 'row end'}, h('div', {class: 'grow'}, h('label', {}, 'Antal hemma'), qty), h('div', {class: 'grow'}, h('label', {}, 'Köp när det är'), minimum)),
    h('label', {}, 'Plats'), place, h('label', {}, 'Hör till'), asset, h('label', {}, 'Anteckning'), note,
    h('button', {class: 'primary wide'}, item.id ? 'Spara' : 'Lägg till'));
}

// Plus, antal och minus. Barn ser bara antalet.
function stockCount(s, again) {
  const step = delta => h('button', {type: 'button', class: 'step', id: `step-${s.id}-${delta}`, 'aria-label': `${delta > 0 ? 'En till' : 'En mindre'}: ${s.name}`,
    onclick: run(async () => { await api(`/stock/${s.id}/count`, 'POST', {delta}); await again(`step-${s.id}-${delta}`); })}, delta > 0 ? '+' : '−');
  return [adult() && step(-1), h('b', {class: 'count'}, String(s.qty)), adult() && step(1)];
}
const stockInfo = s => [s.place, s.asset && 'till ' + s.asset, s.note].filter(Boolean).join(' · ');
const stockLow = s => s.low ? (s.qty ? 'dags att köpa' : 'slut') : null;

// Raden på en saks egen sida.
function stockCard(s, again) {
  return h('div', {class: 'row'},
    h('div', {class: 'grow'}, h('b', {}, s.name), h('div', {class: 'mut'}, stockInfo(s)),
      s.low ? h('span', {class: 'tag warn'}, stockLow(s)) : null),
    stockCount(s, again));
}

async function stockView() {
  const [stock, {assets}, places] = await Promise.all([api('/stock'), api('/assets'), api('/lists/places')]);
  const folds = foldList('stock');
  const openEditor = s => modal(`Ändra ${s.name}`, done => [
    stockForm(s, assets, places, () => done(stockView)),
    h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      if (confirm(`Lägga ${s.name} i papperskorgen?`)) { await api('/stock/' + s.id, 'DELETE'); await done(stockView); }
    })}, 'Ta bort')]);
  const row = s => folds.row({id: s.id, title: s.name, onTitle: adult() ? () => openEditor(s) : null, warn: stockLow(s),
    amount: h('span', {class: 'stockcount'}, stockCount(s, id => redraw(id, stockView))),
    body: [h('div', {class: 'mut'}, stockInfo(s) || 'Inga fler uppgifter.'),
      adult() ? h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: () => openEditor(s)}, ico('pencil'), 'Ändra')) : null]});

  show(backLink('#/inventory', 'Inventarier'), h('h1', {}, 'Förbrukningsvaror'),
    folds.all,
    stock.length ? stock.map(row) : emptyState('spray-can', 'Inget inlagt än. Börja med filter, batterier och glödlampor.'),
    adult() && h('details', {open: !stock.length}, h('summary', {}, ico('plus'), 'Ny vara'), stockForm({}, assets, places, stockView)));
}
