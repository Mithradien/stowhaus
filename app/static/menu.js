// Sidomenyn på breda skärmar (se app.css). Byggs ur registry.js. Använder h(), me, adult(), ROLES och logout() från app.js.
const sidebar = document.querySelector('.side');

// Husbudgets underlänkar går att fälla ihop. Valet sparas per webbläsare.
const FOLD_KEY = 'stowhaus.menu.budget';
let shownPage = null;      // senast ritade sidan
let forcedOpen = false;    // öppnad för att man gick in på en undersida

const savedOpen = () => { try { return localStorage.getItem(FOLD_KEY) !== 'closed'; } catch { return true; } };
const saveOpen = open => { try { localStorage.setItem(FOLD_KEY, open ? 'open' : 'closed'); } catch { /* lagring avstängd */ } };

function hideMenu() {
  shownPage = null;
  document.body.classList.remove('side-on');
  sidebar.replaceChildren();
}

// page: sidan som visas, tab: fliken den hör till
function drawMenu(page, tab) {
  const allowed = x => adult() || !(typeof x.adults === 'function' ? x.adults() : x.adults);
  const pages = Object.entries(PAGES).filter(([name, p]) => p.menu && name !== 'settings' && allowed(p));
  const link = (href, label, on, cls = '') => h('a', {href, class: cls + (on ? ' on' : ''), 'aria-current': on ? 'page' : null}, label);
  const sub = ([name, p]) => link('#/' + name, p.menu, name === page, 'sub');
  // en sida med egen rad i menyn markeras där, annars fliken den hör till
  const ownRow = page === 'settings' || pages.some(([name]) => name === page);
  const tabs = TABS.filter(t => allowed(t));
  const rest = pages.filter(([, p]) => !tabs.some(t => t.id === p.tab));

  for (const t of TABS) document.getElementById('tab-' + t.id).hidden = !allowed(t);
  // bara vid sidbyte, annars skulle pilen inte gå att stänga på en undersida
  if (page !== shownPage) forcedOpen = pages.some(([name, p]) => name === page && p.tab === 'budget');
  shownPage = page;
  const group = t => {
    const top = link(t.href, t.label, t.id === tab && !ownRow, t.id === tab ? 'top here' : 'top');
    const subs = pages.filter(([, p]) => p.tab === t.id).map(sub);
    if (t.id !== 'budget') return h('div', {class: 'group'}, top, subs);
    const open = forcedOpen || savedOpen();
    const toggle = () => {
      saveOpen(!open);
      forcedOpen = false;
      drawMenu(page, tab);
      sidebar.querySelector('.fold').focus();
    };
    return h('div', {class: 'group'},
      h('div', {class: 'head'}, top,
        h('button', {type: 'button', class: 'fold', 'aria-expanded': String(open), 'aria-controls': 'sub-budget',
          'aria-label': 'Undermeny för Husbudget', title: open ? 'Fäll ihop' : 'Visa', onclick: toggle}, open ? '▾' : '▸')),
      h('div', {id: 'sub-budget', hidden: !open}, subs));
  };
  const scrolled = sidebar.querySelector('nav')?.scrollTop;
  sidebar.replaceChildren(
    h('a', {href: '#/', class: 'brand'}, '📦 Stowhaus'),
    h('nav', {'aria-label': 'Huvudmeny'},
      tabs.map(group),
      rest.length ? h('div', {class: 'group'}, h('span', {class: 'top'}, 'Övrigt'), rest.map(sub)) : null),
    h('div', {class: 'who'},
      link('#/settings', '⚙️ Inställningar', page === 'settings'),
      h('div', {class: 'mut'}, `${me.name} · ${ROLES.find(r => r[0] === me.role)[1]}`),
      h('button', {type: 'button', class: 'small', onclick: run(logout)}, 'Logga ut')));
  if (scrolled) sidebar.querySelector('nav').scrollTop = scrolled;
  document.body.classList.add('side-on');
}
