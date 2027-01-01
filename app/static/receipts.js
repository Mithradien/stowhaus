// Kvittovyn. Använder h(), api(), run(), show(), route(), kr(), amount() och today() från de andra filerna.
const DOC_KINDS = ['Kvitto', 'Garanti', 'Manual', 'Övrigt'];
const PROOF = d => d.kind === 'Kvitto' || d.kind === 'Garanti';
const unlinked = d => !d.target && !d.category && !d.assets.length && !d.budget;
const docDate = d => d.bought || new Date(d.created * 1000).toLocaleDateString('sv-SE');
const receiptFilter = {link: '', kind: 'proof', category: '', text: ''};  // minns valet medan appen är öppen
let openDocument = '';  // den som nyss lades till visas utfälld
let openLines = '';     // kvittot vars rader man just arbetar med
let keptRows = {};      // ikryssade rader, så att de står kvar som de var efter "Hoppa över resten"

registerPage('receipts', {tab: 'inventory', menu: 'Kvitton', icon: 'receipt', adults: true, view: arg => receiptsView(arg)});
registerSearch({type: 'Kvitton', key: 'receipts', load: () => adult() ? api('/documents') : Promise.resolve([]),
  find: (rows, has) => rows.filter(d => has(d.name, d.store, d.category, d.target?.label, ...d.assets.map(a => a.name)))
    .map(d => ['#/receipts', d.name, [d.kind, d.store, docDate(d)].filter(Boolean).join(' · ')])});

registerCard({adults: true, load: () => api('/documents'), draw: docs => {
  if (!docs) return null;
  const proofs = docs.filter(PROOF), loose = proofs.filter(unlinked).length;
  return [h('h2', {}, ico('receipt'), 'Kvitton', h('small', {}, proofs.length ? `${proofs.length} st` : '')),
    loose ? h('p', {}, h('a', {href: '#/receipts/unlinked'}, h('span', {class: 'tag warn'}, `${loose} okopplade`), ' Koppla dem'))
      : h('p', {class: 'dim'}, proofs.length ? 'Alla är kopplade.' : 'Inga kvitton än.'),
    proofs.slice(0, 3).map(d => h('a', {class: 'feed', href: '#/receipts'}, h('span', {class: 'grow'}, h('b', {}, d.name),
      h('span', {class: 'dim'}, [docDate(d), d.target?.label || d.category || 'Okopplad'].join(' · '))))),
    h('p', {}, h('a', {href: '#/receipts'}, 'Alla kvitton'))];
}});

function chips(d) {
  const icon = {asset: 'armchair', item: 'paperclip', box: 'package', purchase: 'shopping-cart'};
  return h('div', {class: 'chips'},
    d.target ? h('a', {class: 'tag', href: d.target.href}, ico(icon[d.target.type]), d.target.label) : null,
    d.assets.map(a => h('a', {class: 'tag', href: '#/thing/' + a.id}, ico('armchair'), a.name)),
    d.category ? h('span', {class: 'tag cat'}, d.category) : null,
    d.budget ? h('a', {class: 'tag', href: '#/budgetbills'}, ico('wallet'), 'Husbudget') : null,
    unlinked(d) ? h('span', {class: 'tag warn'}, 'Okopplad') : null);
}

// Fälten för en bilaga, både ny och ändrad.
function documentFields(d, targets, categories) {
  const f = {};
  const input = (key, label, attrs = {}) => {
    f[key] = h('input', {value: d[key] ?? '', ...attrs});
    return h('div', {class: 'grow'}, h('label', {}, label), f[key]);
  };
  const select = (key, label, options) => {
    f[key] = h('select', {}, options);
    return h('div', {class: 'grow'}, h('label', {}, label), f[key]);
  };
  const option = (value, text, chosen) => h('option', {value, selected: value === chosen}, text);
  const nodes = [
    input('name', 'Namn', {maxlength: 120, placeholder: 'T.ex. Kvitto soffa'}),
    h('div', {class: 'row end'}, select('kind', 'Typ', DOC_KINDS.map(k => option(k, k, d.kind || 'Kvitto'))),
      input('bought', 'Datum', {type: 'date'})),
    h('div', {class: 'row end'}, input('store', 'Butik', {maxlength: 80}),
      input('amount', 'Belopp (kr)', {inputmode: 'decimal', value: d.amount == null ? '' : String(d.amount).replace('.', ',')})),
    select('target', 'Kopplat till', [option('', 'Inget', d.target?.value || ''), Object.entries(targets).filter(([, list]) => list.length)
      .map(([group, list]) => h('optgroup', {label: group}, list.map(t => option(t.value, t.label, d.target?.value))))]),
    select('category', 'Kategori (går även utan sak)', [option('', 'Ingen', d.category || ''), categories.map(c => option(c, c, d.category))])];
  const read = () => ({...Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value])), amount: amount(f.amount)});
  return {nodes, read};
}

// Kompakt lista över kvittots avlästa rader, för att kontrollera att allt kom med.
function receiptItems(file, total) {
  const box = h('div', {class: 'receiptitems'});
  run(async () => {
    const lines = await api(`/documents/${file}/lines`);
    if (!lines.length) return;
    const sum = Math.round(lines.reduce((n, l) => n + (l.price || 0), 0) * 100) / 100;
    const count = lines.reduce((n, l) => n + l.qty, 0);
    box.append(h('h3', {}, 'Rader på kvittot'),
      ...lines.map(l => h('div', {class: 'fact'},
        h('span', {}, l.name, h('div', {class: 'sub'}, [l.article_number, l.unit_price == null ? `${l.qty} st` : `${l.qty} × ${kr(l.unit_price)}`].filter(Boolean).join(' · '))),
        h('span', {}, l.price == null ? '–' : kr(l.price)))),
      h('div', {class: 'fact'}, h('b', {}, `${lines.length} rader · ${count} artiklar`), h('b', {}, kr(sum))),
      total != null && Math.abs(total - sum) >= 0.5 ? h('p', {class: 'mut'}, `Kvittots belopp är ${kr(total)}. Raderna summerar till ${kr(sum)}.`) : '');
  })();
  return box;
}

// Utlästa rader. Inget blir inventarier förrän man trycker på Godkänn.
function linesPanel(d) {
  const body = h('div', {});
  const summary = h('summary', {}, d.pending ? `Utlästa rader (${d.pending} att gå igenom)` : 'Utlästa rader');
  const status = h('p', {class: 'mut', role: 'status'});
  const panel = h('details', {open: d.file === openLines}, summary, status, body);
  const reload = () => { openLines = d.file; return route(); };

  const draw = lines => {
    const rows = lines.filter(l => l.status === 'pending').map(l => {
      const tick = h('input', {type: 'checkbox', class: 'tick', 'aria-label': 'Välj ' + l.name});
      const name = h('input', {value: l.name, maxlength: 120, 'aria-label': 'Namn'});
      const qty = h('input', {class: 'num', type: 'number', min: 1, max: 999, value: l.qty, 'aria-label': 'Antal'});
      const price = h('input', {class: 'grow', inputmode: 'decimal', value: l.price == null ? '' : String(l.price).replace('.', ','), 'aria-label': 'Pris för raden', placeholder: 'Pris'});
      const like = l.matches.map(m => m.id);
      const option = (value, text) => h('option', {value}, text);
      const what = h('select', {'aria-label': 'Vad raden ska bli', onchange: () => { tick.checked = true; }},
        l.discount === 'loose' ? option('skip', 'Rabattrad, hoppa över') : null,
        l.matches.map(m => option('link:' + m.id, 'Koppla till: ' + m.name)),
        option('new', 'Skapa nytt inventarium'), l.discount === 'loose' ? null : option('skip', 'Ej inventarium, hoppa över'),
        h('optgroup', {label: 'Koppla till annat inventarium'}, allAssets.filter(a => !like.includes(a.id)).map(a => option('link:' + a.id, a.name))));
      const kept = keptRows[l.id];
      if (kept) {
        delete keptRows[l.id];
        tick.checked = true;
        [name.value, qty.value, price.value, what.value] = kept;
      }
      const state = () => [name.value, qty.value, price.value, what.value];
      const action = () => what.value.split(':')[0];
      const read = () => {
        const [action, id] = what.value.split(':');
        return {id: l.id, action, asset_id: id ? +id : null, name: name.value, qty: parseInt(qty.value) || 1, price: amount(price)};
      };
      return {id: l.id, tick, state, action, read, node: h('div', {class: 'line'}, h('div', {class: 'row'}, tick, h('div', {class: 'grow'}, name)),
        h('div', {class: 'row'}, h('label', {class: 'field'}, 'Antal', qty), h('label', {class: 'field grow'}, 'Pris för raden (kr)', price)), what, l.matches.length ? h('p', {class: 'mut'}, 'Liknar något som redan finns.') : null,
        l.discount === 'applied' ? h('p', {class: 'mut'}, 'Rabatt avdragen, kontrollera priset. På kvittot: ' + l.raw.replace(' | rabatt: ', ' · ')) : null,
        l.discount === 'loose' ? h('p', {class: 'mut'}, 'Rabatten är inte avdragen. Ändra priset på varan den gäller, och hoppa sedan över den här raden.') : null)};
    });
    const together = h('input', {type: 'checkbox'});
    const add = {name: h('input', {class: 'grow', maxlength: 120, placeholder: 'Lägg till rad för hand', 'aria-label': 'Ny rad'}),
      price: h('input', {class: 'num', inputmode: 'decimal', placeholder: 'Pris', 'aria-label': 'Pris för ny rad'})};
    let saving = false;
    const approve = async (picked, purchase) => {
      if (saving) return;
      saving = true;
      try {
        const done = await api(`/documents/${d.file}/lines/approve`, 'POST', {lines: picked, purchase});
        if (done.other_purchase.length) alert('Hör redan till ett annat inköp och flyttades inte: ' + done.other_purchase.join(', '));
      } finally { saving = false; }
      await reload();
    };
    const main = h('button', {type: 'button', class: 'primary wide', onclick: run(async () => {
      const picked = rows.filter(r => r.tick.checked).map(r => r.read());
      if (!picked.length) return alert('Kryssa i minst en rad.');
      await approve(picked, together.checked);
    })});
    const rest = h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      const left = rows.filter(r => !r.tick.checked).map(r => ({...r.read(), action: 'skip', asset_id: null}));
      if (!confirm(`Hoppa över ${left.length} rader? Inga inventarier skapas. Varorna räknas i Prishistoriken.`)) return;
      keptRows = Object.fromEntries(rows.filter(r => r.tick.checked).map(r => [r.id, r.state()]));
      await approve(left, false);
    })}, 'Hoppa över resten');
    // Knapparna säger vad som faktiskt händer med det som är ikryssat.
    const relabel = () => {
      const picked = rows.filter(r => r.tick.checked), skipping = picked.length && picked.every(r => r.action() === 'skip');
      main.textContent = !picked.length ? 'Godkänn valda' : skipping ? `Hoppa över valda (${picked.length})` : 'Godkänn valda till inventarier';
      rest.hidden = picked.length === rows.length;
    };
    body.onchange = relabel;
    relabel();
    body.replaceChildren(
      ...rows.map(r => r.node),
      rows.length ? h('div', {},
        d.target ? null : h('label', {class: 'check'}, together, ' Samla dem i ett inköp'),
        main, rest) : null,
      ...lines.filter(l => l.status !== 'pending').map(l => h('div', {class: 'row line'},
        h('div', {class: 'grow'}, h('span', {}, l.name), h('div', {class: 'sub'},
          l.status === 'dismissed' ? 'Överhoppad' : l.asset_id ? h('a', {href: '#/thing/' + l.asset_id}, 'Godkänd: ' + l.asset) : 'Saken har tagits bort')),
        l.asset_id ? null : h('button', {type: 'button', class: 'small', onclick: run(async () => { await api(`/documents/${d.file}/lines/${l.id}/reopen`, 'POST'); await reload(); })}, 'Ta upp igen'))),
      h('form', {class: 'row', onsubmit: run(async () => {
        if (!add.name.value.trim()) return;
        await api(`/documents/${d.file}/lines`, 'POST', {name: add.name.value, price: amount(add.price)});
        await reload();
      })}, add.name, add.price, h('button', {class: 'small'}, 'Lägg till')));
  };

  let allAssets = [];
  const load = async () => {
    const [lines, inv] = await Promise.all([api(`/documents/${d.file}/lines`), api('/assets')]);
    allAssets = inv.assets;
    draw(lines);
  };
  const readWith = (method, label) => h('button', {type: 'button', class: 'grow', onclick: run(async e => {
    const button = e.currentTarget;
    button.disabled = true;
    status.textContent = 'Läser av kvittot…';
    try {
      const [r, inv] = await Promise.all([api(`/documents/${d.file}/read`, 'POST', {method}), api('/assets')]);
      allAssets = inv.assets;
      status.textContent = r.message || `${r.added} nya rader. Kontrollera dem innan du godkänner.`;
      d.amount = r.amount;  // annars skulle modalen spara tillbaka ett tomt belopp
      draw(r.lines);
    } finally { button.disabled = false; }
  })}, ico(method === 'ai' ? 'sparkles' : 'search'), label);
  panel.insertBefore(h('div', {class: 'row'}, readWith('local', 'Läs av raderna'), me.ai !== 'none' ? readWith('ai', 'Läs av med AI') : null), status);
  let loaded = false;
  const open = () => { if (panel.open && !loaded) { loaded = true; run(load)(); } };
  panel.addEventListener('toggle', open);
  open();
  return panel;
}

async function receiptsView(arg) {
  const [docs, targets, categories] = await Promise.all([api('/documents'), api('/documents/targets'), api('/lists/categories')]);
  if (arg === 'unlinked') { receiptFilter.link = 'unlinked'; history.replaceState(null, '', '#/receipts'); }
  const fields = documentFields({}, targets, categories);
  const send = async file => {
    const body = new FormData();
    for (const [k, v] of Object.entries(fields.read())) body.append(k, v ?? '');
    body.append('file', file);
    openDocument = (await api('/documents', 'POST', body)).file;
    Object.assign(receiptFilter, {link: '', kind: '', category: '', text: ''});  // så att den nya syns
    route();
  };
  const picker = attrs => {
    const input = h('input', {type: 'file', hidden: true, ...attrs, onchange: run(async () => { if (input.files[0]) await send(input.files[0]); })});
    return input;
  };
  const camera = picker({accept: 'image/*', capture: 'environment'}), file = picker({accept: 'image/*,application/pdf'});

  const list = h('div', {});
  const folds = foldList('receipts');
  const openEditor = d => modal(`Ändra och koppla ${d.name}`, done => {
    const edit = documentFields(d, targets, categories);
    return [
      h('form', {onsubmit: run(async () => { await api('/documents/' + d.file, 'PUT', edit.read()); await done(); })},
        edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
      receiptItems(d.file, d.amount),
      h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        if (confirm(`Lägga ${d.name} i papperskorgen?`)) { await api('/documents/' + d.file, 'DELETE'); await done(); }
      })}, 'Ta bort')];
  });
  const row = d => folds.row({id: d.file, title: d.name, onTitle: () => openEditor(d),
    amount: d.amount == null ? null : kr(d.amount), meta: docDate(d),
    badges: [h('span', {class: 'tag place'}, ico(d.file.endsWith('.pdf') ? 'file-text' : 'image'), d.file.endsWith('.pdf') ? 'PDF' : 'Bild'), chips(d), d.pending ? h('span', {class: 'tag warn'}, `${d.pending} rader att gå igenom`) : null],
    body: [
      h('div', {class: 'mut'}, [d.kind, d.store].filter(Boolean).join(' · ')),
      h('div', {class: 'chips'},
        h('a', {class: 'tag', href: '/docs/' + d.file, target: '_blank'}, ico('file-text'), 'Öppna filen'),
        h('button', {type: 'button', class: 'small', onclick: () => openEditor(d)}, ico('pencil'), 'Ändra och koppla')),
      d.kind === 'Kvitto' || d.pending || d.assets.length ? linesPanel(d) : null]});
  const draw = () => {
    const s = receiptFilter.text.trim().toLowerCase();
    const wanted = docs.filter(d =>
      (!receiptFilter.kind || (receiptFilter.kind === 'proof' ? PROOF(d) : d.kind === receiptFilter.kind))
      && (!receiptFilter.link || (receiptFilter.link === 'unlinked' ? unlinked(d) : receiptFilter.link === 'category' ? !d.target && d.category
        : d.target?.type === receiptFilter.link || (receiptFilter.link === 'box' && d.target?.type === 'item') || (receiptFilter.link === 'asset' && d.assets.length)))
      && (!receiptFilter.category || d.categories.includes(receiptFilter.category))
      && (!s || [d.name, d.store, d.category, d.target?.label, ...d.assets.map(a => a.name)].join(' ').toLowerCase().includes(s)));
    folds.clear();
    list.replaceChildren(h('p', {class: 'mut'}, `${wanted.length} av ${docs.length}`), ...(wanted.length ? wanted.map(row) : [emptyState('receipt', docs.length ? 'Ingen träff.' : 'Inga kvitton än.')]));
  };
  const filter = (key, label, options) => h('select', {class: 'grow', 'aria-label': label, onchange: e => { receiptFilter[key] = e.target.value; draw(); }},
    options.map(([value, text]) => h('option', {value, selected: value === receiptFilter[key]}, text)));
  const search = h('input', {type: 'search', 'aria-label': 'Sök kvitton', placeholder: 'Sök namn, butik eller sak…',
    value: receiptFilter.text, oninput: () => { receiptFilter.text = search.value; draw(); }});

  show(h('h1', {}, 'Kvitton'),
    h('div', {class: 'card'},
      h('div', {class: 'row'}, h('button', {type: 'button', class: 'primary grow', onclick: () => camera.click()}, ico('camera'), 'Fota kvitto'),
        h('button', {type: 'button', class: 'grow', onclick: () => file.click()}, ico('file-text'), 'Bild eller PDF')),
      camera, file,
      h('details', {}, h('summary', {}, 'Fyll i uppgifter först (valfritt)'), fields.nodes)),
    filterbar(search,
      h('div', {class: 'row'}, filter('link', 'Koppling', [['', 'Alla kopplingar'], ['unlinked', 'Okopplade'], ['asset', 'Prylar'],
        ['box', 'Lådor och saker'], ['purchase', 'Inköp'], ['category', 'Bara kategori']]),
        filter('kind', 'Typ', [['proof', 'Kvitton och garantier'], ['', 'Alla typer'], ...DOC_KINDS.map(k => [k, k])])),
      h('div', {class: 'row'}, filter('category', 'Kategori', [['', 'Alla kategorier'], ...categories.map(c => [c, c])]))),
    folds.all,
    list);
  draw();
  const added = docs.find(d => d.file === openDocument);  // den nyss uppladdade öppnas direkt för koppling
  if (added) openEditor(added);
  openDocument = '';
  openLines = '';
}
