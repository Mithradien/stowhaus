// Smart hem. Använder h(), api(), run(), show(), when() och adult() från app.js.
async function smartView() {
  const {ready, low, at, devices} = await api('/smart');
  const title = h('h1', {}, 'Smart hem');
  if (!ready && !devices.length) {
    show(title, h('p', {}, 'Här visas alla prylar i Home Assistant, med batterinivå och vilka som inte svarar.'),
      h('p', {class: 'mut'}, admin() ? 'Lägg in adress och nyckel under ⚙️ → Home Assistant.' : 'En admin behöver koppla in Home Assistant under inställningar.'),
      admin() ? h('a', {class: 'btn primary wide', href: '#/settings'}, 'Till inställningar') : null);
    return;
  }
  const isLow = d => d.battery != null && d.battery <= low;
  const q = h('input', {type: 'search', placeholder: 'Sök namn, rum, märke…', oninput: draw});
  const only = h('select', {'aria-label': 'Visa', onchange: draw},
    [['', `Alla (${devices.length})`], ['low', `Lågt batteri (${devices.filter(isLow).length})`], ['off', `Svarar inte (${devices.filter(d => d.offline).length})`]]
      .map(([v, t]) => h('option', {value: v}, t)));
  const list = h('div', {});
  const card = d => h('div', {class: 'card'}, h('b', {}, d.name),
    h('div', {class: 'mut'}, [d.maker, d.model, d.sw && 'version ' + d.sw].filter(Boolean).join(' · ')),
    d.battery != null ? h('span', {class: isLow(d) ? 'tag warn' : 'tag'}, `🔋 ${d.battery} %`) : null,
    d.offline ? h('span', {class: 'tag warn'}, 'svarar inte') : null,
    d.linked ? h('a', {class: 'btn wide', href: '#/thing/' + d.linked}, 'Visa i inventarier')
      : adult() ? h('button', {type: 'button', class: 'wide', onclick: run(async () => {
        location.hash = '#/thing/' + (await api(`/smart/${encodeURIComponent(d.id)}/asset`, 'POST')).id;
      })}, '+ Lägg in i inventarier') : null);
  function draw() {
    const s = q.value.trim().toLowerCase();
    const hits = devices.filter(d => (only.value !== 'low' || isLow(d)) && (only.value !== 'off' || d.offline)
      && (!s || `${d.name} ${d.area} ${d.maker} ${d.model}`.toLowerCase().includes(s)));
    const rooms = [...new Set(hits.map(d => d.area))];
    list.replaceChildren(...(hits.length ? rooms.flatMap(room => {
      const inRoom = hits.filter(d => d.area === room);
      return [h('h2', {}, `${room || 'Inget rum'} (${inRoom.length})`), ...inRoom.map(card)];
    }) : [h('p', {class: 'mut'}, devices.length ? 'Ingen träff.' : 'Inget hämtat än.')]));
  }
  draw();
  show(title, at ? h('p', {class: 'mut'}, 'Hämtat ' + when(at)) : null,
    adult() && ready ? h('button', {type: 'button', class: 'primary wide', onclick: run(async e => {
      const button = e.currentTarget;
      button.disabled = true; button.textContent = 'Hämtar…';
      try { await api('/smart/sync', 'POST'); await smartView(); }
      finally { button.disabled = false; button.textContent = '🔄 Hämta från Home Assistant'; }
    })}, '🔄 Hämta från Home Assistant') : null,
    q, only, list);
}
