// Gemensamt för listvyerna: hopfällbara sammanfattningsrader och redigeringsmodalen.
// Använder h(), route() och me från de andra filerna.

// Datumtexten på en räkningsrad. Bara obetalda förfaller: en betald visar sitt fakturadatum, och statusen
// står redan i etiketten bredvid. automatic (autogiro eller betalas via lån) blir aldrig förfallen.
function billDate(e, today, automatic) {
  if (e.status === 'paid' || !e.due_date) return e.date;
  return (!automatic && e.due_date < today ? 'förfallen ' : 'förfaller ') + e.due_date;
}
if (typeof module !== 'undefined') module.exports = {billDate};

// Ritar om efter en ändring utan att tappa bort sig: samma rullningsläge, och fokus tillbaka på knappen med focusId.
async function redraw(focusId, draw = route) {
  const y = scrollY;
  await draw();
  scrollTo(0, y);
  if (focusId) document.getElementById(focusId)?.focus({preventScroll: true});
}

// Redigeringsmodalen. build(done) ger innehållet först när den öppnas, så en stängd modal lämnar inga osparade
// ändringar kvar. done(draw) ritar om efter en sparad ändring. Stängs med ✕, Escape eller klick utanför.
function modal(title, build) {
  const opener = document.activeElement;
  // öppnad från en knapp inne i en rad utan eget id: efter en omritning går fokus till radens namn
  const backTo = opener?.id || opener?.closest('.foldrow')?.querySelector('.foldlink')?.id;
  let closing = false, pressedOutside = false;
  const close = async () => {
    if (closing) return;
    closing = true;
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
      node.classList.add('closing');
      await node.animate({opacity: [1, 0], transform: ['none', 'scale(.95)']}, {duration: 140, easing: 'ease-in', fill: 'forwards'}).finished;
    }
    node.close();
    node.remove();
    if (opener?.isConnected) opener.focus({preventScroll: true});
  };
  // klick på den skuggade bakgrunden har själva dialogen som mål, men ligger utanför dess ruta
  const outside = e => {
    const r = node.getBoundingClientRect();
    return e.target === node && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom);
  };
  const node = h('dialog', {class: 'modal', 'aria-label': title,
    oncancel: e => { e.preventDefault(); close(); }, onclose: () => node.remove(),
    // en markering som börjar i ett fält och släpps utanför ska inte stänga
    onpointerdown: e => { pressedOutside = outside(e); },
    onclick: e => { if (pressedOutside && outside(e)) close(); }},
    h('div', {class: 'modalhead'}, h('h2', {}, title),
      h('button', {type: 'button', class: 'small', 'aria-label': 'Stäng', onclick: close}, ico('x', 'solo'))),
    build(draw => redraw(backTo, draw)));
  view.append(node);  // ligger i vyn så att den försvinner om sidan byts
  node.showModal();
}

// Utfällda rader sparas per lista, användare och enhet. Alla är minimerade från början.
const foldMemory = new Map();  // minns även när lagringen är spärrad, tills sidan laddas om
function foldState(key) {
  if (!foldMemory.has(key)) {
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(key)) || []; } catch { /* spärrad eller trasig lagring */ }
    foldMemory.set(key, new Set(Array.isArray(saved) ? saved : []));
  }
  return foldMemory.get(key);
}

// En lista med hopfällbara rader och knappen "Minimera alla / Expandera alla" (all), som gäller raderna som visas.
// oneLine: en hopfälld rad är alltid en enda rad; namnet kortas och sekundära uppgifter göms när det är trångt.
// Anropa clear() innan samma lista ritas om, t.ex. efter ett filterbyte.
function foldList(name, {oneLine = false} = {}) {
  const key = `stowhaus.${name}.open.${me.id}`;
  const open = foldState(key);
  const rows = [];
  const save = () => { try { localStorage.setItem(key, JSON.stringify([...open])); } catch { /* bara i minnet */ } };
  const allOpen = () => rows.every(x => open.has(x.id));
  const label = () => { all.textContent = allOpen() ? 'Minimera alla' : 'Expandera alla'; all.hidden = !rows.length; };
  const all = h('button', {type: 'button', class: 'small foldall', onclick: () => {
    const next = !allOpen();
    rows.forEach(x => x.set(next));
    save();
    label();
  }});
  label();

  // onTitle: gör namnet klickbart (öppnar oftast modalen). warn: text bredvid en varningsikon.
  // Namn och chevron är syskon, så ett klick på det ena når aldrig det andra.
  function row({id, title, onTitle, badges, warn, amount, meta, body}) {
    const domId = `fold-${name}-${id}`;
    const inner = h('div', {class: 'foldbody', id: domId + '-body'}, h('div', {}, body));
    const toggle = h('button', {type: 'button', class: 'foldtoggle', id: domId + '-toggle', 'aria-controls': domId + '-body',
      onclick: () => { set(!open.has(id)); save(); label(); }});
    const tags = [badges, warn ? h('span', {class: 'tag warn'}, ico('triangle-alert'), warn) : null].flat(Infinity).filter(Boolean);
    const node = h('div', {class: oneLine ? 'card foldrow oneline' : 'card foldrow'},
      h('div', {class: 'foldhead'},
        h('div', {class: 'foldmain'},
          h('div', {class: 'foldname'},
            onTitle ? h('button', {type: 'button', class: 'foldlink', id: domId, 'aria-haspopup': 'dialog', title: oneLine ? title : null, onclick: onTitle}, title) : h('b', {}, title),
            tags.length ? h('div', {class: 'foldtags'}, tags) : null),
          amount != null || meta ? h('div', {class: 'foldside'},
            amount != null ? h('b', {class: 'foldamount'}, amount) : null,
            meta ? h('div', {class: 'mut'}, meta) : null) : null),
        toggle),
      inner);
    const set = next => {
      open[next ? 'add' : 'delete'](id);
      node.classList.toggle('open', next);
      inner.inert = !next;
      toggle.setAttribute('aria-expanded', String(next));
      toggle.setAttribute('aria-label', `${next ? 'Minimera' : 'Expandera'} ${title}`);
    };
    set(open.has(id));
    rows.push({id, set});
    label();
    return node;
  }
  return {row, all, clear: () => { rows.length = 0; label(); }};
}
