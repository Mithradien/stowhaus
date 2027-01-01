// KpiCard: nyckeltalskort med ikon, rubrik, huvudsiffra och valfri undertext, trend, sparkline eller mätare.
// Återanvändbart i alla vyer, lägg korten i <div class="stats">. Använder h() (app.js) och svg() (dashboard.js).
//
// kpiCard({
//   icon: 'package',                     namn i KPI_ICONS
//   label: 'Lådor', value: 12,
//   tone: 'info',                        accent (förval), ok, warn, danger, info eller violet
//   href: '#/boxes',                     valfri, gör hela kortet till en länk
//   note: 'i förrådet', warn: false,     valfri undertext, bärnsten om warn
//   trend: {dir: 'up', text: '4 % mot förra månaden', good: true},     valfri; dir: up, down eller flat
//   spark: [3, 5, 4, 8],                 valfri, minst två tal
//   progress: {value: 3, max: 12, label: 'Andel packade lådor'},       valfri, visas om spark saknas
// })

// Ikoner från Lucide (ISC, se lucide-LICENSE.txt). Fler läggs till genom att kopiera in ikonens path-data.
const KPI_ICONS = {
  package: ['M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z', 'M12 22V12', 'M3.29 7 12 12l8.71-5', 'm7.5 4.27 9 5.15'],
  coins: ['M13.744 17.736a6 6 0 1 1-7.48-7.48', 'M15 6h1v4', 'm6.134 14.768.866-.5 2 3.464', 'M10 8a6 6 0 1 0 12 0a6 6 0 1 0-12 0'],
  history: ['M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8', 'M3 3v5h5', 'M12 7v5l4 2'],
  backpack: ['M4 10a4 4 0 0 1 4-4h8a4 4 0 0 1 4 4v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z', 'M8 10h8', 'M8 18h8', 'M8 22v-6a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v6', 'M9 6V4a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2'],
  up: ['M16 7h6v6', 'm22 7-8.5 8.5-5-5L2 17'],
  down: ['M16 17h6v-6', 'm22 17-8.5-8.5-5 5L2 7'],
  flat: ['M5 12h14'],
};
const TREND_WORDS = {up: 'Ökar', down: 'Minskar', flat: 'Oförändrat'};

// Ren uträkning utan DOM, så att den går att testa.
// Linjens punkter i en ruta på width × height, med luft för linjebredden. Null om det inte finns en linje att rita.
function sparkPoints(values, width = 100, height = 28, pad = 2) {
  if (!Array.isArray(values) || values.length < 2 || !values.every(Number.isFinite)) return null;
  const low = Math.min(...values), span = Math.max(...values) - low;
  return values.map((v, i) => [i * width / (values.length - 1),
    span ? height - pad - (v - low) / span * (height - 2 * pad) : height / 2]);
}
// Andelen i hela procent, 0–100. Null när det inte finns något att mäta mot.
function progressPercent({value, max = 100}) {
  return Number.isFinite(value) && max > 0 ? Math.round(Math.min(Math.max(value / max, 0), 1) * 100) : null;
}

function kpiIcon(name, cls, label) {
  return svg('svg', {viewBox: '0 0 24 24', class: cls, ...(label ? {role: 'img', 'aria-label': label} : {'aria-hidden': 'true'})},
    ...(KPI_ICONS[name] || ICONS[name]).map(d => svg('path', {d})));
}

function kpiCard({icon, label, value, tone = 'accent', href, onclick, note, warn, trend, spark, progress}) {
  const points = sparkPoints(spark);
  const percent = !points && progress ? progressPercent(progress) : null;
  const line = points && 'M' + points.map(p => p.map(n => +n.toFixed(2)).join(' ')).join('L');
  return h(href ? 'a' : 'div', {class: 'kpi ' + tone, href, onclick},
    kpiIcon(icon, 'kpimark'),
    h('div', {class: 'kpitop'}, h('span', {class: 'kpitile'}, kpiIcon(icon, 'kpisvg')), h('span', {class: 'kpilabel'}, label)),
    h('div', {class: 'kpivalue'}, value),
    trend ? h('div', {class: 'kpitrend' + (trend.good == null ? '' : trend.good ? ' good' : ' bad')},
      kpiIcon(trend.dir, 'kpisvg', TREND_WORDS[trend.dir]), h('span', {}, trend.text)) : null,
    note ? h('div', {class: warn ? 'kpinote warn' : 'kpinote'}, note) : null,
    points ? svg('svg', {viewBox: '0 0 100 28', preserveAspectRatio: 'none', class: 'kpispark', 'aria-hidden': 'true'},
      svg('path', {class: 'area', d: line + 'L100 28L0 28Z'}), svg('path', {class: 'line', d: line})) : null,
    percent != null ? h('div', {class: 'kpibar', role: 'meter', 'aria-label': progress.label, 'aria-valuemin': 0, 'aria-valuemax': 100,
      'aria-valuenow': percent, 'aria-valuetext': percent + ' %'}, h('i', {style: `width:${percent}%`})) : null);
}

if (typeof module !== 'undefined') module.exports = {sparkPoints, progressPercent};
