// Säg eller skriv en lista. Använder h(), show(), reviewForm() och me från app.js.
const NUMBER_WORDS = (() => {
  const ones = {en: 1, ett: 1, två: 2, tre: 3, fyra: 4, fem: 5, sex: 6, sju: 7, åtta: 8, nio: 9};
  const all = {...ones, tio: 10, elva: 11, tolv: 12, tretton: 13, fjorton: 14, femton: 15, sexton: 16, sjutton: 17, arton: 18, nitton: 19};
  ['tjugo', 'trettio', 'fyrtio', 'femtio', 'sextio', 'sjuttio', 'åttio', 'nittio'].forEach((tens, i) => {
    all[tens] = (i + 2) * 10;
    for (const [word, n] of Object.entries(ones)) all[tens + word] = (i + 2) * 10 + n;
  });
  return all;
})();
const count = word => /^\d{1,3}$/.test(word) ? +word : NUMBER_WORDS[word.toLowerCase()] ?? 0;
// Efter de här orden hör en siffra till saken ("storlek 38"), och före de här är den ett mått ("5 meter").
const KEEPS_NEXT = new Set('stl storlek nr nummer i på för med om till från av'.split(' '));
const UNITS = new Set('m meter cm mm liter l dl watt w volt v tum år kg gram delar bitar pack'.split(' '));

function parseSpoken(text) {
  const items = [];
  const chunks = text.split(/[\n;!?]+|[,.](?!\d)|(?<![\p{L}\d])(?:och|samt|sen|sedan|plus|nästa)(?![\p{L}\d])/iu);
  for (const chunk of chunks) {
    const words = (chunk || '').trim().replace(/^(?:(?:jag lägger i|jag har|så|också|även)\s+)+/i, '').split(/\s+/).filter(Boolean);
    let part = [];
    const flush = () => {
      let qty = 1;
      if (part.length > 1 && count(part[0]) && !UNITS.has(part[1].toLowerCase())) qty = count(part.shift());
      else if (part.length > 1 && /^\d{1,3}(st|x)$/i.test(part[0])) qty = parseInt(part.shift());
      if (part.length > 1 && /^(st|stycken|x)$/i.test(part[0])) part.shift();
      const name = part.join(' ').trim().slice(0, 120);
      part = [];
      if (name && !count(name)) items.push({name: name[0].toUpperCase() + name.slice(1), qty: Math.max(1, qty)});
    };
    words.forEach((word, i) => {
      // ett antal mitt i texten börjar nästa sak: "tre julkulor två ljusslingor"
      const previous = part.at(-1)?.toLowerCase(), next = words[i + 1]?.toLowerCase();
      if (count(word) && next && part.length && !count(previous) && !KEEPS_NEXT.has(previous) && !UNITS.has(next)) flush();
      part.push(word);
    });
    flush();
  }
  return items;
}

let listening = null;
function stopListening() {
  const active = listening;
  listening = null;
  active?.abort();
}
if (typeof window !== 'undefined') window.addEventListener('hashchange', stopListening);

function voiceView(id) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const usable = Recognition && window.isSecureContext;
  const text = h('textarea', {rows: 6, maxlength: 4000, 'aria-label': 'Lista', placeholder: 'T.ex. tre julkulor, två ljusslingor och en tomte'});
  const status = h('p', {class: 'mut', role: 'status'});
  const mic = h('button', {type: 'button', class: 'primary wide', onclick: () => listening ? done() : start()}, ico('mic'), 'Börja prata');
  function done(message = '') {
    stopListening();
    mic.replaceChildren(ico('mic'), 'Börja prata');
    status.textContent = message;
  }
  function start() {
    const r = new Recognition();
    r.lang = 'sv-SE';  // en mening i taget, Android dubblerar annars texten i kontinuerligt läge
    r.onresult = e => { if (listening === r && text.isConnected) text.value += (text.value.trim() ? '\n' : '') + e.results[0][0].transcript; };
    r.onerror = e => {
      if (e.error === 'no-speech' || e.error === 'aborted' || listening !== r) return;
      done({'not-allowed': 'Mikrofonen är blockerad. Tillåt den för sidan i webbläsaren.', network: 'Taligenkänningen kräver internet.',
        'audio-capture': 'Ingen mikrofon hittades.'}[e.error] || 'Taligenkänningen fungerade inte. Använd tangentbordets mikrofon i stället.');
    };
    let started = Date.now(), silent = 0;
    r.onend = () => {
      if (listening !== r) return;
      silent = Date.now() - started < 1000 ? silent + 1 : 0;
      if (!text.isConnected || silent > 3) return done();
      started = Date.now();
      r.start();
    };
    listening = r;
    r.start();
    mic.replaceChildren(ico('square'), 'Sluta lyssna');
    status.textContent = 'Lyssnar… säg en sak i taget, t.ex. ”tre julkulor”.';
  }
  const secure = !window.isSecureContext && me.https_port ? `https://${location.hostname}:${me.https_port}/${location.hash}` : null;
  show(h('h1', {}, `Enhet ${id}: säg vad du lägger i`),
    usable ? mic : h('p', {class: 'mut'}, 'Tryck i rutan och använd mikrofonen på tangentbordet.',
      secure ? [' Eller öppna ', h('a', {href: secure}, 'den säkra adressen'), ' för en egen mikrofonknapp.'] : null),
    status, text,
    h('button', {type: 'button', class: 'wide', onclick: () => {
      const items = parseSpoken(text.value);
      if (!items.length) { status.textContent = 'Säg eller skriv minst en sak först.'; return; }
      stopListening();
      reviewForm(id, null, items, 'Kontrollera listan innan du sparar.');
    }}, 'Gå igenom listan'),
    h('button', {type: 'button', class: 'wide', onclick: () => { stopListening(); route(); }}, 'Avbryt'));
}

if (typeof module !== 'undefined') module.exports = {parseSpoken};
