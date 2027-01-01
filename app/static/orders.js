// Husbudget: orderbekräftelser som väntar på faktura eller kreditavtal. Använder hjälparna i budget.js och rows.js.
let orderDraft = null;          // inskannad orderbekräftelse som väntar på godkännande
let orderFilter = 'kommande';   // 'kommande', 'kopplad' eller '' för alla

registerPage('budgetorders', {tab: 'budget', adults: true, menu: 'Orderbekräftelser', icon: 'package', view: () => budgetOrderView()});

async function suggestOrder(file) {
  const r = await api('/budget/suggest', 'POST', {file, method: 'local', what: 'order'});
  const s = r.suggestion;
  orderDraft = {by: me.id, file, message: r.message, values: {title: s.payee, order_number: s.order_number, amount: s.amount,
    to_pay: s.to_pay, advance: s.advance, date: s.date, due_date: s.due_date, payment_hint: s.payment_hint, delivery: s.delivery,
    lines: s.lines || []}};
}

// En rad i formuläret. part: underkomponent i paketet ovanför.
function orderLineFields(lines) {
  const rows = h('div', {}), items = [];
  const add = x => {
    const field = (label, value, attrs) => h('input', {class: 'grow', 'aria-label': label, placeholder: label, value: value ?? '', ...attrs});
    const item = {name: field('Artikel', x.name, {maxlength: 120}), qty: field('Antal', x.qty ?? 1, {type: 'number', min: 1, max: 999, class: 'num'}),
      price: field('Radens pris (kr)', budgetInput(x.price), {inputmode: 'decimal'}), part: h('input', {type: 'checkbox', checked: !!x.part}),
      article_number: x.article_number || '', note: x.note || ''};
    const node = h('div', {class: 'line'}, h('div', {class: 'row'}, item.name), h('div', {class: 'row'}, item.qty, item.price),
      h('label', {class: 'check'}, item.part, ' Ingår i paketet ovanför'), item.note ? h('p', {class: 'mut'}, item.note) : null,
      h('button', {type: 'button', class: 'small', onclick: () => { items.splice(items.indexOf(item), 1); node.remove(); }}, 'Ta bort rad'));
    items.push(item);
    rows.append(node);
  };
  (lines || []).forEach(add);
  const node = h('details', {open: !!items.length}, h('summary', {}, 'Artikelrader'), rows,
    h('button', {type: 'button', class: 'small', onclick: () => add({})}, ico('plus'), 'Lägg till rad'));
  const read = () => items.filter(x => x.name.value.trim()).map(x => ({name: x.name.value, qty: parseInt(x.qty.value) || 1,
    price: amount(x.price), part: x.part.checked, article_number: x.article_number, note: x.note}));
  return {node, read};
}

function orderForm(x, categories) {
  const {f, input, select} = budgetForm();
  const sharing = sharingFields(x);
  const lines = orderLineFields(x.lines);
  const nodes = [
    input('title', 'Butik eller leverantör', x.title, {maxlength: 120}),
    input('order_number', 'Ordernummer', x.order_number, {maxlength: 40}),
    h('div', {class: 'row end'}, input('amount', 'Ordersumma (kr)', budgetInput(x.amount), {inputmode: 'decimal'}),
      select('category_id', 'Kategori', categoryOptions(categories), x.category_id)),
    h('div', {class: 'row end'}, input('advance', 'Förskott betalt (kr)', budgetInput(x.advance || null), {inputmode: 'decimal'}),
      input('to_pay', 'Att betala (kr)', budgetInput(x.to_pay), {inputmode: 'decimal'})),
    h('div', {class: 'row end'}, input('date', 'Orderdatum', x.date || today(), {type: 'date'}),
      input('due_date', 'Förfallodatum', x.due_date, {type: 'date'})),
    h('div', {class: 'row end'}, input('payment_hint', 'Betalning', x.payment_hint, {maxlength: 60, placeholder: 'T.ex. Resurs'}),
      input('delivery', 'Leveransvecka', x.delivery, {maxlength: 40, placeholder: 'T.ex. v. 8'})),
    input('note', 'Anteckning', x.note, {maxlength: 1000}),
    lines.node, ...sharing.nodes];
  const read = () => ({title: f.title.value, order_number: f.order_number.value, ...required(f), advance: amount(f.advance) || 0,
    to_pay: amount(f.to_pay), date: f.date.value, due_date: f.due_date.value, payment_hint: f.payment_hint.value,
    delivery: f.delivery.value, note: f.note.value, lines: lines.read(), ...sharing.read()});
  return {nodes, read};
}

// Byt mellan inköp, faktura, kredit och väntande. Artikelraderna ligger kvar på ordern hela tiden.
function orderLinker(o, entries, credits) {
  const options = [['', 'Välj…'], ['purchase', 'Inköp'], ['bill', 'Faktura'],
    ...(o.credit ? [] : [['credit', 'Kredit & lån (nytt)']]),
    ...credits.filter(c => c.id !== o.credit?.id).map(c => ['c:' + c.id, 'Befintligt lån: ' + c.name]),
    ...entries.filter(e => e.id !== o.entry?.id && e.kind !== 'recurring_instance')
      .slice(0, 30).map(e => ['e:' + e.id, `Koppla till: ${e.title} ${kr(e.amount)} (${e.date})`]),
    ...(o.status === 'kommande' ? [] : [['kommande', 'Tillbaka till väntande']])];
  const what = h('select', {'aria-label': `Hantera ordern från ${o.title} som`}, options.map(([value, text]) => h('option', {value}, text)));
  const field = (label, attrs) => h('input', {class: 'grow', 'aria-label': label, placeholder: label, ...attrs});
  const monthly = field('Månadsbelopp (kr)', {inputmode: 'decimal'}), months = field('Antal månader', {type: 'number', min: 1, max: 600});
  const start = field('Första betalningen', {type: 'date'});
  const loan = h('div', {hidden: true}, h('div', {class: 'row'}, monthly, months, start));
  what.addEventListener('change', () => { loan.hidden = what.value !== 'credit'; });
  return h('form', {onsubmit: run(async () => {
    const [kind, id] = what.value.split(':');
    if (!kind) return;
    const body = kind === 'c' ? {to: 'credit', credit_id: +id}
      : kind === 'e' ? {to: entries.find(e => e.id === +id).kind, entry_id: +id} : {to: kind};
    if (kind === 'credit') Object.assign(body, {monthly: amount(monthly), months: parseInt(months.value) || null, start_date: start.value});
    await api(`/budget/orders/${o.id}/classify`, 'POST', body);
    await redraw(`fold-orders-${o.id}-toggle`);
  })}, h('label', {}, 'Hantera som'), what, loan, h('button', {class: 'small'}, 'Byt'));
}

// Artikelrader att bocka av till inventarierna. Frakt och tjänster står som ej inventarie.
function orderItems(o) {
  const ticks = [];
  const rows = o.lines.map(l => {
    const tick = l.asset_id ? null : h('input', {type: 'checkbox', class: 'tick', 'aria-label': 'Till inventarier: ' + l.name,
      checked: !l.service && !l.part});
    if (tick) ticks.push([l.id, tick]);
    return h('div', {class: 'fact'},
      h('span', {}, h('label', {class: 'check'}, tick, ' ', l.part ? '↳ ' : '', l.name),
        h('div', {class: 'sub'}, [l.qty > 1 ? `${l.qty} st` : null, l.article_number, l.note].filter(Boolean).join(' · '))),
      h('span', {}, l.asset_id ? h('a', {class: 'tag', href: '#/thing/' + l.asset_id}, ico('armchair'), 'i inventariet')
        : l.service ? h('span', {class: 'tag'}, 'ej inventarie') : null, ' ', l.price == null ? '' : kr(l.price)));
  });
  return h('div', {class: 'receiptitems'}, rows, ticks.length ? h('button', {type: 'button', class: 'small', onclick: run(async () => {
    const line_ids = ticks.filter(([, tick]) => tick.checked).map(([id]) => id);
    if (!line_ids.length) throw new Error('Bocka av minst en rad');
    await api(`/budget/orders/${o.id}/inventory`, 'POST', {line_ids});
    await redraw(`fold-orders-${o.id}-toggle`);
  })}, ico('plus'), 'Lägg valda i inventariet') : null);
}

async function budgetOrderView() {
  if (orderDraft && orderDraft.by !== me.id) orderDraft = null;
  const [data, categories, entries, credits] = await Promise.all([budgetApi('/budget/orders'), api('/budget/categories'),
    budgetApi('/budget/entries'), budgetApi('/budget/credits'), loadPeople()]);
  const folds = foldList('orders');
  const save = async body => {
    const done = await api('/budget/orders', 'POST', body);
    if (done.matched) budgetNotice = `${body.title}: ordern kopplades till en räkning som redan fanns.`;
  };

  const draft = () => {
    const form = orderForm(orderDraft.values, categories);
    return h('div', {class: 'card'}, h('h2', {}, 'Granska innan du sparar'),
      h('p', {}, h('a', {href: '/docs/' + orderDraft.file, target: '_blank'}, ico('file-text'), 'Öppna filen')),
      h('p', {class: orderDraft.message ? 'err' : 'mut', role: 'status'}, orderDraft.message || 'Kontrollera uppgifterna och raderna.'),
      h('form', {onsubmit: run(async () => {
        const body = {...form.read(), doc_file: orderDraft.file};
        await save(body);
        await api('/documents/' + orderDraft.file, 'PUT', {name: `Order ${body.title}`.slice(0, 120), store: body.title.slice(0, 80),
          bought: body.date, amount: body.amount, kind: 'Övrigt'});
        orderDraft = null;
        route();
      })}, form.nodes, h('button', {class: 'primary wide'}, ico('check'), 'Godkänn och spara')),
      h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        await api('/documents/' + orderDraft.file, 'DELETE');
        orderDraft = null;
        route();
      })}, 'Avbryt och släng filen'));
  };
  const manual = orderForm({}, categories);

  const badge = o => o.status === 'kommande' ? h('span', {class: 'tag warn'}, 'kommande')
    : h('a', {class: 'tag', href: o.credit ? '#/budgetloans' : '#/budgetbills'}, ico(o.credit ? 'credit-card' : 'receipt'),
      o.credit ? 'Kredit & lån' : o.entry.kind === 'purchase' ? 'Inköp' : 'Faktura');
  const row = o => folds.row({id: o.id, title: o.title, amount: kr(o.amount),
    meta: o.delivery ? 'leverans ' + o.delivery : o.due_date ? 'förfaller ' + o.due_date : o.date,
    badges: [badge(o), o.payment_hint ? h('span', {class: 'tag'}, o.payment_hint) : null,
      o.order_number ? h('span', {class: 'tag cat'}, 'Order ' + o.order_number) : null],
    body: [
      h('div', {class: 'mut'}, [`Beställd ${o.date}`, o.due_date ? 'förfaller ' + o.due_date : null,
        o.advance ? 'förskott ' + kr(o.advance) : null, 'att betala ' + kr(o.to_pay), o.note].filter(Boolean).join(' · ')),
      sharingTags(o),
      o.doc ? h('div', {class: 'chips'}, h('a', {class: 'tag', href: '/docs/' + o.doc, target: '_blank'}, ico('file-text'), 'Öppna bilagan')) : null,
      orderItems(o),
      orderLinker(o, entries, credits),
      h('button', {type: 'button', class: 'small', onclick: run(async () => {
        if (!confirm(`Lägga ordern från ${o.title} i papperskorgen? Räkningar, lån och inventarier ligger kvar.`)) return;
        await api('/budget/orders/' + o.id, 'DELETE');
        route();
      })}, 'Ta bort ordern')]});

  const shown = data.orders.filter(o => !orderFilter || o.status === orderFilter);
  const chip = (value, text) => h('button', {type: 'button', class: 'chip', 'aria-pressed': String(orderFilter === value),
    onclick: () => { orderFilter = value; route(); }}, text);
  const list = shown.map(row);
  show(h('h1', {}, 'Orderbekräftelser'), budgetNav('budgetorders'), noticeCard(),
    h('p', {class: 'card'}, data.waiting.count
      ? [h('b', {}, `${data.waiting.count} väntar · ${kr(data.waiting.to_pay)} att betala`),
        h('br'), 'En prognos: räknas inte i budgeten förrän ordern kopplas till inköp, faktura eller kredit.']
      : 'Inga order väntar.'),
    orderDraft ? draft() : scanCard(suggestOrder, 'Fota orderbekräftelse', 'Order'),
    h('details', {class: 'card'}, h('summary', {}, ico('plus'), 'Lägg till för hand'),
      h('form', {onsubmit: run(async () => { await save(manual.read()); route(); })},
        manual.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    h('div', {class: 'chips', role: 'group', 'aria-label': 'Status'}, chip('kommande', 'Väntande'), chip('kopplad', 'Kopplade'), chip('', 'Alla')),
    folds.all, list.length ? list : h('p', {class: 'mut'}, 'Inget att visa.'));
}
