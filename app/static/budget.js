// Husbudget. Använder h(), api(), run(), show(), route(), me, kr(), amount() och today() från de andra filerna.
const BUDGET_PERIODS = {monthly: 'varje månad', quarterly: 'varje kvartal', yearly: 'varje år'};
const BUDGET_KINDS = {bill: 'Räkning', purchase: 'Inköp', recurring_instance: 'Återkommande'};
let budgetMonth = '';                                      // vald månad, gemensam för vyerna
const billFilter = {month: '', category: '', status: ''};  // minns valet medan appen är öppen
let budgetDraft = null;                                    // inskannad fil som väntar på godkännande

const budgetTitle = m => new Date(m + '-15').toLocaleDateString('sv-SE', {month: 'long', year: 'numeric'});
const stepMonth = (m, n) => new Date(+m.slice(0, 4), +m.slice(5) - 1 + n, 15).toLocaleDateString('sv-SE').slice(0, 7);
const budgetInput = v => v == null ? '' : String(v).replace('.', ',');

registerTab('budget', '#/budget', '💰 Husbudget', {adults: true});
registerPage('budget', {tab: 'budget', adults: true, view: () => budgetView()});
registerPage('budgetfixed', {tab: 'budget', adults: true, menu: '🏠 Fasta kostnader', view: () => budgetRecurringView('fixed')});
registerPage('budgetsubs', {tab: 'budget', adults: true, menu: '🔁 Abonnemang', view: () => budgetRecurringView('subscription')});
registerPage('budgetbills', {tab: 'budget', adults: true, menu: '🧾 Räkningar & inköp', view: () => budgetBillsView()});

// Flikarna inom Husbudget (sidomenyn finns bara på datorn).
function budgetNav(on) {
  return h('nav', {class: 'chips', 'aria-label': 'Husbudget'}, [['budget', 'Översikt'], ['budgetfixed', 'Fasta kostnader'],
    ['budgetsubs', 'Abonnemang'], ['budgetbills', 'Räkningar & inköp']].map(([page, text]) =>
    h('a', {class: 'chip', href: '#/' + page, 'aria-current': page === on ? 'page' : null}, text)));
}

// Ett formulär byggt av rubriker och fält. f[nyckel] är elementet.
function budgetForm() {
  const f = {};
  const field = (key, label, el) => { f[key] = el; return h('div', {class: 'grow'}, h('label', {}, label), el); };
  return {f, field,
    input: (key, label, value, attrs = {}) => field(key, label, h('input', {value: value ?? '', ...attrs})),
    select: (key, label, options, chosen, attrs = {}) => field(key, label, h('select', attrs,
      options.map(([value, text]) => h('option', {value, selected: String(value) === String(chosen ?? '')}, text))))};
}
const categoryOptions = (categories, first = 'Välj kategori…') => [['', first], ...categories.map(c => [c.id, c.name])];

function required(f) {
  const value = amount(f.amount);
  if (value === null) throw new Error('Skriv ett belopp');
  if (!f.category_id.value) throw new Error('Välj en kategori');
  return {amount: value, category_id: +f.category_id.value};
}

// ---------- översikten ----------
async function budgetView() {
  budgetMonth = budgetMonth || today().slice(0, 7);
  const [s, categories] = await Promise.all([api('/budget/month?m=' + budgetMonth), api('/budget/categories')]);
  const go = m => { budgetMonth = m; route(); };
  const top = Math.max(1, ...s.categories.map(c => c.amount));

  const due = s.due.map(x => {
    const late = x.due_date && x.due_date < today();
    const pay = run(async () => {
      if (x.recurring_id && !x.status) await api(`/budget/recurring/${x.recurring_id}/pay`, 'POST', {month: s.month});
      else await api(`/budget/entries/${x.id}/status`, 'POST', {status: 'paid'});
      route();
    });
    return h('div', {class: 'row line'},
      h('div', {class: 'grow'}, h('b', {}, x.title), h('div', {class: 'mut'}, [kr(x.amount), x.due_date ? 'förfaller ' + x.due_date : 'inget förfallodatum', x.category].filter(Boolean).join(' · ')),
        late ? h('span', {class: 'tag warn'}, 'förfallen') : null),
      h('button', {type: 'button', class: 'small', 'aria-label': 'Markera som betald: ' + x.title, onclick: pay}, '✓ Betald'));
  });

  show(h('h1', {}, 'Husbudget'), budgetNav('budget'),
    h('div', {class: 'row'},
      h('button', {type: 'button', 'aria-label': 'Föregående månad', onclick: () => go(stepMonth(s.month, -1))}, '◀'),
      h('h2', {class: 'grow month'}, budgetTitle(s.month)),
      h('button', {type: 'button', 'aria-label': 'Nästa månad', onclick: () => go(stepMonth(s.month, 1))}, '▶')),
    h('div', {class: 'card'}, h('div', {class: 'mut'}, 'Månadens total'), h('div', {class: 'total'}, kr(s.total)),
      [['Fasta kostnader', s.parts.fixed], ['Abonnemang & tjänster', s.parts.subscription], ['Räkningar & inköp', s.parts.entries]]
        .map(([label, value]) => h('div', {class: 'fact'}, h('span', {}, label), h('span', {}, kr(value))))),
    h('a', {class: 'card', href: '#/budgetbills'}, h('div', {class: 'grow'}, h('b', {}, '📷 Skanna in räkning eller kvitto'),
      h('div', {class: 'mut'}, 'Fota eller ladda upp, kontrollera och godkänn'))),
    h('div', {class: 'card'}, h('h2', {}, 'Kommande och obetalda'), due.length ? due : h('p', {class: 'mut'}, 'Allt är betalt.')),
    h('div', {class: 'card'}, h('h2', {}, 'Per kategori'), s.categories.length ? s.categories.map(c => h('div', {},
      h('div', {class: 'fact'}, h('span', {}, c.name), h('span', {}, kr(c.amount))),
      h('div', {class: 'meter', 'aria-hidden': 'true'}, h('i', {style: `width:${Math.round(c.amount / top * 100)}%`})))) : h('p', {class: 'mut'}, 'Inget den här månaden.')),
    h('div', {class: 'card'}, h('h2', {}, 'Abonnemang & tjänster'),
      h('div', {class: 'fact'}, h('span', {}, 'Aktiva'), h('span', {}, s.subscriptions.count + ' st')),
      h('div', {class: 'fact'}, h('span', {}, 'Per månad i snitt'), h('span', {}, kr(s.subscriptions.monthly))),
      h('div', {class: 'fact'}, h('span', {}, 'Per år'), h('span', {}, kr(s.subscriptions.yearly))),
      h('p', {}, h('a', {href: '#/budgetsubs'}, 'Hantera abonnemang'))),
    budgetCategories(categories));
}

function budgetCategories(categories) {
  const add = h('input', {class: 'grow', maxlength: 40, placeholder: 'Ny kategori', 'aria-label': 'Ny kategori'});
  return h('details', {class: 'card'}, h('summary', {}, 'Redigera kategorier'),
    categories.map(c => {
      const name = h('input', {class: 'grow', maxlength: 40, value: c.name, 'aria-label': 'Namn på ' + c.name});
      return h('form', {class: 'row', onsubmit: run(async () => { await api('/budget/categories/' + c.id, 'PUT', {name: name.value}); route(); })},
        name, h('button', {class: 'small'}, 'Spara'),
        h('button', {type: 'button', class: 'small danger', 'aria-label': 'Ta bort ' + c.name, onclick: run(async () => {
          if (confirm(`Lägga kategorin ${c.name} i papperskorgen?`)) { await api('/budget/categories/' + c.id, 'DELETE'); route(); }
        })}, '✕'));
    }),
    h('form', {class: 'row', onsubmit: run(async () => { await api('/budget/categories', 'POST', {name: add.value}); route(); })},
      add, h('button', {class: 'small'}, 'Lägg till')));
}

// ---------- fasta kostnader och abonnemang ----------
function recurringFields(x, categories) {
  const {f, input, select} = budgetForm();
  const paused = h('input', {type: 'checkbox', checked: !!x.paused});
  const nodes = [
    input('name', 'Namn', x.name, {maxlength: 120, placeholder: x.kind === 'subscription' ? 'T.ex. Spotify' : 'T.ex. Hyra'}),
    h('div', {class: 'row end'}, input('amount', 'Belopp (kr)', budgetInput(x.amount), {inputmode: 'decimal'}),
      select('period', 'Intervall', Object.entries(BUDGET_PERIODS), x.period || 'monthly')),
    h('div', {class: 'row end'}, select('category_id', 'Kategori', categoryOptions(categories), x.category_id),
      input('due_day', 'Förfallodag (1–31)', x.due_day, {type: 'number', min: 1, max: 31, placeholder: 'som startdatum'})),
    h('div', {class: 'row end'}, input('start_date', 'Startdatum', x.start_date || today(), {type: 'date'}),
      input('end_date', 'Slutdatum (valfritt)', x.end_date, {type: 'date'})),
    input('note', 'Anteckning', x.note, {maxlength: 1000}),
    h('label', {class: 'check'}, paused, ' Pausad')];
  const read = () => ({name: f.name.value, kind: x.kind, period: f.period.value, ...required(f),
    due_day: f.due_day.value ? +f.due_day.value : null, start_date: f.start_date.value, end_date: f.end_date.value,
    note: f.note.value, paused: paused.checked});
  return {nodes, read};
}

async function budgetRecurringView(kind) {
  const [all, categories] = await Promise.all([api('/budget/recurring'), api('/budget/categories')]);
  const rows = all.filter(x => x.kind === kind);
  const title = kind === 'fixed' ? 'Fasta kostnader' : 'Abonnemang';
  const fresh = recurringFields({kind}, categories);
  const active = rows.filter(x => !x.paused && (!x.end_date || x.end_date >= today()));
  const yearly = active.reduce((sum, x) => sum + x.amount * {monthly: 12, quarterly: 4, yearly: 1}[x.period], 0);

  show(h('h1', {}, title), budgetNav(kind === 'fixed' ? 'budgetfixed' : 'budgetsubs'),
    rows.length ? h('p', {class: 'mut'}, `Aktiva: ${kr(Math.round(yearly / 12 * 100) / 100)} per månad i snitt, ${kr(Math.round(yearly * 100) / 100)} per år.`) : null,
    h('details', {class: 'card', open: !rows.length}, h('summary', {}, kind === 'fixed' ? '➕ Ny fast kostnad' : '➕ Nytt abonnemang'),
      h('form', {onsubmit: run(async () => { await api('/budget/recurring', 'POST', fresh.read()); route(); })},
        fresh.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    rows.map(x => {
      const edit = recurringFields(x, categories);
      return h('div', {class: 'card'},
        h('div', {class: 'fact'}, h('b', {}, x.name), h('b', {}, kr(x.amount))),
        h('div', {class: 'mut'}, [BUDGET_PERIODS[x.period], x.category, x.due_day ? `förfaller den ${x.due_day}` : null,
          'från ' + x.start_date, x.end_date ? 'till ' + x.end_date : null, x.note].filter(Boolean).join(' · ')),
        x.paused ? h('span', {class: 'tag warn'}, 'pausad sedan ' + x.paused) : null,
        x.end_date && x.end_date < today() ? h('span', {class: 'tag'}, 'avslutad') : null,
        h('details', {}, h('summary', {}, 'Ändra'),
          h('form', {onsubmit: run(async () => { await api('/budget/recurring/' + x.id, 'PUT', edit.read()); route(); })},
            edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
          h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
            if (confirm(`Lägga ${x.name} i papperskorgen? Betalda månader ligger kvar.`)) { await api('/budget/recurring/' + x.id, 'DELETE'); route(); }
          })}, 'Ta bort')));
    }));
}

// ---------- räkningar och inköp ----------
// docs: befintliga bilagor att välja bland, utelämnas när filen just skannats in
function entryFields(x, categories, docs) {
  const {f, input, select} = budgetForm();
  const nodes = [
    input('title', 'Mottagare eller butik', x.title, {maxlength: 120}),
    h('div', {class: 'row end'}, input('amount', 'Belopp (kr)', budgetInput(x.amount), {inputmode: 'decimal'}),
      select('category_id', 'Kategori', categoryOptions(categories), x.category_id)),
    h('div', {class: 'row end'}, input('date', 'Datum', x.date || today(), {type: 'date'}),
      input('due_date', 'Förfallodatum', x.due_date, {type: 'date'})),
    h('div', {class: 'row end'},
      x.kind === 'recurring_instance' ? null : select('kind', 'Typ', [['bill', 'Räkning'], ['purchase', 'Inköp']], x.kind || 'bill'),
      select('status', 'Betalstatus', [['unpaid', 'Obetald'], ['paid', 'Betald']], x.status || 'unpaid')),
    docs ? select('doc_file', 'Bilaga från Kvitton (valfritt)', [['', 'Ingen'],
      ...(x.doc && !docs.some(d => d.file === x.doc) ? [[x.doc, x.doc_name]] : []), ...docs.map(d => [d.file, d.name])], x.doc) : null,
    input('note', 'Anteckning', x.note, {maxlength: 1000})];
  const read = () => ({title: f.title.value, ...required(f), date: f.date.value, due_date: f.due_date.value,
    kind: f.kind ? f.kind.value : 'bill', status: f.status.value, note: f.note.value,
    doc_file: f.doc_file ? f.doc_file.value : ''});
  return {nodes, read};
}

// Förslaget visas i ett formulär. Ingenting blir en budgetpost förrän man trycker på Godkänn.
function reviewCard(categories) {
  const draft = budgetDraft;
  const form = entryFields(draft.values, categories, null);
  const status = h('p', {class: draft.message ? 'err' : 'mut', role: 'status'}, draft.message || 'Kontrollera uppgifterna och välj kategori.');
  let saving = false;
  return h('div', {class: 'card'},
    h('h2', {}, 'Granska innan du sparar'),
    h('p', {}, h('a', {href: '/docs/' + draft.file, target: '_blank'}, '📄 Öppna filen')),
    status,
    h('form', {onsubmit: run(async () => {
      const body = {...form.read(), doc_file: draft.file};
      if (saving) return;
      saving = true;
      try {
        await api('/budget/entries', 'POST', body);
        budgetDraft = null;
        // filen får samma namn och uppgifter bland kvittona
        await api('/documents/' + draft.file, 'PUT', {name: body.title, store: body.title, bought: body.date,
          amount: body.amount, kind: body.kind === 'purchase' ? 'Kvitto' : 'Övrigt'});
      } finally { saving = false; }
      Object.assign(billFilter, {month: '', category: '', status: ''});
      route();
    })}, form.nodes, h('button', {class: 'primary wide'}, '✓ Godkänn och spara')),
    me.ai !== 'none' ? h('button', {type: 'button', class: 'wide', onclick: run(async e => {
      e.currentTarget.disabled = true;
      status.textContent = 'Läser av med AI…';
      await suggestFor(draft.file, 'ai');
      route();
    })}, '✨ Läs av med AI') : null,
    h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      await api('/documents/' + draft.file, 'DELETE');
      budgetDraft = null;
      route();
    })}, 'Avbryt och släng filen'));
}

async function suggestFor(file, method) {
  const r = await api('/budget/suggest', 'POST', {file, method});
  const s = r.suggestion;
  budgetDraft = {file, message: r.message, values: {title: s.payee, amount: s.amount, date: s.date, due_date: s.due_date,
    kind: s.kind || 'bill', status: s.kind === 'purchase' ? 'paid' : 'unpaid'}};
}

function scanCard() {
  const status = h('p', {class: 'mut', role: 'status'});
  const send = async file => {
    status.textContent = 'Laddar upp och läser av…';
    const body = new FormData();
    body.append('kind', 'Övrigt');
    body.append('name', 'Räkning ' + today());
    body.append('file', file);
    const {file: stored} = await api('/documents', 'POST', body);
    await suggestFor(stored, 'local');
    route();
  };
  const picker = attrs => {
    const input = h('input', {type: 'file', hidden: true, ...attrs, onchange: run(async () => {
      try { if (input.files[0]) await send(input.files[0]); } finally { status.textContent = ''; }
    })});
    return input;
  };
  const camera = picker({accept: 'image/*', capture: 'environment'}), file = picker({accept: 'image/*,application/pdf'});
  return h('div', {class: 'card'},
    h('div', {class: 'row'}, h('button', {type: 'button', class: 'primary grow', onclick: () => camera.click()}, '📷 Fota räkning'),
      h('button', {type: 'button', class: 'grow', onclick: () => file.click()}, '📄 Bild eller PDF')),
    camera, file, status);
}

async function budgetBillsView() {
  const [entries, categories, docs] = await Promise.all([api('/budget/entries'), api('/budget/categories'), api('/documents')]);
  const fresh = entryFields({}, categories, docs);
  const list = h('div', {});

  const draw = () => {
    const wanted = entries.filter(e => (!billFilter.month || e.month === billFilter.month)
      && (!billFilter.category || String(e.category_id) === billFilter.category)
      && (!billFilter.status || e.status === billFilter.status));
    const sum = wanted.reduce((total, e) => total + e.amount, 0);
    list.replaceChildren(h('p', {class: 'mut'}, `${wanted.length} av ${entries.length} · ${kr(Math.round(sum * 100) / 100)}`), ...wanted.map(e => {
      const edit = entryFields(e, categories, docs);
      const paid = e.status === 'paid';
      return h('div', {class: 'card'},
        h('div', {class: 'fact'}, h('b', {}, e.title), h('b', {}, kr(e.amount))),
        h('div', {class: 'mut'}, [BUDGET_KINDS[e.kind], e.category, e.date, e.due_date ? 'förfaller ' + e.due_date : null, e.note].filter(Boolean).join(' · ')),
        h('div', {class: 'chips'},
          h('span', {class: paid ? 'tag' : 'tag warn'}, paid ? 'betald' : 'obetald'),
          e.doc ? h('a', {class: 'tag', href: '/docs/' + e.doc, target: '_blank'}, '📄 Öppna bilagan') : null,
          e.doc_gone ? h('span', {class: 'tag warn'}, 'bilagan är borttagen') : null),
        h('button', {type: 'button', class: 'small', onclick: run(async () => {
          await api(`/budget/entries/${e.id}/status`, 'POST', {status: paid ? 'unpaid' : 'paid'});
          route();
        })}, paid ? 'Markera som obetald' : '✓ Markera som betald'),
        h('details', {}, h('summary', {}, 'Ändra'),
          h('form', {onsubmit: run(async () => { await api('/budget/entries/' + e.id, 'PUT', edit.read()); route(); })},
            edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
          h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
            if (confirm(`Lägga ${e.title} i papperskorgen?`)) { await api('/budget/entries/' + e.id, 'DELETE'); route(); }
          })}, 'Ta bort')));
    }));
  };

  const month = h('input', {type: 'month', class: 'grow', 'aria-label': 'Månad', value: billFilter.month, oninput: () => { billFilter.month = month.value; draw(); }});
  const filter = (key, label, options) => h('select', {class: 'grow', 'aria-label': label, onchange: e => { billFilter[key] = e.target.value; draw(); }},
    options.map(([value, text]) => h('option', {value, selected: String(value) === billFilter[key]}, text)));

  show(h('h1', {}, 'Räkningar & inköp'), budgetNav('budgetbills'),
    budgetDraft ? reviewCard(categories) : scanCard(),
    h('details', {class: 'card'}, h('summary', {}, '➕ Lägg till för hand'),
      h('form', {onsubmit: run(async () => { await api('/budget/entries', 'POST', fresh.read()); route(); })},
        fresh.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    h('div', {class: 'row'}, month, h('button', {type: 'button', class: 'small', onclick: () => { billFilter.month = month.value = ''; draw(); }}, 'Alla månader')),
    h('div', {class: 'row'}, filter('category', 'Kategori', categoryOptions(categories, 'Alla kategorier')),
      filter('status', 'Betalstatus', [['', 'Alla'], ['unpaid', 'Obetalda'], ['paid', 'Betalda']])),
    list);
  draw();
}
