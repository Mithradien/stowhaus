// Inköpslistan. Använder h(), api(), run(), show(), route() och adult() från app.js.
const shopNumber = v => String(v).replace('.', ',');
const shopParse = text => text.trim() ? Number(text.trim().replace(',', '.')) : null;
const shopKr = v => v.toLocaleString('sv-SE', {minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2}) + ' kr';
let shopPrivate = false;  // vilken lista snabbfältet lägger till på

function shopSelect(values, value, label) {
  return h('select', {'aria-label': label}, values.map(v => h('option', {value: v, selected: v === value}, v)));
}
function shopField(value, label) {
  return h('input', {inputmode: 'decimal', value: value == null ? '' : shopNumber(value), 'aria-label': label});
}

async function shoppingView() {
  const [list, catalog] = await Promise.all([api('/shopping'), api('/shopping/catalog')]);
  const mayPrivate = adult();
  if (!mayPrivate) shopPrivate = false;
  let busy = false;
  const add = async body => {
    if (busy) return;
    busy = true;
    try {
      await api('/shopping/items', 'POST', {...body, visibility: shopPrivate ? 'private' : 'shared'});
      await shoppingView();
    } finally { busy = false; }
  };

  const name = h('input', {required: true, maxlength: 80, placeholder: 'Lägg till vara…', autocomplete: 'off',
    enterkeyhint: 'done', 'aria-label': 'Vara', oninput: () => suggest()});
  const qty = h('input', {class: 'num', inputmode: 'decimal', placeholder: 'Antal', 'aria-label': 'Antal'});
  const hits = h('div', {class: 'chips'});
  const amountTyped = () => {
    const n = shopParse(qty.value);
    if (n !== null && !(n > 0)) throw new Error('Antalet ska vara ett tal större än noll.');
    return n === null ? {} : {qty: n};
  };
  function suggest() {
    const typed = name.value.trim().toLowerCase();
    hits.replaceChildren(...(typed ? catalog.filter(p => p.name.toLowerCase().includes(typed)).slice(0, 6) : [])
      .map(p => h('button', {type: 'button', class: 'chip', onclick: run(async () => add({name: p.name, ...amountTyped()}))}, p.name)));
  }
  const quick = h('form', {class: 'card', onsubmit: run(async () => add({name: name.value, ...amountTyped()}))},
    h('div', {class: 'row'}, h('div', {class: 'grow'}, name), qty, h('button', {class: 'primary', 'aria-label': 'Lägg till'}, ico('plus', 'solo'))),
    hits,
    mayPrivate && h('label', {class: 'shopcheck'}, h('input', {type: 'checkbox', checked: shopPrivate,
      onchange: e => { shopPrivate = e.target.checked; }}), ico('lock'), 'Lägg till på min privata lista'));

  const common = catalog.slice(0, 12);
  const commonRow = common.length ? [h('h2', {}, 'Vanliga varor'), h('div', {class: 'shopcommon'}, common.map(p =>
    h('button', {type: 'button', class: 'chip', onclick: run(async () => add({name: p.name}))}, ico('plus'), p.name)))] : null;

  function editForm(x) {
    const title = h('input', {required: true, maxlength: 80, value: x.name});
    const amount = shopField(x.qty, 'Antal');
    const unit = shopSelect(list.units, x.unit, 'Enhet');
    const category = shopSelect(list.categories, x.category, 'Avdelning');
    const note = h('input', {maxlength: 200, value: x.note});
    const price = shopField(x.price, 'Pris per enhet');
    const hidden = h('input', {type: 'checkbox', checked: x.visibility === 'private', disabled: !x.mine});
    return h('form', {onsubmit: run(async () => {
      const n = shopParse(amount.value), cost = shopParse(price.value);
      if (!(n > 0)) throw new Error('Antalet ska vara ett tal större än noll.');
      if (cost !== null && !(cost >= 0)) throw new Error('Priset ska vara ett tal, eller tomt.');
      await api('/shopping/items/' + x.id, 'PUT', {name: title.value, qty: n, unit: unit.value, category: category.value,
        note: note.value, visibility: hidden.checked ? 'private' : 'shared', price: cost === x.price ? null : cost});
      await shoppingView();
    })}, h('label', {}, 'Vara'), title,
      h('div', {class: 'row end'}, h('div', {class: 'grow'}, h('label', {}, 'Antal'), amount), h('div', {class: 'grow'}, h('label', {}, 'Enhet'), unit)),
      h('label', {}, 'Avdelning'), category, h('label', {}, 'Anteckning'), note,
      h('label', {}, 'Pris per enhet (kr, sparas för delade varor)'), price,
      h('label', {class: 'shopcheck'}, hidden, ico('lock'), 'Privat'),
      h('button', {class: 'primary wide'}, 'Spara'),
      h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        await api('/shopping/items/' + x.id, 'DELETE');
        await shoppingView();
      })}, 'Ta bort (till papperskorgen)'));
  }

  function row(x) {
    const box = h('input', {type: 'checkbox', checked: !!x.checked, onchange: run(async () => {
      try { await api(`/shopping/items/${x.id}/check`, 'POST', {checked: box.checked}); }
      finally { await shoppingView(); }  // raden kan ha rensats av någon annan
    })});
    const amount = x.qty === 1 && x.unit === 'st' ? '' : `${shopNumber(x.qty)} ${x.unit}`;
    const edit = h('div', {hidden: true});
    return h('div', {class: 'shopitem' + (x.checked ? ' done' : '')},
      h('div', {class: 'row'},
        h('label', {class: 'shoprow grow'}, box, h('span', {class: 'grow'},
          h('b', {class: 'name'}, x.name), x.visibility === 'private' ? ico('lock', 'after') : null,
          h('div', {class: 'mut'}, [amount, x.note].filter(Boolean).join(' · ')))),
        adult() && h('button', {type: 'button', class: 'small', 'aria-label': 'Ändra ' + x.name, onclick: () => {
          if (!edit.firstChild) edit.append(editForm(x));
          edit.hidden = !edit.hidden;
        }}, ico('pencil', 'solo'))), edit);
  }

  const groups = list.categories.map(c => {
    const rows = list.items.filter(x => x.category === c);
    return rows.length ? [h('h2', {}, c), h('div', {class: 'card list'}, rows.map(row))] : null;
  });

  const {sum, priced, unchecked} = list.estimate;
  const estimate = priced ? h('p', {}, 'Ungefär ', h('b', {}, shopKr(sum)),
    h('span', {class: 'mut'}, ` · pris finns för ${priced} av ${unchecked} varor kvar`)) : null;

  function productForm(p) {
    const category = shopSelect(list.categories, p.category, 'Avdelning');
    const unit = shopSelect(list.units, p.unit, 'Enhet');
    const price = shopField(p.last_price, 'Pris per enhet');
    return h('form', {class: 'item', onsubmit: run(async () => {
      const cost = shopParse(price.value);
      if (cost !== null && !(cost >= 0)) throw new Error('Priset ska vara ett tal, eller tomt.');
      await api('/shopping/catalog/' + p.id, 'PUT', {category: category.value, unit: unit.value, price: cost});
      await shoppingView();
    })}, h('b', {}, p.name), h('span', {class: 'mut'}, ` · tillagd ${p.use_count} ggr`),
      h('div', {class: 'row'}, category, unit, price),
      h('div', {class: 'row'}, h('button', {class: 'small'}, 'Spara'),
        h('button', {type: 'button', class: 'small danger', onclick: run(async () => {
          if (confirm(`Ta bort ${p.name} ur katalogen?`)) { await api('/shopping/catalog/' + p.id, 'DELETE'); await shoppingView(); }
        })}, 'Ta bort')));
  }
  const manage = h('details', {ontoggle: () => {
    if (manage.open && manage.children.length === 1) manage.append(...catalog.map(productForm));
  }}, h('summary', {}, 'Hantera varukatalogen'));

  if (location.hash !== '#/shopping') return;  // man hann byta sida medan listan hämtades
  show(h('h1', {}, 'Inköpslista'), quick, commonRow,
    list.items.length ? groups : emptyState('shopping-cart', 'Listan är tom.'),
    estimate,
    list.items.some(x => x.checked) && adult() && h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      await api('/shopping/clear', 'POST');
      await shoppingView();
    })}, ico('brush'), 'Rensa avbockade'),
    adult() && catalog.length ? manage : null);
}

registerPage('shopping', {tab: 'shopping', view: () => shoppingView()});
// Någon annan kan ha ändrat listan medan mobilen låg i fickan. Pågår inmatning rörs inget.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && me && location.hash === '#/shopping' && !view.querySelector('.shopitem form') && !view.querySelector('input:focus')) route();
});
