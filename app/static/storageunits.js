// Förrådets enhetstyper: uppslag, filter, chip och inställningar. Använder h(), api(), run(), modal(), settingsView().
const DEFAULT_UNIT_TYPE = 1;  // "Låda (flera saker)", även om den bytt namn eller arkiverats
const BUILTIN_UNIT_TYPE = {id: DEFAULT_UNIT_TYPE, name: 'Låda', scope: 'multi', icon: '📦', color: '#62c8ff', archived: false};
const UNIT_SCOPES = [['multi', 'Flera saker'], ['single', 'En sak']];
const UNIT_ICONS = ['📦', '🎁', '🎒', '👝', '🛍️', '🧳', '🧺', '🪣', '🧰', '🗃️', '💼', '👜'];

// Enhetens typ. Saknas den, eller finns den inte längre, gäller förvald typ.
const unitTypeOf = (unit, types) => types.find(t => t.id === unit.unit_type_id)
  || types.find(t => t.id === DEFAULT_UNIT_TYPE) || BUILTIN_UNIT_TYPE;
// typeId 0 = alla.
const unitsOfType = (units, types, typeId) => units.filter(u => !typeId || unitTypeOf(u, types).id === typeId);
// Typerna som minst en enhet har, i sorteringsordningen. Även arkiverade, så att enheterna går att filtrera fram.
const typesInUse = (units, types) => {
  const used = new Set(units.map(u => unitTypeOf(u, types).id));
  return types.filter(t => used.has(t.id));
};
// Det som går att välja: aktiva typer, plus den enheten redan har.
const typeChoices = (types, current) => types.filter(t => !t.archived || t.id === current);

// Förvalen sparas som emoji i databasen och ritas som Lucide-ikoner. En egen symbol visas som den är.
const UNIT_LUCIDE = {'📦': 'package', '🎁': 'gift', '🎒': 'backpack', '👝': 'wallet-minimal', '🛍️': 'shopping-bag', '🧳': 'luggage',
  '🧺': 'shopping-basket', '🪣': 'paint-bucket', '🧰': 'toolbox', '🗃️': 'archive', '💼': 'briefcase', '👜': 'handbag'};
const unitIcon = icon => UNIT_LUCIDE[icon] ? ico(UNIT_LUCIDE[icon]) : icon + ' ';

function unitChip(unit, types) {
  const t = unitTypeOf(unit, types);
  return h('span', {class: 'tag unit', style: `--tone:${t.color}`}, unitIcon(t.icon), t.name);
}

function unitTypeForm(type, done) {
  const name = h('input', {required: true, maxlength: 40, value: type?.name, placeholder: 'T.ex. Back'});
  const scope = h('select', {}, UNIT_SCOPES.map(([v, t]) => h('option', {value: v, selected: v === type?.scope}, t)));
  const icons = type && !UNIT_ICONS.includes(type.icon) ? [...UNIT_ICONS, type.icon] : UNIT_ICONS;
  const icon = h('select', {}, icons.map(i => h('option', {value: i, selected: i === type?.icon}, i)));
  const color = h('input', {type: 'color', class: 'swatch', value: type?.color || BUILTIN_UNIT_TYPE.color});
  const saved = () => done(() => settingsView('unittypes'));
  return h('form', {onsubmit: run(async () => {
    const body = {name: name.value, scope: scope.value, icon: icon.value, color: color.value};
    await api('/storage-unit-types' + (type ? '/' + type.id : ''), type ? 'PUT' : 'POST', body);
    await saved();
  })}, h('label', {}, 'Namn'), name, h('label', {}, 'Innehåll'), scope, h('label', {}, 'Ikon'), icon, h('label', {}, 'Färg'), color,
    h('button', {class: 'primary wide'}, type ? 'Spara' : 'Lägg till'),
    type ? h('button', {type: 'button', class: 'wide', onclick: run(async () => {
      await api('/storage-unit-types/' + type.id, 'PUT', {archived: !type.archived});
      await saved();
    })}, type.archived ? 'Visa igen' : 'Arkivera') : null,
    type && !type.archived ? h('p', {class: 'mut'}, 'En arkiverad typ går inte att välja, men enheter som har den behåller den.') : null);
}

function unitTypesCard(types, open) {
  const move = (index, step) => run(async () => {
    const ids = types.map(t => t.id);
    [ids[index], ids[index + step]] = [ids[index + step], ids[index]];
    await api('/storage-unit-types/order', 'PUT', {ids});
    await settingsView('unittypes');
  });
  return h('details', {class: 'card', open}, h('summary', {}, `Förråd: Enhetstyper (${types.filter(t => !t.archived).length})`),
    types.map((t, n) => h('div', {class: 'row item'},
      h('div', {class: 'grow'}, unitChip({unit_type_id: t.id}, types),
        h('div', {class: 'sub'}, UNIT_SCOPES.find(s => s[0] === t.scope)[1] + (t.archived ? ' · arkiverad' : ''))),
      h('button', {type: 'button', class: 'small', disabled: n === 0, 'aria-label': 'Flytta upp ' + t.name, onclick: move(n, -1)}, ico('arrow-up', 'solo')),
      h('button', {type: 'button', class: 'small', disabled: n === types.length - 1, 'aria-label': 'Flytta ner ' + t.name, onclick: move(n, 1)}, ico('arrow-down', 'solo')),
      h('button', {type: 'button', class: 'small', 'aria-haspopup': 'dialog', 'aria-label': 'Ändra ' + t.name,
        onclick: () => modal('Ändra enhetstyp', done => unitTypeForm(t, done))}, 'Ändra'))),
    h('button', {type: 'button', class: 'wide', 'aria-haspopup': 'dialog',
      onclick: () => modal('Ny enhetstyp', done => unitTypeForm(null, done))}, ico('plus'), 'Ny enhetstyp'));
}

if (typeof module !== 'undefined') module.exports = {unitTypeOf, unitsOfType, typesInUse, typeChoices};
