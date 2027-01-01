// Värdering av inventarier. Ren kod utan DOM, så att den går att testa.
// Regeln: har ett inköp ett totalpris räknas det EN gång, och de ingående sakernas egna belopp räknas inte.
// Saknar inköpet pris räknas sakerna var för sig, precis som saker utan inköp.
const worth = a => a.value ?? a.price;
const packaged = a => a.purchase_id != null && a.purchase_price != null;
// Paketets totalpris täcker sakerna i det. Ett eget värde är inget inköpspris, men 0 kr är ett.
const missingPrice = a => a.price == null && !packaged(a);
const roomOf = a => (a.place || 'Ingen plats').split(' / ')[0];

// Hemma eller i förrådet: en plats där någon nivå heter något med förråd, t.ex. "Förrådet / Hylla 2".
const inStorage = a => /förråd/i.test((a.place || '').normalize('NFC'));
// Lådornas saker på samma form som inventarierna. De ligger alltid i förrådet, var lådan än står.
const boxItems = boxes => boxes.flatMap(b => (b.items || []).map(i => ({...i, box: b.id, box_name: b.name, place: b.location || ''})));

function valuation(assets) {
  const loose = assets.filter(a => !packaged(a));
  const packages = new Map();
  for (const a of assets.filter(packaged)) {
    if (!packages.has(a.purchase_id)) packages.set(a.purchase_id, {id: a.purchase_id, title: a.purchase_title, price: a.purchase_price, assets: []});
    packages.get(a.purchase_id).assets.push(a);
  }
  const list = [...packages.values()].sort((a, b) => a.title.localeCompare(b.title, 'sv'));
  return {
    packages: list,
    total: loose.reduce((s, a) => s + (worth(a) ?? 0), 0) + list.reduce((s, p) => s + p.price, 0),
    unpriced: loose.filter(a => worth(a) == null),
  };
}

// Värdet av det som ligger i förrådet: lådornas saker och inventarier med förrådet som plats.
// Ett paket räknas bara om alla dess saker ligger där. Annars går förrådets del inte att veta, och sakerna räknas som utan belopp.
function storageValuation(assets, boxes) {
  const items = boxItems(boxes), stored = assets.filter(inStorage);
  const split = new Set(assets.filter(a => packaged(a) && !inStorage(a)).map(a => a.purchase_id));
  const whole = stored.filter(a => !(packaged(a) && split.has(a.purchase_id)));
  const {total, unpriced} = valuation([...items, ...whole]);
  return {total, count: items.length + stored.length, unvalued: unpriced.length + stored.length - whole.length};
}

// Summan per rum. Ett paket hamnar i rummet om alla dess saker står där, annars under "Flera rum".
function valuePerRoom(assets) {
  const sums = new Map();
  const add = (room, amount) => { if (amount) sums.set(room, (sums.get(room) || 0) + amount); };
  for (const a of assets.filter(a => !packaged(a))) add(roomOf(a), worth(a));
  for (const p of valuation(assets).packages) {
    const rooms = [...new Set(p.assets.map(roomOf))];
    add(rooms.length === 1 ? rooms[0] : 'Flera rum', p.price);
  }
  return [...sums].sort((a, b) => b[1] - a[1]);
}

if (typeof module !== 'undefined') module.exports = {worth, packaged, missingPrice, inStorage, boxItems, valuation, storageValuation, valuePerRoom};
