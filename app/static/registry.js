// Sidregister: varje sida anmäler sig här, så att route() inte behöver känna till den.
//   registerPage('pantry', {view: arg => pantryView(arg), tab: 'pantry', adults: false});
//   registerTab('pantry', '#/pantry', 'Skafferi');
// tab: fliken som ska lysa ('home', 'boxes', 'inventory', 'smart', en egen eller '' för ingen).
// adults: true (eller en funktion av arg) stänger sidan för barn.
const PAGES = {};

function registerPage(name, {view, tab = '', adults = false}) {
  if (PAGES[name]) throw new Error('Sidan finns redan: ' + name);
  PAGES[name] = {view, tab, adults};
}

function registerTab(id, href, label) {
  const a = document.createElement('a');
  a.href = href;
  a.id = 'tab-' + id;
  a.textContent = label;
  document.querySelector('.tabs').append(a);
}
