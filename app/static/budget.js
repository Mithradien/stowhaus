// Husbudget. Använder h(), api(), run(), show(), route(), me, kr(), amount() och today() från de andra filerna.
const BUDGET_PERIODS = {monthly: 'varje månad', quarterly: 'varje kvartal', yearly: 'varje år'};
const BUDGET_KINDS = {bill: 'Räkning', purchase: 'Inköp', recurring_instance: 'Återkommande'};
let budgetMonth = '';                                      // vald månad, gemensam för vyerna
let budgetYear = '';                                       // årsöversikten: tomt = senaste 12 månaderna
const billFilter = {month: '', category: '', status: '', type: '', recipient: ''};  // minns valet medan appen är öppen
let budgetDraft = null;                                    // inskannad fil som väntar på godkännande
let budgetAddOpen = false;                                 // översiktens "Lägg till utgift" öppnar formuläret direkt
let budgetView_ = 'shared';                                // vyväljaren: 'mine' eller 'shared'
let budgetPeople = [];                                     // de vuxna, hämtas när en sida ritas
let budgetMembers = [];                                    // alla i hushållet, med lön och ekonomival
let personFilter = '';                                     // vald person i listorna
let loanFilter = '';                                       // vald lånetyp, tomt = alla grupperade
let recurringFilter = '';                                  // löpande räkningar: tomt = alla, annars fixed/subscription
const RECURRING_KINDS = {fixed: 'Fast kostnad', subscription: 'Abonnemang'};
const BILLING_KINDS = {one_off: 'Engångsköp', ...RECURRING_KINDS, loan_credit: 'Lån/kredit'};
const PAYMENT_METHODS = {manual: 'Betalas för hand', autogiro: 'Autogiro', efaktura: 'E-faktura'};
const PURCHASE_LOAN = 'Kreditköp / Delbetalning';
const TAG_LABEL = 'Taggar (separera med komma)';
const BUCKET_LABELS = {lan: 'Lån & krediter', abonnemang: 'Abonnemang', grundfasta: 'Övriga fasta kostnader'};
const LOAN_TYPES = ['Bostadslån', 'Billån', 'Privatlån / Blancolån', 'Studielån (CSN)', 'SMS-lån / Snabblån', PURCHASE_LOAN, 'Annat lån'];

const budgetTitle = m => new Date(m + '-15').toLocaleDateString('sv-SE', {month: 'long', year: 'numeric'});
const stepMonth = (m, n) => new Date(+m.slice(0, 4), +m.slice(5) - 1 + n, 15).toLocaleDateString('sv-SE').slice(0, 7);
const budgetInput = v => v == null ? '' : String(v).replace('.', ',');

registerTab('budget', '#/budget', 'Husbudget', {adults: true, icon: 'wallet'});
registerPage('budget', {tab: 'budget', adults: true, menu: 'Översikt', icon: 'chart-column', view: () => budgetView()});
registerPage('budgethome', {tab: 'budget', adults: true, menu: 'Hushåll', icon: 'users', view: () => budgetHouseholdView()});
registerPage('budgetincome', {tab: 'budget', adults: true, menu: 'Inkomster', icon: 'banknote', view: () => budgetIncomeView()});
registerPage('budgetyear', {tab: 'budget', adults: true, menu: 'Årsöversikt', icon: 'trending-up', view: () => budgetYearView()});
registerPage('budgetfixed', {tab: 'budget', adults: true, menu: 'Fasta kostnader', icon: 'house', view: () => budgetRecipientView()});
// en flik under Räkningar, därför inget eget menyval
registerPage('budgetrunning', {tab: 'budget', adults: true, view: () => budgetRecurringView()});
// abonnemangen ligger numera bland de löpande räkningarna, gamla länkar hamnar där
registerPage('budgetsubs', {tab: 'budget', adults: true, view: () => { recurringFilter = 'subscription'; location.replace('#/budgetrunning'); }});
registerPage('budgetloans', {tab: 'budget', adults: true, menu: 'Lån & krediter', icon: 'credit-card', view: () => budgetCreditView()});
// gamla bokmärken till Kreditköp: byt adressen utan ett extra steg i historiken
registerPage('budgetcredit', {tab: 'budget', adults: true, view: () => location.replace('#/budgetloans')});
registerPage('budgetbills', {tab: 'budget', adults: true, menu: 'Räkningar & inköp', icon: 'receipt', view: () => budgetBillsView()});
registerPage('budgetprices', {tab: 'budget', adults: true, menu: 'Prishistorik', icon: 'tag', view: () => budgetPriceView()});

// Vyväljaren och, på smala skärmar, flikarna inom Husbudget. På datorn döljs flikarna (app.css): där finns alla sidor i sidomenyn.
function budgetNav(on) {
  if (budgetDraft && budgetDraft.by !== me.id) budgetDraft = null;  // någon annan har loggat in på samma enhet
  return h('div', {},
    h('div', {class: 'chips budgetview', role: 'group', 'aria-label': 'Vy'}, [['mine', 'Min budget'], ['shared', 'Gemensam']].map(([view, text]) =>
      h('button', {type: 'button', class: 'chip', 'aria-pressed': String(budgetView_ === view), onclick: () => { budgetView_ = view; route(); }}, text))),
    h('nav', {class: 'chips budgetpages', 'aria-label': 'Husbudget'}, [['budget', 'Översikt'], ['budgethome', 'Hushåll'], ['budgetincome', 'Inkomster'], ['budgetyear', 'Årsöversikt'], ['budgetfixed', 'Fasta kostnader'],
      ['budgetloans', 'Lån & krediter'], ['budgetbills', 'Räkningar & inköp'], ['budgetorders', 'Orderbekräftelser'], ['budgetprices', 'Prishistorik']].map(([page, text]) =>
      h('a', {class: 'chip', href: '#/' + page, 'aria-current': page === on ? 'page' : null}, text))));
}

// ---------- taggar och Fasta kostnader ----------
const tagChip = (tag, onclick, text = tag, pressed = null) =>
  h('button', {type: 'button', class: 'chip', 'aria-pressed': pressed, onclick}, text);
// taggarna på en listrad, klick visar allt med samma tagg i vald månad
const tagChips = tags => tags ? tags.split(',').map(t => tagChip(t, () => tagModal([t]), '#' + t)) : null;

function tagModal(first) {
  const month = budgetMonth || today().slice(0, 7);
  let chosen = first;
  modal(`Taggar · ${budgetTitle(month)}`, () => {
    const body = h('div', {'aria-live': 'polite'});
    const draw = run(async () => {
      const found = await budgetApi(`/budget/tags?m=${month}` + chosen.map(t => '&tag=' + encodeURIComponent(t)).join(''));
      body.replaceChildren(
        h('div', {class: 'chips', role: 'group', 'aria-label': 'Valda taggar'}, chosen.map(t =>
          tagChip(t, () => { chosen = chosen.filter(x => x !== t); draw(); }, [`#${t}`, ico('x', 'after')], 'true'))),
        h('p', {}, `${plural(found.posts.length, 'post', 'poster')} · `, h('b', {}, kr(found.total))),
        ...(found.related.length ? [h('h3', {}, 'Smalna av'),
          h('div', {class: 'chips'}, found.related.map(r =>
            tagChip(r.tag, () => { chosen = [...chosen, r.tag]; draw(); }, `#${r.tag} · ${kr(r.amount)}`))),
          h('p', {class: 'mut'}, 'En post med flera taggar syns under var och en, men räknas en gång i totalen.')] : []),
        ...found.posts.map(x => h('div', {class: 'fact'}, h('span', {}, x.title), h('span', {}, kr(x.amount)))));
    });
    draw();
    return [body];
  });
}

// Alla löpande räkningar i månaden, delade i hinkar som summerar till totalen.
function fixedCard(s) {
  const {total, buckets, posts} = s.fixed_costs;
  return h('div', {class: 'card'}, h('h2', {}, `Fasta kostnader · ${budgetTitle(s.month)}`),
    h('div', {class: 'total'}, kr(total)),
    Object.entries(BUCKET_LABELS).map(([key, label]) => {
      const rows = posts.filter(x => x.bucket === key);
      return h('details', {}, h('summary', {}, `${label}: `, h('b', {}, kr(buckets[key]))),
        rows.length ? rows.map(x => h('div', {class: 'fact'}, h('span', {}, x.title), h('span', {}, kr(x.amount))))
          : h('p', {class: 'mut'}, 'Inget den här månaden.'));
    }),
    s.tags.length ? h('div', {class: 'chips', role: 'group', 'aria-label': 'Taggar'},
      s.tags.map(t => tagChip(t.tag, () => tagModal([t.tag]), `#${t.tag} (${t.count})`))) : null);
}

// ---------- delning ----------
const POOLED = 'Gemensam (delas inte upp)';                // betalt ur gemensamma pengar, ingen skuld
const budgetApi = path => api(path + (path.includes('?') ? '&' : '?') + 'view=' + budgetView_);
const loadPeople = async () => {
  budgetMembers = await api('/budget/members');
  budgetPeople = budgetMembers.filter(p => p.adult);
};
const personName = id => budgetMembers.find(p => p.id === id)?.name;
// I Min budget gäller alltid jag själv: servern sorterar bort det som gäller en annan vuxen, och valet används inte.
const forPerson = rows => budgetView_ !== 'mine' && personFilter ? rows.filter(x => String(x.person ?? '') === personFilter) : rows;
// Listfiltret "Gäller person". Visas bara i Gemensam, och inte för den som är ensam i hushållet.
function personSelect(change) {
  if (budgetView_ === 'mine') return null;
  if (budgetMembers.length < 2) { personFilter = ''; return null; }
  if (personFilter && !personName(+personFilter)) personFilter = '';
  return h('select', {class: 'grow', 'aria-label': 'Gäller person', onchange: e => { personFilter = e.target.value; change(); }},
    [['', 'Alla personer'], ...budgetMembers.map(p => [p.id, p.name])]
      .map(([value, text]) => h('option', {value, selected: String(value) === personFilter}, text)));
}
const viewAmount = (x, full) => budgetView_ === 'mine' ? x.share : full;

function sharingTags(x) {
  const owner = personName(x.owner) || 'ägaren';
  const split = x.split_mode === 'common' ? null : x.split_mode === 'percent' ? `${budgetInput(x.split_value)} % till ${owner}`
    : x.split_mode === 'fixed' ? `${kr(x.split_value)} till ${owner}`
      : x.split_mode === 'salary' ? (x.salary_missing ? 'efter lön (lön saknas, delas lika)' : 'efter lön') : null;
  const person = personName(x.person) ? [ico('user'), personName(x.person)] : null;
  return h('div', {class: 'states'}, (x.visibility === 'private' ? [person, [ico('lock'), 'Privat']]
    : [person, x.shared_with ? `Gemensam ekonomi: ${owner} och ${personName(x.shared_with)}` : x.split_mode === 'common' ? 'Gemensam' : 'Delad',
      x.shared_with && x.split_mode === 'common' ? 'Gemensam (delas inte upp)' : split,
      personName(x.paid_by) ? 'betalas av ' + personName(x.paid_by) : null,
      budgetView_ === 'mine' ? 'din andel ' + kr(x.share) : null]).filter(Boolean).map(part => h('span', {class: 'tag place'}, part)));
}

// x: befintlig rad, eller tomt för en ny. Betalda månader följer kostnadens synlighet.
function sharingFields(x) {
  const {f, input, select} = budgetForm();
  const fresh = !x.id;
  const mine = fresh || x.owner == null || x.owner === me.id;
  const ownerId = x.owner ?? me.id;
  // en ny post förifylls med mitt ekonomival, annars med vyns förval
  const own = (fresh && budgetPeople.find(p => p.id === me.id)) || {};
  const joint = own.economy === 'joint' && own.partner;
  const pooled = own.economy === 'common';
  const kind = x.visibility === 'private' ? 'private' : x.shared_with ? 'joint' : x.visibility ? 'shared'
    : joint ? 'joint' : own.economy === 'private' ? 'private' : own.economy === 'equal' || pooled ? 'shared'
      : budgetView_ === 'mine' ? 'private' : 'shared';
  const owner = mine ? 'Din' : `${personName(x.owner) || 'Ägarens'}s`;
  const paid = x.paid_by ?? (fresh ? me.id : '');
  const locked = !mine || x.kind === 'recurring_instance' && !!(x.recurring_id || x.credit_id);
  const partners = budgetPeople.filter(p => p.id !== ownerId);
  const who = select('person', 'Gäller person (valfritt)', [['', 'Ingen särskild'], ...budgetMembers.map(p => [p.id, p.name])], x.person);
  const first = h('div', {class: 'row end'},
    // låst: privat förblir privat och delat förblir delat, men vem det delas med går att ändra
    select('visibility', 'Delas med', [['shared', 'Delad mellan alla vuxna'],
      ...(partners.length || kind === 'joint' ? [['joint', 'Gemensam ekonomi']] : []), ['private', 'Privat']]
      .filter(([v]) => !locked || (v === 'private') === (kind === 'private')), kind, {disabled: locked && kind === 'private'}));
  const partner = select('shared_with', mine ? 'Gemensam med' : `${personName(x.owner) || 'Ägaren'} delar med`,
    partners.map(p => [p.id, p.name]), x.shared_with ?? (joint || partners[0]?.id));
  const value = input('split_value', '', budgetInput(x.split_value ?? (kind === 'joint' && fresh ? own.split_value : null)), {inputmode: 'decimal'});
  const shared = h('div', {},
    partner,
    h('div', {class: 'row end'},
      select('split_mode', 'Fördelning', [['common', POOLED], ['equal', '50/50 (lika)'], ['salary', 'Efter lön'], ['percent', 'Anpassad (%)'], ['fixed', 'Anpassad (kr)']],
        x.split_mode || (kind === 'joint' && own.split_mode) || (kind === 'shared' && pooled && 'common') || 'equal', {'data-split': ''}),
      value),
    select('paid_by', 'Betalad av', [['', 'Inte angivet'], ...budgetPeople.map(p => [p.id, p.name])], paid));
  const pooledNote = h('p', {class: 'mut'}, 'Syns och räknas under Gemensam. Gäller posten en vuxen räknas den även i den personens Min budget, annars inte i Min budget.');
  shared.append(pooledNote);
  const payer = f.paid_by.parentElement;
  const custom = () => ['percent', 'fixed'].includes(f.split_mode.value);
  const show_ = () => {
    shared.hidden = f.visibility.value === 'private';
    partner.hidden = f.visibility.value !== 'joint';
    payer.hidden = f.split_mode.value === 'common';
    pooledNote.hidden = !payer.hidden;
    value.hidden = !custom();
    value.querySelector('label').textContent = `${owner} andel (${f.split_mode.value === 'percent' ? '%' : 'kr'})`;
  };
  f.visibility.addEventListener('change', show_);
  f.split_mode.addEventListener('change', show_);
  show_();
  const read = () => {
    const hidden = f.visibility.value === 'private';
    const share = !hidden && custom() ? amount(f.split_value) : null;
    if (!hidden && custom() && share === null) throw new Error('Ange andelen');
    return {visibility: hidden ? 'private' : 'shared', split_mode: hidden ? 'equal' : f.split_mode.value, split_value: share,
      shared_with: f.visibility.value === 'joint' && f.shared_with.value ? +f.shared_with.value : null,
      paid_by: !payer.hidden && f.paid_by.value ? +f.paid_by.value : null, person: f.person.value ? +f.person.value : null};
  };
  return {nodes: [who, first, shared], read};
}

// ---------- hushållet ----------
const ECONOMY = [['', 'Inte valt'], ['private', 'Privat'], ['common', POOLED], ['equal', 'Delad 50/50'], ['joint', 'Gemensam ekonomi']];

function memberForm(p, done) {
  const {f, input, select} = budgetForm();
  const partners = budgetPeople.filter(x => x.id !== p.id);
  const salary = input('salary', 'Lön per månad (kr, valfritt)', budgetInput(p.salary), {inputmode: 'decimal'});
  const economy = select('economy', 'Ekonomi', partners.length ? ECONOMY : ECONOMY.filter(([v]) => v !== 'joint'), p.economy);
  const value = input('split_value', `${p.name}s andel (%)`, budgetInput(p.split_value), {inputmode: 'decimal'});
  const joint = h('div', {},
    h('div', {class: 'row end'}, select('partner', 'Gemensam med', partners.map(x => [x.id, x.name]), p.partner ?? partners[0]?.id),
      select('split_mode', 'Fördelning', [['common', POOLED], ['equal', '50/50 (lika)'], ['salary', 'Efter lön'], ['percent', 'Anpassad (%)']], p.split_mode)),
    value);
  const show_ = () => {
    joint.hidden = f.economy.value !== 'joint';
    value.hidden = f.split_mode.value !== 'percent';
  };
  f.economy.addEventListener('change', show_);
  f.split_mode.addEventListener('change', show_);
  show_();
  const save = run(async () => {
    const together = f.economy.value === 'joint';
    await api('/budget/members/' + p.id, 'PUT', {salary: f.salary.value.trim() ? amount(f.salary) : null, economy: f.economy.value,
      partner: together ? +f.partner.value : null, split_mode: together ? f.split_mode.value : 'equal',
      split_value: together && f.split_mode.value === 'percent' ? amount(f.split_value) : null});
    await done();
  });
  return h('form', {onsubmit: save}, salary, economy, joint, h('button', {class: 'primary wide'}, 'Spara'));
}

function memberRow(folds, p) {
  if (!p.adult) return folds.row({id: p.id, title: p.name, badges: h('span', {class: 'tag'}, 'barn'), body: h('p', {class: 'mut'}, 'Barn har ingen lön eller ekonomival.')});
  const openEditor = () => modal(`Ändra ${p.name}`, done => memberForm(p, done));
  const economy = ECONOMY.find(([v]) => v === p.economy)?.[1];
  const partner = p.economy === 'joint' && personName(p.partner);
  return folds.row({id: p.id, title: p.name, onTitle: openEditor,
    amount: p.salary == null ? null : kr(p.salary) + '/mån', meta: p.salary == null ? 'ingen lön angiven' : null,
    warn: !p.linked && p.salary != null ? 'lönen saknas under Inkomster' : null,
    body: [
      h('div', {class: 'mut'}, 'Ekonomi: ' + (partner ? `${economy} med ${partner}` : economy)),
      p.linked ? h('p', {class: 'mut'}, ico('banknote'), 'Lönen finns under ', h('a', {href: '#/budgetincome'}, 'Inkomster'), '.')
        : p.salary != null ? h('p', {class: 'mut'}, 'Lönen finns inte under Inkomster än. Spara under Ändra för att lägga in den, eller koppla en inkomst du redan har under ',
          h('a', {href: '#/budgetincome'}, 'Inkomster'), '.') : null,
      h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: openEditor}, ico('pencil'), 'Ändra'))]});
}

async function budgetHouseholdView() {
  await loadPeople();
  const folds = foldList('members');
  show(h('h1', {}, 'Hushåll'), budgetNav('budgethome'),
    h('p', {class: 'mut'}, 'Lönen används för att fördela kostnader efter lön och syns för alla vuxna. Den läggs också in under Inkomster, och ändringar följer med åt båda hållen. '
      + 'Ekonomivalet förifyller delningen när personen lägger in något nytt.'),
    folds.all,
    budgetMembers.map(p => memberRow(folds, p)),
    h('p', {class: 'mut'}, me.role === 'admin' ? 'Nya personer läggs till som konton under Inställningar.' : 'Nya personer läggs till som konton av en administratör.'));
}

// Ett formulär byggt av rubriker och fält. f[nyckel] är elementet.
function budgetForm() {
  const f = {};
  const field = (key, label, el) => { f[key] = el; return h('div', {class: 'grow'}, h('label', {}, label), el); };
  return {f, field,
    input: (key, label, value, attrs = {}) => field(key, label, h('input', {value: value ?? '', ...attrs})),
    select: (key, label, options, chosen, attrs = {}) => field(key, label, h('select', attrs,
      options.map(([value, text]) => h('option', {value, selected: String(value) === String(chosen ?? '')}, text))))};
}
const categoryOptions = (categories, first = 'Välj kategori…') => [['', first], ...categories.map(c => [c.id, c.name])];

// "Hör till pryl": kostnaden räknas in i prylens ägandekostnad.
const assetOptions = assets => [['', 'Ingen'], ...assets.map(a => [a.id, a.name])];
const loadAssets = async () => (await api('/assets')).assets;

function required(f) {
  const value = amount(f.amount);
  if (value === null) throw new Error('Skriv ett belopp');
  if (!f.category_id.value) throw new Error('Välj en kategori');
  return {amount: value, category_id: +f.category_id.value};
}

// ---------- översikten ----------
// Nyckeltalsrutan överst, samma KpiCard som på startsidan.
const budgetStat = ({value, ...card}) => kpiCard({...card, value: money(value)});

// autogirot drar själv, så det räknas aldrig som förfallet
const overdue = x => !x.planned && x.payment_method !== 'autogiro' && !!x.due_date && x.due_date < today();

// Ändrar bara den valda månaden. Tom ändring återställer den.
const saveMonth = (x, month, change) => api(x.recurring_id ? `/budget/recurring/${x.recurring_id}/month/${month}`
  : `/budget/recipients/${x.recipient_id}/month/${month}`, 'PUT', {...change, ...(x.recurring_id ? {} : {visibility: x.visibility})});

// Åtgärderna på en återkommande rad som väntar på sin räkning.
function monthActions(x, month, key) {
  const set = change => run(async () => { await saveMonth(x, month, change); await redraw(`fold-due-${key}-toggle`); });
  if (x.skipped) return h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: set({})}, ico('undo-2'), 'Ta med igen'));
  const amount = h('input', {class: 'grow', inputmode: 'decimal', 'aria-label': `Belopp för ${x.title} bara denna månad`,
    value: budgetInput(x.full_amount ?? x.amount)});
  return h('div', {},
    h('form', {class: 'row', onsubmit: run(async () => {
      const value = num(amount);
      if (!(value >= 0 && value <= 1e9)) throw new Error('Skriv ett belopp');
      await set({amount: value})();
    })}, amount, h('button', {class: 'small'}, 'Ändra bara denna månad')),
    h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: set({skipped: true})}, ico('skip-forward'), 'Hoppa över månaden'),
      x.adjusted ? h('button', {type: 'button', class: 'small', onclick: set({})}, ico('undo-2'), 'Återställ belopp') : null));
}

// Kommande och obetalda som kompakta rader. Betald-knappen syns även på en hopfälld rad.
function dueRow(folds, x, month) {
  const late = overdue(x);
  const waiting = x.planned && !x.credit_id;
  const key = `${x.id ?? (x.credit_id ? 'kredit' + x.credit_id : x.recurring_id ? 'fast' + x.recurring_id : 'mottagare' + x.recipient_id + x.visibility)}-${month}`;
  const pay = run(async () => {
    if (x.credit_id && !x.status) await api(`/budget/credits/${x.credit_id}/pay`, 'POST', {month});
    else if (x.recurring_id && !x.status) await api(`/budget/recurring/${x.recurring_id}/pay`, 'POST', {month});
    else await api(`/budget/entries/${x.id}/status`, 'POST', {status: 'paid'});
    await redraw();
  });
  const info = [x.full_amount !== undefined && x.full_amount !== x.amount ? `din del av ${kr(x.full_amount)}` : null,
    x.category, personName(x.person),
    x.ocr_ref ? 'OCR ' + x.ocr_ref : null,
    x.estimate ? 'Senaste räkningens belopp. Räknas inte i månadssumman förrän räkningen finns.' : null].filter(Boolean).join(' · ');
  return folds.row({id: key, title: x.title, meta: x.due_date ? (waiting ? 'väntas ' : 'förfaller ') + x.due_date : 'inget förfallodatum',
    badges: [waiting ? h('span', {class: 'tag cat'}, 'återkommande') : null,
      x.skipped ? h('span', {class: 'tag'}, 'överhoppad') : x.adjusted ? h('span', {class: 'tag'}, 'justerad') : null,
      x.loan_type ? loanBadge(x.loan_type) : null, x.payment_method === 'autogiro' ? h('span', {class: 'tag'}, ico('refresh-cw'), 'autogiro') : null], warn: late ? 'förfallen' : null,
    amount: h('span', {class: 'duepay'}, h('span', {}, (x.estimate ? 'ca ' : '') + kr(x.amount)),
      x.skipped || x.estimate ? null : h('button', {type: 'button', class: 'small', 'aria-label': 'Markera som betald: ' + x.title, onclick: pay}, 'Markera betald')),
    body: [h('div', {class: 'mut'}, info || 'Inga fler uppgifter.'), waiting ? monthActions(x, month, key) : null]});
}

// Inkomst, kostnaderna som ring och hur stor del av inkomsten de tar.
function costCard(s) {
  const used = s.income ? s.total / s.income * 100 : 0;
  return h('div', {class: 'card'}, h('h2', {}, `${budgetView_ === 'mine' ? 'Min månadskostnad' : 'Månadskostnad'} · ${budgetTitle(s.month)}`),
    h('div', {class: 'donutwrap'},
      donut(COST_PARTS.map(([key, , color]) => [s.parts[key], color]),
        h('b', {class: money(s.total).length > 10 ? 'long' : ''}, money(s.total)), h('span', {class: 'mut'}, 'i månaden')),
      h('div', {class: 'legend'}, COST_PARTS.map(([key, label, color, href]) => h('a', {href},
        h('span', {}, h('i', {style: 'background:' + color}), label), h('b', {}, kr(s.parts[key])))))),
    s.income ? h('div', {class: 'usage'},
      h('div', {class: 'fact'}, h('span', {}, 'Inkomst'), h('span', {}, kr(s.income))),
      h('div', {class: 'fact'}, h('span', {}, 'Av inkomsten går åt'), h('b', {}, `${Math.round(used)} %`)),
      h('div', {class: 'bar', role: 'progressbar', 'aria-label': 'Budgetutnyttjande', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.min(100, Math.round(used))},
        h('div', {class: used > 100 ? 'over' : used > 90 ? 'tight' : '', style: `width:${Math.min(100, used)}%`})))
      : h('p', {class: 'mut'}, 'Ingen inkomst den här månaden. ', h('a', {href: '#/budgetincome'}, 'Lägg in inkomster')));
}

// ---------- översikten ----------
async function budgetView() {
  budgetMonth = budgetMonth || today().slice(0, 7);
  const [s, categories, radar] = await Promise.all([budgetApi('/budget/month?m=' + budgetMonth), api('/budget/categories'),
    budgetApi('/budget/radar'), loadPeople()]);
  const go = m => { budgetMonth = m; route(); };
  const top = Math.max(1, ...s.categories.map(c => c.amount));
  const unpaid = s.due.reduce((sum, x) => sum + x.amount, 0);
  const late = s.due.filter(overdue).length;
  const folds = foldList('due');
  const due = [...s.due, ...s.expected, ...s.skipped].map(x => dueRow(folds, x, s.month));
  const quick = (href, icon, label, onclick) => h('a', {class: 'dcard', href, onclick}, ico(icon), label);

  show(h('div', {class: 'bdash'}, h('h1', {}, 'Husbudget'), budgetNav('budget'),
    h('div', {class: 'row'},
      h('button', {type: 'button', 'aria-label': 'Föregående månad', onclick: () => go(stepMonth(s.month, -1))}, ico('chevron-left', 'solo')),
      h('h2', {class: 'grow month'}, budgetTitle(s.month)),
      h('button', {type: 'button', 'aria-label': 'Nästa månad', onclick: () => go(stepMonth(s.month, 1))}, ico('chevron-right', 'solo'))),
    h('div', {class: 'stats'},
      budgetStat({href: '#/budgetincome', tone: 'ok', icon: 'wallet', label: 'Kvar att leva på', value: s.left, warn: s.left < 0,
        note: s.income ? `av ${money(s.income)} i inkomst` : 'Ingen inkomst inlagd'}),
      budgetStat({tone: 'info', icon: 'receipt', label: budgetView_ === 'mine' ? 'Min månadskostnad' : 'Månadskostnad', value: s.total, note: budgetTitle(s.month)}),
      budgetStat({tone: 'warn', icon: 'calendar', label: 'Kvar att betala', value: unpaid, warn: late,
        note: late ? `${late} ${late === 1 ? 'förfallen' : 'förfallna'}` : `${s.due.length} st`}),
      budgetStat({href: '#/budgetloans', tone: 'violet', icon: 'credit-card', label: 'Lån & krediter', value: s.parts.credit, note: 'den här månaden'})),
    missingTerms(s.incomplete_credits),
    h('nav', {class: 'quick', 'aria-label': 'Snabbåtgärder'},
      quick('#/budgetbills', 'camera', 'Fota räkning'), quick('#/budgetloans', 'scan-line', 'Skanna avtal'),
      quick('#/budgetbills', 'plus', 'Lägg till utgift', () => { budgetAddOpen = true; })),
    h('div', {class: 'bcols'},
      h('div', {},
        h('section', {'aria-label': 'Kommande och obetalda'}, h('h2', {}, 'Kommande och obetalda'), folds.all,
          due.length ? due : emptyState('circle-check', 'Allt är betalt.')),
        s.debts ? h('div', {class: 'card'}, h('h2', {}, 'Vem är skyldig vem?'),
          s.debts.transfers.length ? s.debts.transfers.map(t => h('p', {}, `${t.creditor} ligger +${kr(t.amount)} mot ${t.debtor}`))
            : h('p', {class: 'mut'}, 'Ingen är skyldig någon något den här månaden.'),
          h('div', {class: 'mut'}, 'Räknar delade poster som markerats betalda, inte de gemensamma.'
            + (s.debts.without_payer ? ` ${s.debts.without_payer} betalda saknar betalare och är inte med.` : ''))) : null,
        radarCard(radar), bufferCard(s.buffer)),
      h('div', {},
        fixedCard(s),
        costCard(s),
        splitCard(s),
        h('div', {class: 'card'}, h('h2', {}, 'Per kategori'), s.categories.length ? s.categories.map(c => h('div', {},
          h('div', {class: 'fact'}, h('span', {}, c.name), h('span', {}, kr(c.amount))),
          h('div', {class: 'meter', 'aria-hidden': 'true'}, h('i', {style: `width:${Math.round(c.amount / top * 100)}%`})))) : h('p', {class: 'mut'}, 'Inget den här månaden.')),
        h('div', {class: 'card'}, h('h2', {}, 'Abonnemang & tjänster'),
          h('div', {class: 'fact'}, h('span', {}, 'Aktiva'), h('span', {}, s.subscriptions.count + ' st')),
          h('div', {class: 'fact'}, h('span', {}, `Månadskostnad ${budgetTitle(s.month)}`), h('span', {}, kr(s.subscriptions.monthly))),
          h('p', {}, h('a', {href: '#/budgetsubs'}, 'Visa abonnemangen'))),
        budgetExport('month=' + s.month + '&view=' + budgetView_, `Exportera CSV (${budgetTitle(s.month)})`),
        budgetCategories(categories)))));
}

// ---------- fördelning & split ----------
const SPLIT_GROUPS = [['equal', '50/50'], ['common', 'Gemensam'], ['private', 'Enskild'], ['other', 'Annan delning']];
const SPLIT_TYPES = {recurring: 'Återkommande', credit: 'Lån & krediter'};
let splitFilter = '';                                      // vald chip i listan, tomt = alla
let splitSearch = '';

// Privata poster finns bara i Min budget, så i Gemensam visas ingen siffra för Enskild.
const splitHidden = group => group === 'private' && budgetView_ !== 'mine';
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function splitCard(s) {
  const {groups, issues, total} = s.split;
  const line = ([key, label]) => key === 'other' && !groups.other.count ? null : h('span', {class: 'fact'},
    h('span', {}, label),
    splitHidden(key) ? h('span', {class: 'mut'}, 'bara i Min budget')
      : h('span', {}, h('span', {class: 'mut'}, plural(groups[key].count, 'post', 'poster') + ' · '), h('b', {}, kr(groups[key].amount))));
  return h('button', {type: 'button', class: 'card splitcard', id: 'splitcard', 'aria-haspopup': 'dialog',
    onclick: () => { splitFilter = ''; splitSearch = ''; splitList(s); }},
    h('span', {class: 'splithead'}, h('span', {class: 'splittitle'}, 'Fördelning & split'),
      issues.count ? h('span', {class: 'tag warn'}, ico('triangle-alert'), plural(issues.count, 'avvikelse', 'avvikelser')) : null),
    h('span', {class: 'mut'}, `Månadskostnad ${budgetTitle(s.month)}`),
    SPLIT_GROUPS.map(line),
    h('span', {class: 'mut'}, total.count ? `${budgetView_ === 'mine' ? 'Din andel. ' : ''}Visa ${plural(total.count, 'post', 'poster')} ›` : 'Inget den här månaden.'));
}

function splitBadge(x) {
  if (x.group === 'private') return [ico('lock'), 'Enskild'];
  if (x.group === 'common') return 'Gemensam';
  const owner = personName(x.owner) || 'ägaren';
  const rule = x.split_mode === 'salary' ? 'Efter lön' : x.split_mode === 'percent' ? `${budgetInput(x.split_value)} % till ${owner}`
    : x.split_mode === 'fixed' ? `${kr(x.split_value)} till ${owner}` : '50/50';
  return x.shared_with ? `${rule} · ${owner} och ${personName(x.shared_with)}` : rule;
}

function splitList(s) {
  const {items} = s.split;
  const matches = (x, key) => !key || (key === 'issues' ? x.issues.length > 0 : x.group === key);
  const chips = [['', 'Alla'], ...SPLIT_GROUPS.filter(([key]) => !splitHidden(key) && (key !== 'other' || s.split.groups.other.count)),
    ['issues', 'Avvikelser']];
  if (!chips.some(([key]) => key === splitFilter)) splitFilter = '';

  modal(`Fördelning & split · ${budgetTitle(s.month)}`, () => {
    const list = h('div', {});
    const status = h('p', {class: 'mut', role: 'status'});
    const group = h('div', {class: 'chips', role: 'group', 'aria-label': 'Filter'});
    const draw = () => {
      const needle = splitSearch.trim().toLocaleLowerCase('sv-SE');
      const wanted = items.filter(x => matches(x, splitFilter)
        && `${x.title} ${x.category}`.toLocaleLowerCase('sv-SE').includes(needle));
      for (const button of group.children) button.setAttribute('aria-pressed', String(button.dataset.key === splitFilter));
      status.textContent = `${wanted.length} av ${items.length} · månadskostnad ${kr(Math.round(wanted.reduce((sum, x) => sum + x.amount, 0) * 100) / 100)}`;
      list.replaceChildren(...wanted.map(row));
    };
    group.append(...chips.map(([key, label]) => h('button', {type: 'button', class: 'chip', 'data-key': key,
      onclick: () => { splitFilter = key; draw(); }}, `${label} (${items.filter(x => matches(x, key)).length})`)));
    const search = h('input', {type: 'search', value: splitSearch, placeholder: 'Sök namn eller kategori',
      'aria-label': 'Sök namn eller kategori', oninput: () => { splitSearch = search.value; draw(); }});
    draw();
    return [h('p', {class: 'mut'}, `${budgetView_ === 'mine' ? 'Din andel. ' : ''}Tryck på en rad för att ändra den.`),
      group, search, status, list];
  });

  function row(x) {
    const type = SPLIT_TYPES[x.type] || BUDGET_KINDS[x.kind] || 'Post';
    return h('button', {type: 'button', class: 'splitrow', id: `split-${x.type}-${x.id}`, 'aria-haspopup': 'dialog',
      onclick: run(() => splitEdit(x, s))},
      h('span', {class: 'fact'}, h('b', {}, x.title), h('b', {}, kr(x.amount))),
      h('span', {class: 'mut'}, [type, x.category || 'Utan kategori', x.date,
        x.full_amount !== x.amount ? `av ${kr(x.full_amount)}` : null].filter(Boolean).join(' · ')),
      h('span', {class: 'foldtags'}, h('span', {class: 'tag'}, splitBadge(x)),
        x.issues.map(text => h('span', {class: 'tag warn'}, ico('triangle-alert'), text))));
  }
}

// Öppnar samma formulär som på postens egen sida. Efter sparning ritas översikten om och listan öppnas igen.
async function splitEdit(x, s) {
  const reopen = async () => {
    await route();
    const fresh = await budgetApi('/budget/month?m=' + s.month);
    splitList(fresh);
    document.getElementById(`split-${x.type}-${x.id}`)?.focus();
  };
  const [categories, {assets}, docs, recurring, recipients] = await Promise.all([api('/budget/categories'), api('/assets'), api('/documents'),
    api('/budget/recurring'), api('/budget/recipients')]);
  const find = (rows, id) => {
    const found = rows.find(y => y.id === id);
    if (!found) throw new Error('Posten finns inte längre');
    return found;
  };
  if (x.type === 'recurring') editRecurring(find(recurring, x.id), categories, assets, recipients, reopen);
  else if (x.type === 'credit') {
    const [credits, entries] = await Promise.all([api('/budget/credits'), api('/budget/entries')]);
    editCredit(find(credits, x.id), categories, {assets, recurring, recipients, entries: entries.filter(e => e.kind !== 'recurring_instance')}, docs, reopen);
  } else {
    const entry = find(await api('/budget/entries'), x.id);
    const cost = recurring.find(r => r.id === entry.recurring_id);
    // en betald månad har sin egen delning: kommande månader ändras på kostnaden
    editEntry(entry, categories, docs, assets, recurring, recipients, reopen, cost && h('button', {type: 'button', class: 'wide', onclick: e => {
      e.currentTarget.closest('dialog').remove();
      editRecurring(cost, categories, assets, recipients, reopen);
      focusSplit();
    }}, `Ändra den löpande kostnaden ${cost.name} (kommande månader)`));
  }
  focusSplit();
}

// Fokus på delningen, eller på kategorin när delningen inte går att välja (privat post).
function focusSplit() {
  const dialog = [...document.querySelectorAll('dialog.modal')].pop();
  const chosen = dialog?.querySelector('[data-split]');
  const target = chosen?.offsetParent ? chosen : [...dialog?.querySelectorAll('label') || []]
    .find(l => l.textContent === 'Kategori')?.parentElement.querySelector('select');
  target?.focus({preventScroll: true});
  target?.scrollIntoView({block: 'center'});
}

// Radarn: det som händer snart, räknat från idag oavsett vald månad.
function radarCard(radar) {
  if (!radar.items.length) return null;
  const day = d => new Date(d + 'T12:00').toLocaleDateString('sv-SE', {day: 'numeric', month: 'short'});
  const row = x => {
    const [icon, href, text] = x.type === 'warranty'
      ? ['shield-check', `#/${x.target}/${x.id}`, `Garantin går ut: ${x.title}`]
      : x.type === 'credit'
        ? ['credit-card', '#/budgetloans', `${x.title} slutbetalt ${x.months_left ? `om ${x.months_left} mån` : 'denna månad'} – frigör ${kr(x.amount)}/mån`]
        : [x.period === 'monthly' ? 'repeat' : 'alarm-clock', x.kind === 'subscription' ? '#/budgetsubs' : '#/budgetrunning',
          `${x.title}${personName(x.person) ? ` (${personName(x.person)})` : ''} · ${kr(x.amount)} · ${BUDGET_PERIODS[x.period] || ''}${x.visibility === 'private' ? ' · privat' : ''}`];
    return h('div', {class: 'fact'}, h('a', {href}, ico(icon), text), h('span', {class: 'mut', style: 'white-space:nowrap'}, day(x.date)));
  };
  // kvartals- och årskostnader, garantier och kredit går före månadskostnaderna när allt inte får plats
  const monthly = x => x.type === 'bill' && x.period === 'monthly';
  const important = radar.items.filter(x => !monthly(x));
  const top = (important.length ? important : radar.items).slice(0, 4);
  const rest = radar.items.filter(x => !top.includes(x));
  return h('div', {class: 'card'}, h('h2', {}, `Radar · närmaste ${radar.days} dagarna`), top.map(row),
    rest.length ? h('details', {}, h('summary', {}, `Visa ${rest.length} till`), rest.map(row)) : null);
}

function bufferCard(b) {
  if (!b.yearly) return null;
  return h('div', {class: 'card'}, h('h2', {}, 'Buffertkoll ' + b.year),
    h('p', {}, h('b', {}, `Sätt av ${kr(b.monthly)}/mån för att slippa chockmånader`)),
    h('p', {class: 'mut'}, `Kvartals- och årskostnader under året: ${kr(b.yearly)}. Störst toppar:`),
    b.peaks.map(p => h('div', {class: 'fact'}, h('span', {}, budgetTitle(p.month)), h('span', {}, kr(p.amount)))));
}

const budgetExport = (query, label) =>
  h('a', {class: 'btn wide', href: '/api/budget/export.csv' + (query && '?' + query), download: ''}, ico('download'), label);

// ---------- årsöversikten ----------
// Samma ordning i staplarna, förklaringen och tabellen. Färgerna finns i app.css.
const BUDGET_PARTS = [['fixed', 'Löpande fasta'], ['subscription', 'Abonnemang'], ['credit', 'Lån & krediter'], ['entries', 'Räkningar & inköp']];

async function budgetYearView() {
  const s = await budgetApi('/budget/overview' + (budgetYear && '?year=' + budgetYear));
  const thisYear = +today().slice(0, 4), thisMonth = today().slice(0, 7);
  const go = y => { budgetYear = String(y); route(); };
  const top = Math.max(1, ...s.months.map(m => m.total));
  const short = m => new Date(m + '-15').toLocaleDateString('sv-SE', {month: 'short', year: '2-digit'});
  const open = m => h('a', {href: '#/budget', onclick: () => { budgetMonth = m; }}, short(m));
  const chip = (text, on, click) => h('button', {type: 'button', class: 'chip', 'aria-pressed': String(on), onclick: click}, text);
  const numbers = x => [...BUDGET_PARTS.map(([key]) => h('td', {}, kr(x.parts[key]))), h('td', {}, h('b', {}, kr(x.total)))];
  const average = {total: s.average, parts: Object.fromEntries(BUDGET_PARTS.map(([key]) => [key, Math.round(s.parts[key] / s.months.length * 100) / 100]))};

  show(h('h1', {}, 'Årsöversikt'), budgetNav('budgetyear'),
    h('div', {class: 'chips'}, chip('Senaste 12 månaderna', !budgetYear, () => go('')),
      chip('Kalenderår', !!budgetYear, () => go(budgetYear || thisYear))),
    budgetYear ? h('div', {class: 'row'},
      h('button', {type: 'button', 'aria-label': 'Föregående år', onclick: () => go(+budgetYear - 1)}, ico('chevron-left', 'solo')),
      h('h2', {class: 'grow month'}, budgetYear),
      h('button', {type: 'button', 'aria-label': 'Nästa år', onclick: () => go(+budgetYear + 1)}, ico('chevron-right', 'solo'))) : null,
    h('div', {class: 'stats'},
      kpiCard({icon: 'wallet', label: 'Totalt för perioden', value: kr(s.total), spark: s.months.map(m => m.total)}),
      kpiCard({icon: 'calendar', tone: 'info', label: 'Snitt per månad', value: kr(s.average)})),
    h('div', {class: 'card'}, h('h2', {}, 'Månad för månad'),
      h('div', {class: 'chips budgetkey'}, BUDGET_PARTS.map(([key, label]) => h('span', {}, h('i', {class: key}), label))),
      s.months.map(m => h('div', {class: 'budgetbar' + (m.month > thisMonth ? ' ahead' : '')},
        open(m.month),
        h('div', {class: 'stack', 'aria-hidden': 'true'}, BUDGET_PARTS.filter(([key]) => m.parts[key] > 0)
          .map(([key]) => h('i', {class: key, style: `width:${m.parts[key] / top * 100}%`}))),
        h('span', {}, kr(m.total)))),
      s.months.some(m => m.month > thisMonth) ? h('p', {class: 'mut'}, 'Nedtonade månader ligger framåt i tiden och visar bara det som redan är känt.') : null),
    h('div', {class: 'card scroll', tabindex: 0, role: 'region', 'aria-label': 'Belopp per månad'}, h('table', {class: 'budgettable'},
      h('thead', {}, h('tr', {}, ['Månad', ...BUDGET_PARTS.map(([, label]) => label), 'Total'].map(t => h('th', {scope: 'col'}, t)))),
      h('tbody', {}, s.months.map(m => h('tr', {}, h('th', {scope: 'row'}, open(m.month)), numbers(m)))),
      h('tfoot', {}, h('tr', {}, h('th', {scope: 'row'}, 'Summa'), numbers(s)),
        h('tr', {}, h('th', {scope: 'row'}, 'Snitt/mån'), numbers(average))))),
    budgetExport((budgetYear && 'year=' + budgetYear + '&') + 'view=' + budgetView_, `Exportera CSV (${budgetYear || 'senaste 12 månaderna'})`));
}

function budgetCategories(categories) {
  const add = h('input', {class: 'grow', maxlength: 40, placeholder: 'Ny kategori', 'aria-label': 'Ny kategori'});
  return h('details', {class: 'card'}, h('summary', {}, 'Redigera kategorier'),
    categories.map(c => {
      const name = h('input', {class: 'grow', maxlength: 40, value: c.name, 'aria-label': 'Namn på ' + c.name});
      return h('form', {class: 'row', onsubmit: run(async () => { await api('/budget/categories/' + c.id, 'PUT', {name: name.value}); route(); })},
        name, h('button', {class: 'small'}, 'Spara'),
        h('button', {type: 'button', class: 'small danger', 'aria-label': 'Ta bort ' + c.name, onclick: run(async () => {
          if (confirm(`Lägga kategorin ${c.name} i papperskorgen?`)) { await api('/budget/categories/' + c.id, 'DELETE'); route(); }
        })}, ico('x', 'solo')));
    }),
    h('form', {class: 'row', onsubmit: run(async () => { await api('/budget/categories', 'POST', {name: add.value}); route(); })},
      add, h('button', {class: 'small'}, 'Lägg till')));
}

// ---------- löpande räkningar och mottagarkatalogen (Fasta kostnader) ----------
function recurringFields(x, categories, assets, recipients) {
  const {f, input, select} = budgetForm();
  const paused = h('input', {type: 'checkbox', checked: !!x.paused});
  const nodes = [
    input('name', 'Namn', x.name, {maxlength: 120, placeholder: 'T.ex. Hyra eller Spotify'}),
    h('div', {class: 'row end'}, select('kind', 'Typ', Object.entries(RECURRING_KINDS), x.kind || 'fixed'),
      select('payment_method', 'Betalsätt', Object.entries(PAYMENT_METHODS), x.payment_method || 'manual')),
    select('recipient_id', 'Fast kostnad (mottagare)', [['', x.id ? 'Behåll' : 'Skapas från namnet'], ...recipients.map(r => [r.id, r.name])], x.recipient_id),
    h('div', {class: 'row end'}, input('amount', 'Belopp (kr)', budgetInput(x.amount), {inputmode: 'decimal'}),
      select('period', 'Intervall', Object.entries(BUDGET_PERIODS), x.period || 'monthly')),
    h('div', {class: 'row end'}, select('category_id', 'Kategori', categoryOptions(categories), x.category_id),
      input('due_day', 'Förfallodag (1–31)', x.due_day, {type: 'number', min: 1, max: 31, placeholder: 'som startdatum'})),
    h('div', {class: 'row end'}, input('start_date', 'Startdatum', x.start_date || today(), {type: 'date'}),
      input('end_date', 'Slutdatum (valfritt)', x.end_date, {type: 'date'})),
    select('asset_id', 'Hör till pryl (valfritt)', assetOptions(assets), x.asset_id),
    input('tags', TAG_LABEL, x.tags, {maxlength: 200, placeholder: 'T.ex. bil, försäkring'}),
    input('note', 'Anteckning', x.note, {maxlength: 1000}),
    h('label', {class: 'check'}, paused, ' Pausad')];
  const correction = h('input', {type: 'checkbox'});
  if (x.id) nodes.push(h('label', {class: 'check'}, correction, ' Ändrat belopp är en rättelse (sparas inte i prishistoriken)'));
  const sharing = sharingFields(x);
  nodes.push(...sharing.nodes);
  const read = () => ({price_correction: correction.checked, name: f.name.value, kind: f.kind.value, period: f.period.value, ...required(f),
    due_day: f.due_day.value ? +f.due_day.value : null, start_date: f.start_date.value, end_date: f.end_date.value,
    note: f.note.value, tags: f.tags.value, paused: paused.checked, payment_method: f.payment_method.value,
    ...(f.recipient_id.value ? {recipient_id: +f.recipient_id.value} : {}),
    asset_id: f.asset_id.value ? +f.asset_id.value : null, ...sharing.read()});
  return {nodes, read};
}

// Det som känner igen mottagaren på en inskannad räkning.
function recipientFields(x) {
  const {f, input, select} = budgetForm();
  const autogiro = h('input', {type: 'checkbox', checked: !!x.autogiro});
  const expect = h('input', {type: 'checkbox', checked: !!x.expect_bill});
  const nodes = [
    input('name', 'Namn', x.name, {maxlength: 120, placeholder: 'T.ex. Hyresvärden'}),
    input('aliases', 'Andra namn (kommatecken emellan)', x.aliases, {maxlength: 500}),
    input('keywords', 'Ord i dokumentet som pekar ut mottagaren', x.keywords, {maxlength: 500}),
    h('div', {class: 'row end'}, input('bankgiro', 'Bankgiro', x.bankgiro, {maxlength: 20}), input('plusgiro', 'Plusgiro', x.plusgiro, {maxlength: 20})),
    input('customer_number', 'Kundnummer', x.customer_number, {maxlength: 40}),
    h('div', {class: 'row end'}, select('period', 'Förväntat intervall', [['', 'Inte angivet'], ...Object.entries(BUDGET_PERIODS)], x.period),
      input('tolerance', 'Prisvarning vid avvikelse över (%)', budgetInput(x.tolerance ?? 10), {inputmode: 'decimal'})),
    h('label', {class: 'check'}, autogiro, ' Betalas med autogiro (räkningarna blir aldrig förfallna)'),
    h('label', {class: 'check'}, expect, ' Varna om en väntad räkning uteblir (kräver intervall)'),
    input('note', 'Anteckning', x.note, {maxlength: 1000}),
    x.id ? null : select('visibility', 'Synlighet', [['shared', 'Delad'], ['private', 'Privat']], budgetView_ === 'mine' ? 'private' : 'shared')];
  const read = () => {
    const tolerance = num(f.tolerance);
    if (!(tolerance >= 0 && tolerance <= 1000)) throw new Error('Skriv toleransen i procent');
    return {...Object.fromEntries(['name', 'aliases', 'keywords', 'bankgiro', 'plusgiro', 'customer_number', 'period', 'note']
      .map(key => [key, f[key].value])), tolerance, autogiro: autogiro.checked, expect_bill: expect.checked, ...(f.visibility ? {visibility: f.visibility.value} : {})};
  };
  return {nodes, read};
}

function recipientModal(x) {
  modal(x.id ? `Ändra ${x.name}` : 'Ny mottagare', done => {
    const edit = recipientFields(x);
    return [
      h('form', {onsubmit: run(async () => {
        await api('/budget/recipients' + (x.id ? '/' + x.id : ''), x.id ? 'PUT' : 'POST', edit.read());
        await done();
      })}, edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
      x.id ? h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        if (confirm(`Lägga ${x.name} i papperskorgen? Avtal, räkningar och lån ligger kvar.`)) { await api('/budget/recipients/' + x.id, 'DELETE'); await done(); }
      })}, 'Ta bort') : null];
  });
}

// Räkningarna som hör till ett avtal, nyast först.
function historyModal(title, bills) {
  modal(`Historik för ${title}`, () => bills.length ? bills.map(e => h('div', {class: 'row line'},
    h('div', {class: 'grow'}, h('b', {}, e.due_date || e.date), h('div', {class: 'mut'}, [kr(e.amount), e.status === 'paid' ? 'betald' : 'obetald'].join(' · '))),
    e.doc ? h('a', {class: 'tag', href: '/docs/' + e.doc, target: '_blank'}, ico('file-text'), 'Öppna') : null))
    : emptyState('receipt', 'Inga räkningar har kopplats än.'));
}

// draw: ritar om efter sparning, om det är något annat än själva sidan.
function editRecurring(x, categories, assets, recipients, draw) {
  modal(`Ändra ${x.name}`, done => {
    const edit = recurringFields(x, categories, assets, recipients);
    return [
      h('form', {onsubmit: run(async () => { await api('/budget/recurring/' + x.id, 'PUT', edit.read()); await done(draw); })},
        edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
      h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        if (confirm(`Lägga ${x.name} i papperskorgen? Betalda månader ligger kvar.`)) { await api('/budget/recurring/' + x.id, 'DELETE'); await done(draw); }
      })}, 'Ta bort')];
  });
}

// Fasta kostnader: bara mottagarna. Siffrorna räknas av servern (/recipients/summary) med samma regler som översikten.
const ITEM_KINDS = {bill: 'Räkning', payment: 'Betalning på lån', purchase: 'Inköp', credit: 'Lån/kredit enligt plan', recurring: 'Löpande'};
const LOAN_COUNTED = {plan: 'summerat ovan enligt plan', entry: 'summerat ovan via räkning eller betalning',
  unrecorded: 'inte summerat: inget underlag', none: 'ingen betalning den här månaden'};

async function openCredit(id) {
  const [categories, {assets}, docs, recurring, recipients, credits, entries] = await Promise.all([api('/budget/categories'), api('/assets'),
    api('/documents'), api('/budget/recurring'), api('/budget/recipients'), api('/budget/credits'), api('/budget/entries')]);
  const credit = credits.find(c => c.id === id);
  if (!credit) throw new Error('Lånet finns inte längre');
  editCredit(credit, categories, {assets, recurring, recipients, entries: entries.filter(e => e.kind !== 'recurring_instance')}, docs);
}

async function budgetRecipientView() {
  budgetMonth = budgetMonth || today().slice(0, 7);
  const month = budgetMonth;
  const [recipients, summary, overview] = await Promise.all([api('/budget/recipients'), budgetApi('/budget/recipients/summary?m=' + month),
    budgetApi('/budget/month?m=' + month), loadPeople()]);
  const sums = new Map(summary.map(x => [x.id, x]));
  const folds = foldList('recipients', {oneLine: true});
  const go = m => { budgetMonth = m; route(); };
  const doc = file => file ? [' ', h('a', {class: 'tag', href: '/docs/' + file, target: '_blank'}, ico('file-text'), 'Öppna')] : null;
  const loanButton = (id, name) => h('button', {type: 'button', class: 'foldlink', onclick: run(() => openCredit(id))}, name);

  const item = x => h('div', {class: 'row line'},
    h('div', {class: 'grow'}, x.type === 'credit' ? loanButton(x.id, x.title) : h('span', {}, x.title),
      h('div', {class: 'mut'}, [ITEM_KINDS[x.type], x.date, x.paid ? 'betald' : null,
        x.covers.length ? 'avser ' + x.covers.join(', ') : null].filter(Boolean).join(' · '), doc(x.doc)),
      x.issues.map(text => h('div', {}, h('span', {class: 'tag warn'}, ico('triangle-alert'), text)))),
    h('b', {}, kr(x.amount)));

  function row(r) {
    const s = sums.get(r.id) || {total: 0, items: [], unrecorded: [], bills: [], loans: [], history: [], average: null, unlinked: []};
    const ended = s.loans.filter(c => c.finished).length;
    const inMonth = s.items.filter(x => x.type === 'bill').length;
    const count = [inMonth === 1 ? '1 räkning i månaden' : `${inMonth} räkningar i månaden`,
      s.loans.length ? `${s.loans.length} lån & krediter${ended ? ` (${ended} avslutade)` : ''}` : null].filter(Boolean).join(' · ');
    return folds.row({id: r.id, title: r.name, onTitle: () => recipientModal(r),
      amount: s.items.length ? kr(s.total) : null, meta: count,
      badges: [r.period ? h('span', {class: 'tag cat'}, BUDGET_PERIODS[r.period]) : null,
        r.autogiro ? h('span', {class: 'tag'}, PAYMENT_METHODS.autogiro) : null,
        r.visibility === 'private' ? h('span', {class: 'tag private'}, ico('lock'), 'Privat') : null,
        s.unlinked.length ? h('span', {class: 'tag warn'}, s.unlinked.length === 1 ? '1 okopplat lån' : `${s.unlinked.length} okopplade lån`) : null],
      body: [
        h('div', {}, h('b', {}, `Ingår i ${budgetTitle(month)}: ${kr(s.total)}`),
          s.items.length ? s.items.map(item) : h('div', {class: 'mut'}, r.visibility === 'private' && budgetView_ !== 'mine'
            ? 'Privata poster visas under Min budget.' : s.unrecorded.length ? 'Inget underlag den här månaden.' : 'Inget att betala den här månaden.')),
        s.unrecorded.length ? h('div', {class: 'mut'}, 'Enligt plan men utan underlag, inte summerat: ' +
          s.unrecorded.map(x => `${x.title} ${kr(x.amount)}`).join(' · ')) : null,
        s.average === null ? null : h('div', {}, `Snitt ${kr(s.average)} per månad (${s.history.length} mån med underlag)`,
          h('div', {class: 'mut'}, s.history.map(x => `${x.month}: ${kr(x.amount)}`).join(' · '))),
        s.loans.length ? h('div', {}, h('b', {}, 'Kopplade lån & krediter'), s.loans.map(c => h('div', {class: 'row line'},
          h('div', {class: 'grow'}, loanButton(c.id, c.name), h('div', {class: 'mut'}, [c.loan_type, c.counted === 'entry' && c.via
            ? (c.via.marker ? 'betalmarkerad, summerat ovan' : `redan med i räkningen ${c.via.title} (${kr(c.via.amount)}), räknas inte en gång till`)
            : LOAN_COUNTED[c.counted]].join(' · '))),
          h('span', {class: 'mut'}, c.finished ? 'avslutat' : `plan ${kr(c.monthly)}/mån`)))) : null,
        s.unlinked.length ? h('div', {}, h('b', {}, 'Ser ut att höra hit, men är inte kopplade'),
          s.unlinked.map(c => loanButton(c.id, c.name)), h('div', {class: 'mut'}, 'Välj mottagaren på lånet för att räkna med det.')) : null,
        h('div', {class: 'mut'}, [r.aliases && 'även ' + r.aliases, r.keywords && 'nyckelord: ' + r.keywords, r.bankgiro && 'BG ' + r.bankgiro,
          r.plusgiro && 'PG ' + r.plusgiro, r.customer_number && 'kundnr ' + r.customer_number, r.note].filter(Boolean).join(' · ')),
        h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: () => recipientModal(r)}, ico('pencil'), 'Ändra'),
          h('button', {type: 'button', class: 'small', onclick: () => historyModal(r.name, s.bills)}, ico('history'), `Alla räkningar (${s.bills.length})`))]});
  }

  show(h('h1', {}, 'Fasta kostnader'), budgetNav('budgetfixed'),
    h('div', {class: 'row'},
      h('button', {type: 'button', 'aria-label': 'Föregående månad', onclick: () => go(stepMonth(month, -1))}, ico('chevron-left', 'solo')),
      h('h2', {class: 'grow month'}, budgetTitle(month)),
      h('button', {type: 'button', 'aria-label': 'Nästa månad', onclick: () => go(stepMonth(month, 1))}, ico('chevron-right', 'solo'))),
    fixedCard(overview),
    h('p', {class: 'mut'}, 'Mottagarna som räkningar och lån kopplas till. Ändra dem under ',
      h('a', {href: '#/budgetbills'}, 'Räkningar'), ', ', h('a', {href: '#/budgetrunning'}, 'Löpande räkningar'), ' och ',
      h('a', {href: '#/budgetloans'}, 'Lån & krediter'), '.'),
    h('button', {type: 'button', class: 'small', onclick: () => recipientModal({})}, ico('plus'), 'Ny mottagare'),
    folds.all,
    recipients.length ? recipients.map(row) : emptyState('house', 'Inga mottagare än.'));
}

// Flikarna under Räkningar.
const billTabs = on => h('div', {class: 'chips', role: 'group', 'aria-label': 'Räkningar'},
  [['budgetbills', 'Räkningar & inköp'], ['budgetrunning', 'Löpande räkningar']].map(([page, text]) =>
    h('button', {type: 'button', class: 'chip', 'aria-pressed': String(on === page), onclick: () => { location.hash = '#/' + page; }}, text)));

async function budgetRecurringView() {
  const month = budgetMonth || today().slice(0, 7);
  const [all, categories, assets, stats, recipients, entries, summary] = await Promise.all([budgetApi('/budget/recurring'), api('/budget/categories'), loadAssets(),
    budgetApi('/budget/price-changes'), api('/budget/recipients'), api('/budget/entries'), budgetApi('/budget/month?m=' + month), loadPeople()]);
  const latest = Object.fromEntries(stats.costs.map(c => [c.id, c.history[0]]));
  const rows = forPerson(all).filter(x => !recurringFilter || x.kind === recurringFilter);
  const fresh = recurringFields({kind: recurringFilter || 'fixed'}, categories, assets, recipients);
  // utan filter räknas allt, även en betald månad vars avtal har tagits bort
  const shown = new Set(rows.map(x => x.id));
  const cost = summary.running.reduce((sum, x) => sum + (rows.length === all.length || shown.has(x.recurring_id) ? x.amount : 0), 0);

  const folds = foldList('fixed');
  const known = id => recipients.find(r => r.id === id);

  show(h('h1', {}, 'Löpande räkningar'), budgetNav('budgetbills'), billTabs('budgetrunning'),
    filterbar(h('div', {class: 'chips', role: 'group', 'aria-label': 'Typ'}, [['', 'Alla'], ['fixed', 'Fasta'], ['subscription', 'Abonnemang']].map(([value, text]) =>
      h('button', {type: 'button', class: 'chip', 'aria-pressed': String(recurringFilter === value), onclick: () => { recurringFilter = value; route(); }}, text))),
      personSelect(() => route())),
    h('p', {class: 'mut'}, `Månadskostnad ${budgetTitle(month)}: `, h('b', {}, kr(round2(cost)))),
    h('details', {class: 'card', open: !all.length}, h('summary', {}, ico('plus'), 'Ny löpande räkning eller abonnemang'),
      h('form', {onsubmit: run(async () => { await api('/budget/recurring', 'POST', fresh.read()); route(); })},
        fresh.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    folds.all,
    rows.length ? rows.map(row) : emptyState('repeat', 'Inga löpande räkningar att visa.'));

  const openEditor = x => editRecurring(x, categories, assets, recipients);

  function row(x) {
    const change = latest[x.id];
    const recipient = known(x.recipient_id);
    const bills = entries.filter(e => e.recurring_id === x.id);
    const last = bills[0];
    const average = bills.length ? bills.reduce((sum, e) => sum + e.amount, 0) / bills.length : null;
    return folds.row({id: x.id, title: x.name, onTitle: () => openEditor(x), amount: kr(x.amount), meta: BUDGET_PERIODS[x.period],
      badges: [
        h('span', {class: 'tag cat'}, RECURRING_KINDS[x.kind]),
        x.payment_method === 'manual' ? null : h('span', {class: 'tag'}, PAYMENT_METHODS[x.payment_method]),
        change ? h('a', {class: change.diff > 0 ? 'tag warn' : 'tag', href: '#/budgetprices'},
          ico(change.diff > 0 ? 'trending-up' : 'trending-down'), `${change.diff > 0 ? 'Höjd' : 'Sänkt'} ${change.date}: ${changeText(change)}`) : null,
        x.paused ? h('span', {class: 'tag warn'}, 'pausad sedan ' + x.paused) : null,
        x.end_date && x.end_date < today() ? h('span', {class: 'tag'}, 'avslutad') : null, tagChips(x.tags)],
      body: [
        recipient ? h('div', {}, 'Mottagare: ', h('b', {}, recipient.name)) : null,
        last ? h('div', {}, `Senaste räkningen: ${kr(last.amount)} (${last.due_date || last.date}) · snitt ${kr(Math.round(average * 100) / 100)} av ${bills.length}`,
          last.doc ? [' ', h('a', {class: 'tag', href: '/docs/' + last.doc, target: '_blank'}, ico('file-text'), 'Öppna')] : null)
          : h('div', {class: 'mut'}, 'Ingen räkning kopplad än.'),
        h('div', {class: 'mut'}, [x.category, x.due_day ? `förfaller den ${x.due_day}` : null,
          'från ' + x.start_date, x.end_date ? 'till ' + x.end_date : null, x.note].filter(Boolean).join(' · ')),
        sharingTags(x),
        h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: () => openEditor(x)}, ico('pencil'), 'Ändra'),
          h('button', {type: 'button', class: 'small', onclick: () => historyModal(x.name, bills)}, ico('history'), 'Historik'),
          recipient ? h('button', {type: 'button', class: 'small', onclick: () => recipientModal(recipient)}, ico('search'), 'Matchning') : null)]});
  }
}

// ---------- inkomster ----------
const INCOME_PERIODS = {...BUDGET_PERIODS, once: 'en gång'};

function incomeFields(x) {
  const {f, input, select} = budgetForm();
  const mine = !x.id || x.owner === me.id;
  const nodes = [
    input('title', 'Källa', x.title, {maxlength: 120, placeholder: 'T.ex. Lön eller Barnbidrag'}),
    h('div', {class: 'row end'}, input('amount', 'Belopp (kr)', budgetInput(x.amount), {inputmode: 'decimal'}),
      select('period', 'Intervall', Object.entries(INCOME_PERIODS).filter(([v]) => !x.person || v !== 'once'), x.period || 'monthly')),
    h('div', {class: 'row end'}, input('start_date', 'Första datum', x.start_date || today(), {type: 'date'}),
      input('end_date', 'Slutdatum (valfritt)', x.end_date, {type: 'date'})),
    input('note', 'Anteckning', x.note, {maxlength: 1000}),
    h('div', {class: 'row end'}, select('visibility', 'Synlighet', [['shared', 'Delad'], ['private', 'Privat']],
      x.visibility || (budgetView_ === 'mine' ? 'private' : 'shared'), {disabled: !mine}))];
  const once = () => { f.end_date.parentElement.hidden = f.period.value === 'once'; };
  f.period.addEventListener('change', once);
  once();
  const read = () => {
    const value = amount(f.amount);
    if (value === null) throw new Error('Skriv ett belopp');
    return {title: f.title.value, amount: value, period: f.period.value, start_date: f.start_date.value,
      end_date: f.period.value === 'once' ? '' : f.end_date.value, note: f.note.value, visibility: f.visibility.value};
  };
  return {nodes, read};
}

async function budgetIncomeView() {
  const [all] = await Promise.all([api('/budget/incomes'), loadPeople()]);
  // Min budget: det jag äger (samma som räknas). Gemensam: de delade.
  const rows = all.filter(x => budgetView_ === 'mine' ? x.owner === me.id : x.visibility === 'shared');
  const fresh = incomeFields({});

  const folds = foldList('incomes');

  show(h('h1', {}, 'Inkomster'), budgetNav('budgetincome'),
    h('p', {class: 'mut'}, budgetView_ === 'mine' ? 'Dina egna inkomster, privata och delade. De räknas helt i Min budget.'
      : 'Delade inkomster. De räknas i Gemensam.'),
    h('details', {class: 'card', open: !rows.length}, h('summary', {}, ico('plus'), 'Ny inkomst'),
      h('form', {onsubmit: run(async () => { await api('/budget/incomes', 'POST', fresh.read()); route(); })},
        fresh.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    folds.all,
    rows.length ? rows.map(row) : emptyState('banknote', 'Inga inkomster att visa.'));

  function openEditor(x) {
    modal(`Ändra ${x.title}`, done => {
      const edit = incomeFields(x);
      return [
        h('form', {onsubmit: run(async () => { await api('/budget/incomes/' + x.id, 'PUT', edit.read()); await done(); })},
          edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
        h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
          if (confirm(`Lägga ${x.title} i papperskorgen?` + (x.person ? ` ${personName(x.person)}s lön under Hushåll töms också.` : ''))) { await api('/budget/incomes/' + x.id, 'DELETE'); await done(); }
        })}, 'Ta bort'), linkSalary(x, done)];
    });
  }

  function row(x) {
    return folds.row({id: x.id, title: x.title, onTitle: () => openEditor(x), amount: kr(x.amount), meta: INCOME_PERIODS[x.period],
      badges: [x.visibility === 'private' ? h('span', {class: 'tag'}, ico('lock'), 'Privat') : null, x.person ? h('span', {class: 'tag'}, ico('house'), 'lön') : null],
      body: [
        h('div', {class: 'mut'}, [(x.period === 'once' ? '' : 'från ') + x.start_date, x.end_date ? 'till ' + x.end_date : null, x.note].filter(Boolean).join(' · ')),
        x.visibility === 'private' ? null
          : h('div', {class: 'mut'}, ['Delad', !x.person && personName(x.owner) ? 'inlagd av ' + personName(x.owner) : null].filter(Boolean).join(' · ')),
        x.person ? h('div', {class: 'mut'}, ico('house'), `Från Hushåll: ${personName(x.person)}s lön. Beloppet syns för alla vuxna och ändras på båda ställena.`) : null,
        h('div', {class: 'chips'}, h('button', {type: 'button', class: 'small', onclick: () => openEditor(x)}, ico('pencil'), 'Ändra'))]});
  }
}

// Gör en befintlig inkomst till någons lön. En privat inkomst kan bara bli den egna.
function linkSalary(x, done) {
  if (x.person || x.period === 'once') return null;
  const people = budgetPeople.filter(p => x.visibility === 'shared' || p.id === me.id);
  if (!people.length) return null;
  const {f, select} = budgetForm();
  const who = select('person', 'Är lön för', people.map(p => [p.id, p.name]), x.owner ?? me.id);
  return h('form', {onsubmit: run(async () => {
    const p = people.find(y => y.id === +f.person.value);
    const month = Math.round(x.amount / ({quarterly: 3, yearly: 12}[x.period] || 1) * 100) / 100;
    if (!confirm(`${kr(month)} per månad blir ${p.name}s lön under Hushåll och syns för alla vuxna.`
      + (p.linked ? ' Den post som redan är kopplad läggs i papperskorgen.' : ''))) return;
    await api(`/budget/incomes/${x.id}/link`, 'POST', {person: p.id});
    await done();
  })}, who, h('button', {class: 'wide'}, 'Koppla till lönen'));
}

// ---------- prishistorik ----------
let priceSearch = '';                                      // minns sökningen medan appen är öppen
const percent = n => `${n > 0 ? '+' : ''}${budgetInput(Math.round(n))} %`;

let priceYear = '';                                        // tomt = i år

function runningStats(stats) {
  const year = +stats.year;
  const go = y => { priceYear = String(y); route(); };
  const fact = (label, value) => h('div', {class: 'fact'}, h('span', {}, label), h('span', {}, value));
  const folds = foldList('running');
  const row = c => folds.row({id: c.id, title: c.name,
    amount: h('span', {class: c.diff > 0 ? 'err' : ''}, signed(c.diff) + PER[c.period]), meta: signedPercent(c.percent),
    body: [
      fact(`Från ${kr(c.first)} till ${kr(c.latest)}`, signedPercent(c.percent)),
      fact('Höjningar under året', `${c.increases} st, totalt ${signed(c.increase_sum)}${PER[c.period]}`),
      h('h3', {}, 'Historik'),
      c.history.map(x => h('div', {class: 'row line'},
        h('div', {class: 'grow'}, h('b', {}, x.date), h('div', {class: 'mut'}, `${changeText(x)} · gäller från ${budgetTitle(x.month)}`)),
        x.latest ? h('button', {type: 'button', class: 'small', onclick: run(async () => {
          if (confirm(`Ångra prisändringen för ${c.name}? Nivån går tillbaka till den förra.`)) {
            await api('/budget/price-changes/' + x.id, 'DELETE');
            await redraw(`fold-running-${c.id}-toggle`);
          }
        })}, 'Ångra') : null))]});
  const rows = stats.costs.map(row);
  return h('div', {},
    h('h2', {}, 'Löpande räkningar'),
    h('div', {class: 'row'},
      h('button', {type: 'button', 'aria-label': 'Föregående år', onclick: () => go(year - 1)}, ico('chevron-left', 'solo')),
      h('h2', {class: 'grow month'}, stats.year),
      h('button', {type: 'button', 'aria-label': 'Nästa år', onclick: () => go(year + 1)}, ico('chevron-right', 'solo'))),
    stats.costs.length ? h('div', {class: 'stats'},
      kpiCard({icon: 'up', tone: stats.total.yearly_diff > 0 ? 'danger' : 'ok', label: budgetView_ === 'mine' ? 'Din andel: ökning per år' : 'Ökning per år',
        value: signed(stats.total.yearly_diff), note: stats.total.percent == null ? null : 'Förändring ' + signedPercent(stats.total.percent)}),
      kpiCard({icon: 'history', tone: 'warn', label: 'Antal höjningar', value: stats.total.increases + ' st'}))
      : emptyState('trending-up', 'Inga prisändringar än. De sparas när en räkning kopplas till en löpande kostnad med nytt belopp, eller när beloppet ändras.'),
    folds.all,
    rows);
}

async function budgetPriceView() {
  const [goods, stats] = await Promise.all([budgetApi('/budget/prices'), budgetApi('/budget/price-changes' + (priceYear && '?year=' + priceYear)),
    loadPeople()]);
  const risen = goods.filter(x => Math.round(x.change) > 0).slice(0, 3);  // listan kommer sorterad efter förändring
  const list = h('div', {});
  const draw = () => {
    const wanted = goods.filter(x => x.name.toLocaleLowerCase('sv-SE').includes(priceSearch.trim().toLocaleLowerCase('sv-SE')));
    list.replaceChildren(h('p', {class: 'mut'}, `${wanted.length} av ${goods.length} varor`), ...wanted.map(x => {
      const change = Math.round(x.change);
      return h('div', {class: 'card'},
        h('div', {class: 'fact'}, h('b', {}, x.name), h('b', {class: change > 0 ? 'err' : ''}, percent(x.change))),
        risen.includes(x) ? h('span', {class: 'tag warn'}, ico('trending-up'), 'bland de största ökningarna') : null,
        h('div', {class: 'mut'}, `${x.count} köp · först ${kr(x.first)} (${x.first_date}) · senast ${kr(x.last)} (${x.last_date})`),
        h('div', {class: 'mut'}, `lägst ${kr(x.lowest)} · högst ${kr(x.highest)}`));
    }));
  };
  const search = h('input', {type: 'search', value: priceSearch, placeholder: 'Sök vara', 'aria-label': 'Sök vara',
    oninput: () => { priceSearch = search.value; draw(); }});
  show(h('h1', {}, 'Prishistorik'), budgetNav('budgetprices'), runningStats(stats), h('h2', {}, 'Varor'),
    h('p', {class: 'mut'}, 'Styckpriser från godkända och överhoppade kvittorader, för varor som köpts minst två gånger. Procenten jämför senaste priset med det första.'),
    goods.length ? h('div', {}, filterbar(search), list)
      : emptyState('tag', 'Ingen vara har två köp än. Läs av raderna och godkänn eller hoppa över dem på dina ', h('a', {href: '#/receipts'}, 'kvitton'), '.'));
  draw();
}

// ---------- räkningar och inköp ----------
// Räkningens specifikation: en rad per tjänst eller avgift. Summan jämförs med beloppet, men stoppar aldrig.
function lineFields(lines, total) {
  const rows = h('div', {}), note = h('p', {role: 'status'});
  const items = [];
  // num() tillåter minus (rabatter); ett halvskrivet tal räknas inte in i summan
  const number = input => { const n = num(input); return Number.isFinite(n) ? n : null; };
  const check = () => {
    const sum = Math.round(items.reduce((s, x) => s + (number(x.amount) || 0), 0) * 100) / 100;
    const wanted = number(total);
    const differs = items.length && wanted != null && Math.abs(sum - wanted) >= 1;
    note.className = differs ? 'err' : 'mut';
    note.textContent = items.length ? `Summa rader: ${kr(sum)}` + (differs ? ` (beloppet är ${kr(wanted)})` : '') : '';
  };
  const add = x => {
    const field = (label, value, attrs) => h('input', {class: 'grow', 'aria-label': label, placeholder: label, value: value ?? '', ...attrs});
    const item = {description: field('Beskrivning', x.description, {maxlength: 120}),
      amount: field('Belopp (kr)', budgetInput(x.amount), {inputmode: 'decimal', oninput: check}),
      period: field('Period (valfritt)', x.period, {maxlength: 40}),
      category: field('Kategori', x.category, {maxlength: 40, list: 'linecategories'})};
    const node = h('div', {class: 'card'}, h('div', {class: 'row'}, item.description, item.amount),
      h('div', {class: 'row'}, item.period, item.category),
      h('button', {type: 'button', class: 'small', onclick: () => { items.splice(items.indexOf(item), 1); node.remove(); check(); }}, 'Ta bort rad'));
    items.push(item);
    rows.append(node);
  };
  (lines || []).forEach(add);
  total.addEventListener('input', check);
  check();
  const node = h('details', {open: !!items.length}, h('summary', {}, 'Specifikation'), rows, note,
    h('datalist', {id: 'linecategories'}, ['Bredband', 'TV/Streaming', 'Mobil', 'Telefoni', 'Fakturaavgift'].map(value => h('option', {value}))),
    h('button', {type: 'button', class: 'small', onclick: () => { add({}); check(); }}, ico('plus'), 'Lägg till rad'));
  // helt tomma rader hoppas över, en halvt ifylld stoppar så att inget försvinner tyst
  const read = () => items.filter(x => x.description.value.trim() || x.amount.value.trim()).map(x => {
    const value = number(x.amount);
    if (!x.description.value.trim() || value == null) throw new Error('Fyll i beskrivning och belopp på varje rad');
    return {description: x.description.value, amount: value, period: x.period.value, category: x.category.value};
  });
  return {node, read};
}

// docs: befintliga bilagor att välja bland, utelämnas när filen just skannats in
function entryFields(x, categories, docs, assets, recurring, recipients) {
  const {f, input, select} = budgetForm();
  const nodes = [
    input('title', 'Mottagare eller butik', x.title, {maxlength: 120}),
    select('recipient_id', 'Fast kostnad (mottagare)', [['', 'Ingen'], ...recipients.map(r => [r.id, r.name])], x.recipient_id),
    h('div', {class: 'row end'}, select('billing_kind', 'Faktureringstyp', Object.entries(BILLING_KINDS), x.billing_kind || 'one_off'),
      select('payment_method', 'Betalsätt', Object.entries(PAYMENT_METHODS), x.payment_method || 'manual')),
    h('div', {class: 'row end'}, input('amount', 'Belopp (kr)', budgetInput(x.amount), {inputmode: 'decimal'}),
      select('category_id', 'Kategori', categoryOptions(categories), x.category_id)),
    h('div', {class: 'row end'}, input('date', 'Datum', x.date || today(), {type: 'date'}),
      input('due_date', 'Förfallodatum', x.due_date, {type: 'date'})),
    h('div', {class: 'row end'},
      x.kind === 'recurring_instance' ? null : select('kind', 'Typ', [['bill', 'Räkning'], ['purchase', 'Inköp']], x.kind || 'bill'),
      select('status', 'Betalstatus', [['unpaid', 'Obetald'], ['paid', 'Betald']], x.status || 'unpaid')),
    docs ? select('doc_file', 'Bilaga från Kvitton (valfritt)', [['', 'Ingen'],
      ...(x.doc && !docs.some(d => d.file === x.doc) ? [[x.doc, x.doc_name]] : []), ...docs.map(d => [d.file, d.name])], x.doc) : null,
    x.kind === 'recurring_instance' ? null : select('asset_id', 'Hör till pryl (valfritt)', assetOptions(assets), x.asset_id),
    input('ocr_ref', 'OCR-nummer (valfritt)', x.ocr_ref, {maxlength: 40, inputmode: 'numeric'}),
    input('tags', TAG_LABEL, x.tags, {maxlength: 200, placeholder: 'T.ex. bil, service'}),
    input('note', 'Anteckning', x.note, {maxlength: 1000})];
  const sharing = sharingFields(x);
  const spec = lineFields(x.lines, f.amount);
  const shareBox = h('div', {}, sharing.nodes);
  const linkedAlready = !!(x.id && (x.recurring_id || x.credit_id)) || !!x.financed;
  // redan kopplade räkningar och betalda månader har ingen väljare
  const running = recurring && !linkedAlready ? runningFields(x, f, recurring, shareBox)
    : monthlyToggle(x, recurring);
  const quick = quickRecipient(f, recipients, () => sharing.read().visibility);
  nodes.splice(nodes.indexOf(f.recipient_id.parentElement) + 1, 0, quick);
  f.recipient_id.addEventListener('change', () => {
    if (recipients.find(r => String(r.id) === f.recipient_id.value)?.autogiro) f.payment_method.value = 'autogiro';
  });
  // en kopplad post får kopplingens typ
  if (x.credit_id || x.financed || x.id && x.recurring_id) f.billing_kind.parentElement.hidden = true;
  // egna omslag, så att lånevalet kan dölja delarna utan att krocka med det löpande räkningar döljer
  const shareWrap = h('div', {}, shareBox), runningWrap = h('div', {}, running?.node);
  const loan = linkedAlready ? null : loanPicker(x, f, [shareWrap, runningWrap, f.billing_kind.parentElement]);
  nodes.push(loan?.node, spec.node, runningWrap, shareWrap);
  const read = () => {
    const credit = f.kind?.value !== 'purchase' && loan?.value();
    const link = credit ? {credit_id: credit} : running?.read() || {};
    return {title: f.title.value, ...required(f), lines: spec.read(), date: f.date.value, due_date: f.due_date.value,
      kind: f.kind ? f.kind.value : 'bill', status: f.status.value, note: f.note.value, tags: f.tags.value, ocr_ref: f.ocr_ref.value.trim(),
      doc_file: f.doc_file ? f.doc_file.value : '', asset_id: f.asset_id?.value ? +f.asset_id.value : null,
      recipient_id: f.recipient_id.value ? +f.recipient_id.value : null, billing_kind: f.billing_kind.value, payment_method: f.payment_method.value,
      // en kopplad räkning delas som den löpande kostnaden
      ...(link.recurring_id || link.credit_id ? {} : sharing.read()), ...link};
  };
  return {nodes, read};
}

const monthlyActive = r => r.period === 'monthly' && !r.paused && (!r.end_date || r.end_date >= today());
const monthlyBox = checked => {
  const box = h('input', {type: 'checkbox', checked});
  return {box, node: h('label', {class: 'check'}, box, ' Löpande månadsfaktura')};
};

// En redan kopplad månadsräkning: det enda som går att ändra är om fler fakturor väntas.
function monthlyToggle(x, recurring) {
  if (!x.id || recurring?.find(r => r.id === x.recurring_id)?.period !== 'monthly') return null;
  const {box, node} = monthlyBox(!!x.recurring_monthly);
  return {node: h('div', {}, node, h('p', {class: 'mut'},
    'Avmarkerad: inga fler fakturor väntas. Sparade räkningar ligger kvar.')),
    // bara en ändring skickas
    read: () => box.checked === !!x.recurring_monthly ? {} : {recurring_monthly: box.checked}};
}

// Räkningen som månadens betalning på ett lån hos samma mottagare. Lånen hämtas när formuläret ritas.
function loanPicker(x, f, replaced) {
  let wanted = String(x.credit_id || ''), credits = [];
  const select = h('select', {'aria-label': 'Betalning på lån eller kredit'});
  const node = h('div', {hidden: true}, h('label', {}, 'Betalning på lån/kredit'), select);
  const update = () => {
    const found = credits.filter(c => String(c.recipient_id ?? '') === f.recipient_id.value && !c.finished);
    select.replaceChildren(h('option', {value: ''}, 'Nej'), ...found.map(c => h('option', {value: c.id}, `${c.name} (${kr(c.monthly_total)}/mån)`)));
    select.value = found.some(c => String(c.id) === wanted) ? wanted : '';
    node.hidden = !found.length;
    toggle();
  };
  const toggle = () => {  // en låneräkning delas som lånet och kan inte också vara löpande
    for (const el of replaced) el.hidden = !!select.value;
  };
  select.addEventListener('change', () => { wanted = select.value; toggle(); });
  f.recipient_id.addEventListener('change', update);
  run(async () => { credits = await api('/budget/credits'); update(); })();
  // innan lånen har hämtats gäller förslaget från inskanningen
  return {node, value: () => +(credits.length ? select.value : wanted) || null};
}

// Ny mottagare direkt från räkningsformuläret, utan att tappa det som redan är ifyllt.
function quickRecipient(f, recipients, visibility) {
  const name = h('input', {maxlength: 120, class: 'grow', 'aria-label': 'Namn på ny mottagare',
    onkeydown: e => { if (e.key === 'Enter') { e.preventDefault(); add.click(); } }});  // inte skicka hela räkningen
  const add = h('button', {type: 'button', class: 'small', onclick: run(async () => {
    const body = {name: name.value.trim(), visibility: visibility()};
    // finns namnet redan väljs den, så att det inte blir två likadana
    let id = recipients.find(r => r.visibility === body.visibility && r.name.toLowerCase() === body.name.toLowerCase())?.id;
    if (!id) {
      ({id} = await api('/budget/recipients', 'POST', body));
      recipients.push({id, ...body});
      f.recipient_id.append(h('option', {value: id}, body.name));
    }
    f.recipient_id.value = id;
    f.recipient_id.dispatchEvent(new Event('change'));
    box.hidden = true;
    open.hidden = false;
  })}, 'Skapa');
  const box = h('div', {hidden: true}, h('div', {class: 'row'}, name, add));
  const open = h('button', {type: 'button', class: 'small', onclick: () => {
    open.hidden = true;
    box.hidden = false;
    name.value = f.title.value;
    name.focus();
  }}, ico('plus'), 'Ny mottagare');
  return h('div', {}, open, box);
}

// ---------- löpande räkningar ----------
let budgetNotice = '';                                     // visas en gång efter att en räkning sparats
const PER = {monthly: '/mån', quarterly: '/kvartal', yearly: '/år'};
const signed = n => (n > 0 ? '+' : '') + kr(n);
const signedPercent = n => n == null ? '' : `${n > 0 ? '+' : ''}${budgetInput(n)} %`;
const changeText = x => `${kr(x.old)} → ${kr(x.new)} (${signed(x.diff)}${x.percent == null ? '' : ', ' + signedPercent(x.percent)})`;

// Valet "Löpande" på en räkning, med förslag på befintlig kostnad och besked om prisändring.
function runningFields(x, f, recurring, shareBox) {
  const choice = h('select', {}, [['', 'Nej'], ...Object.entries({monthly: 'Ja, månadsvis (ny)', quarterly: 'Ja, kvartalsvis (ny)', yearly: 'Ja, årsvis (ny)'}),
    ...recurring.map(r => ['id:' + r.id, `Hör till: ${r.name} (${kr(r.amount)}${PER[r.period]}${r.visibility === 'private' ? ', privat' : ''})`])]
    .map(([value, text]) => h('option', {value}, text)));
  const info = h('div', {role: 'status'});
  // en sparad räkning föreslås inget åt, och en matchning från inskanningen står kvar
  const matched = !x.id && recurring.some(r => r.id === x.recurring_id);
  if (matched) choice.value = 'id:' + x.recurring_id;
  else if (!x.id && x.period) choice.value = x.period;
  let touched = !!x.id || matched || !!x.period, found = null, action = '', turn = 0;
  const linked = () => choice.value.startsWith('id:') ? +choice.value.slice(3) : null;

  const {box, node: monthlyRow} = monthlyBox(false);
  const costOf = () => recurring.find(r => r.id === linked());
  let synced = '';  // rutan följer valet, men en egen avbockning står kvar tills valet ändras
  const sync = () => {
    const cost = costOf();
    monthlyRow.hidden = !!cost && cost.period !== 'monthly';
    if (synced === choice.value) return;
    synced = choice.value;
    box.checked = cost ? monthlyActive(cost) : choice.value === 'monthly';
  };

  const draw = () => {
    sync();
    shareBox.hidden = !!linked();
    f.billing_kind.parentElement.hidden = !!choice.value;  // följer då av den löpande kostnaden
    const match = found && found.id === linked() ? found : null;
    const rows = [];
    if (linked()) {
      const cost = recurring.find(r => r.id === linked());
      rows.push(h('p', {class: 'mut'}, `Räkningen räknas som periodens betalning, inte en gång till. Delningen följer den löpande räkningen (${cost?.visibility === 'private' ? 'privat' : 'delad'}).`));
    }
    if (choice.value) rows.push(h('p', {class: 'mut'}, 'Betalstatus gäller bara den här räkningen. Kommande månader är inte betalda förrän du markerar dem.'));
    if (match && match.diff && match.older) rows.push(h('p', {class: 'mut'}, 'Äldre faktura än den senaste prisändringen. Nivån ändras inte.'));
    else if (match && match.diff) {
      const radio = (value, text) => h('label', {class: 'check'},
        h('input', {type: 'radio', name: 'price_action', value, checked: action === value, onchange: () => { action = value; }}), ' ' + text);
      rows.push(h('div', {class: 'card'},
        h('b', {class: match.diff > 0 ? 'err' : ''}, ico(match.diff > 0 ? 'triangle-alert' : 'trending-down'), `${match.diff > 0 ? 'Prishöjning' : 'Prissänkning'}: ${changeText(match)}`),
        radio('update', `Ny nivå ${kr(match.new)} – spara i prishistoriken`),
        radio('keep', `Tillfällig avgift eller rabatt – behåll ${kr(match.old)}`)));
    }
    info.replaceChildren(...rows);
  };

  const look = async () => {
    const mine = ++turn, value = num(f.amount), date = f.date.value;
    action = '';
    if (!f.title.value.trim() || !date || f.kind && f.kind.value !== 'bill') { found = null; draw(); return; }
    const r = await api('/budget/recurring/match', 'POST', {title: f.title.value, date, due_date: f.due_date.value,
      amount: value >= 0 && value <= 1e9 ? value : null, recurring_id: linked(), recipient_id: f.recipient_id.value ? +f.recipient_id.value : null});
    if (mine !== turn) return;  // ett nyare svar är på väg
    if (!touched) choice.value = r.suggested ? 'id:' + r.suggested : '';
    found = r.candidates.find(y => y.id === linked()) || null;
    draw();
  };

  const node = h('div', {}, monthlyRow, h('label', {}, 'Löpande (räknas med i budgeten framåt)'), choice, info);
  const kind = () => { node.hidden = !!f.kind && f.kind.value !== 'bill'; if (node.hidden) { choice.value = ''; draw(); } };
  // en vald löpande kostnad tar med sig mottagare och betalsätt
  const follow = () => {
    const cost = recurring.find(r => r.id === linked());
    if (!cost) return;
    if (cost.recipient_id) f.recipient_id.value = cost.recipient_id;
    f.payment_method.value = cost.payment_method;
  };
  choice.addEventListener('change', () => { touched = true; found = null; follow(); draw(); run(look)(); });
  f.kind?.addEventListener('change', () => { kind(); run(look)(); });
  box.addEventListener('change', run(async () => {
    const wanted = box.checked;
    if (wanted && !choice.value) {  // en befintlig kostnad går före en ny
      touched = false;
      await look();
      if (!linked()) choice.value = 'monthly';
      touched = true;
      follow();
    } else if (!wanted && choice.value === 'monthly') choice.value = '';
    draw();
    if (linked()) box.checked = wanted;  // kopplingen står kvar, bara prognosen stoppas
    if (wanted) await look();
  }));
  for (const key of ['title', 'amount', 'date', 'due_date', 'recipient_id']) f[key].addEventListener('change', run(look));
  kind();
  sync();
  if (!x.id && x.title) run(look)();

  const read = () => {
    // "Nej" skickas uttryckligen, så att servern inte kopplar räkningen på egen hand
    if (node.hidden || !choice.value) return x.id ? {} : {recurring_id: null};
    if (!linked()) return {running: choice.value};
    if (found?.diff && !found.older && !action) throw new Error('Beloppet har ändrats: välj ny nivå eller tillfällig avgift');
    const flag = costOf()?.period === 'monthly' ? {recurring_monthly: box.checked} : {};
    return {recurring_id: linked(), price_action: action || null, ...flag};
  };
  return {node, read};
}

// Beskedet efter att en räkning sparats.
function noteChange(result, title) {
  const x = result?.price_change;
  budgetNotice = !x ? '' : x.updated ? `${title}: ny nivå sparad, ${changeText(x)}.`
    : `${title}: avvikelsen ${signed(x.diff)} sparades som tillfällig. Nivån är kvar på ${kr(x.old)}.`;
  if (result?.order) budgetNotice += ` ${title}: kopplad till orderbekräftelsen från ${result.order.title}, räknas en gång.`;
}
function noticeCard() {
  const text = budgetNotice;
  budgetNotice = '';
  return text ? h('p', {class: 'card', role: 'status'}, ico('trending-up'), text) : null;
}

// Förslaget visas i ett formulär. Ingenting blir en budgetpost förrän man trycker på Godkänn.
function reviewCard(categories, assets, recurring, recipients) {
  const draft = budgetDraft;
  const form = entryFields(draft.values, categories, null, assets, recurring, recipients);
  const match = draft.match;
  const status = h('p', {class: draft.message ? 'err' : 'mut', role: 'status'}, draft.message || 'Kontrollera uppgifterna och välj kategori.');
  let saving = false;
  const order = draft.order;
  const useOrder = h('input', {type: 'checkbox', checked: true});
  return h('div', {class: 'card'},
    h('h2', {}, 'Granska innan du sparar'),
    h('p', {}, h('a', {href: '/docs/' + draft.file, target: '_blank'}, ico('file-text'), 'Öppna filen')),
    match ? h('p', {}, h('span', {class: 'tag'}, ico('search'), `Matchad mot ${match.name}`), h('span', {class: 'mut'}, ` via ${match.via}. Du kan ändra nedan.`)) : null,
    match?.loan ? h('p', {class: 'mut'}, `Föreslås som betalning på lånet ${match.loan}.`) : null,
    match?.deviation ? h('p', {class: 'err'}, ico('triangle-alert'), `Beloppet avviker från avtalet: ${changeText(match.deviation)}`) : null,
    order ? h('label', {class: 'check'}, useOrder, ` Hör till orderbekräftelsen från ${order.title}${order.order_number ? ' (' + order.order_number + ')' : ''}`) : null,
    status,
    draft.values.kind === 'purchase' ? receiptItems(draft.file, draft.values.amount) : null,
    h('form', {onsubmit: run(async () => {
      const body = {...form.read(), doc_file: draft.file, ...(order ? {order_id: useOrder.checked ? order.id : 0} : {})};
      if (saving) return;
      saving = true;
      try {
        noteChange(await api('/budget/entries', 'POST', body), body.title);
        budgetDraft = null;
        // filen får samma namn och uppgifter bland kvittona
        await api('/documents/' + draft.file, 'PUT', {name: body.title, store: body.title, bought: body.date,
          amount: body.amount, kind: body.kind === 'purchase' ? 'Kvitto' : 'Övrigt'});
      } finally { saving = false; }
      Object.assign(billFilter, {month: '', category: '', status: '', type: '', recipient: ''});
      personFilter = '';
      route();
    })}, form.nodes, h('button', {class: 'primary wide'}, ico('check'), 'Godkänn och spara')),
    me.ai !== 'none' ? h('button', {type: 'button', class: 'wide', onclick: run(async e => {
      e.currentTarget.disabled = true;
      status.textContent = 'Läser av med AI…';
      await suggestFor(draft.file, 'ai');
      route();
    })}, ico('sparkles'), 'Läs av med AI') : null,
    h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      await api('/documents/' + draft.file, 'DELETE');
      budgetDraft = null;
      route();
    })}, 'Avbryt och släng filen'));
}

async function suggestFor(file, method) {
  const r = await api('/budget/suggest', 'POST', {file, method});
  const s = r.suggestion;
  if (s.is_order) {  // hör hemma under Orderbekräftelser
    await suggestOrder(file);
    location.hash = '#/budgetorders';
    return;
  }
  const drawn = s.payment_method === 'autogiro' && s.due_date && s.due_date < today();  // autogirot har redan dragits
  budgetDraft = {what: 'bill', by: me.id, file, message: r.message, match: s.match, order: s.order, values: {title: s.payee, amount: s.amount, date: s.date,
    due_date: s.due_date, kind: s.kind || 'bill', status: s.kind === 'purchase' || drawn ? 'paid' : 'unpaid', lines: s.lines,
    recipient_id: s.recipient_id, recurring_id: s.recurring_id, credit_id: s.credit_id, billing_kind: s.billing_kind, payment_method: s.payment_method,
    category_id: s.category_id, period: s.period, ocr_ref: s.ocr_ref}};
}

// Ladda upp en fil och läs av den. then(file) visar förslaget.
function scanCard(then = file => suggestFor(file, 'local'), label = 'Fota räkning', name = 'Räkning') {
  const status = h('p', {class: 'mut', role: 'status'});
  const send = async file => {
    status.textContent = 'Laddar upp och läser av…';
    const body = new FormData();
    body.append('kind', 'Övrigt');
    body.append('name', `${name} ${today()}`);
    body.append('file', file);
    body.append('private', '1');  // syns bara för mig tills den sparats som delad
    const {file: stored} = await api('/documents', 'POST', body);
    await then(stored);
    route();
  };
  const picker = attrs => {
    const input = h('input', {type: 'file', hidden: true, ...attrs, onchange: run(async () => {
      try { if (input.files[0]) await send(input.files[0]); } finally { status.textContent = ''; }
    })});
    return input;
  };
  const camera = picker({accept: 'image/*', capture: 'environment'}), file = picker({accept: 'image/*,application/pdf'});
  return h('div', {class: 'card'},
    h('div', {class: 'row'}, h('button', {type: 'button', class: 'primary grow', onclick: () => camera.click()}, ico('camera'), label),
      h('button', {type: 'button', class: 'grow', onclick: () => file.click()}, ico('file-text'), 'Bild eller PDF')),
    camera, file, status);
}

function editEntry(e, categories, docs, assets, recurring, recipients, draw, extra) {
  modal(`Ändra ${e.title}`, done => {
    const edit = entryFields(e, categories, docs, assets, recurring, recipients);
    return [
      h('form', {onsubmit: run(async () => {
        const body = edit.read();
        noteChange(await api('/budget/entries/' + e.id, 'PUT', body), body.title);
        const noticed = !!budgetNotice;
        await done(draw);
        if (noticed) scrollTo(0, 0);  // beskedet om ny nivå står överst
      })}, edit.nodes, h('button', {class: 'primary wide'}, 'Spara')),
      e.kind === 'purchase' && e.doc && !e.doc_gone ? receiptItems(e.doc, e.amount) : null,
      extra || null,
      h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
        if (confirm(`Lägga ${e.title} i papperskorgen?`)) { await api('/budget/entries/' + e.id, 'DELETE'); await done(draw); }
      })}, 'Ta bort')];
  });
}

async function budgetBillsView() {
  const [entries, categories, docs, assets, recurring, recipients] = await Promise.all([budgetApi('/budget/entries'), api('/budget/categories'), api('/documents'), loadAssets(),
    api('/budget/recurring'), api('/budget/recipients'), loadPeople()]);
  const fresh = entryFields({}, categories, docs, assets, recurring, recipients);
  if (billFilter.recipient !== 'none' && !recipients.some(r => String(r.id) === billFilter.recipient)) billFilter.recipient = '';
  const list = h('div', {});
  const folds = foldList('bills');

  const draw = () => {
    const matching = forPerson(entries).filter(e => (!billFilter.category || String(e.category_id) === billFilter.category)
      && (!billFilter.status || e.status === billFilter.status)
      && (!billFilter.type || e.billing_kind === billFilter.type)
      && (!billFilter.recipient || String(e.recipient_id ?? 'none') === billFilter.recipient));
    const wanted = matching.filter(e => !billFilter.month || e.month === billFilter.month);
    const month = billFilter.month || budgetMonth || today().slice(0, 7);
    const sum = matching.reduce((total, e) => total + (e.month !== month || e.financed ? 0 : viewAmount(e, e.amount)), 0);
    folds.clear();
    list.replaceChildren(h('p', {class: 'mut'}, `Månadskostnad ${budgetTitle(month)} (inlagda poster): `, h('b', {}, kr(round2(sum))),
      ` · visar ${wanted.length} av ${entries.length}`), ...wanted.map(row));
  };

  const openEditor = e => editEntry(e, categories, docs, assets, recurring, recipients);

  function row(e) {
    const paid = e.status === 'paid';
    const recipient = recipients.find(r => r.id === e.recipient_id);
    return folds.row({id: e.id, title: e.title, onTitle: () => openEditor(e), amount: kr(e.amount),
      meta: billDate(e, today(), e.financed || e.payment_method === 'autogiro' || recipient?.autogiro),
      badges: [e.financed ? h('a', {class: 'tag', href: '#/budgetloans'}, ico('credit-card'), 'betalas via lån & krediter, räknas inte här')
        : h('span', {class: paid || e.payment_method === 'autogiro' || recipient?.autogiro ? 'tag' : 'tag warn'}, paid ? 'betald' : 'obetald'),
        h('span', {class: 'tag cat'}, BILLING_KINDS[e.billing_kind]),
        recipient ? h('span', {class: 'tag'}, ico('building-2'), recipient.name) : null,
        e.payment_method === 'manual' ? null : h('span', {class: 'tag'}, PAYMENT_METHODS[e.payment_method]), tagChips(e.tags)],
      warn: e.doc_gone ? 'bilagan är borttagen' : null,
      body: [
        h('div', {class: 'mut'}, [e.credit_id ? 'Lån & krediter' : BUDGET_KINDS[e.kind], e.category, e.date, e.ocr_ref ? 'OCR ' + e.ocr_ref : null, e.note].filter(Boolean).join(' · ')),
        sharingTags(e),
        e.doc ? h('div', {class: 'chips'}, h('a', {class: 'tag', href: '/docs/' + e.doc, target: '_blank'}, ico('file-text'), 'Öppna bilagan')) : null,
        h('div', {class: 'chips'},
          e.financed ? null : h('button', {type: 'button', class: 'small', onclick: run(async () => {
            await api(`/budget/entries/${e.id}/status`, 'POST', {status: paid ? 'unpaid' : 'paid'});
            await redraw(`fold-bills-${e.id}-toggle`);
          })}, paid ? 'Markera som obetald' : [ico('check'), 'Markera som betald']),
          h('button', {type: 'button', class: 'small', onclick: () => openEditor(e)}, ico('pencil'), 'Ändra'))]});
  }

  const month = h('input', {type: 'month', class: 'grow', 'aria-label': 'Månad', value: billFilter.month, oninput: () => { billFilter.month = month.value; draw(); }});
  const filter = (key, label, options) => h('select', {class: 'grow', 'aria-label': label, onchange: e => { billFilter[key] = e.target.value; draw(); }},
    options.map(([value, text]) => h('option', {value, selected: String(value) === billFilter[key]}, text)));

  show(h('h1', {}, 'Räkningar & inköp'), budgetNav('budgetbills'), billTabs('budgetbills'),
    noticeCard(),
    budgetDraft?.what === 'bill' ? reviewCard(categories, assets, recurring, recipients) : scanCard(),
    h('details', {class: 'card', open: budgetAddOpen}, h('summary', {}, ico('plus'), 'Lägg till för hand'),
      h('form', {onsubmit: run(async () => { const body = fresh.read(); noteChange(await api('/budget/entries', 'POST', body), body.title); route(); })},
        fresh.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    filterbar(h('div', {class: 'row'}, month, h('button', {type: 'button', class: 'small', onclick: () => { billFilter.month = month.value = ''; draw(); }}, 'Alla månader')),
      h('div', {class: 'row'}, filter('category', 'Kategori', categoryOptions(categories, 'Alla kategorier')),
        filter('status', 'Betalstatus', [['', 'Alla'], ['unpaid', 'Obetalda'], ['paid', 'Betalda']]), personSelect(draw)),
      h('div', {class: 'row'}, filter('type', 'Faktureringstyp', [['', 'Alla typer'], ...Object.entries(BILLING_KINDS)]),
        filter('recipient', 'Mottagare', [['', 'Alla mottagare'], ['none', 'Saknar mottagare'], ...recipients.map(r => [r.id, r.name])]))),
    folds.all,
    list);
  draw();
  if (budgetAddOpen) {
    budgetAddOpen = false;
    // efter route() som rullar överst
    setTimeout(() => document.querySelector('details[open]')?.scrollIntoView(), 0);
  }
}

// ---------- lån & krediter ----------
const round2 = n => Math.round(n * 100) / 100;

async function suggestCredit(file, method, old) {
  const r = await api('/budget/suggest', 'POST', {file, method, what: 'credit'});
  const found = Object.fromEntries(Object.entries(r.suggestion).filter(([, v]) => v !== null && v !== ''));
  // ett befintligt kreditköp behåller det som avläsningen inte hittade
  // avlästa avvikande belopp läggs till de sparade, samma betalning ersätts
  if (found.amounts) found.amounts = Object.values(Object.fromEntries([...(old?.amounts || []), ...found.amounts].map(a => [a.number, a])));
  budgetDraft = {what: 'credit', by: me.id, file, message: r.message, old, values: {...old, ...found, doc_file: file}};
}

// Betalningar med annat belopp än månadsbeloppet, t.ex. en högre första avi.
function paymentFields(amounts) {
  const rows = h('div', {}), items = [];
  const add = x => {
    const item = {number: h('input', {class: 'grow', 'aria-label': 'Betalning nummer', placeholder: 'Betalning nr', type: 'number', min: 1, max: 600, value: x.number ?? ''}),
      amount: h('input', {class: 'grow', 'aria-label': 'Belopp utan aviavgift (kr)', placeholder: 'Belopp (kr)', inputmode: 'decimal', value: budgetInput(x.amount)})};
    const node = h('div', {class: 'row'}, item.number, item.amount,
      h('button', {type: 'button', class: 'small', 'aria-label': 'Ta bort betalningen', onclick: () => { items.splice(items.indexOf(item), 1); node.remove(); }}, ico('x', 'solo')));
    items.push(item);
    rows.append(node);
  };
  (amounts || []).forEach(add);
  const node = h('details', {open: !!items.length}, h('summary', {}, 'Betalningar med annat belopp'),
    h('p', {class: 'mut'}, 'Nummer 1 är den första betalningen. Ange beloppet utan aviavgift. Övriga månader får månadsbeloppet.'),
    rows, h('button', {type: 'button', class: 'small', onclick: () => add({})}, ico('plus'), 'Lägg till belopp'));
  // helt tomma rader hoppas över
  const read = () => items.filter(x => x.number.value || x.amount.value.trim()).map(x => {
    const value = num(x.amount);
    if (!x.number.value || !(value >= 0 && value <= 1e9)) throw new Error('Fyll i nummer och belopp för varje betalning');
    return {number: +x.number.value, amount: value};
  });
  return {node, read};
}

const loanBadge = type => h('span', {class: 'tag cat'}, type);
// Rubrikerna beror på typen: ett kreditköp har en vara och ett pris, övriga lån ett namn och ett lånebelopp.
const loanWords = type => type === PURCHASE_LOAN
  ? {name: 'Vara', example: 'T.ex. TV', creditor: 'Kreditgivare', price: 'Inköpspris', priceLabel: 'Inköpspris kontant (kr)', what: 'inköpspris'}
  : {name: 'Namn på lånet', example: 'T.ex. ' + type, creditor: 'Långivare', price: 'Lånebelopp', priceLabel: 'Lånebelopp (kr)', what: 'lånebelopp'};

// links: listorna att koppla till, utelämnas när ett avtal just skannats in
function creditFields(x, categories, links) {
  const {f, input, select} = budgetForm();
  const money = (key, label) => input(key, label, budgetInput(x[key]), {inputmode: 'decimal'});
  const standard = categories.find(c => c.name === 'Lån & krediter')?.id;
  const pick = (key, label, rows, current) => select(key, label,
    [['', 'Ingen koppling'], ...(x[key] && !rows.some(r => r.id === x[key]) ? [[x[key], current || 'Borttaget']] : []),
      ...rows.map(r => [r.id, r.name || r.title])], x[key]);
  const payments = paymentFields(x.amounts);
  const open = h('input', {type: 'checkbox', checked: !!x.incomplete});
  const rest = h('div', {},
    h('div', {class: 'row end'}, input('remaining_months', 'Återstående månader (valfritt)', '', {type: 'number', min: 1, max: 600}),
      input('end_date', 'Sista betalningen (valfritt)', x.incomplete && !(x.start_date && x.months) ? x.end_date : '', {type: 'date'})),
    h('p', {class: 'mut'}, 'Räcker med namn eller kreditgivare och belopp per månad. Ränta och avgifter räknas inte förrän '
      + 'inköpspris eller lånebelopp, första betalningen och antal månader är ifyllda.'));
  const missingText = document.createTextNode('');
  const nodes = [
    select('loan_type', 'Typ', LOAN_TYPES.map(t => [t, t]), x.loan_type ?? PURCHASE_LOAN),
    h('label', {class: 'check'}, open, missingText),
    input('name', 'Vara', x.name, {maxlength: 120, placeholder: 'T.ex. TV'}),
    h('div', {class: 'row end'}, input('creditor', 'Kreditgivare', x.creditor, {maxlength: 80}),
      select('category_id', 'Kategori', categoryOptions(categories), x.category_id ?? standard)),
    select('recipient_id', 'Fast kostnad (mottagare)', [['', 'Ingen'], ...(links?.recipients || []).map(r => [r.id, r.name])], x.recipient_id),
    h('div', {class: 'row end'}, money('price', 'Inköpspris kontant (kr)'), money('monthly', 'Per månad utan aviavgift (kr)')),
    h('div', {class: 'row end'}, money('invoice_fee', 'Aviavgift per månad (kr)'), money('setup_fee', 'Uppläggningsavgift (kr)')),
    h('div', {class: 'row end'}, money('other_fees', 'Övriga kostnader totalt (kr)'), money('rate', 'Ränta (%)')),
    h('div', {class: 'row end'}, money('effective_rate', 'Effektiv ränta (%)')),
    h('div', {class: 'row end'}, input('months', 'Antal månader', x.months, {type: 'number', min: 1, max: 600}),
      input('start_date', 'Första betalningen', x.start_date, {type: 'date'})),
    rest,
    payments.node,
    links ? [pick('asset_id', 'Inventarium (valfritt)', links.assets, x.asset),
      pick('entry_id', 'Köpet som redan är inlagt (räknas då inte)', links.entries),
      pick('recurring_id', 'Återkommande kostnad den ersätter', links.recurring)] : null,
    input('tags', TAG_LABEL, x.tags, {maxlength: 200, placeholder: 'T.ex. bil, försäkring'}),
    input('note', 'Anteckning', x.note, {maxlength: 1000})];
  const sharing = sharingFields(x);
  nodes.push(...sharing.nodes);
  if (links) lenderPicker(x, f, nodes, links.recipients, () => sharing.read().visibility);
  const show_ = () => {
    const words = loanWords(f.loan_type.value);
    rest.hidden = !open.checked;
    f.name.placeholder = words.example;
    for (const [key, text] of [['name', words.name], ['creditor', words.creditor], ['price', words.priceLabel]])
      f[key].parentElement.querySelector('label').textContent = text;
    missingText.textContent = `Saknar ${words.what} / första betalningsdatum`;
  };
  open.addEventListener('change', show_);
  f.loan_type.addEventListener('change', show_);
  show_();
  const value = (key, label) => {
    const n = num(f[key]);
    if (n !== null && !(n >= 0 && n <= 1e9)) throw new Error(`Kontrollera ${label}`);
    return n;
  };
  const read = () => {
    const price = value('price', 'inköpspriset'), monthly = value('monthly', 'månadsbeloppet');
    if (!monthly) throw new Error('Skriv belopp per månad');
    if (!open.checked && price === null) throw new Error(`Skriv ${loanWords(f.loan_type.value).what}, eller kryssa i att uppgiften saknas`);
    if (!open.checked && !f.months.value) throw new Error('Skriv antal månader');
    if (!f.category_id.value) throw new Error('Välj en kategori');
    const linked = key => f[key] ? (f[key].value ? +f[key].value : null) : x[key] ?? null;
    return {loan_type: f.loan_type.value, name: f.name.value, creditor: f.creditor.value, category_id: +f.category_id.value, price, monthly,
      rate: value('rate', 'räntan'), invoice_fee: value('invoice_fee', 'aviavgiften') || 0,
      setup_fee: value('setup_fee', 'uppläggningsavgiften') || 0, other_fees: value('other_fees', 'övriga kostnader') || 0,
      effective_rate: value('effective_rate', 'den effektiva räntan'), amounts: payments.read(),
      incomplete: open.checked, end_date: open.checked ? f.end_date.value : '',
      remaining_months: open.checked && f.remaining_months.value ? +f.remaining_months.value : null,
      months: f.months.value ? +f.months.value : null, start_date: f.start_date.value, note: f.note.value, tags: f.tags.value, doc_file: x.doc_file || '',
      recipient_id: f.recipient_id.value ? +f.recipient_id.value : null,
      asset_id: linked('asset_id'), entry_id: linked('entry_id'), recurring_id: linked('recurring_id'), ...sharing.read()};
  };
  return {nodes, read};
}

// Långivaren som mottagare: väljs själv för ett nytt lån när namnet finns, annars kan den skapas härifrån.
function lenderPicker(x, f, nodes, recipients, visibility) {
  const wanted = () => (f.creditor.value || f.name.value).trim();
  const find = name => recipients.find(r => r.visibility === visibility() && r.name.toLowerCase() === name.toLowerCase());
  const create = h('button', {type: 'button', class: 'small', onclick: run(async () => {
    const body = {name: wanted(), visibility: visibility()};
    let id = find(body.name)?.id;
    if (!id) {
      ({id} = await api('/budget/recipients', 'POST', body));
      recipients.push({id, ...body});
      f.recipient_id.append(h('option', {value: id}, body.name));
    }
    f.recipient_id.value = id;
    update();
  })});
  const update = () => {
    create.textContent = `+ Skapa fast kostnad: "${wanted()}"`;
    create.hidden = !wanted() || !!f.recipient_id.value || !!find(wanted());
  };
  const match = () => {
    if (!f.recipient_id.value) f.recipient_id.value = find(wanted())?.id ?? '';
    update();
  };
  f.creditor.addEventListener('input', update);
  f.name.addEventListener('input', update);
  f.creditor.addEventListener('change', match);
  f.recipient_id.addEventListener('change', update);
  if (!x.id && !x.recipient_id) match(); else update();
  nodes.splice(nodes.indexOf(f.recipient_id.parentElement) + 1, 0, h('div', {}, create));
}

function creditReview(categories, links) {
  const draft = budgetDraft, old = draft.old;
  const form = creditFields(draft.values, categories, links);
  const status = h('p', {class: draft.message ? 'err' : 'mut', role: 'status'},
    draft.message || 'Jämför med avtalet innan du godkänner.');
  let saving = false;
  return h('div', {class: 'card'},
    h('h2', {}, old ? `Granska avtalet för ${old.name}` : 'Granska innan du sparar'),
    h('p', {}, h('a', {href: '/docs/' + draft.file, target: '_blank'}, ico('file-text'), 'Öppna avtalet')),
    status,
    h('form', {onsubmit: run(async () => {
      const body = form.read();
      if (saving) return;
      saving = true;
      try {
        await api('/budget/credits' + (old ? '/' + old.id : ''), old ? 'PUT' : 'POST', body);
        budgetDraft = null;
        await api('/documents/' + draft.file, 'PUT', {name: `Avtal ${body.name}`.slice(0, 120), store: body.creditor,
          bought: '', amount: body.price, kind: 'Övrigt'});
      } finally { saving = false; }
      route();
    })}, form.nodes, h('button', {class: 'primary wide'}, ico('check'), 'Godkänn och spara')),
    me.ai !== 'none' ? h('button', {type: 'button', class: 'wide', onclick: run(async e => {
      e.currentTarget.disabled = true;
      status.textContent = 'Läser av med AI…';
      await suggestCredit(draft.file, 'ai', old);
      route();
    })}, ico('sparkles'), 'Läs av med AI') : null,
    h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      await api('/documents/' + draft.file, 'DELETE');
      budgetDraft = null;
      route();
    })}, 'Avbryt och släng filen'));
}

// Varningen i översikten och kreditlistan. credits: pågående kreditköp som saknar uppgifter.
function missingTerms(credits) {
  if (!credits.length) return null;
  const count = credits.length === 1 ? '1 kredit saknar underlag' : `${credits.length} krediter saknar underlag`;
  return h('a', {class: 'card', href: '#/budgetloans'}, h('div', {class: 'grow'}, h('b', {class: 'err'}, ico('triangle-alert'), count),
    h('div', {class: 'mut'}, `${credits.map(c => c.name).join(', ')}. Summan för kreditkostnader är inte komplett förrän uppgifterna är ifyllda. `
      + 'Månadskostnaden räknas med i budgeten.')));
}

// Delsummor per typ och totalt, uträknade av servern för samma vy och person som listan.
function loanTotals(summary) {
  const left = x => x.running === x.unknown && x.unknown ? 'kvar okänt' : `${kr(x.remaining)} kvar${x.unknown ? ' + okänt' : ''}`;
  const line = (label, x, total) => h('div', {class: 'fact'}, h(total ? 'b' : 'span', {}, label),
    h(total ? 'b' : 'span', {}, x.running ? `${kr(x.monthly)}/mån · ${left(x)}` : 'inget pågående'));
  return h('div', {class: 'card'}, h('h2', {}, budgetView_ === 'mine' ? 'Min del per typ' : 'Per typ'),
    summary.groups.map(g => line(g.type, g)), line('Totalt', summary.total, true));
}

function editCredit(c, categories, links, docs, draw) {
  const edit = creditFields(c, categories, links);
  const contract = h('select', {'aria-label': 'Avtal bland kvittona'}, [['', 'Inget avtal'],
    ...(c.doc && !docs.some(d => d.file === c.doc) ? [[c.doc, c.doc_name]] : []), ...docs.map(d => [d.file, d.name])]
    .map(([value, text]) => h('option', {value, selected: value === (c.doc || '')}, text)));
  modal(`Ändra ${c.name}`, done => [
    h('form', {onsubmit: run(async () => {
      await api('/budget/credits/' + c.id, 'PUT', {...edit.read(), doc_file: contract.value});
      await done(draw);
    })}, edit.nodes, h('label', {}, 'Avtal'), contract, h('button', {class: 'primary wide'}, 'Spara')),
    h('button', {type: 'button', class: 'danger wide', onclick: run(async () => {
      if (confirm(`Lägga ${c.name} i papperskorgen? Betalda månader ligger kvar.`)) { await api('/budget/credits/' + c.id, 'DELETE'); await done(draw); }
    })}, 'Ta bort')]);
}

async function budgetCreditView() {
  await loadPeople();
  const [all, categories, {assets}, entries, recurring, docs, recipients] = await Promise.all([budgetApi('/budget/credits'),
    api('/budget/categories'), api('/assets'), api('/budget/entries'), api('/budget/recurring'), api('/documents'), api('/budget/recipients')]);
  if (personFilter && !personName(+personFilter)) personFilter = '';
  const credits = forPerson(all);
  const person = budgetView_ !== 'mine' && personFilter ? '&person=' + personFilter : '';
  const summary = await api(`/budget/credits/summary?view=${budgetView_}${person}`);
  if (!summary.groups.some(g => g.type === loanFilter)) loanFilter = '';
  const links = {assets, recurring, recipients, entries: entries.filter(e => e.kind !== 'recurring_instance')};
  const fresh = creditFields({}, categories, links);
  const draft = budgetDraft?.what === 'credit' ? budgetDraft : null;
  const running = credits.filter(c => !c.finished);
  const open = running.filter(c => c.incomplete);
  // ränta och avgifter för hela avtalen, i vyn "Min budget" min andel
  const costs = running.filter(c => !c.incomplete)
    .reduce((s, c) => s + (c.fees + Math.max(0, c.interest)) * (c.monthly_total ? viewAmount(c, c.monthly_total) / c.monthly_total : 0), 0);
  const fact = (label, value) => h('div', {class: 'fact'}, h('span', {}, label), h('span', {}, value));

  const list = foldList('loans');

  show(h('h1', {}, 'Lån & krediter'), budgetNav('budgetloans'),
    credits.length ? h('div', {class: 'stats'},
      kpiCard({icon: 'calendar', tone: 'violet', label: budgetView_ === 'mine' ? 'Min del per månad' : 'Per månad', value: kr(summary.total.monthly),
        note: `${summary.total.running} pågående`}),
      kpiCard({icon: 'coins', label: 'Kvar att betala', value: summary.total.running && summary.total.running === summary.total.unknown ? 'okänt' : kr(summary.total.remaining),
        note: summary.total.unknown ? 'plus okända belopp' : 'på pågående avtal', warn: !!summary.total.unknown})) : null,
    credits.length ? loanTotals(summary) : null,
    running.length > open.length ? h('p', {class: 'mut'}, `Ränta och avgifter på pågående avtal: ${kr(round2(costs))}${open.length ? ' (inte komplett)' : ''}.`) : null,
    missingTerms(open),
    draft ? creditReview(categories, links)
      : scanCard(file => suggestCredit(file, 'local'), 'Fota avtal', 'Avtal'),
    h('details', {class: 'card'}, h('summary', {}, ico('plus'), 'Lägg till för hand'),
      h('form', {onsubmit: run(async () => { await api('/budget/credits', 'POST', fresh.read()); route(); })},
        fresh.nodes, h('button', {class: 'primary wide'}, 'Spara'))),
    summary.groups.length > 1 || budgetView_ !== 'mine' && budgetMembers.length > 1 ? filterbar(personSelect(() => route()),
      summary.groups.length > 1 ? h('div', {class: 'chips', role: 'group', 'aria-label': 'Lånetyp'},
        [['', 'Alla', summary.total.count], ...summary.groups.map(g => [g.type, g.type, g.count])].map(([value, text, count]) =>
          h('button', {type: 'button', class: 'chip', 'aria-pressed': String(loanFilter === value),
            onclick: () => { loanFilter = value; route(); }}, `${text} (${count})`))) : null) : null,
    list.all,
    summary.groups.filter(g => !loanFilter || g.type === loanFilter).map(g => [h('h2', {}, g.type),
    credits.filter(c => c.loan_type === g.type).map(card)]));

  function card(c) {
    const paidOff = c.status === 'paid_off';
    const openEditor = () => editCredit(c, categories, links, docs);
    const body = [
      h('div', {class: 'mut'}, [c.creditor, c.rate == null ? null : `ränta ${budgetInput(c.rate)} %`,
        c.effective_rate == null ? null : `effektiv ${budgetInput(c.effective_rate)} %`, c.category].filter(Boolean).join(' · ')),
      sharingTags(c),
      fact(loanWords(c.loan_type).price, c.price == null ? 'saknas' : kr(c.price)),
      c.amounts.length ? h('div', {class: 'sub'}, 'Annat belopp: ' + c.amounts.map(a => `nr ${a.number}: ${kr(a.amount)}`).join(', ')) : null,
      c.incomplete ? h('p', {class: 'mut'}, c.price != null && c.start_date && c.months
        ? `Totalkostnad, ränta och avgifter visas när krysset Saknar ${loanWords(c.loan_type).what} / första betalningsdatum tas bort (under Ändra).`
        : `Totalkostnad, ränta och avgifter visas när ${loanWords(c.loan_type).what}, första betalningen och antal månader är ifyllda (under Ändra).`)
        : [fact('Totalkostnad', kr(c.total)), fact('Extra kostnad', kr(c.extra)),
          h('div', {class: 'sub'}, `varav avgifter ${kr(c.fees)} och ränta ${kr(c.interest)}`)],
      fact('Kvar', paidOff ? 'slutbetald ' + c.paid_off_date : c.remaining == null ? 'okänt'
        : `${c.remaining}${c.months ? ' av ' + c.months : ''} mån · ${kr(c.remaining_amount)}`),
      fact('Sista betalningen', c.end_date || 'okänd'),
      c.extra < -1 ? h('p', {class: 'err'}, `Betalningarna blir lägre än ${loanWords(c.loan_type).what}et. Kontrollera uppgifterna.`) : null,
      h('div', {class: 'chips'},
        c.doc ? h('a', {class: 'tag', href: '/docs/' + c.doc, target: '_blank'}, ico('file-text'), 'Öppna avtalet') : null,
        c.doc_gone ? h('span', {class: 'tag warn'}, 'avtalet är borttaget') : null,
        c.asset ? h('a', {class: 'tag', href: '#/thing/' + c.asset_id}, ico('armchair'), c.asset) : null),
      h('div', {class: 'chips'},
        h('button', {type: 'button', class: 'small', onclick: run(async () => {
          if (!paidOff && !confirm(`Markera ${c.name} som slutbetald? Kommande månader räknas då inte.`)) return;
          await api(`/budget/credits/${c.id}/status`, 'POST', {status: paidOff ? 'active' : 'paid_off'});
          await redraw(`fold-loans-${c.id}-toggle`);
        })}, paidOff ? 'Öppna igen' : [ico('check'), 'Markera slutbetald']),
        h('button', {type: 'button', class: 'small', onclick: openEditor}, ico('pencil'), 'Ändra')),
      h('details', {}, h('summary', {}, c.doc ? 'Läs in avtalet på nytt' : 'Läs in avtalet'),
        scanCard(file => suggestCredit(file, 'local', c), 'Fota avtal', 'Avtal'))];
    return list.row({id: c.id, title: c.name, onTitle: openEditor, amount: kr(c.monthly_total) + '/mån',
      badges: [loanBadge(c.loan_type), c.finished ? h('span', {class: 'tag'}, paidOff ? 'slutbetald' : 'avslutad enligt planen') : null, tagChips(c.tags)],
      warn: c.incomplete ? 'uppgifter saknas' : null, body});
  }
}
