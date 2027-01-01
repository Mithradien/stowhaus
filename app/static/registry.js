// Sidregister: varje sida anmäler sig här, så att route() och menyerna inte behöver känna till den.
//   registerPage('pantry', {view: arg => pantryView(arg), tab: 'pantry', adults: false, menu: 'Skafferi', icon: 'archive'});
//   registerTab('pantry', '#/pantry', 'Skafferi');
// tab: fliken som ska lysa ('home', 'boxes', 'inventory', 'smart', en egen, 'settings' för gruppen
// Inställningar längst ned i sidomenyn, eller '' för ingen).
// adults: true (eller en funktion av arg) stänger sidan för barn, och döljer den i menyn.
// menu: rubriken i datorns sidomeny, under sin flik. Utan menu syns sidan inte där.
const PAGES = {};
const TABS = [];

function registerPage(name, {view, tab = '', adults = false, menu = '', icon = ''}) {
  if (PAGES[name]) throw new Error('Sidan finns redan: ' + name);
  PAGES[name] = {view, tab, adults, menu, icon};
}

// En flik syns överst på mobilen och i sidomenyn på datorn.
function registerTab(id, href, label, {adults = false, icon = ''} = {}) {
  TABS.push({id, href, label, adults, icon});
  const a = document.createElement('a');
  a.href = href;
  a.id = 'tab-' + id;
  a.append(...(icon ? [ico(icon)] : []), label);
  document.querySelector('.tabs').append(a);
}

// Ett kort på översikten: load() hämtar, draw(data) ritar. adults: true visar det inte för barn.
const CARDS = [];
const registerCard = ({load, draw, adults = false}) => CARDS.push({load, draw, adults});

const lockedPage = (page, arg) => typeof page.adults === 'function' ? page.adults(arg) : page.adults;

registerTab('home', '#/', 'Översikt', {icon: 'house'});
registerTab('boxes', '#/boxes', 'Förråd', {icon: 'package'});
registerTab('inventory', '#/inventory', 'Inventarier', {icon: 'armchair'});
registerTab('smart', '#/smart', 'Smart hem', {icon: 'battery'});
registerTab('shopping', '#/shopping', 'Inköpslista', {icon: 'shopping-cart'});
