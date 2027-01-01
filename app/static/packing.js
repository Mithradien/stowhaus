// Packlistor. Använder h(), api(), run(), show(), route() och adult() från app.js.
async function packingView() {
  const lists = await api('/packing');
  const name = h('input', {required: true, maxlength: 80, placeholder: 'T.ex. Fjällresan'});
  show(h('h1', {}, 'Packlistor'),
    lists.length ? lists.map(l => h('a', {class: 'card', href: '#/packing/' + l.id}, h('div', {class: 'grow'}, h('b', {}, l.name),
      h('div', {class: 'mut'}, l.total ? `${l.done} av ${l.total} framplockade` : 'Tom lista')))) : emptyState('backpack', 'Inga listor än.'),
    adult() && h('form', {class: 'card', onsubmit: run(async () => {
      location.hash = '#/packing/' + (await api('/packing', 'POST', {name: name.value})).id;
    })}, h('label', {}, 'Ny packlista'), name, h('button', {class: 'primary wide'}, 'Skapa')));
}

async function packListView(id) {
  const [list, boxes, {assets}] = await Promise.all([api('/packing/' + id), api('/boxes'), api('/assets')]);
  const done = list.items.filter(i => i.done).length;
  const again = () => packListView(id);
  const rows = list.items.map(i => h('div', {class: i.done ? 'thing out' : 'thing'}, h('div', {class: 'row'},
    h('input', {type: 'checkbox', class: 'tick', checked: !!i.done, 'aria-label': 'Framplockad: ' + i.name, onchange: run(async e => {
      await api(`/packitems/${i.id}/done`, 'POST', {done: e.target.checked}); await again();
    })}),
    h('div', {class: 'grow'}, h('span', {class: 'name'}, i.name), i.href ? h('div', {class: 'sub'}, h('a', {href: i.href}, i.where)) : null),
    adult() && h('button', {type: 'button', class: 'small', 'aria-label': 'Ta bort ' + i.name, onclick: run(async () => {
      await api('/packitems/' + i.id, 'DELETE'); await again();
    })}, ico('x', 'solo')))));

  // Sök bland det ni redan har lagt in, eller lägg till egen text.
  const add = async body => { await api(`/packing/${id}/items`, 'POST', body); await again(); document.getElementById('pack-q')?.focus(); };
  const known = [
    ...boxes.flatMap(b => b.items.map(i => ({name: i.name, where: `Låda ${b.id}: ${b.name}`, body: {item_id: i.id}}))),
    ...assets.map(a => ({name: a.name, where: a.place || 'Inventarier', body: {asset_id: a.id}}))];
  const hits = h('div', {class: 'chips'});
  const q = h('input', {id: 'pack-q', maxlength: 120, placeholder: 'T.ex. skidvantar', autocomplete: 'off', oninput: () => {
    const s = q.value.trim().toLowerCase();
    hits.replaceChildren(...(s ? known.filter(k => k.name.toLowerCase().includes(s)).slice(0, 8) : [])
      .map(k => h('button', {type: 'button', class: 'chip', onclick: run(() => add(k.body))}, `${k.name} · ${k.where}`)));
  }});
  const box = h('select', {'aria-label': 'Lägg till en hel låda', onchange: run(() => add({box_id: +box.value}))},
    h('option', {value: ''}, 'Lägg till en hel låda…'), boxes.filter(b => b.count).map(b => h('option', {value: b.id}, `${b.id}. ${b.name} (${b.count})`)));

  show(backLink('#/packing', 'Alla listor'), h('h1', {}, list.name),
    h('p', {class: 'mut'}, `${done} av ${list.items.length} framplockade`),
    list.items.length ? h('div', {class: 'card list'}, rows) : emptyState('list-checks', 'Inget på listan än.'),
    adult() && h('form', {class: 'card', onsubmit: run(async () => { if (q.value.trim()) await add({name: q.value}); })},
      h('label', {}, 'Lägg till'), q, hits, h('button', {class: 'wide'}, 'Lägg till som egen text'), box),
    done ? h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      if (confirm('Bocka ur allt, så att listan kan användas igen?')) { await api(`/packing/${id}/reset`, 'POST'); await again(); }
    })}, ico('rotate-ccw'), 'Börja om') : null,
    adult() && h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      if (confirm(`Lägga listan ${list.name} i papperskorgen?`)) { await api('/packing/' + id, 'DELETE'); location.hash = '#/packing'; }
    })}, 'Ta bort listan'));
}
