// Sidregister: varje sida anmäler sig här, så att route() och menyerna inte behöver känna till den.
//   registerPage('pantry', {view: arg => pantryView(arg), tab: 'pantry', adults: false, menu: '🥫 Skafferi'});
//   registerTab('pantry', '#/pantry', 'Skafferi');
// tab: fliken som ska lysa ('home', 'boxes', 'inventory', 'smart', en egen, 'settings' för gruppen
// Inställningar längst ned i sidomenyn, eller '' för ingen).
// adults: true (eller en funktion av arg) stänger sidan för barn, och döljer den i menyn.
// menu: rubriken i datorns sidomeny, under sin flik. Utan menu syns sidan inte där.
const PAGES = {};
const TABS = [];

function registerPage(name, {view, tab = '', adults = false, menu = ''}) {
  if (PAGES[name]) throw new Error('Sidan finns redan: ' + name);
  PAGES[name] = {view, tab, adults, menu};
}

// En flik syns överst på mobilen och i sidomenyn på datorn.
function registerTab(id, href, label, {adults = false} = {}) {
  TABS.push({id, href, label, adults});
  const a = document.createElement('a');
  a.href = href;
  a.id = 'tab-' + id;
  a.textContent = label;
  document.querySelector('.tabs').append(a);
}

// Ett kort på översikten: load() hämtar, draw(data) ritar. adults: true visar det inte för barn.
const CARDS = [];
const registerCard = ({load, draw, adults = false}) => CARDS.push({load, draw, adults});

const lockedPage = (page, arg) => typeof page.adults === 'function' ? page.adults(arg) : page.adults;

registerTab('home', '#/', 'Översikt');
registerTab('boxes', '#/boxes', 'Förråd');
registerTab('inventory', '#/inventory', 'Inventarier');
registerTab('smart', '#/smart', 'Smart hem');
registerTab('shopping', '#/shopping', '🛒 Inköpslista');
