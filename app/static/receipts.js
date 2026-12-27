// Kvittovyn. Använder h(), api(), run(), show(), route(), kr(), amount() och today() från de andra filerna.
const DOC_KINDS = ['Kvitto', 'Garanti', 'Manual', 'Övrigt'];
const PROOF = d => d.kind === 'Kvitto' || d.kind === 'Garanti';
const unlinked = d => !d.target && !d.category;
const docDate = d => d.bought || new Date(d.created * 1000).toLocaleDateString('sv-SE');
const receiptFilter = {link: '', kind: 'proof', category: '', text: ''};  // minns valet medan appen är öppen
let openDocument = '';  // den som nyss lades till visas utfälld

registerPage('receipts', {tab: 'inventory', menu: '🧾 Kvitton', adults: true, view: arg => receiptsView(arg)});
registerSearch({type: 'Kvitton', key: 'receipts', load: () => adult() ? api('/documents') : Promise.resolve([]),
  find: (rows, has) => rows.filter(d => has(d.name, d.store, d.category, d.target?.label))
    .map(d => ['#/receipts', d.name, [d.kind, d.store, docDate(d)].filter(Boolean).join(' · ')])});

registerCard({adults: true, load: () => api('/documents'), draw: docs => {
  if (!docs) return null;
  const proofs = docs.filter(PROOF), loose = proofs.filter(unlinked).length;
  return [h('h2', {}, '🧾 Kvitton', h('small', {}, proofs.length ? `${proofs.length} st` : '')),
    loose ? h('p', {}, h('a', {href: '#/receipts/unlinked'}, h('span', {class: 'tag warn'}, `${loose} okopplade`), ' Koppla dem'))
      : h('p', {class: 'dim'}, proofs.length ? 'Alla är kopplade.' : 'Inga kvitton än.'),
    proofs.slice(0, 3).map(d => h('a', {class: 'feed', href: '#/receipts'}, h('span', {class: 'grow'}, h('b', {}, d.name),
      h('span', {class: 'dim'}, [docDate(d), d.target?.label || d.category || 'Okopplad'].join(' · '))))),
    h('p', {}, h('a', {href: '#/receipts'}, 'Alla kvitton'))];
}});

function chips(d) {
  const icon = {asset: '🪑', item: '📎', box: '📦', purchase: '🛒'};
  return h('div', {class: 'chips'},
    d.target ? h('a', {class: 'tag', href: d.target.href}, `${icon[d.target.type]} ${d.target.label}`) : null,
    d.category ? h('span', {class: 'tag cat'}, d.category) : null,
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
  const draw = () => {
    const s = receiptFilter.text.trim().toLowerCase();
    const wanted = docs.filter(d =>
      (!receiptFilter.kind || (receiptFilter.kind === 'proof' ? PROOF(d) : d.kind === receiptFilter.kind))
      && (!receiptFilter.link || (receiptFilter.link === 'unlinked' ? unlinked(d) : receiptFilter.link === 'category' ? !d.target && d.category
        : d.target?.type === receiptFilter.link || (receiptFilter.link === 'box' && d.target?.type === 'item')))
      && (!receiptFilter.category || d.categories.includes(receiptFilter.category))
      && (!s || [d.name, d.store, d.category, d.target?.label].join(' ').toLowerCase().includes(s)));
    list.replaceChildren(h('p', {class: 'mut'}, `${wanted.length} av ${docs.length}`), ...wanted.map(d => {
      const edit = documentFields(d, targets, categories);
      return h('div', {class: 'card'},
        h('a', {class: 'name', href: '/docs/' + d.file, target: '_blank'}, h('b', {}, `${d.file.endsWith('.pdf') ? '📄' : '🖼️'} ${d.name}`)),
        h('div', {class: 'mut'}, [d.kind, d.store, docDate(d), kr(d.amount)].filter(Boolean).join(' · ')),
        chips(d),
        h('details', {open: d.file === openDocument}, h('summary', {}, 'Ändra och koppla'),
          h('form', {onsubmit: run(async () => { await api('/documents/' + d.file, 'PUT', edit.read()); openDocument = ''; route(); })},
            edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
          h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
            if (confirm(`Lägga ${d.name} i papperskorgen?`)) { await api('/documents/' + d.file, 'DELETE'); route(); }
          })}, 'Ta bort')));
    }));
  };
  const filter = (key, label, options) => h('select', {class: 'grow', 'aria-label': label, onchange: e => { receiptFilter[key] = e.target.value; draw(); }},
    options.map(([value, text]) => h('option', {value, selected: value === receiptFilter[key]}, text)));
  const search = h('input', {type: 'search', 'aria-label': 'Sök kvitton', placeholder: 'Sök namn, butik eller sak…',
    value: receiptFilter.text, oninput: () => { receiptFilter.text = search.value; draw(); }});

  show(h('h1', {}, 'Kvitton'),
    h('div', {class: 'card'},
      h('div', {class: 'row'}, h('button', {type: 'button', class: 'primary grow', onclick: () => camera.click()}, '📷 Fota kvitto'),
        h('button', {type: 'button', class: 'grow', onclick: () => file.click()}, '📄 Bild eller PDF')),
      camera, file,
      h('details', {}, h('summary', {}, 'Fyll i uppgifter först (valfritt)'), fields.nodes)),
    search,
    h('div', {class: 'row'}, filter('link', 'Koppling', [['', 'Alla kopplingar'], ['unlinked', 'Okopplade'], ['asset', 'Prylar'],
      ['box', 'Lådor och saker'], ['purchase', 'Inköp'], ['category', 'Bara kategori']]),
      filter('kind', 'Typ', [['proof', 'Kvitton och garantier'], ['', 'Alla typer'], ...DOC_KINDS.map(k => [k, k])])),
    h('div', {class: 'row'}, filter('category', 'Kategori', [['', 'Alla kategorier'], ...categories.map(c => [c, c])])),
    list);
  draw();
  openDocument = '';
}
