// Inventarier. Använder h(), api(), run() och show() från app.js.
const today = () => new Date().toLocaleDateString('sv-SE');
const inDays = n => new Date(Date.now() + n * 864e5).toLocaleDateString('sv-SE');
const kr = n => n == null ? '' : n.toLocaleString('sv-SE', {minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 2}) + ' kr';
const num = el => el.value.trim() === '' ? null : Number(el.value.replace(/\s/g, '').replace(',', '.'));
function amount(el) {
  const n = num(el);
  if (n !== null && !(n >= 0 && n <= 1e9)) throw new Error('Skriv beloppet med bara siffror, t.ex. 1499,50');
  return n;
}

function warrantyTag(a) {
  const end = a.warranty || a.purchase_warranty;  // sakens egen gäller före inköpets
  if (!end) return null;
  if (end < today()) return h('span', {class: 'tag'}, 'garantin slut');
  return h('span', {class: end <= inDays(90) ? 'tag warn' : 'tag'}, 'garanti till ' + end);
}

// bara vuxna får ändra inventarier, så barn ser inte att priset saknas
const priceTag = a => adult() && missingPrice(a) ? h('span', {class: 'tag warn'}, 'saknar inköpspris') : null;

function assetCard(a) {
  return h('a', {class: 'card', href: '#/thing/' + a.id},
    a.photo ? h('img', {class: 'thumb', src: '/pictures/thumb_' + a.photo, alt: ''}) : h('div', {class: 'thumb'}, ico('armchair', 'solo')),
    h('div', {class: 'grow'}, h('b', {}, a.name), a.maker || a.model ? h('div', {class: 'mut'}, [a.maker, a.model].filter(Boolean).join(' · ')) : null,
      h('div', {class: 'states'}, placeTag(a.place), a.category ? h('span', {class: 'tag cat'}, a.category) : null, warrantyTag(a),
        a.fate ? h('span', {class: 'tag warn'}, a.fate) : null, priceTag(a), packaged(a) ? h('span', {class: 'tag'}, ico('package'), a.purchase_title) : null),
      !packaged(a) && worth(a) != null ? h('span', {class: 'mut'}, kr(worth(a))) : null));
}

// En sak i en förrådslåda, i samma lista som inventarierna. Den ändras från sin låda.
function boxItemCard(i) {
  return h('a', {class: 'card', href: '#/box/' + i.box}, h('div', {class: 'thumb'}, ico('package', 'solo')),
    h('div', {class: 'grow'}, h('b', {}, i.qty > 1 ? `${i.qty} × ${i.name}` : i.name),
      h('div', {class: 'states'}, placeTag(i.place), h('span', {class: 'tag'}, ico('package'), `Låda ${i.box}: ${i.box_name}`)),
      i.value != null ? h('span', {class: 'mut'}, kr(i.value)) : null));
}

// Ren filtrering utan DOM, så att den går att testa. where: '' = alla, 'home' eller 'storage'.
const inventoryHits = (things, where, s) => things.filter(x => (!where || (x.box != null || inStorage(x)) === (where === 'storage'))
  && (!s || [x.name, x.maker, x.model, x.serial, x.place, x.category, x.tags, x.note, x.purchase_title, x.box && `låda ${x.box} ${x.box_name}`]
    .filter(Boolean).join(' ').toLowerCase().includes(s)));

async function inventoryView() {
  const [{assets, tasks}, boxes] = await Promise.all([api('/assets'), api('/boxes')]);
  const things = [...assets, ...boxItems(boxes)].sort((a, b) => a.name.localeCompare(b.name, 'sv'));
  let where = '';
  const chips = h('div', {class: 'chips', role: 'group', 'aria-label': 'Plats'});
  const drawChips = () => chips.replaceChildren(...[['', 'Alla'], ['home', 'Hemma'], ['storage', 'Förråd']].map(([key, text]) => h('button', {
    type: 'button', class: 'chip', 'aria-pressed': String(key === where), onclick: () => { where = key; drawChips(); draw(); }},
    `${text} (${inventoryHits(things, key, '').length})`)));
  drawChips();
  const list = h('div', {});
  const q = h('input', {type: 'search', placeholder: 'Sök namn, märke, serienummer, plats…', oninput: draw});
  function draw() {
    const s = q.value.trim().toLowerCase();
    const hits = inventoryHits(things, where, s);
    list.replaceChildren(...(hits.length ? hits.map(x => x.box != null ? boxItemCard(x) : assetCard(x)) : [emptyState('armchair', things.length ? 'Ingen träff.' : 'Inget inlagt än. Börja med det som vore dyrast att ersätta.')]));
  }
  draw();
  const due = tasks.filter(t => t.due <= inDays(30));
  const soon = d => d && d >= today() && d <= inDays(90);
  const packages = new Map(assets.filter(a => soon(a.purchase_warranty)).map(a => [a.purchase_id, a]));  // en rad per inköp
  const ending = [...assets.filter(a => soon(a.warranty) && a.warranty !== a.purchase_warranty).map(a => ['#/thing/' + a.id, a.name, a.warranty]),
    ...[...packages.values()].map(a => ['#/purchase/' + a.purchase_id, a.purchase_title, a.purchase_warranty])].sort((a, b) => a[2].localeCompare(b[2]));
  const todo = (href, title, text, late) => h('a', {class: 'card', href}, h('div', {class: 'grow'}, h('b', {}, title),
    h('div', {class: late ? 'err' : 'mut'}, text)));
  const shortcut = (href, icon, label) => h('a', {class: 'btn', href}, ico(icon), label);
  const [camera, scan, hint] = scanButton();
  show(h('h1', {}, 'Inventarier'),
    filterbar(h('div', {class: 'toolbar'}, q, h('div', {class: 'actions'},
      adult() && h('a', {class: 'btn primary', href: '#/thing/new'}, ico('plus'), 'Ny sak'), camera, scan)), hint, chips),
    h('nav', {class: 'shortcuts always', 'aria-label': 'Genvägar'},
      adult() && shortcut('#/receipts', 'receipt', 'Kvitton'), shortcut('#/purchases', 'package-plus', 'Inköp och paket'),
      shortcut('#/stock', 'spray-can', 'Förbrukningsvaror'), shortcut('#/report', 'file-text', 'Försäkringsrapport'),
      shortcut('#/loans', 'handshake', 'Utlånat'), adult() && shortcut('#/clear', 'brush', 'Rensa ut'),
      shortcut('#/thinglabels', 'tag', 'Skriv ut etiketter')),
    due.length ? [h('h2', {}, 'Underhåll att göra'), due.map(t => todo('#/thing/' + t.asset_id, `${t.title}: ${t.asset}`,
      t.due < today() ? `Försenat, skulle gjorts ${t.due}` : `Senast ${t.due}`, t.due < today()))] : null,
    ending.length ? [h('h2', {}, 'Garantier som snart går ut'), ending.map(([href, name, date]) => todo(href, name, 'Till ' + date))] : null,
    h('h2', {}, `Saker (${things.length})`), list);
}

// Två knappar: kameran direkt, eller bilder som redan finns i telefonen.
function photoButtons(onPick, shoot = ['camera', 'Ta bild'], pick = ['image', 'Välj bild']) {
  const input = attrs => h('input', {type: 'file', accept: 'image/*', hidden: true, ...attrs, onchange: run(async e => {
    const files = [...e.target.files];
    e.target.value = '';
    if (files.length) await onPick(files);
  })});
  const camera = input({capture: 'environment'}), library = input({multiple: true});
  return [camera, library, h('div', {class: 'row'},
    h('button', {type: 'button', class: 'grow', onclick: () => camera.click()}, ico(shoot[0]), shoot[1]),
    h('button', {type: 'button', class: 'grow', onclick: () => library.click()}, ico(pick[0]), pick[1]))];
}

async function uploadPictures(id, files) {
  for (const picked of files) {
    const fd = new FormData(); fd.append('file', picked);
    await api(`/assets/${id}/pictures`, 'POST', fd);
  }
}

function assetForm(a, places, cats, purchases) {
  const photos = [];  // bilder tagna innan saken finns, laddas upp när den sparas
  const previews = h('div', {class: 'photos'});
  const drawPreviews = () => previews.replaceChildren(...photos.map(p => h('div', {class: 'shot'},
    h('img', {src: p.url, alt: 'Vald bild'}),
    h('button', {type: 'button', class: 'small danger', onclick: () => { URL.revokeObjectURL(p.url); photos.splice(photos.indexOf(p), 1); drawPreviews(); }}, 'Ta bort'))));
  let saving = false;

  const f = {};
  const input = (key, label, attrs = {}) => {
    f[key] = h('input', {value: a[key] ?? '', ...attrs});
    return h('div', {class: 'grow'}, h('label', {}, label), f[key]);
  };
  const money = (key, label) => input(key, label, {inputmode: 'decimal', value: a[key] == null ? '' : String(a[key]).replace('.', ',')});
  const all = a.place && !places.includes(a.place) ? [...places, a.place] : places;
  f.place = h('select', {}, h('option', {value: ''}, 'Välj plats…'), all.map(p => h('option', {value: p, selected: p === a.place}, p)));
  f.category = h('input', {maxlength: 40, value: a.category ?? '', list: 'cats'});
  f.note = h('textarea', {maxlength: 2000, rows: 2}, a.note ?? '');
  f.purchase_id = h('select', {}, h('option', {value: ''}, 'Inget, köpt för sig'),
    purchases.map(p => h('option', {value: p.id, selected: p.id === a.purchase_id}, p.title)));
  const plateStatus = h('p', {class: 'mut', role: 'status'});
  async function readPlate([file]) {
    plateStatus.textContent = 'AI:n läser skylten…';
    let found;
    try {
      const fd = new FormData(); fd.append('file', file);
      found = await api('/plate', 'POST', fd);
    } catch (x) { plateStatus.textContent = ''; throw x; }
    const filled = [], kept = [];
    for (const [key, label] of [['name', 'Namn'], ['maker', 'Tillverkare'], ['model', 'Modell'], ['serial', 'Serienummer'], ['note', 'Anteckning']]) {
      const value = found[key], now = f[key].value.trim();
      if (!value || value === now) continue;
      if (!now) { f[key].value = value; filled.push(label); }
      else if (key !== 'name' && key !== 'note') kept.push(`${label} (skylten: ${value})`);  // skriv aldrig över det som redan står
    }
    photos.push({file, url: URL.createObjectURL(file)}); drawPreviews();  // skyltbilden följer med när man sparar
    plateStatus.textContent = (filled.length ? `Ifyllt: ${filled.join(', ')}. Kontrollera mot skylten och spara.` : 'Inget nytt att fylla i.')
      + (kept.length ? ` Behöll det som redan stod i ${kept.join(', ')}.` : '');
  }
  return h('form', {class: 'card', onsubmit: run(async () => {
    const body = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]));
    body.price = amount(f.price); body.value = amount(f.value);
    body.purchase_id = f.purchase_id.value ? Number(f.purchase_id.value) : null;
    if (a.id) {
      await api('/assets/' + a.id, 'PUT', body);
      try { await uploadPictures(a.id, photos.map(p => p.file)); }
      catch (x) { alert('Uppgifterna är sparade, men alla bilder kom inte med: ' + x.message); }
      route(); return;
    }
    if (saving) return;  // dubbeltryck ska inte ge två saker
    saving = true;
    let id;
    try { id = (await api('/assets', 'POST', body)).id; }
    catch (x) { saving = false; throw x; }
    try { await uploadPictures(id, photos.map(p => p.file)); }
    catch (x) { alert('Saken är sparad, men alla bilder kom inte med: ' + x.message); }
    photos.forEach(p => URL.revokeObjectURL(p.url));
    location.hash = '#/thing/' + id;
  })},
    a.id ? null : [h('label', {}, 'Bilder på produkten'),
      photoButtons(files => { photos.push(...files.map(file => ({file, url: URL.createObjectURL(file)}))); drawPreviews(); })],
    previews,
    h('label', {}, 'Typskylt'),
    me.ai === 'none' ? h('p', {class: 'mut'}, 'Lägg in en AI-tjänst under Inställningar för att läsa av skylten automatiskt.')
      : [photoButtons(readPlate, ['scan-line', 'Fota skylten'], ['image', 'Välj skyltbild']), plateStatus],
    input('name', 'Namn', {required: true, maxlength: 120, placeholder: 'T.ex. Värmepump'}),
    h('label', {}, 'Plats'), f.place, h('p', {class: 'mut'}, 'Nya platser lägger du till under Inställningar.'),
    h('label', {}, 'Kategori'), f.category, h('datalist', {id: 'cats'}, cats.map(c => h('option', {value: c}))),
    h('div', {class: 'row end'}, input('maker', 'Tillverkare', {maxlength: 80}), input('model', 'Modell', {maxlength: 80})),
    input('serial', 'Serienummer', {maxlength: 80}),
    h('div', {class: 'row end'}, input('bought', 'Köpt', {type: 'date'}), input('warranty', 'Garanti till', {type: 'date'})),
    h('div', {class: 'row end'}, money('price', 'Inköpspris (kr)'), money('value', 'Ersättningsvärde (kr)')),
    h('label', {}, 'Ingår i inköp eller paket'), f.purchase_id,
    input('tags', 'Taggar (separera med komma)', {maxlength: 200}), h('label', {}, 'Anteckning'), f.note,
    h('button', {class: 'primary wide'}, a.id ? 'Spara' : 'Lägg in saken'));
}

// Dold filväljare och knappen som öppnar den.
function upload(label, path, attrs, extra = () => ({}), cls = 'wide') {
  const file = h('input', {type: 'file', hidden: true, ...attrs, onchange: run(async () => {
    if (!file.files[0]) return;
    const fd = new FormData(); fd.append('file', file.files[0]);
    for (const [k, v] of Object.entries(extra())) fd.append(k, v);
    file.value = '';
    await api(path, 'POST', fd);
    route();
  })});
  return [file, h('button', {type: 'button', class: cls, onclick: () => file.click()}, label)];
}
const removeButton = (question, path) => adult() && h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
  if (confirm(question)) { await api(path, 'DELETE'); route(); }
})}, 'Ta bort');

function taskRow(t) {
  const done = h('input', {type: 'date', value: today(), required: true});
  const cost = h('input', {inputmode: 'decimal', placeholder: 'Valfritt'});
  const note = h('input', {maxlength: 500, placeholder: 'Valfritt'});
  const form = h('form', {hidden: true, onsubmit: run(async () => {
    await api(`/tasks/${t.id}/done`, 'POST', {done: done.value, cost: amount(cost), note: note.value});
    route();
  })}, h('label', {}, 'Utfört'), done, h('label', {}, 'Kostnad (kr)'), cost, h('label', {}, 'Anteckning'), note,
    h('button', {class: 'primary wide'}, 'Spara'));
  return h('div', {class: 'thing'}, h('div', {class: 'row'},
    h('div', {class: 'grow'}, h('span', {class: 'name'}, t.title),
      h('div', {class: t.due < today() ? 'err sub' : 'sub'}, `${t.due}${t.months ? ' · ' + ({1: 'varje månad', 3: 'var tredje månad', 6: 'varje halvår', 12: 'varje år', 24: 'vartannat år'}[t.months] || `var ${t.months}:e månad`) : ''}`)),
    adult() && h('button', {type: 'button', class: 'small', onclick: () => { form.hidden = !form.hidden; }}, 'Klart'),
    removeButton(`Ta bort underhållet ${t.title}?`, '/tasks/' + t.id)), adult() ? form : null);
}

// Verklig ägandekostnad. Visas bara när något i Husbudget är kopplat till saken.
const TCO_WHY = {credit: 'betalas genom lånet eller krediten', price: 'själva köpet, finns i inköpspriset',
  missing: 'uppgifter om krediten saknas'};
function tcoCard(t) {
  if (!t?.linked) return null;
  const fact = (label, value, strong) => h('div', {class: 'fact'}, h('span', {class: strong ? '' : 'mut'}, label), h(strong ? 'b' : 'span', {}, value));
  const row = x => {
    const [href, icon, text] = x.type === 'credit' ? ['#/budgetloans', 'credit-card', x.title + ': ränta och avgifter']
      : x.type === 'recurring' ? [x.kind === 'subscription' ? '#/budgetsubs' : '#/budgetrunning', 'repeat', `${x.title} (${x.count} ggr)`]
        : ['#/budgetbills', 'receipt', `${x.title} · ${x.date}`];
    return h('div', {class: 'fact'}, h('span', {}, h('a', {href}, ico(icon), text, x.private ? ico('lock', 'after') : null),
      x.counted ? null : h('div', {class: 'mut'}, 'Räknas inte: ' + TCO_WHY[x.reason])), h('span', {class: x.counted ? '' : 'mut'}, x.amount == null ? 'okänt' : kr(x.amount)));
  };
  return [h('h2', {}, 'Ägandekostnad'), h('div', {class: 'card'},
    fact(t.price_source === 'credit' ? 'Inköpspris (från krediten)' : 'Inköpspris', t.price == null ? 'saknas' : kr(t.price)),
    t.credit_cost ? fact('Ränta och avgifter', kr(t.credit_cost)) : null,
    t.other_cost ? fact('Övriga kopplade kostnader', kr(t.other_cost)) : null,
    fact('Total ägandekostnad', kr(t.total), true),
    t.per_month == null ? null : fact(`Per månad (${t.months} mån)`, kr(t.per_month), true),
    t.price == null ? h('p', {class: 'mut'}, 'Inköpspriset saknas, så totalen visar bara övriga kostnader.') : null,
    t.per_month == null ? h('p', {class: 'mut'}, 'Fyll i när den köptes för att se kostnaden per månad.') : null,
    t.incomplete_credits ? h('p', {class: 'err'}, 'Totalen är inte komplett: kreditens ränta och avgifter saknas tills uppgifterna är ifyllda.') : null,
    t.private ? h('p', {class: 'mut'}, ico('lock'), 'Dina privata poster är med. Andra ser en annan summa.') : null,
    h('details', {}, h('summary', {}, 'Vad ingår?'), t.lines.map(row),
      h('p', {class: 'mut'}, 'Lån och krediter räknas med hela avtalets ränta och avgifter, återkommande kostnader till och med idag.')))];
}

async function assetView(id) {
  const [a, places, cats, {out: lent}, purchases] = await Promise.all([api('/assets/' + id), api('/lists/places'), api('/lists/categories'), api('/loans'), api('/purchases')]);
  const supplies = (await api('/stock')).filter(s => s.asset_id === a.id);
  const tco = adult() ? await api('/budget/tco/' + a.id) : null;  // Husbudget ska barn inte se
  const loan = lent.find(l => l.asset_id === a.id);
  const kind = h('select', {}, ['Manual', 'Garanti', 'Kvitto', 'Övrigt'].map(k => h('option', {value: k}, k)));
  const title = h('input', {required: true, maxlength: 120, placeholder: 'T.ex. Byt filter'});
  const due = h('input', {type: 'date', required: true, value: inDays(30)});
  const every = h('select', {}, [[0, 'En gång'], [1, 'Varje månad'], [3, 'Var tredje månad'], [6, 'Varje halvår'], [12, 'Varje år'], [24, 'Vartannat år']]
    .map(([v, t]) => h('option', {value: v}, t)));
  const facts = [['Tillverkare', a.maker], ['Modell', a.model], ['Serienummer', a.serial], ['Köpt', a.bought],
    ['Inköpspris', kr(a.price)], ['Ersättningsvärde', kr(a.value)], ['Anteckning', a.note]].filter(x => x[1]);
  show(backLink('#/inventory', 'Alla saker'), h('h1', {}, a.name),
    h('div', {class: 'mut'}, a.place || 'Ingen plats angiven'),
    h('div', {class: 'states'}, a.category ? h('span', {class: 'tag cat'}, a.category) : null, warrantyTag(a), priceTag(a),
      a.tags ? a.tags.split(', ').map(t => h('span', {class: 'tag'}, t)) : null),
    facts.length ? h('div', {class: 'card'}, facts.map(([k, v]) => h('div', {class: 'fact'}, h('span', {class: 'mut'}, k), h('span', {}, v)))) : null,
    tcoCard(tco),
    a.photos.length ? h('div', {class: 'photos'}, a.photos.map(p => h('div', {class: 'shot'},
      h('a', {href: '/pictures/' + p, target: '_blank'}, h('img', {src: '/pictures/' + p, alt: 'Foto av ' + a.name})),
      removeButton('Ta bort fotot?', '/assetfiles/pictures/' + p)))) : null,
    adult() && photoButtons(async files => { try { await uploadPictures(id, files); } finally { route(); } }),
    adult() && [h('h2', {}, 'Rensa ut'), fateButtons('asset', a.id, a.fate)],
    (adult() || loan) && h('h2', {}, 'Utlåning'),
    loan ? h('div', {class: 'card'}, loanText(loan), adult() && h('button', {type: 'button', class: 'primary wide', onclick: run(async () => { await api(`/loans/${loan.id}/return`, 'POST'); route(); })}, 'Återlämnad'))
      : adult() && h('details', {}, h('summary', {}, 'Låna ut'), h('div', {class: 'card'}, lendForm({asset_id: a.id}, route))),
    purchaseSection(a, purchases),
    h('h2', {}, 'Manualer, garanti och kvitton'),
    a.docs.length ? h('div', {class: 'card list'}, a.docs.map(d => h('div', {class: 'thing'}, h('div', {class: 'row'},
      h('a', {class: 'grow name', href: '/docs/' + d.file, target: '_blank'}, `${d.kind}: ${d.name}`),
      d.shared ? h('span', {class: 'tag'}, 'från kvitto') : removeButton(`Ta bort ${d.name}?`, '/assetfiles/docs/' + d.file))))) : null,
    adult() && h('div', {class: 'row'}, h('div', {class: 'grow'}, kind),
      upload([ico('plus'), 'Bild eller PDF'], `/assets/${id}/docs`, {accept: 'image/*,application/pdf'}, () => ({kind: kind.value}), '')),
    supplies.length ? [h('h2', {}, 'Förbrukningsvaror'), h('div', {class: 'card'}, supplies.map(s => stockCard(s, async () => route())))] : null,
    h('h2', {}, 'Underhåll'),
    a.tasks.length ? h('div', {class: 'card list'}, a.tasks.map(taskRow)) : emptyState('calendar-clock', 'Inget inplanerat.'),
    adult() && h('details', {}, h('summary', {}, 'Planera underhåll'), h('form', {class: 'card', onsubmit: run(async () => {
      await api(`/assets/${id}/tasks`, 'POST', {title: title.value, due: due.value, months: +every.value});
      route();
    })}, h('label', {}, 'Vad ska göras?'), title, h('label', {}, 'Första gången'), due, h('label', {}, 'Hur ofta?'), every,
      h('button', {class: 'primary wide'}, 'Lägg till'))),
    a.log.length ? h('details', {}, h('summary', {}, `Underhållslogg (${a.log.length})`), a.log.map(l => h('div', {class: 'card'},
      h('b', {}, l.title), h('div', {class: 'mut'}, [l.done, kr(l.cost), l.who].filter(Boolean).join(' · ')), l.note))) : null,
    h('h2', {}, 'QR-kod'), h('div', {class: 'card', style: 'text-align:center'}, h('img', {src: `/api/assets/${id}/qr.svg`, width: 180, alt: 'QR-kod för saken'}), h('br'), h('a', {href: '#/thinglabels/' + id}, 'Skriv ut etikett')),
    h('details', {}, h('summary', {}, 'Historik'), a.history.map(e => h('div', {class: 'card'}, e.what, h('div', {class: 'mut'}, `${e.who} · ${when(e.at)}`)))),
    adult() && h('details', {}, h('summary', {}, 'Ändra uppgifterna'), assetForm(a, places, cats, purchases),
      h('button', {class: 'danger wide', onclick: run(async () => {
        if (confirm(`Lägga ${a.name} med foton, dokument och underhåll i papperskorgen?`)) { await api('/assets/' + id, 'DELETE'); location.hash = '#/inventory'; }
      })}, 'Ta bort saken')));
}

async function newAssetView() {
  const [places, cats, purchases] = await Promise.all([api('/lists/places'), api('/lists/categories'), api('/purchases')]);
  show(h('h1', {}, 'Ny sak'), h('p', {class: 'mut'}, 'Bara namnet krävs. Fler bilder och dokument kan du lägga till senare.'), assetForm({}, places, cats, purchases));
}

async function reportView() {
  const [{assets}, boxes, purchases] = await Promise.all([api('/assets'), api('/report/boxes'), api('/purchases')]);
  const bought = new Map(purchases.map(p => [p.id, p]));
  const sum = list => list.reduce((s, a) => s + (packaged(a) ? 0 : worth(a) ?? 0), 0);  // paketen summeras för sig
  const groups = [...new Set(assets.map(a => a.place || 'Ingen plats'))].sort((a, b) => a.localeCompare(b, 'sv'));
  const {total, unpriced, packages} = valuation(assets);
  const pieces = boxes.reduce((s, b) => s + b.items.reduce((n, i) => n + i.qty, 0), 0);
  const contents = h('div', {},
    h('h2', {}, 'Innehåll i förvaringslådor'), h('p', {class: 'mut'}, `${boxes.length} lådor · ${pieces} föremål. Lådornas innehåll ingår inte i totalsumman.`),
    boxes.map(b => h('div', {class: 'boxreport'},
      h('b', {}, `Låda ${b.id}: ${b.name}`), h('div', {class: 'sub'}, b.location || 'Ingen plats'),
      b.items.length ? h('ul', {}, b.items.map(i => h('li', {}, `${i.qty} × ${i.name}`, i.note ? ` (${i.note})` : '', i.receipts ? ' · kvitto finns' : ''))) : h('div', {class: 'sub'}, 'Innehållet är bara fotograferat.'),
      b.photos.length ? h('div', {class: 'shots'}, b.photos.slice(0, 4).map(p => h('img', {src: '/photos/' + p, alt: 'Foto av innehållet'}))) : null)));
  const include = h('input', {type: 'checkbox', checked: true, onchange: () => { contents.hidden = !include.checked; }});
  show(h('div', {class: 'noprint'}, backLink('#/inventory', 'Alla saker'),
    boxes.length ? h('label', {class: 'check'}, include, ' Ta med lådornas innehåll') : null,
    h('button', {class: 'primary wide', onclick: () => print()}, 'Skriv ut eller spara som PDF')),
    h('h1', {}, 'Inventarielista'), h('p', {class: 'mut'}, `${today()} · ${assets.length} saker`),
    h('p', {}, h('b', {}, 'Totalt värde: ' + kr(total))),
    packages.length ? h('p', {class: 'mut'}, 'Saker som köpts i paket räknas en gång, med paketets pris. Se Paket längre ner.') : null,
    unpriced.length ? h('p', {class: 'mut'}, `${unpriced.length} saker saknar belopp och ingår inte i summan.`) : null,
    groups.map(g => {
      const list = assets.filter(a => (a.place || 'Ingen plats') === g);
      return [h('h2', {}, list.every(packaged) ? g : `${g}: ${kr(sum(list))}`), list.map(a => h('div', {class: 'report'},
        a.photo ? h('img', {class: 'thumb', src: '/pictures/' + a.photo, alt: ''}) : h('div', {class: 'thumb'}),
        h('div', {class: 'grow'}, h('b', {}, a.name),
          h('div', {class: 'sub'}, [a.maker, a.model, a.serial && 'serienr ' + a.serial].filter(Boolean).join(' · ')),
          packaged(a)
            ? h('div', {class: 'sub'}, ico('package'), `Ingår i ${a.purchase_title}, räknas i paketets pris`)
            : h('div', {class: 'sub'}, [a.bought && 'köpt ' + a.bought, a.price != null && 'pris ' + kr(a.price), a.value != null && 'värde ' + kr(a.value),
              a.purchase_id && 'köpt i ' + a.purchase_title].filter(Boolean).join(' · '))))),
      ];
    }),
    packages.length ? [h('h2', {}, `Paket: ${kr(packages.reduce((s, p) => s + p.price, 0))}`), packages.map(p => {
      const info = bought.get(p.id) || {};
      return h('div', {class: 'boxreport'}, h('b', {}, `${p.title}: ${kr(p.price)}`),
        h('div', {class: 'sub'}, [info.store, info.bought && 'köpt ' + info.bought, info.warranty && 'garanti till ' + info.warranty].filter(Boolean).join(' · ')),
        h('ul', {}, p.assets.map(a => h('li', {}, `${a.name} (${a.place || 'ingen plats'})`))));
    })] : null,
    boxes.length ? contents : null);
}

if (typeof module !== 'undefined') module.exports = {inventoryHits};
