// Inköp och paket. Använder h(), api(), run(), show(), adult(), kr(), amount(), upload() och removeButton().
let newPurchasePick = null;  // saken som man utgick från när man skapar ett paket

registerPage('purchases', {tab: 'inventory', menu: 'Inköp och paket', icon: 'package-plus', view: () => purchasesView()});
registerPage('purchase', {tab: 'inventory', adults: arg => arg === 'new',
  view: arg => arg === 'new' ? newPurchaseView() : purchaseView(+arg)});

const facts = rows => rows.filter(x => x[1]).map(([k, v]) => h('div', {class: 'fact'}, h('span', {class: 'mut'}, k), h('span', {}, v)));
const purchaseFacts = p => facts([['Butik', p.store], ['Köpt', p.bought], ['Totalpris', kr(p.price)], ['Garanti till', p.warranty], ['Anteckning', p.note]]);

function purchaseFields(p) {
  const f = {};
  const input = (key, label, attrs = {}) => {
    f[key] = h('input', {value: p[key] ?? '', ...attrs});
    return h('div', {class: 'grow'}, h('label', {}, label), f[key]);
  };
  const nodes = [
    input('title', 'Namn på inköpet', {required: true, maxlength: 120, placeholder: 'T.ex. Högtalarpaket'}),
    input('store', 'Butik eller leverantör', {maxlength: 80}),
    h('div', {class: 'row end'}, input('bought', 'Inköpsdatum', {type: 'date'}), input('warranty', 'Garanti till', {type: 'date'})),
    input('price', 'Totalpris (kr)', {inputmode: 'decimal', value: p.price == null ? '' : String(p.price).replace('.', ',')}),
    h('label', {}, 'Anteckning'), f.note = h('textarea', {maxlength: 2000, rows: 2}, p.note ?? '')];
  const read = () => ({...Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value])), price: amount(f.price)});
  return {nodes, read};
}

function purchaseDocs(p) {
  const kind = h('select', {}, ['Kvitto', 'Garanti', 'Manual', 'Övrigt'].map(k => h('option', {value: k}, k)));
  return [p.docs.length ? h('div', {class: 'card list'}, p.docs.map(d => h('div', {class: 'thing'}, h('div', {class: 'row'},
      h('a', {class: 'grow name', href: '/docs/' + d.file, target: '_blank'}, `${d.kind}: ${d.name}`),
      removeButton(`Ta bort ${d.name}?`, '/purchasefiles/' + d.file))))) : emptyState('paperclip', 'Inga bilagor än.'),
    adult() && h('div', {class: 'row'}, h('div', {class: 'grow'}, kind),
      upload([ico('plus'), 'Bild eller PDF'], `/purchases/${p.id}/docs`, {accept: 'image/*,application/pdf'}, () => ({kind: kind.value}), ''))];
}

function memberList(p, current) {
  return h('div', {class: 'card list'}, p.assets.length ? p.assets.map(a => h('div', {class: 'thing'}, h('div', {class: 'row'},
    h('a', {class: 'grow name', href: '#/thing/' + a.id}, a.name, h('div', {class: 'sub'}, a.id === current ? 'den här saken' : a.place || 'Ingen plats')),
    adult() && h('button', {type: 'button', class: 'small', 'aria-label': 'Koppla loss ' + a.name, onclick: run(async () => {
      if (!confirm(`Koppla loss ${a.name} från ${p.title}? Saken och paketet finns kvar.`)) return;
      await api(`/purchases/${p.id}/assets/${a.id}`, 'DELETE'); route();
    })}, 'Koppla loss')))) : emptyState('link-2', 'Inga saker är kopplade.'));
}

// Delen om inköpet på en saks sida.
function purchaseSection(a, purchases) {
  const p = a.purchase;
  if (p) return [h('h2', {}, 'Inköp och paket'),
    h('div', {class: 'card'}, h('a', {href: '#/purchase/' + p.id}, h('b', {}, ico('package'), p.title)), purchaseFacts(p),
      p.price != null && h('p', {class: 'mut'}, 'Värdet räknas i paketets totalpris. Sakens egna belopp räknas inte.')),
    h('h2', {}, `I samma paket (${p.assets.length})`), memberList(p, a.id),
    h('h2', {}, 'Paketets kvitton och dokument'), purchaseDocs(p)];
  if (!adult()) return null;
  const pick = h('select', {'aria-label': 'Välj befintligt inköp'}, h('option', {value: ''}, 'Välj befintligt inköp…'),
    purchases.map(x => h('option', {value: x.id}, x.title)));
  return [h('h2', {}, 'Inköp och paket'), h('div', {class: 'card'},
    purchases.length ? h('div', {class: 'row'}, h('div', {class: 'grow'}, pick), h('button', {type: 'button', onclick: run(async () => {
      if (!pick.value) return;
      await api(`/purchases/${pick.value}/assets`, 'POST', {asset_ids: [a.id]}); route();
    })}, 'Koppla')) : null,
    h('button', {type: 'button', class: 'wide', onclick: () => { newPurchasePick = a.id; location.hash = '#/purchase/new'; }}, ico('plus'), 'Nytt paket med den här saken'))];
}

async function purchasesView() {
  const list = await api('/purchases');
  show(backLink('#/inventory', 'Alla saker'), h('h1', {}, 'Inköp och paket'),
    h('p', {class: 'mut'}, 'Ett kvitto, en garanti och ett totalpris för flera saker. Totalpriset räknas en gång.'),
    adult() && h('a', {class: 'btn primary wide', href: '#/purchase/new'}, ico('plus'), 'Nytt paket'),
    list.length ? list.map(p => h('a', {class: 'card', href: '#/purchase/' + p.id}, h('div', {class: 'grow'}, h('b', {}, p.title),
      h('div', {class: 'mut'}, [`${p.count} saker`, kr(p.price), p.store, p.bought].filter(Boolean).join(' · '))))) : emptyState('package-plus', 'Inget inlagt än.'));
}

async function newPurchaseView() {
  const [{assets}, places] = await Promise.all([api('/assets'), api('/lists/places')]);
  const free = assets.filter(a => a.purchase_id == null);
  const picked = new Set(newPurchasePick ? [newPurchasePick] : []);
  newPurchasePick = null;
  const form = purchaseFields({});
  const rows = free.map(a => ({a, row: h('label', {class: 'check'},
    h('input', {type: 'checkbox', checked: picked.has(a.id), onchange: e => { e.target.checked ? picked.add(a.id) : picked.delete(a.id); }}),
    ` ${a.name} (${a.place || 'ingen plats'})`)}));
  const q = h('input', {type: 'search', placeholder: 'Filtrera sakerna…', oninput: () => {
    const s = q.value.trim().toLowerCase();
    rows.forEach(({a, row}) => { row.hidden = !`${a.name} ${a.place}`.toLowerCase().includes(s); });
  }});
  const names = h('textarea', {rows: 4, placeholder: 'Vänster högtalare\nHöger högtalare\nSubwoofer'});
  const place = h('select', {}, h('option', {value: ''}, 'Välj plats…'), places.map(p => h('option', {value: p}, p)));
  let saving = false;
  show(backLink('#/purchases', 'Inköp och paket'), h('h1', {}, 'Nytt paket'),
    h('form', {class: 'card', onsubmit: run(async () => {
      if (saving) return;
      const body = {...form.read(), asset_ids: [...picked], new_assets: names.value.split('\n').map(n => n.trim()).filter(Boolean), place: place.value};
      saving = true;
      try { location.hash = '#/purchase/' + (await api('/purchases', 'POST', body)).id; }
      finally { saving = false; }
    })}, form.nodes,
      h('h2', {}, 'Saker som redan finns'), free.length ? [q, rows.map(x => x.row)] : h('p', {class: 'mut'}, 'Alla inlagda saker hör redan till ett paket.'),
      h('h2', {}, 'Nya saker, en per rad'), names, h('label', {}, 'Var står de nya?'), place,
      h('button', {class: 'primary wide'}, 'Spara paketet')),
    h('p', {class: 'mut'}, 'Kvittot lägger du till på paketets sida när det är sparat.'));
}

async function purchaseView(id) {
  const [p, {assets}] = await Promise.all([api('/purchases/' + id), api('/assets')]);
  const form = purchaseFields(p);
  const free = assets.filter(a => a.purchase_id == null);
  const pick = h('select', {'aria-label': 'Lägg till en sak'}, h('option', {value: ''}, 'Lägg till en sak…'),
    free.map(a => h('option', {value: a.id}, `${a.name} (${a.place || 'ingen plats'})`)));
  show(backLink('#/purchases', 'Inköp och paket'), h('h1', {}, p.title),
    h('div', {class: 'card'}, purchaseFacts(p)),
    h('h2', {}, `Saker (${p.assets.length})`), memberList(p),
    adult() && free.length ? h('div', {class: 'row'}, h('div', {class: 'grow'}, pick), h('button', {type: 'button', onclick: run(async () => {
      if (!pick.value) return;
      await api(`/purchases/${id}/assets`, 'POST', {asset_ids: [Number(pick.value)]}); route();
    })}, 'Lägg till')) : null,
    h('h2', {}, 'Kvitton och dokument'), purchaseDocs(p),
    adult() && h('details', {}, h('summary', {}, 'Ändra uppgifterna'),
      h('form', {class: 'card', onsubmit: run(async () => { await api('/purchases/' + id, 'PUT', form.read()); route(); })},
        form.nodes, h('button', {class: 'primary wide'}, 'Spara')),
      h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        if (confirm(`Lägga ${p.title} med bilagor i papperskorgen? Sakerna finns kvar.`)) { await api('/purchases/' + id, 'DELETE'); location.hash = '#/purchases'; }
      })}, 'Ta bort paketet')));
}
