const view = document.getElementById('view');
let me = null;

// Bygger element; text sätts alltid som textnoder, aldrig som HTML.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(Infinity).filter(k => k != null && k !== false));
  return el;
}
const show = (...n) => view.replaceChildren(...n.flat(Infinity).filter(Boolean));
// Samma tomläge, filterrad och tillbakalänk på alla sidor.
const emptyState = (icon, ...kids) => h('div', {class: 'empty'}, ico(icon, 'solo'), h('p', {}, kids));
const filterbar = (...kids) => h('div', {class: 'filterbar'}, kids);
const backLink = (href, label) => h('a', {class: 'back', href}, ico('chevron-left'), label);
const categoriesOf = boxes => [...new Set(boxes.map(b => b.category).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'sv'));
const when = t => new Date(t * 1000).toLocaleString('sv-SE', {dateStyle: 'medium', timeStyle: 'short'});

async function api(path, method = 'GET', body) {
  const opt = {method};
  if (body instanceof FormData) opt.body = body;
  else if (body) { opt.body = JSON.stringify(body); opt.headers = {'Content-Type': 'application/json'}; }
  const r = await fetch('/api' + path, opt);
  if (r.status === 401 && path !== '/login') { me = null; loginView(); throw new Error('Logga in'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Något gick fel');
  return data;
}
const run = fn => async e => { e?.preventDefault(); try { await fn(e); } catch (x) { alert(x.message); } };

// Barnkonton får titta och ta ut eller lägga tillbaka. Servern avgör, det här döljer bara knapparna.
const adult = () => me?.role !== 'child';
const admin = () => me?.role === 'admin';
const ROLES = [['admin', 'Admin'], ['adult', 'Vuxen'], ['child', 'Barn']];

function loginView() {
  stopDashboard();
  hideMenu();
  document.body.classList.remove('dashboard');
  const name = h('input', {required: true, maxlength: 30, autocomplete: 'username'});
  const pw = h('input', {type: 'password', required: true, autocomplete: 'current-password'});
  const label = h('label', {}, 'Lösenord');
  const info = h('p', {class: 'mut'});
  show(h('h1', {}, 'Logga in'), h('form', {class: 'card', onsubmit: run(async () => {
    await api('/login', 'POST', {name: name.value, password: pw.value});
    route();
  })}, h('label', {}, 'Ditt namn'), name, label, pw, info, h('button', {class: 'primary wide'}, 'Logga in')));
  fetch('/api/setup').then(r => r.json()).then(s => {
    if (!s.first) return;
    label.textContent = 'Hushållets lösenord';
    info.textContent = 'Första gången: skriv ditt namn och hushållets lösenord. Det kontot blir admin.';
  }).catch(() => {});
}

// En tonad chip per tillstånd. Platsen är neutral, övriga toner kommer från boxStates() (boxoverview.js).
const placeTag = place => h('span', {class: 'tag place'}, place || 'Ingen plats');
const stateTags = b => boxStates(b, Date.now() / 1000).map(([tone, text]) => h('span', {class: 'tag ' + tone}, text));

function boxCard(b, extra, types) {
  return h('a', {class: 'card', href: '#/box/' + b.id},
    b.photo ? h('img', {class: 'thumb', src: '/photos/thumb_' + b.photo, alt: ''}) : h('div', {class: 'thumb'}, String(b.id)),
    h('div', {class: 'grow'}, h('b', {class: 'title'}, `${b.id}. ${b.name}`),
      h('div', {class: 'states'}, unitChip(b, types), placeTag(b.location), b.category ? h('span', {class: 'tag cat'}, b.category) : null,
        b.season ? h('span', {class: 'tag'}, b.season) : null, stateTags(b)),
      fillBar(b),
      extra && h('div', {class: 'mut hint'}, extra)));
}

// Läser en QR-kod ur ett foto. Fungerar över vanlig http, till skillnad från levande kameravy.
// Bara numret används, så etiketterna gäller även om serverns adress ändras.
const labelTarget = data => { const m = data.match(/#\/(box|thing)\/(\d+)$/); return m ? `#/${m[1]}/${m[2]}` : null; };

async function readQr(picked) {
  const img = await createImageBitmap(picked);
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  for (const size of [1000, 1600, 600]) {
    const k = Math.min(1, size / Math.max(img.width, img.height));
    canvas.width = Math.round(img.width * k); canvas.height = Math.round(img.height * k);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const found = jsQR(ctx.getImageData(0, 0, canvas.width, canvas.height).data, canvas.width, canvas.height);
    if (found) {
      const target = labelTarget(found.data);
      if (!target) throw new Error('Det där är inte en Stowhaus-etikett.');
      return target;
    }
  }
  throw new Error('Hittade ingen QR-kod. Gå närmare, så att koden syns tydligt, och försök igen.');
}

let stopScan = () => {};

// Levande kamera: hoppar till lådan eller saken så fort koden syns. Kräver https.
async function liveScan() {
  const video = h('video', {playsinline: true, muted: true, autoplay: true});
  const hint = h('p', {role: 'status'}, 'Rikta kameran mot QR-koden');
  const overlay = h('div', {class: 'scanner'}, video, hint, h('button', {onclick: () => stopScan()}, 'Avbryt'));
  let stream = null, timer = 0, done = false;
  stopScan = () => {
    done = true; clearTimeout(timer); overlay.remove();
    stream?.getTracks().forEach(t => t.stop());
  };
  document.body.append(overlay);
  try {
    stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'environment', width: {ideal: 1280}}, audio: false});
    if (done) return stopScan();  // avbröts medan frågan om kameran visades
    video.muted = true; video.srcObject = stream; await video.play();
  } catch (x) {
    if (done) return;
    stopScan();
    throw new Error('Kunde inte starta kameran. Tillåt kamera för sidan i mobilens inställningar.');
  }
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', {willReadFrequently: true});
  (function tick() {
    if (done) return;
    if (video.videoWidth) {
      const k = Math.min(1, 900 / Math.max(video.videoWidth, video.videoHeight));
      canvas.width = Math.round(video.videoWidth * k); canvas.height = Math.round(video.videoHeight * k);
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const found = jsQR(ctx.getImageData(0, 0, canvas.width, canvas.height).data, canvas.width, canvas.height);
      if (found) {
        const target = labelTarget(found.data);
        if (target) { stopScan(); navigator.vibrate?.(60); location.hash = target; return; }
        hint.textContent = 'Det där är inte en Stowhaus-etikett.';
      }
    }
    timer = setTimeout(tick, 120);
  })();
}
addEventListener('hashchange', () => stopScan());
document.addEventListener('visibilitychange', () => { if (document.hidden) stopScan(); });

function scanButton() {
  const live = window.isSecureContext && navigator.mediaDevices?.getUserMedia;
  const file = h('input', {type: 'file', accept: 'image/*', capture: 'environment', hidden: true, onchange: run(async () => {
    const picked = file.files[0];
    file.value = '';
    if (picked) location.hash = await readQr(picked);
  })});
  return [file, h('button', {class: 'wide', onclick: run(async () => { if (live) await liveScan(); else file.click(); })}, ico('qr-code'), 'Skanna etikett'),
    !live && me.https_port ? h('p', {class: 'mut scanhint'}, 'Direktskanning kräver https. ',
      h('a', {href: `https://${location.hostname}:${me.https_port}/`}, 'Byt till den säkra adressen')) : null];
}

async function homeView() {
  const [boxes, types] = await Promise.all([api('/boxes'), api('/storage-unit-types')]);
  const list = h('div', {class: 'boxgrid'});
  const q = h('input', {type: 'search', placeholder: 'Sök sak, tagg, enhet eller plats…', oninput: draw});
  const cats = categoriesOf(boxes);
  let cat = '';
  const chips = h('div', {class: 'chips'});
  function drawChips() {
    chips.replaceChildren(...(cats.length ? ['', ...cats] : []).map(c => h('button', {
      type: 'button', class: 'chip', 'aria-pressed': String(c === cat), onclick: () => { cat = c; drawChips(); draw(); }}, c || 'Alla')));
  }
  drawChips();
  const used = typesInUse(boxes, types);
  let typeId = 0;
  const typeChips = h('div', {class: 'chips', role: 'group', 'aria-label': 'Enhetstyp'});
  function drawTypeChips() {
    typeChips.replaceChildren(...[{id: 0, name: 'Alla typer'}, ...used].map(t => h('button', {
      type: 'button', class: 'chip', 'aria-pressed': String(t.id === typeId), onclick: () => { typeId = t.id; drawTypeChips(); draw(); }},
      t.icon ? [unitIcon(t.icon), t.name] : t.name)));
  }
  drawTypeChips();
  function draw() {
    const s = q.value.trim().toLowerCase();
    const hits = unitsOfType(boxes, types, typeId).filter(b => !cat || b.category === cat).map(b => {
      const found = s ? b.items.filter(i => `${i.name} ${i.tags} ${i.note}`.toLowerCase().includes(s)).map(i => i.name) : [];
      const own = `${b.id} ${b.name} ${b.location} ${b.grp} ${b.season} ${b.category}`.toLowerCase().includes(s);
      return (!s || own || found.length) ? boxCard(b, found.length ? 'Innehåller: ' + found.join(', ') : b.count + (b.count === 1 ? ' sak' : ' saker'), types) : null;
    }).filter(Boolean);
    list.replaceChildren(...(hits.length ? hits : [emptyState('package', boxes.length ? 'Ingen träff.' : 'Inga enheter än. Skapa den första!')]));
  }
  draw();
  const [file, scan, hint] = scanButton();
  const shortcut = (href, icon, label) => h('a', {class: 'btn', href}, ico(icon), label);
  show(
    // på dator finns genvägarna redan i vänstermenyn och döljs (se app.css)
    h('nav', {class: 'shortcuts', 'aria-label': 'Genvägar'},
      shortcut('#/boxoverview', 'chart-column', 'Översikt'), shortcut('#/loans', 'handshake', 'Utlånat'), adult() && shortcut('#/receipts', 'receipt', 'Kvitton'), shortcut('#/packing', 'backpack', 'Packlistor'),
      adult() && [shortcut('#/clear', 'brush', 'Rensa ut'), shortcut('#/stale', 'clock', 'Bortglömda'), shortcut('#/move', 'truck', 'Flytt')]),
    filterbar(
      h('div', {class: 'toolbar'}, q, h('div', {class: 'actions'}, adult() && h('a', {class: 'btn primary', href: '#/new'}, ico('plus'), 'Ny enhet'), file, scan)), hint,
      cats.length ? chips : null, used.length ? typeChips : null),
    list);
}

function boxForm(b = {}, used = [], places = [], next = null, types = []) {
  const name = h('input', {required: true, maxlength: 80, value: b.name, placeholder: 'T.ex. Vinterkläder barn'});
  const NEW = '\u0000ny';
  const opt = (value, text = value) => h('option', {value, selected: value === (b.location || '')}, text);
  const list = b.location && !places.includes(b.location) ? [...places, b.location] : places;
  const loc = h('select', {onchange: run(async () => {
    if (loc.value !== NEW) return;
    const typed = (prompt('Namn på den nya platsen') || '').trim().slice(0, 80);
    loc.value = '';
    if (!typed) return;
    const {name} = await api('/lists/places', 'POST', {name: typed});
    if (![...loc.options].some(o => o.value === name)) loc.add(new Option(name, name), loc.options.length - 1);
    loc.value = name;
  })}, opt('', 'Välj plats…'), list.map(p => opt(p)), h('option', {value: NEW}, '+ Ny plats…'));
  const season = h('select', {}, ['', 'vinter', 'vår', 'sommar', 'höst'].map(s => h('option', {value: s, selected: s === (b.season || '')}, s || 'Ingen')));
  const current = b.id ? unitTypeOf(b, types).id : null;
  const unitType = h('select', {}, typeChoices(types, current).map(t => h('option', {value: t.id, selected: t.id === current}, t.name)));
  const grp = h('input', {maxlength: 60, value: b.grp, placeholder: 'Samma namn = enheterna hör ihop'});
  const category = h('input', {maxlength: 40, value: b.category, placeholder: 'Välj nedan eller skriv en egen'});
  const picks = h('div', {class: 'chips'}, used.map(c =>
    h('button', {type: 'button', class: 'chip', onclick: () => { category.value = c; }}, c)));
  const capacity = h('input', {type: 'number', min: 1, max: 100000, step: 1, inputmode: 'numeric', value: b.capacityMax,
    placeholder: 'Valfritt, antal saker'});
  let saving = false;
  return h('form', {class: 'card', onsubmit: run(async () => {
    const body = {name: name.value, location: loc.value, season: season.value, grp: grp.value, category: category.value,
      unit_type_id: +unitType.value || null, capacityMax: capacity.value ? +capacity.value : null};
    if (b.id) { await api('/boxes/' + b.id, 'PUT', body); route(); }
    else {
      if (saving) return;  // dubbeltryck ska inte ge två lådor
      saving = true;
      try {
        const {id} = await api('/boxes', 'POST', body);
        if (next && id !== next.id) alert(`Enheten fick nummer ${id}, inte ${next.id}. Någon annan hann före. Märk den med ${id}.`);
        location.hash = '#/box/' + id;
      } finally { saving = false; }
    }
  })},
    next && h('p', {class: 'boxnumber'}, 'Enheten får nummer ', h('b', {}, String(next.id))),
    next?.held.length ? h('p', {class: 'mut'}, `Nummer ${next.held.join(', ')} hålls av papperskorgen och blir ledigt när den töms.`) : null,
    h('label', {}, 'Namn'), name, h('label', {}, 'Enhetstyp'), unitType, h('label', {}, 'Kapacitet (max antal saker)'), capacity, h('label', {}, 'Kategori'), category, picks, h('label', {}, 'Plats'), loc, h('label', {}, 'Säsong'), season,
    h('label', {}, 'Hör ihop med (grupp)'), grp, h('button', {class: 'primary wide'}, b.id ? 'Spara' : next ? `Skapa enhet ${next.id}` : 'Skapa enhet'));
}

// Rader som användaren godkänner innan något sparas.
function reviewForm(boxId, photo, suggestions, note) {
  const rows = h('div', {});
  const addRow = (name = '', qty = 1) => {
    const row = h('div', {class: 'row card'},
      h('input', {class: 'grow', value: name, placeholder: 'Vad är det?', maxlength: 120}),
      h('input', {class: 'num', type: 'number', min: 1, max: 999, value: qty}),
      h('button', {type: 'button', class: 'small', 'aria-label': 'Ta bort raden', onclick: () => row.remove()}, ico('x', 'solo')));
    rows.append(row);
  };
  suggestions.forEach(s => addRow(s.name, s.qty));
  if (!suggestions.length) addRow();
  const common = h('input', {maxlength: 200, placeholder: 'Valfritt, t.ex. barn, stl 104'});
  show(h('h1', {}, `Enhet ${boxId}: vad lägger du i?`),
    photo && h('div', {class: 'photos'}, h('img', {src: '/photos/' + photo, alt: 'Fotot'})),
    note && h('p', {class: 'mut'}, note),
    rows, h('button', {onclick: () => addRow()}, ico('plus'), 'En rad till'), h('label', {}, 'Taggar för allt ovan'), common,
    h('button', {class: 'primary wide', onclick: run(async () => {
      const items = [...rows.children].map(r => {
        const [n, a] = r.querySelectorAll('input');
        return {name: n.value.trim(), qty: Math.max(1, parseInt(a.value) || 1), tags: common.value};
      }).filter(i => i.name);
      await api(`/boxes/${boxId}/items`, 'POST', {items, photo});
      route();
    })}, 'Spara i enheten'));
}

// Formuläret för att låna ut en sak eller ett inventarium (target = {item_id} eller {asset_id}).
function lendForm(target, done) {
  const borrower = h('input', {required: true, maxlength: 80, placeholder: 'T.ex. Kalle'});
  const due = h('input', {type: 'date'});
  return h('form', {onsubmit: run(async () => {
    await api('/loans', 'POST', {...target, borrower: borrower.value, due: due.value});
    done();
  })}, h('label', {}, 'Vem lånar?'), borrower, h('label', {}, 'Ska tillbaka (valfritt)'), due, h('button', {class: 'wide'}, ico('handshake'), 'Låna ut'));
}

const loanText = l => `Utlånad till ${l.borrower} sedan ${l.lent}${l.due ? ', tillbaka ' + l.due : ''}`;

async function loansView() {
  const {out, back} = await api('/loans');
  const what = h('input', {required: true, maxlength: 120, placeholder: 'T.ex. Stegen'});
  const borrower = h('input', {required: true, maxlength: 80, placeholder: 'T.ex. Grannen'});
  const due = h('input', {type: 'date'});
  const name = l => l.href ? h('a', {href: l.href}, h('b', {}, l.what)) : h('b', {}, l.what);
  const remove = l => h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
    if (confirm(`Ta bort lånet ${l.what}?`)) { await api('/loans/' + l.id, 'DELETE'); await loansView(); }
  })}, 'Ta bort');
  show(h('h1', {}, 'Utlånat'),
    out.length ? out.map(l => h('div', {class: 'card'}, name(l),
      h('div', {class: 'mut'}, loanText(l)), l.due && l.due < today() ? h('div', {class: 'states'}, h('span', {class: 'tag danger'}, 'försenad')) : null,
      adult() && h('div', {class: 'row'},
        h('button', {type: 'button', class: 'primary grow', onclick: run(async () => { await api(`/loans/${l.id}/return`, 'POST'); await loansView(); })}, 'Återlämnad'),
        remove(l)))) : emptyState('handshake', 'Inget är utlånat just nu.'),
    adult() && [h('details', {}, h('summary', {}, 'Låna ut något annat'), h('form', {class: 'card', onsubmit: run(async () => {
      await api('/loans', 'POST', {what: what.value, borrower: borrower.value, due: due.value});
      await loansView();
    })}, h('label', {}, 'Vad?'), what, h('label', {}, 'Vem lånar?'), borrower, h('label', {}, 'Ska tillbaka (valfritt)'), due,
      h('button', {class: 'primary wide'}, ico('handshake'), 'Låna ut'))),
    h('p', {class: 'mut'}, 'Saker i enheter och inventarier lånar du ut från deras egna sidor.')],
    back.length ? h('details', {}, h('summary', {}, `Återlämnat (${back.length})`), back.map(l => h('div', {class: 'card'}, name(l),
      h('div', {class: 'mut'}, `${l.borrower} · ${l.lent} till ${l.returned}`), adult() && remove(l)))) : null);
}

const FATES = [['skänkes', 'Skänkes', 'gift'], ['säljes', 'Säljes', 'coins'], ['slängs', 'Slängs', 'trash-2']];

// Tre knappar. Tryck på den valda igen för att ta bort märkningen.
const fateButtons = (kind, id, current) => h('div', {class: 'chips'}, FATES.map(([value, label, icon]) => h('button', {
  type: 'button', class: 'chip', 'aria-pressed': String(current === value),
  onclick: run(async () => { await api('/fate', 'POST', {kind, id, fate: current === value ? '' : value}); route(); })}, ico(icon), label)));

async function clearView() {
  const all = await api('/fates');
  const gone = x => h('button', {type: 'button', class: 'primary grow', onclick: run(async () => {
    if (confirm(`Är ${x.name} borta? Den läggs i papperskorgen.`)) { await api(`/${x.kind}s/${x.id}`, 'DELETE'); await clearView(); }
  })}, 'Borta nu');
  show(h('h1', {}, 'Rensa ut'),
    all.length ? FATES.map(([value, label, icon]) => {
      const list = all.filter(x => x.fate === value);
      const worthSum = list.reduce((s, x) => s + (x.value ?? 0), 0);
      return list.length ? [h('h2', {}, ico(icon), `${label} (${list.length})`),
        value === 'säljes' && worthSum ? h('p', {class: 'mut'}, 'Inventarierna här är värderade till ' + kr(worthSum) + '.') : null,
        list.map(x => h('div', {class: 'card'}, h('a', {href: x.href}, h('b', {}, x.name)), h('div', {class: 'mut'}, x.where),
          h('div', {class: 'row'}, gone(x), h('button', {type: 'button', class: 'small', onclick: run(async () => {
            await api('/fate', 'POST', {kind: x.kind, id: x.id, fate: ''}); await clearView();
          })}, 'Behåll'))))] : null;
    }) : emptyState('brush', 'Inget är märkt. Märk saker från enheten (…) eller från ett inventariums sida.'));
}

const olderThan = (box, days) => Date.now() / 1000 - box.touched > days * 86400;
let staleDays = 365;

async function staleView() {
  const [found, types] = await Promise.all([api('/boxes'), api('/storage-unit-types')]);
  const boxes = found.sort((a, b) => a.touched - b.touched);
  const list = h('div', {});
  const pick = h('select', {'aria-label': 'Hur länge', onchange: () => { staleDays = +pick.value; draw(); }},
    [[365, 'Inte rörda på ett år'], [730, 'Inte rörda på två år'], [182, 'Inte rörda på ett halvår'], [0, 'Alla enheter, äldst först']]
      .map(([v, t]) => h('option', {value: v, selected: v === staleDays}, t)));
  function draw() {
    const hits = boxes.filter(b => !staleDays || olderThan(b, staleDays));
    list.replaceChildren(...(hits.length ? hits.map(b => h('div', {class: 'card'},
      h('a', {href: '#/box/' + b.id}, h('b', {}, `${b.id}. ${b.name}`)),
      h('div', {class: 'states'}, unitChip(b, types), placeTag(b.location)), h('div', {class: 'mut'}, `senast ${when(b.touched)}`),
      h('button', {type: 'button', class: 'wide', onclick: run(async () => { await api(`/boxes/${b.id}/checked`, 'POST'); await staleView(); })}, ico('check'), 'Jag har gått igenom den')))
      : [emptyState('clock', boxes.length ? 'Ingen enhet har legat så länge.' : 'Inga enheter än.')]));
  }
  draw();
  show(h('h1', {}, 'Bortglömda enheter'), h('p', {class: 'mut'}, 'Räknas från senaste gången något ändrades i enheten.'), filterbar(pick), list);
}

let openPhoto = null;

// Redigering av en av lådans bilder: vrida, anteckna, koppla till saker, göra en ny sak eller ta bort.
function photoEditor(boxId, photo, things) {
  const path = `/boxes/${boxId}/photos/${photo.file}`;
  const note = h('textarea', {maxlength: 1000, rows: 2}, photo.note);
  const ticks = things.map(i => [i.id, h('input', {type: 'checkbox', class: 'tick', checked: photo.items.includes(i.id)})]);
  const name = h('input', {class: 'grow', required: true, maxlength: 120, placeholder: 'Vad är det?'});
  const save = () => api(path, 'PUT', {note: note.value, item_ids: ticks.filter(([, t]) => t.checked).map(([id]) => id)});
  return h('div', {class: 'card'},
    h('div', {class: 'photos'}, h('img', {src: '/photos/' + photo.file, alt: photo.note || 'Fotot'})),
    h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      await save();  // det som redan är ifyllt ska inte försvinna när sidan ritas om
      openPhoto = (await api(path + '/rotate', 'POST')).photo;
      route();
    })}, ico('rotate-cw'), 'Vrid'),
    h('label', {}, 'Anteckning'), note,
    things.length ? [h('label', {}, 'Visar de här sakerna'), things.map((i, n) => h('label', {class: 'row'}, ticks[n][1], h('span', {class: 'grow'}, i.name)))] : null,
    h('button', {type: 'button', class: 'primary wide', onclick: run(async () => { await save(); route(); })}, 'Spara'),
    h('label', {}, 'Ny sak från bilden'),
    h('form', {class: 'row', onsubmit: run(async () => {
      await save();
      await api(`/boxes/${boxId}/items`, 'POST', {items: [{name: name.value.trim()}], photo: photo.file});
      route();
    })}, name, h('button', {}, 'Skapa')),
    h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      if (confirm('Ta bort fotot för gott? Det går inte att ångra.')) { await api(path, 'DELETE'); route(); }
    })}, 'Ta bort fotot'));
}

async function boxView(id) {
  const [b, all, places, {out: lent}] = await Promise.all([api('/boxes/' + id), api('/boxes'), api('/lists/places'), api('/loans')]);
  const moving = adult() && (await api('/move')).active;
  const [cats, types] = await Promise.all([api('/lists/categories'), api('/storage-unit-types')]);
  const file = h('input', {type: 'file', accept: 'image/*', capture: 'environment', hidden: true, onchange: run(async () => {
    if (!file.files[0]) return;
    const fd = new FormData(); fd.append('file', file.files[0]);
    show(h('p', {}, me.ai === 'none' ? 'Laddar upp…' : 'AI:n tittar på bilden…'));
    try {
      const r = await api(`/boxes/${id}/photo`, 'POST', fd);
      reviewForm(id, r.photo, r.suggestions, r.error || (me.ai === 'none' ? 'AI är avstängd. Skriv in sakerna.' : 'Kontrollera förslaget, AI:n kan gissa fel.'));
    } catch (x) { route(); throw x; }
  })});
  const items = b.items.map(i => {
    const loan = lent.find(l => l.item_id === i.id);
    const name = h('input', {value: i.name, maxlength: 120, required: true});
    const qty = h('input', {class: 'num', type: 'number', min: 1, max: 999, value: i.qty});
    const tags = h('input', {value: i.tags, maxlength: 200, placeholder: 'T.ex. barn, stl 104, skänkes'});
    const note = h('textarea', {maxlength: 1000, rows: 2}, i.note);
    const value = h('input', {inputmode: 'decimal', value: i.value == null ? '' : String(i.value).replace('.', ','), placeholder: 'Valfritt'});
    const receipt = h('input', {type: 'file', accept: 'image/*,application/pdf', hidden: true, onchange: run(async () => {
      if (!receipt.files[0]) return;
      const fd = new FormData(); fd.append('file', receipt.files[0]);
      await api(`/items/${i.id}/receipts`, 'POST', fd);
      route();
    })});
    // utan capture, så att telefonen låter en välja mellan kameran och bildbiblioteket
    const picture = h('input', {type: 'file', accept: 'image/*', hidden: true, onchange: run(async () => {
      if (!picture.files[0]) return;
      const fd = new FormData(); fd.append('file', picture.files[0]);
      await api(`/items/${i.id}/photo`, 'POST', fd);
      route();
    })});
    const extra = h('div', {class: 'extra', hidden: true},
      h('form', {onsubmit: run(async () => {
        await api('/items/' + i.id, 'PUT', {name: name.value, qty: parseInt(qty.value) || 1, tags: tags.value, note: note.value, value: amount(value)});
        route();
      })}, h('div', {class: 'row'}, h('div', {class: 'grow'}, name), qty),
        h('label', {}, 'Taggar (separera med komma)'), tags, h('label', {}, 'Värde totalt, inte per styck (kr)'), value,
        h('label', {}, 'Anteckning'), note,
        h('button', {class: 'primary wide'}, 'Spara')),
      h('label', {}, 'Rensa ut'), fateButtons('item', i.id, i.fate),
      loan ? null : lendForm({item_id: i.id}, route),
      h('label', {}, 'Kvitton och garantier'),
      i.receipts.map(r => h('div', {class: 'row'},
        h('a', {class: 'grow name', href: '/docs/' + r.file, target: '_blank'}, ico('receipt'), r.name),
        h('button', {class: 'small danger', onclick: run(async () => { if (confirm(`Ta bort kvittot ${r.name}?`)) { await api('/receipts/' + r.file, 'DELETE'); route(); } })}, 'Ta bort'))),
      receipt, h('button', {class: 'wide', onclick: () => receipt.click()}, ico('plus'), 'Lägg till kvitto (bild eller PDF)'),
      h('label', {}, 'Bilder'),
      i.photos.length ? h('div', {class: 'gallery'}, i.photos.map((p, n) => h('div', {class: 'tile'},
        h('a', {href: '/photos/' + p, target: '_blank'}, h('img', {src: '/photos/thumb_' + p, alt: `Bild ${n + 1} av ${i.name}`, loading: 'lazy'})),
        h('button', {type: 'button', class: 'del', title: 'Koppla loss bilden', 'aria-label': `Koppla loss bild ${n + 1}`,
          onclick: run(async () => { await api(`/items/${i.id}/photos/${p}`, 'DELETE'); route(); })}, ico('x', 'solo')),
        h('button', {type: 'button', class: 'erase', 'aria-label': `Ta bort bild ${n + 1}`, onclick: run(async () => {
          const shared = b.photos.find(x => x.file === p)?.items.length > 1;
          if (!confirm(shared ? `Ta bort bilden från ${i.name}? Den används av fler saker och finns kvar för dem.`
              : `Ta bort bilden från ${i.name}? Saken ligger kvar i enheten.`)) return;
          await api(`/items/${i.id}/photos/${p}?delete_file=true`, 'DELETE'); route();
        })}, 'Ta bort bild')))) : null,
      picture, h('button', {type: 'button', class: 'wide', onclick: () => picture.click()}, ico('camera'), 'Fota eller välj bild'),
      h('div', {class: 'row'},
        h('select', {class: 'grow', onchange: run(async e => { await api(`/items/${i.id}/move`, 'POST', {box_id: +e.target.value}); route(); })},
          h('option', {value: id}, 'Flytta till…'), all.filter(o => o.id !== b.id).map(o => h('option', {value: o.id}, `${o.id}. ${o.name}`))),
        h('button', {class: 'small danger', onclick: run(async () => { if (confirm(`Ta bort ${i.name} ur listan?`)) { await api('/items/' + i.id, 'DELETE'); route(); } })}, 'Ta bort sak')));
    const more = adult() && h('button', {class: 'small', 'aria-label': 'Mer för ' + i.name, 'aria-expanded': 'false', onclick: () => {
      extra.hidden = !extra.hidden; more.setAttribute('aria-expanded', String(!extra.hidden));
    }}, ico('ellipsis', 'solo'));
    return h('div', {class: i.out ? 'thing out' : 'thing'},
      h('div', {class: 'row'},
        i.photos.length ? h('a', {href: '/photos/' + i.photos[0], target: '_blank'}, h('img', {class: 'mini', src: '/photos/thumb_' + i.photos[0], alt: ''}))
          : h('div', {class: 'mini none', 'aria-hidden': 'true'}, ico('camera', 'solo')),
        i.photos.length > 1 ? h('span', {class: 'sub'}, '+' + (i.photos.length - 1)) : null,
        h('div', {class: 'grow'}, h('span', {class: 'name'}, `${i.qty} × ${i.name}`), i.receipts.length ? ico('receipt', 'after') : null,
          i.fate ? h('a', {href: '#/clear'}, h('span', {class: 'tag warn'}, i.fate)) : null,
          loan ? h('div', {class: 'sub'}, h('a', {href: '#/loans'}, ico('handshake'), loanText(loan))) : null,
          (i.tags || i.note) ? h('div', {class: 'sub'}, i.tags ? i.tags.split(', ').map(t => h('span', {class: 'tag'}, t)) : null, i.note) : null),
        h('button', {class: 'small', onclick: run(async () => { await api(`/items/${i.id}/out`, 'POST', {out: !i.out}); route(); })}, i.out ? 'Lägg tillbaka' : 'Ta ut'),
        more),
      adult() ? extra : null);
  });
  const editor = h('div', {});
  const reopen = b.photos.find(p => p.file === openPhoto);  // efter vridning, så att redigeringen ligger kvar
  openPhoto = null;
  if (reopen) editor.append(photoEditor(id, reopen, b.items));
  const packed = b.items.length ? Math.min(...b.items.map(i => i.created)) : null;
  show(
    h('h1', {}, `Enhet ${b.id}: ${b.name}`),
    h('div', {class: 'mut'}, b.location || 'Ingen plats angiven', packed && ' · packad ' + when(packed)),
    h('div', {class: 'states'}, unitChip(b, types), b.category ? h('span', {class: 'tag cat'}, b.category) : null, b.season && h('span', {class: 'tag'}, b.season), stateTags(all.find(o => o.id === id) || b)),
    fillBar(b),
    moving ? h('div', {class: 'card'}, h('b', {}, ico('truck'), 'Flytt'), moveControls(b, places, route)) : null,
    h('div', {class: 'boxactions'},
      h('button', {onclick: run(async () => { await api(`/boxes/${id}/out`, 'POST', {out: !b.out}); route(); })}, b.out ? 'Ställ tillbaka enheten' : 'Ta fram enheten'),
      adult() ? [h('button', {onclick: run(async () => { await api(`/boxes/${id}/full`, 'POST', {full: !b.markedFull}); route(); })},
        b.markedFull ? 'Inte full längre' : 'Markera som full'), file, h('button', {class: 'primary', onclick: () => file.click()}, ico('camera'), 'Fota och lägg i'),
        h('button', {onclick: () => voiceView(id)}, ico('mic'), 'Säg vad du lägger i'),
        h('button', {onclick: () => reviewForm(id, null, [], null)}, 'Lägg till utan foto')] : null),
    b.photos.length ? [h('h2', {}, `Bilder (${b.photos.length})`), h('div', {class: 'gallery'}, b.photos.map((p, n) => h('div', {class: 'tile'},
      h('a', {href: '/photos/' + p.file, target: '_blank'}, h('img', {src: '/photos/thumb_' + p.file, alt: p.note || `Foto ${n + 1} av innehållet`, loading: 'lazy'})),
      p.items.length ? null : h('span', {class: 'tag warn loose'}, 'okopplad'),
      adult() && h('button', {type: 'button', class: 'edit', title: 'Redigera fotot', 'aria-label': `Redigera foto ${n + 1}`,
        onclick: () => editor.replaceChildren(photoEditor(id, p, b.items))}, ico('pencil', 'solo'))))), editor] : null,
    h('h2', {}, `Innehåll (${items.length})`), items.length ? h('div', {class: 'card list'}, items) : emptyState('package-open', 'Tom enhet.'),
    b.linked.length ? [h('h2', {}, 'Hör ihop med: ' + b.grp), b.linked.map(o => boxCard(all.find(x => x.id === o.id) || o, null, types))] : null,
    h('h2', {}, 'QR-kod'), h('div', {class: 'card', style: 'text-align:center'}, h('img', {src: `/api/boxes/${id}/qr.svg`, width: 180, alt: 'QR-kod för enheten'}), h('br'), h('a', {href: '#/labels/' + id}, 'Skriv ut etikett')),
    h('details', {}, h('summary', {}, 'Historik'), b.events.map(e => h('div', {class: 'card'}, e.what, h('div', {class: 'mut'}, `${e.who} · ${when(e.at)}`)))),
    b.docs.length ? [h('h2', {}, 'Enhetens kvitton och dokument'), h('div', {class: 'card list'}, b.docs.map(d => h('div', {class: 'thing'},
      h('a', {class: 'name', href: '/docs/' + d.file, target: '_blank'}, `${d.kind}: ${d.name}`))))] : null,
    adult() && h('details', {}, h('summary', {}, 'Ändra enheten'), boxForm(b, cats, places, null, types),
      h('button', {class: 'danger wide', onclick: run(async () => { if (confirm(`Lägga enhet ${id} med innehåll och foton i papperskorgen?`)) { await api('/boxes/' + id, 'DELETE'); location.hash = '#/boxes'; } })}, 'Ta bort enheten')));
}

function listEditor(kind, title, items, placeholder) {
  const places = kind === 'places';
  const depth = i => places ? i.split(' / ').length - 1 : 0;
  const name = h('input', {required: true, maxlength: 80, placeholder});
  return h('details', {class: 'card'}, h('summary', {}, `${title} (${items.length})`),
    h('form', {class: 'row', onsubmit: run(async () => { await api('/lists/' + kind, 'POST', {name: name.value}); await settingsView(kind); })},
      h('div', {class: 'grow'}, name), h('button', {class: 'primary'}, 'Lägg till')),
    items.map(i => h('div', {class: 'row item', style: `padding-left:${depth(i) * 18}px`},
      h('span', {class: 'grow'}, places ? i.split(' / ').at(-1) : i),
      places ? h('button', {type: 'button', class: 'small', 'aria-label': 'Lägg till under ' + i, onclick: run(async () => {
        const typed = (prompt(`Ny plats under ${i} (t.ex. Hylla 2)`) || '').trim().slice(0, 40);
        if (typed) { await api('/lists/places', 'POST', {name: typed, parent: i}); await settingsView(kind); }
      })}, ico('plus'), 'Under') : null,
      h('button', {type: 'button', class: 'small', 'aria-label': 'Byt namn på ' + i, onclick: run(async () => {
        const old = places ? i.split(' / ').at(-1) : i;
        const typed = (prompt(`Nytt namn på ${i}`, old) || '').trim().slice(0, places ? 80 : 40);
        if (typed && typed !== old) { await api('/lists/' + kind, 'PUT', {name: i, new: typed}); await settingsView(kind); }
      })}, 'Byt namn'),
      h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
        if (confirm(`Ta bort ${i}?`)) { await api(`/lists/${kind}?name=${encodeURIComponent(i)}`, 'DELETE'); await settingsView(kind); }
      })}, 'Ta bort'))));
}

const restored = r => { alert(`Klart: ${r.boxes} lådor, ${r.items} saker i lådorna, ${r.assets} inventarier.`); location.hash = '#/'; };

function autoBackupCard({files, error}) {
  const size = n => n < 1e6 ? Math.max(1, Math.round(n / 1e3)) + ' kB' : (n / 1e6).toLocaleString('sv-SE', {maximumFractionDigits: 1}) + ' MB';
  return h('div', {class: 'card'}, h('h2', {}, 'Automatisk backup'),
    h('p', {class: 'mut'}, 'Görs varje natt. De sju senaste nätterna sparas på servern.'),
    error ? h('p', {class: 'err'}, 'Senaste försöket misslyckades: ' + error) : null,
    files.length ? files.map(f => h('div', {class: 'row item'},
      h('a', {class: 'grow', href: '/api/backups/' + f.name, download: ''}, `${when(f.at)}${f.manual ? ' (för hand)' : ''}`, h('div', {class: 'mut'}, size(f.size))),
      h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
        if (!confirm(`Återställa till ${when(f.at)}? Allt som lagts in eller ändrats sedan dess försvinner.`)) return;
        restored(await api(`/backups/${f.name}/restore`, 'POST'));
      })}, 'Återställ'))) : emptyState('archive', 'Ingen backup än.'),
    h('button', {type: 'button', class: 'wide', onclick: run(async e => {
      e.target.disabled = true;
      try { await api('/backups', 'POST'); await settingsView(); } finally { e.target.disabled = false; }
    })}, 'Spara en kopia nu'));
}

async function logout() {
  await api('/logout', 'POST');
  me = null; location.hash = '#/'; loginView();
}

function accountCard() {
  const old = h('input', {type: 'password', required: true, autocomplete: 'current-password'});
  const next = h('input', {type: 'password', required: true, minlength: 8, autocomplete: 'new-password'});
  return h('div', {class: 'card'}, h('h2', {}, 'Mitt konto'), h('p', {class: 'mut'}, `${me.name} · ${ROLES.find(r => r[0] === me.role)[1]}`),
    h('details', {}, h('summary', {}, 'Byt lösenord'), h('form', {onsubmit: run(async () => {
      await api('/password', 'POST', {old: old.value, new: next.value});
      old.value = next.value = '';
      alert('Lösenordet är bytt. Andra enheter har loggats ut.');
    })}, h('label', {}, 'Nuvarande lösenord'), old, h('label', {}, 'Nytt lösenord (minst 8 tecken)'), next, h('button', {class: 'primary wide'}, 'Byt'))),
    h('button', {type: 'button', class: 'wide', onclick: run(logout)}, 'Logga ut'));
}

const roleSelect = (value, attrs = {}) => h('select', attrs, ROLES.map(([v, t]) => h('option', {value: v, selected: v === value}, t)));

function usersCard(list) {
  const name = h('input', {required: true, maxlength: 30, autocomplete: 'off'});
  const pw = h('input', {type: 'password', required: true, minlength: 8, autocomplete: 'new-password'});
  const role = roleSelect('adult');
  return h('div', {class: 'card'}, h('h2', {}, 'Konton'),
    h('p', {class: 'mut'}, 'Vuxna får hantera allt innehåll. Barn får titta, söka, skanna och ta ut eller lägga tillbaka.'),
    list.map(u => u.id === me.id ? h('div', {class: 'row item'}, h('span', {class: 'grow'}, `${u.name} (du)`)) : h('div', {class: 'row item userrow'},
      h('span', {class: 'grow'}, u.name),
      roleSelect(u.role, {'aria-label': 'Roll för ' + u.name, onchange: run(async e => { await api('/users/' + u.id, 'PUT', {role: e.target.value}); await settingsView(); })}),
      h('button', {type: 'button', class: 'small', onclick: run(async () => {
        const typed = prompt(`Nytt lösenord för ${u.name} (minst 8 tecken)`);
        if (typed === null) return;
        if (typed.length < 8) throw new Error('Lösenordet måste ha minst 8 tecken');
        await api('/users/' + u.id, 'PUT', {password: typed}); alert('Lösenordet är ändrat');
      })}, 'Lösenord'),
      h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
        if (confirm(`Ta bort kontot ${u.name}?`)) { await api('/users/' + u.id, 'DELETE'); await settingsView(); }
      })}, 'Ta bort'))),
    h('details', {}, h('summary', {}, 'Nytt konto'), h('form', {onsubmit: run(async () => {
      await api('/users', 'POST', {name: name.value, password: pw.value, role: role.value});
      await settingsView();
    })}, h('label', {}, 'Namn'), name, h('label', {}, 'Lösenord (minst 8 tecken)'), pw, h('label', {}, 'Roll'), role,
      h('button', {class: 'primary wide'}, 'Skapa konto'))));
}

function csvCard() {
  const link = (what, label) => h('a', {class: 'btn wide', href: `/api/export/${what}.csv`, download: ''}, ico('download'), label);
  const load = (what, label) => {
    const file = h('input', {type: 'file', accept: '.csv,text/csv', hidden: true, onchange: run(async () => {
      const picked = file.files[0];
      file.value = '';
      if (!picked) return;
      const send = dry => { const fd = new FormData(); fd.append('file', picked); return api(`/import/${what}?dry=${dry}`, 'POST', fd); };
      const found = await send(true);
      if (found.error_count) throw new Error(`Inget lästes in. Rätta ${found.error_count} fel:\n` + found.errors.join('\n'));
      const summary = `${found.added} nya saker${found.boxes ? `, ${found.boxes} nya lådor` : ''}. ${found.skipped} finns redan och hoppas över.`;
      if (!found.added && !found.boxes) { alert('Inget nytt att läsa in. ' + summary); return; }
      if (!confirm('Läsa in? ' + summary)) return;
      await send(false);
      alert('Klart: ' + summary);
    })});
    return [file, h('button', {type: 'button', class: 'wide', onclick: () => file.click()}, ico('upload'), label)];
  };
  return h('div', {class: 'card'}, h('h2', {}, 'Excel (CSV)'),
    link('inventarier', 'Inventarier'), link('lador', 'Lådor och innehåll'), link('forbrukning', 'Förbrukningsvaror'),
    h('p', {class: 'mut'}, 'Vill ni läsa in: ladda ner först, fyll på med nya rader under samma rubriker och spara som CSV. Befintliga saker ändras inte.'),
    load('inventarier', 'Läs in inventarier'), load('lador', 'Läs in lådinnehåll'));
}

async function settingsView(open) {
  if (!adult()) { show(h('h1', {}, 'Inställningar'), accountCard()); return; }
  const [places, cats, types] = await Promise.all([api('/lists/places'), api('/lists/categories'), api('/storage-unit-types')]);
  const editors = [listEditor('places', 'Platser', places, 'T.ex. Vinden'), listEditor('categories', 'Kategorier', cats, 'T.ex. Camping'),
    unitTypesCard(types, open === 'unittypes')];
  if (open === 'places') editors[0].open = true;
  if (open === 'categories') editors[1].open = true;
  const trashLink = h('a', {class: 'btn wide', href: '#/trash'}, ico('trash-2'), 'Papperskorgen');
  if (!admin()) { show(h('h1', {}, 'Inställningar'), accountCard(), trashLink, editors, csvCard()); return; }
  const [s, saved, people] = await Promise.all([api('/settings'), api('/backups'), api('/users')]);
  const f = {};
  const field = (key, label, attrs = {}) => {
    const secret = key.endsWith('_key') || key === 'ha_token';
    f[key] = h('input', {type: secret ? 'password' : 'text', autocomplete: secret ? 'new-password' : 'off', value: secret ? '' : s[key],
      placeholder: secret && s[key] ? 'Sparad (lämna tomt för att behålla)' : '', ...attrs});
    return [h('label', {}, label), f[key]];
  };
  const groups = {
    anthropic: h('div', {}, field('anthropic_key', 'API-nyckel'), field('anthropic_model', 'Modell')),
    openai: h('div', {}, field('openai_key', 'API-nyckel'), field('openai_model', 'Modell (måste kunna läsa bilder)'), field('openai_url', 'Adress till tjänsten')),
    ollama: h('div', {}, field('ollama_url', 'Adress till Ollama'), field('ollama_model', 'Modell')),
  };
  const toggle = () => Object.entries(groups).forEach(([k, el]) => el.hidden = k !== provider.value);
  const provider = h('select', {onchange: toggle}, [['none', 'Ingen (skriv in själv)'], ['anthropic', 'Claude (Anthropic)'], ['openai', 'OpenAI eller kompatibel'], ['ollama', 'Ollama (lokalt)']]
    .map(([v, t]) => h('option', {value: v, selected: v === s.provider}, t)));
  const status = h('p', {class: 'mut', role: 'status'});
  const baseField = field('base_url', 'Adress i QR-koderna', {placeholder: 'http://192.168.1.10:8088'});
  const limitField = field('ask_limit', 'Fråga AI: högst antal per person och timme', {type: 'number', min: 0, max: 9999, placeholder: '15'});
  const notifyField = field('notify_url', 'Webhook-adress (tomt = avstängt)', {placeholder: 'http://homeassistant.local:8123/api/webhook/…'});
  const notifyStatus = h('p', {class: s.notify_error ? 'err' : 'mut', role: 'status'}, s.notify_error || '');
  const haFields = [field('ha_url', 'Adress', {placeholder: 'http://homeassistant.local:8123'}), field('ha_token', 'Långlivad åtkomstnyckel')];
  const haStatus = h('p', {class: 'mut', role: 'status'});
  const save = async () => {
    const body = {provider: provider.value};
    for (const [k, el] of Object.entries(f)) body[k] = el.value;
    await api('/settings', 'PUT', body);
  };
  const form = h('form', {class: 'card', onsubmit: run(async () => { await save(); await settingsView(); alert('Sparat'); })},
    h('h2', {}, 'AI för bildigenkänning'), h('label', {}, 'Tjänst'), provider, Object.values(groups), limitField,
    h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      status.textContent = 'Sparar och testar…';
      try { await save(); await api('/settings/test', 'POST'); status.replaceChildren(ico('circle-check'), 'AI:n svarar.'); }
      catch (x) { status.replaceChildren(ico('circle-x'), x.message); }
    })}, 'Spara och testa AI'), status,
    h('h2', {}, 'Notiser till mobilen'), notifyField,
    h('p', {class: 'mut'}, 'En gång om dagen efter kl 08 skickas förfallet underhåll, lån som ska tillbaka, garantier som går ut och backupfel.'),
    h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      notifyStatus.className = 'mut'; notifyStatus.textContent = 'Sparar och skickar…';
      try { await save(); await api('/settings/notify-test', 'POST'); notifyStatus.replaceChildren(ico('circle-check'), 'Skickat. Kom notisen fram i telefonen?'); }
      catch (x) { notifyStatus.replaceChildren(ico('circle-x'), x.message); }
    })}, 'Spara och skicka testnotis'), notifyStatus,
    h('h2', {}, 'Home Assistant'), haFields,
    h('p', {class: 'mut'}, 'Nyckeln skapar du i Home Assistant under din profil → Säkerhet. Stowhaus läser bara, den styr ingenting.'),
    h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      haStatus.textContent = 'Sparar och hämtar…';
      try { await save(); const r = await api('/smart/sync', 'POST'); haStatus.replaceChildren(ico('circle-check'), `Hämtade ${r.count} enheter. Se fliken Smart hem.`); f.ha_token.value = ''; }
      catch (x) { haStatus.replaceChildren(ico('circle-x'), x.message); }
    })}, 'Spara och hämta enheter'), haStatus,
    h('h2', {}, 'QR-koder'), baseField, h('p', {class: 'mut'}, 'Ändrar du adressen måste etiketterna skrivas ut igen.'),
    h('button', {class: 'primary wide'}, 'Spara'));
  toggle();
  const file = h('input', {type: 'file', accept: '.zip', hidden: true, onchange: run(async () => {
    const picked = file.files[0];
    file.value = '';
    if (!picked || !confirm('Återställa från ' + picked.name + '? ALLA lådor, saker, inventarier och bilder i den här installationen ersätts.')) return;
    const fd = new FormData(); fd.append('file', picked);
    restored(await api('/backup', 'POST', fd));
  })});
  const backupCard = h('div', {class: 'card'}, h('h2', {}, 'Säkerhetskopia'),
    h('p', {class: 'mut'}, 'Lådor, inventarier, bilder, dokument, historik och inställningar. Konton, API-nycklar och QR-adressen följer inte med.'),
    h('a', {class: 'btn wide', href: '/api/backup', download: ''}, 'Ladda ner backup'),
    file, h('button', {class: 'wide danger', onclick: () => file.click()}, 'Återställ från backup'));
  show(h('h1', {}, 'Inställningar'), accountCard(), usersCard(people), trashLink, editors, form, csvCard(), autoBackupCard(saved), backupCard);
}

async function trashView() {
  const entries = await api('/trash');
  show(backLink('#/settings', 'Inställningar'), h('h1', {}, 'Papperskorgen'),
    h('p', {class: 'mut'}, 'Det borttagna sparas i 30 dagar.'),
    entries.length ? entries.map(e => h('div', {class: 'card'},
      h('b', {}, e.label), h('div', {class: 'mut'}, `${e.kind} · ${e.who} · ${when(e.at)} · ${e.days_left} dagar kvar`),
      h('div', {class: 'row'},
        h('button', {type: 'button', class: 'primary grow', onclick: run(async () => { await api(`/trash/${e.id}/restore`, 'POST'); await trashView(); })}, 'Återställ'),
        h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
          if (confirm(`Ta bort ${e.label} för gott? Det går inte att ångra här.`)) { await api('/trash/' + e.id, 'DELETE'); await trashView(); }
        })}, 'Ta bort för gott')))) : emptyState('trash-2', 'Tom.'));
}

async function seasonView() {
  const [boxes, types] = await Promise.all([api('/boxes'), api('/storage-unit-types')]);
  const pick = h('select', {onchange: draw}, ['vinter', 'vår', 'sommar', 'höst'].map(s => h('option', {value: s}, s)));
  const m = new Date().getMonth();
  pick.value = m >= 2 && m <= 4 ? 'vår' : m >= 5 && m <= 7 ? 'sommar' : m >= 8 && m <= 10 ? 'höst' : 'vinter';
  const res = h('div', {});
  const section = (title, list, out, label) => [h('h2', {}, title), list.length ? list.map(b => h('div', {},
    boxCard(b, null, types), h('button', {class: 'small', onclick: run(async () => { await api(`/boxes/${b.id}/out`, 'POST', {out}); route(); })}, label)))
    : emptyState('check', 'Inget att göra.')];
  function draw() {
    const s = pick.value;
    res.replaceChildren(...[
      section('Ta fram', boxes.filter(b => b.season === s && !b.out), true, 'Markera framtagen'),
      section('Packa undan', boxes.filter(b => b.season && b.season !== s && b.out), false, 'Markera undanställd')].flat(2));
  }
  draw();
  show(h('h1', {}, 'Säsongsbyte'), filterbar(h('label', {}, 'Säsong som börjar'), pick), res);
}

async function labelsView(one) {
  const boxes = (await api('/boxes')).filter(b => !one || b.id === one);
  show(h('div', {class: 'noprint'}, h('h1', {}, 'Etiketter'), h('button', {class: 'primary wide', onclick: () => print()}, 'Skriv ut')),
    h('div', {class: 'labels'}, boxes.map(b => h('div', {class: 'label'}, h('b', {}, String(b.id)), h('img', {src: `/api/boxes/${b.id}/qr.svg`, alt: ''}), h('div', {}, b.name), b.dest ? h('strong', {}, '→ ' + b.dest) : null, b.category ? h('small', {}, b.category) : null))));
}

// Etiketter för inventarier. Tryck bort dem du inte vill skriva ut.
async function thingLabelsView(one) {
  const all = (await api('/assets')).assets;
  const assets = all.filter(a => !one || a.id === one);
  show(h('div', {class: 'noprint'}, backLink(one ? '#/thing/' + one : '#/inventory', 'Tillbaka'), h('h1', {}, 'Etiketter'),
      one ? null : h('p', {class: 'mut'}, 'Bocka ur dem du inte vill skriva ut.'),
      h('button', {class: 'primary wide', onclick: () => print()}, 'Skriv ut')),
    assets.length ? h('div', {class: 'labels'}, assets.map(a => {
      const label = h('div', {class: 'label'},
        one ? null : h('input', {type: 'checkbox', class: 'noprint', checked: true, 'aria-label': 'Skriv ut ' + a.name, onchange: e => label.classList.toggle('skip', !e.target.checked)}),
        h('strong', {}, a.name), h('img', {src: `/api/assets/${a.id}/qr.svg`, alt: 'QR-kod'}),
        h('small', {}, [a.place, a.model].filter(Boolean).join(' · ')));
      return label;
    })) : emptyState('tag', 'Inget att skriva ut än.'));
}

async function route() {
  stopDashboard();
  try {
    me = await api('/me');
    const [, page, arg] = location.hash.split('/');
    const found = PAGES[page];
    const tab = found ? found.tab : 'home';  // okänd adress visar översikten
    document.querySelectorAll('.tabs a').forEach(a => a.classList.toggle('on', a.id === 'tab-' + tab));
    document.body.classList.toggle('dashboard', tab === 'home');
    document.querySelectorAll('.boxonly').forEach(el => el.hidden = !['home', 'boxes', ''].includes(tab));
    drawMenu(page, tab);
    const locked = !adult() && found && lockedPage(found, arg);
    if (locked) show(h('p', {class: 'mut'}, 'Det här kan bara vuxna göra.'), h('a', {href: '#/'}, 'Till startsidan'));
    else await (found ? found.view(arg) : dashboardView());
    scrollTo(0, 0);
  } catch (x) { if (me) show(h('p', {class: 'err'}, x.message), h('a', {href: '#/'}, 'Till startsidan')); }
}
// ---------- sidorna ----------
registerPage('box', {tab: 'boxes', view: arg => boxView(+arg)});
registerPage('boxes', {menu: 'Översikt', icon: 'chart-column', tab: 'boxes', view: () => homeView()});
registerPage('new', {tab: 'boxes', adults: true,
  view: async () => show(h('h1', {}, 'Ny enhet'), boxForm({}, await api('/lists/categories'), await api('/lists/places'), await api('/boxes/next'),
    await api('/storage-unit-types')))});
registerPage('settings', {menu: 'Inställningar', tab: 'settings', view: () => settingsView()});
registerPage('trash', {menu: 'Papperskorgen', icon: 'trash-2', tab: 'settings', adults: true, view: () => trashView()});
registerPage('boxoverview', {menu: 'Översikt', icon: 'chart-column', tab: 'boxes', view: () => boxOverviewView()});
registerPage('stale', {menu: 'Bortglömda', icon: 'clock', tab: 'boxes', adults: true, view: () => staleView()});
registerPage('move', {menu: 'Flytta', icon: 'truck', tab: 'boxes', adults: true, view: () => moveView()});
registerPage('packing', {menu: 'Packlistor', icon: 'backpack', tab: 'boxes', view: arg => arg ? packListView(+arg) : packingView()});
registerPage('season', {menu: 'Säsong', icon: 'leaf', tab: 'boxes', view: () => seasonView()});
registerPage('labels', {menu: 'Etiketter', icon: 'tag', tab: 'boxes', view: arg => labelsView(+arg || null)});
registerPage('loans', {menu: 'Utlånat', icon: 'handshake', view: () => loansView()});
registerPage('clear', {menu: 'Rensa ut', icon: 'brush', adults: true, view: () => clearView()});
registerPage('smart', {tab: 'smart', view: () => smartView()});
registerPage('stock', {menu: 'Förbrukningsvaror', icon: 'spray-can', tab: 'inventory', view: () => stockView()});
registerPage('inventory', {tab: 'inventory', view: () => inventoryView()});
registerPage('thing', {tab: 'inventory', adults: arg => arg === 'new', view: arg => arg === 'new' ? newAssetView() : assetView(+arg)});
registerPage('report', {menu: 'Försäkringsrapport', icon: 'file-text', tab: 'inventory', view: () => reportView()});
registerPage('thinglabels', {menu: 'Etiketter', icon: 'tag', tab: 'inventory', view: arg => thingLabelsView(+arg || null)});

addEventListener('hashchange', route);
route();
