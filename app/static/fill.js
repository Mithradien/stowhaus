// Fyllnadsgrad för förrådets enheter: mätaren på enheten och vätskekortet i Förråd → Översikt.
// Vyerna använder h() (app.js) och svg() (dashboard.js), uträkningarna är utan DOM så att de går att testa.
const fillTone = percent => percent >= 100 ? 'full' : percent >= 80 ? 'high' : percent >= 50 ? 'mid' : 'low';
// Avrundas nedåt, så att 100 % bara visas när det verkligen är fullt.
const fillPercent = (used, max) => Math.floor(Math.min(used * 100 / max, 100));

// En enhet. Null när den varken har kapacitet eller är markerad som full. Antalet är sakraderna, som i "3 saker".
function unitFill(unit) {
  const max = unit.capacityMax > 0 ? unit.capacityMax : null;
  const full = Boolean(unit.markedFull);
  if (!max && !full) return null;
  const count = unit.count ?? unit.items?.length ?? 0;
  const percent = full ? 100 : fillPercent(count, max);
  return {count, max, full, percent, tone: fillTone(percent)};
}

// Alla enheter med kapacitet, viktat: summan av sakerna / summan av kapaciteten. En fullmarkerad räknas som sitt max,
// och det som ligger över max räknas inte, så att en överfull enhet inte döljer ledig plats i en annan.
function totalFill(units) {
  const rated = units.map(unitFill).filter(f => f && f.max);
  if (!rated.length) return null;
  const used = rated.reduce((sum, f) => sum + (f.full ? f.max : Math.min(f.count, f.max)), 0);
  const capacity = rated.reduce((sum, f) => sum + f.max, 0);
  const percent = fillPercent(used, capacity);
  return {used, capacity, units: rated.length, without: units.length - rated.length, percent, tone: fillTone(percent)};
}

const meterAttrs = (percent, label, text) => ({role: 'meter', 'aria-label': label, 'aria-valuemin': 0, 'aria-valuemax': 100,
  'aria-valuenow': percent, 'aria-valuetext': text});

function fillBar(unit) {
  const f = unitFill(unit);
  if (!f) return null;
  const amount = f.max ? `${f.count} / ${f.max}` : '';
  const text = f.full ? ['Full', amount].filter(Boolean).join(' · ') : amount;
  return h('div', {class: 'fill fill-' + f.tone},
    h('div', {class: 'fillbar', ...meterAttrs(f.percent, 'Fyllnadsgrad', `${f.percent} %, ${text}`)}, h('i', {style: `width:${f.percent}%`})),
    h('span', {class: 'filltext'}, text));
}

// En våglängd är 100 enheter, så en förflyttning på 100 går runt utan skarv.
const WAVE = 'M-200 0Q-175-5-150 0T-100 0T-50 0T0 0T50 0T100 0T150 0T200 0V130H-200Z';

function liquidCard(units) {
  const t = totalFill(units);
  const card = (...kids) => h('section', {class: 'card liquidcard', 'aria-label': 'Totalt utrymme'}, h('h2', {}, 'Totalt utrymme'), ...kids);
  if (!t) return card(h('p', {class: 'mut'},
    'Ingen enhet har någon kapacitet angiven ännu. Öppna en enhet, välj "Ändra enheten" och fyll i kapacitet.'));
  // helt tom och helt full göms vågkammen utanför rutan
  const level = t.percent >= 100 ? -6 : t.percent <= 0 ? 106 : 100 - t.percent;
  const wave = (cls, dy) => svg('g', {transform: `translate(0 ${level + dy})`}, svg('path', {class: cls, d: WAVE}));
  const text = `${t.used} av ${t.capacity} platser · ${t.units} ${t.units === 1 ? 'enhet' : 'enheter'} med kapacitet`;
  return card(
    h('div', {class: 'tank fill-' + t.tone, ...meterAttrs(t.percent, 'Totalt utrymme', `${t.percent} %, ${text}`)},
      svg('svg', {viewBox: '0 0 200 100', preserveAspectRatio: 'none', 'aria-hidden': 'true'}, wave('wave back', -3), wave('wave', 0)),
      h('b', {}, t.percent + ' %')),
    h('p', {class: 'mut'}, text + (t.without ? `. ${t.without} utan kapacitet räknas inte.` : '')));
}

if (typeof module !== 'undefined') module.exports = {unitFill, totalFill, fillTone};
