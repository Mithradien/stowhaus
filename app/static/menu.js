// Sidomenyn på breda skärmar (se app.css). Byggs ur registry.js. Använder h(), me, adult(), ROLES och logout() från app.js.
const sidebar = document.querySelector('.side');

// Flikarnas underlänkar går att fälla ihop. Valet sparas per flik och webbläsare.
const foldKey = id => 'stowhaus.menu.' + id;
let shownPage = null;      // senast ritade sidan
let forcedOpen = null;     // fliken som öppnats för att man gick in på en av dess undersidor

const savedOpen = id => { try { return localStorage.getItem(foldKey(id)) !== 'closed'; } catch { return true; } };
const saveOpen = (id, open) => { try { localStorage.setItem(foldKey(id), open ? 'open' : 'closed'); } catch { /* lagring avstängd */ } };

function hideMenu() {
  shownPage = null;
  document.body.classList.remove('side-on');
  sidebar.replaceChildren();
}

// page: sidan som visas, tab: fliken den hör till
function drawMenu(page, tab) {
  const allowed = x => adult() || !(typeof x.adults === 'function' ? x.adults() : x.adults);
  const pages = Object.entries(PAGES).filter(([name, p]) => p.menu && name !== 'settings' && allowed(p));
  const link = (href, label, on, cls = '', icon = '') => h('a', {href, class: cls + (on ? ' on' : ''), 'aria-current': on ? 'page' : null}, icon ? ico(icon) : null, label);
  const sub = ([name, p]) => link('#/' + name, p.menu, name === page, 'sub', p.icon);
  // en sida med egen rad i menyn markeras där, annars fliken den hör till
  const ownRow = page === 'settings' || pages.some(([name]) => name === page);
  const tabs = TABS.filter(t => allowed(t));
  // Husbudget ligger direkt under Inventarier här. Mobilens flikar har kvar ordningen de registrerades i.
  const budget = tabs.findIndex(t => t.id === 'budget');
  if (budget >= 0) tabs.splice(tabs.findIndex(t => t.id === 'inventory') + 1, 0, ...tabs.splice(budget, 1));
  // Inställningar är ingen flik utan en egen grupp längst ned, med sina undersidor
  const settings = {id: 'settings', href: '#/settings', label: 'Inställningar', icon: 'settings'};
  const rest = pages.filter(([, p]) => p.tab !== settings.id && !tabs.some(t => t.id === p.tab));

  for (const t of TABS) document.getElementById('tab-' + t.id).hidden = !allowed(t);
  // bara vid sidbyte, annars skulle pilen inte gå att stänga på en undersida
  if (page !== shownPage) forcedOpen = pages.find(([name]) => name === page)?.[1].tab ?? null;
  shownPage = page;
  const group = t => {
    const on = t === settings ? page === 'settings' : t.id === tab && !ownRow;
    const top = link(t.href, t.label, on, t.id === tab ? 'top here' : 'top', t.icon);
    const subs = pages.filter(([, p]) => p.tab === t.id).map(sub);
    if (!subs.length) return h('div', {class: 'group'}, top);
    const open = forcedOpen === t.id || savedOpen(t.id);
    const id = 'sub-' + t.id;
    const toggle = () => {
      saveOpen(t.id, !open);
      if (forcedOpen === t.id) forcedOpen = null;
      drawMenu(page, tab);
      sidebar.querySelector(`[aria-controls="${id}"]`).focus();
    };
    return h('div', {class: 'group'},
      h('div', {class: top.classList.contains('on') ? 'head on' : 'head'}, top,
        h('button', {type: 'button', class: 'fold', 'aria-expanded': String(open), 'aria-controls': id,
          'aria-label': 'Undermeny för ' + t.label, title: open ? 'Fäll ihop' : 'Visa', onclick: toggle}, ico(open ? 'chevron-down' : 'chevron-right', 'solo'))),
      h('div', {id, hidden: !open}, subs));
  };
  const scrolled = sidebar.querySelector('nav')?.scrollTop;
  sidebar.replaceChildren(
    h('a', {href: '#/', class: 'brand'}, ico('package'), 'Stowhaus'),
    h('nav', {'aria-label': 'Huvudmeny'},
      tabs.map(group),
      rest.length ? h('div', {class: 'group'}, h('span', {class: 'top'}, 'Övrigt'), rest.map(sub)) : null),
    h('div', {class: 'who'},
      group(settings),
      h('div', {class: 'mut'}, `${me.name} · ${ROLES.find(r => r[0] === me.role)[1]}`),
      h('button', {type: 'button', class: 'small', onclick: run(logout)}, 'Logga ut')));
  if (scrolled) sidebar.querySelector('nav').scrollTop = scrolled;
  document.body.classList.add('side-on');
}
