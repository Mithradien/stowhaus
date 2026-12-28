# Valbara moduler: arkitektur och PR-plan

**Status:** förslag, inget av det här är byggt. Kartläggningen utgår från `main` efter PR #20 (databasschema v14).

**Mål:** en och samma Docker-bild, där hushållet väljer vilka delar som syns. Man börjar med vilken del som helst och slår på fler under **Inställningar → Moduler**, utan ombyggnad eller fler containrar.

## Sammanfattning

- En-containerupplägget finns redan: en bild, en tjänst, en SQLite-databas. Det som saknas är **av/på-läget**.
- Alla moduler installeras och migreras alltid. Att stänga av en modul döljer och spärrar den, men **raderar ingenting**.
- **Ingen databasmigrering behövs.** Valen ryms i den befintliga tabellen `settings`.
- Inget beroende mellan modulerna är hårt. Alla kopplingar kan falla bort utan att den andra modulen slutar fungera, men gränssnittet förutsätter i dag att allt finns.

## 1. Nuläget

| Del | Hur det fungerar i dag |
|---|---|
| Backend | FastAPI. `app/main.py` har inloggning, inställningar, backup, lådor, saker, papperskorg m.m. Övriga rutter kommer från `app/modules/`. |
| Modulregister | `app/modules/__init__.py` hittar alla moduler automatiskt. `Module` anger router, tabeller, filmappar, register som används, påminnelser och AI-sökning. Allt är alltid aktivt. |
| Behörighet | `user()` i `main.py` kontrollerar inloggning och roll. Alla datarutter går genom den. Reglerna i `app/users.py` bygger på sökvägen. |
| Frontend | Ren JavaScript utan byggsteg. Sidor och flikar anmäls i `registry.js` (`registerPage`, `registerTab`, `registerCard`, `registerSearch`). |
| Databas | SQLite, en gemensam kedja av migreringar i `app/migrate.py` (`PRAGMA user_version`). |
| Bakgrundsjobb | En tråd i `app/serve.py`, var tionde minut: papperskorg, nattlig backup, miniatyrer, Home Assistant-synk och notiser. |
| Processer | `serve.py` startar **två** uvicorn-processer (http och https) mot samma databas. |

Registrets nuvarande moduler är tekniska delar (`loans`, `move`, `packing` …), inte det användaren skulle slå av och på. Förslaget är ett lager ovanpå: **funktionsmoduler** som var och en samlar rutter, sidor, påminnelser och sökningar.

## 2. Core och moduler

### Core (kan inte stängas av)

- Inloggning, konton, roller och sessioner.
- Inställningar, inklusive AI-tjänst.
- Platser och kategorier (`places`, `categories`).
- Bilagor, kvitton och dokument: tabellerna `docs` och `receipt_lines`, avläsningen (`extract.py`, `imageprep.py`, `ai.py`) och visningen `/docs/{name}`.
- Papperskorg, säkerhetskopia, återställning, migreringar.
- Översikten, sökning, Fråga AI, "Att göra" och notiser, som ramverk för det modulerna bidrar med.

Kvitton ligger i Core eftersom lådor, saker, inventarier, inköp och Husbudget alla använder `docs`. Det som skapar inventarier ur kvittorader hör däremot till Inventarier.

### Funktionsmoduler

| Id | Namn | Sidor (`#/…`) | API | Egna tabeller |
|---|---|---|---|---|
| `forrad` | Förråd | `boxes`, `box`, `new`, `season`, `labels`, `stale`, `move`, `packing` | `/api/boxes*`, `/api/items*`, `/api/move*`, `/api/packing*`, `/api/packitems*`, `/api/report/boxes`, `/api/receipts/*`, `/photos/*`, `/receipts/*` | `boxes`, `items`, `photos`, `events`, `packlists`, `packitems` |
| `inventarier` | Inventarier | `inventory`, `thing`, `thinglabels`, `report`, `purchases`, `purchase` | `/api/assets*`, `/api/assetfiles/*`, `/api/tasks*`, `/api/purchases*`, `/api/purchasefiles/*`, `/api/plate`, `/pictures/*`, `/purchase_docs/*`, godkänn rader till inventarier | `assets`, `pictures`, `tasks`, `tasklog`, `history`, `purchases` |
| `husbudget` | Husbudget | `budget*` | `/api/budget*` | `budget_*` |
| `inkopslista` | Inköpslista | `shopping` | `/api/shopping*` | `shopping_catalog`, `shopping_items` |
| `smarthem` | Smart hem | `smart` | `/api/smart*` | `devices` |
| `forbrukning` | Förbrukningsvaror | `stock` | `/api/stock*` | `stock` |
| `utlaning` | Utlåning | `loans` | `/api/loans*` | `loans` |

Core har dessutom `/`, `/static/*`, `/api/login`, `/api/logout`, `/api/me`, `/api/setup`, `/api/password`, `/api/users*`, `/api/settings*`, `/api/backup*` och `/docs/{name}`. Observera att `/docs/{name}` i dag ligger i `inventory.py` men visar bilagor även för lådor, inköp och Husbudget.

Delade mellan flera moduler och därför Core: `/api/lists/*`, `/api/documents*` (utom `…/lines/approve`), `/api/todos`, `/api/feed`, `/api/fate`, `/api/fates`, `/api/ask`, `/api/export/*`, `/api/import/*`, `/api/trash*`. De ska **filtrera innehållet** efter aktiva moduler i stället för att spärras helt. Export och import spärras per fil (`lador` → `forrad`, `inventarier` → `inventarier`, `forbrukning` → `forbrukning`).

## 3. Beroenden mellan modulerna

| Från | Till | Koppling | När målet är avstängt |
|---|---|---|---|
| Husbudget | Inventarier | `asset_id` på kostnader, poster och krediter. Radarn läser garantier ur `assets` och `purchases`. | Dölj prylväljaren och garantiraderna. |
| Inventarier | Husbudget | Sakens sida hämtar `/api/budget/tco/{id}`. | Hämta inte, visa ingen ägandekostnad. |
| Husbudget | Core (kvitton) | Skannar in till `docs`. Prishistoriken läser `receipt_lines`. | Kan inte hända. |
| Core (kvitton) | Husbudget | Dokumentlistan läser `budget_entries` och `budget_credits` för märkningen. | Dölj märkningen. |
| Core (kvitton) | Inventarier, Förråd | Kopplingsmål och "godkänn rad till inventarie". | Erbjud bara mål i aktiva moduler. |
| Inventarier | Förråd | Försäkringsrapporten tar med lådornas innehåll. | Utelämna lådavsnittet. |
| Inventarier | Utlåning, Förbrukning | Sakens sida visar lån och förbrukningsvaror. | Hämta inte. |
| Förråd | Utlåning | Lådans sida visar lån. `/api/items/*/out` och `/move` uppdaterar `loans`. | Dölj. Skrivningarna får vara kvar så att datat hålls riktigt. |
| Förråd | Inventarier | Packlistor kan innehålla inventarier. | Erbjud bara lådsaker. |
| Utlåning | Förråd, Inventarier | `item_id`, `asset_id`, eller fri text. | Fri text fungerar alltid. |
| Smart hem | Inventarier | En enhet kan kopplas till en pryl och skriver då i `history`. | Dölj kopplingsknappen. |
| Förbrukning | Inventarier | `asset_id` (vad varan hör till). | Dölj väljaren. |
| Core | Förråd, Inventarier, Förbrukning | `/api/ask` (`find.py`), `/api/feed`, `/api/fates`, påminnelser, CSV, kontrollen när en plats tas bort. | Filtrera. Borttagningskontrollen ska gälla **även** avstängda moduler. |

Delade kodhjälpare som inte är datakopplingar: `budget.py` importerar `valid_date` från `inventory.py` och `csvio.write`. Det påverkar inte av/på-läget.

## 4. Styrning av aktiva moduler

### Lagring

En rad per modul i `settings`: `module_<id>` = `on` eller `off`. Ordningen för vad som gäller:

1. Det som sparats i appen.
2. Annars `ENABLE_MODULES`, om den är satt.
3. Annars **på**.

Det följer samma mönster som AI-inställningarna i `config()`: miljövariabeln gäller tills något har sparats i appen.

Följder:

- Befintliga installationer märker ingenting vid uppgradering.
- En rad per modul (i stället för en lista över påslagna) gör att valet för en ny modul i en senare version är öppet. Vad den ska få för läge tas upp under öppna frågor.

### `ENABLE_MODULES`

```
ENABLE_MODULES=forrad,inkopslista
```

- Kommaseparerade id. Tomt räknas som inte satt.
- Ett okänt id stoppar starten med ett tydligt fel, på samma sätt som ett för kort `APP_PASSWORD`. Ett stavfel ska inte tyst dölja en modul.
- Måste läggas till i `docker-compose.yml` och `.env.example`, annars når den aldrig containern.

### Startguide

Efter att första admin-kontot skapats, om inga `module_*`-rader finns, databasen är tom och `ENABLE_MODULES` inte är satt: visa ett val med alla moduler förkryssade. Hoppar man över gäller allt på.

### API

| Anrop | Vem | Gör |
|---|---|---|
| `GET /api/me` | alla inloggade | får fältet `modules` med aktiva id |
| `GET /api/settings/modules` | admin | alla moduler med namn, läge och antal rader med data |
| `PUT /api/settings/modules` | admin | sparar läget |

`/api/settings/*` är redan bara för admin enligt `ADMIN_ONLY` i `users.py`.

Läget ska **läsas ur databasen vid varje anrop**, inte cachas i minnet. Http- och https-servern är två processer och skulle annars kunna visa olika saker.

## 5. Gränssnitt och rutter

### Servern är spärren

- Alla routrar registreras alltid. Ingen omstart behövs när läget ändras.
- En tabell i en ny fil, `app/features.py`, kopplar sökvägar till funktionsmodul.
- `user()` kontrollerar tabellen efter rollkontrollen. Avstängd modul ger `404` med texten "Modulen … är avstängd".
- Ett test går igenom `app.routes` och kräver att varje rutt är märkt som Core eller en modul. Då kan en ny rutt inte glömmas bort.

### Frontend

- `registerPage`, `registerTab`, `registerCard` och `registerSearch` får egenskapen `module`.
- `drawMenu` och flikraden döljer avstängda moduler, på samma ställe som `adults` hanteras i dag.
- En direktadress eller QR-kod till en avstängd sida visar: "Förråd är avstängt." Admin får dessutom en länk till Inställningar → Moduler. Ingen tyst omdirigering, så att en skannad etikett får en förklaring.
- Rollreglerna ändras inte. En påslagen modul ger aldrig ett barn mer behörighet.

### Ställen som går sönder om de inte ändras först

- **Översikten** (`dashboard.js`) hämtar lådor, inventarier, lån, Smart hem och förbrukning ovillkorligt, flera av dem i ett `Promise.all`. Ett spärrat anrop tar ner hela sidan. Nyckeltal, "Värde per rum", säsongskortet och snabblänkarna måste byggas efter vad som är aktivt.
- **Sakens sida** och **lådans sida** hämtar `/api/loans`, `/api/stock` och `/api/budget/tco` på samma sätt.
- **Sidor som råkar höra till fliken Förråd:** `settings` och `trash` har `tab: 'boxes'`, men är Core och måste nås när Förråd är av.
- **Knapparna överst** "Säsong" och "Etiketter" i `index.html` är hårdkodade.
- **Inställningar** visar CSV-kort och Home Assistant-fält oavsett modul.
- **Rensa ut** spänner över Förråd och Inventarier och ska synas om någon av dem är på.

## 6. Databas, migreringar och bakgrundsjobb

### Ett gemensamt schema

**Förslag:** behåll en databas och en migreringskedja. Migrera alltid allt.

| Alternativ | Bedömning |
|---|---|
| Gemensamt schema (förslag) | Inget nytt i migreringar, backup eller återställning. Tomma tabeller kostar i praktiken inget. |
| Egna databaser eller scheman per modul | Kopplingarna mellan `assets`, `docs` och `budget_*` tappar främmande nycklar. Migreringar, backup och återställning måste skrivas om. |
| Skapa tabeller först när modulen slås på | Varje installation får ett eget schema. `PRAGMA user_version` räcker inte längre, och testningen blir mångdubbelt större. |

### Vad av/på påverkar

| Funktion | Avstängd modul |
|---|---|
| Migreringar, backup, återställning | Ingår alltid. |
| Papperskorgen och dess 30-dagarsrensning | Ingår alltid. Poster kan återställas även om modulen är av. |
| Miniatyrer | Ingår alltid. |
| Påminnelser och notiser | Hoppas över. |
| Home Assistant-synk | Körs bara när `smarthem` är på. |
| Sökning, Fråga AI, "Senast hänt" | Filtreras bort. |

Viktigt i koden: `modules.installed()` får **inte** filtreras. Backup och papperskorg hämtar sina tabeller därifrån, och en filtrering skulle tappa data ur säkerhetskopian.

## 7. PR-plan

Frontend görs tålig före serverspärren, annars går översikten sönder mellan två PR:er.

### PR 1: Läget, utan någon synlig effekt

- `app/features.py`: moduler, sökvägstabell och läsning av läget.
- `ENABLE_MODULES` i kod, compose och `.env.example`.
- `modules` i `/api/me`, samt `GET` och `PUT /api/settings/modules`.
- Tester: ordningen sparat → miljö → på, okänt id, rolluppgift, rutt-täckningen.

**Klart när:** alla befintliga tester går igenom oförändrade och allt är på som förval.

### PR 2: Frontend klarar avstängda moduler

- `module` i registren, filtrering av meny, flikar, kort och sök.
- Sidan "Modulen är avstängd".
- Översikten, sakens sida, lådans sida och Inställningar enligt avsnitt 5.

**Klart när:** appen går att använda med `ENABLE_MODULES` satt till en enda modul i taget, för var och en av de sju.

### PR 3: Serverspärr och bakgrundsjobb

- Kontrollen i `user()`.
- Filtrering i påminnelser, notiser, Smart hem-synk, sökning, "Senast hänt", Rensa ut, export och import.
- Tester per modul: spärrade rutter ger `404`, och backup → återställning behåller avstängd data.

### PR 4: Inställningar → Moduler

- Ett kort för admin med ett reglage per modul och en rad om vad som döljs.
- Bekräftelse vid avstängning: "Inget raderas."
- Tydligare fel när en plats inte kan tas bort för att en avstängd modul använder den.

### PR 5: Startguide och dokumentation

- Valet vid första start.
- README på båda språken och `app/modules/README.md` (hur en ny modul anger sin funktionsmodul).

## 8. Risker

| Risk | Motåtgärd |
|---|---|
| En rutt glöms bort och är öppen trots avstängd modul. | Testet för rutt-täckning. |
| Översikten eller en detaljsida går sönder i en ovanlig kombination. | 7 moduler ger 128 kombinationer. Testa "bara en på", "bara en av" och allt på. |
| Återställning av en äldre backup ändrar modulvalet: `settings` ersätts av kopians rader. | Förslag: låt `module_*` höra till installationen, som `LOCAL_SETTINGS`. Se fråga 3. |
| En återaktiverad modul skickar gamla notiser igen, eftersom `notify.tick` glömmer nycklar som inte längre finns. | Godtagbart (en gång), eller behåll nycklarna för avstängda moduler. |
| Avstängning uppfattas som sekretess. | Skriv ut att det är en visningsfråga. Data ligger kvar i databas och backup, och admin kan slå på igen. |
| Tekniska moduler och funktionsmoduler blandas ihop. | Håll dem isär i namn: `modules/` är kodindelning, `features.py` är det användaren väljer. |

## 9. Öppna frågor före kodning

Förslaget står inom parentes.

1. **Är indelningen rätt?** Ska Utlåning och Förbrukningsvaror vara egna val, eller följa med Inventarier? (Egna.)
2. **Kvitton:** ska sidan alltid finnas, även när bara Inköpslistan är på? (Visa den när Förråd, Inventarier eller Husbudget är på. Datat är Core oavsett.)
3. **Ska modulvalet följa med i säkerhetskopian?** (Nej, det hör till installationen.)
4. **Ny modul i en senare version:** på eller av hos den som redan gjort sitt val? (Av, med en notis till admin. Det blir ett undantag från regel 3 i avsnitt 4: finns det redan `module_*`-rader men ingen för den nya modulen, räknas den som av.)
5. **Noll moduler:** tillåtet? (Nej, minst en.)
6. **Vem får ändra?** (Bara admin.)
7. **Val per person** utöver hushållets? (Inte nu.)
8. **Ska man kunna radera en moduls data?** (Inte i den här planen. Det bör i så fall bli en egen funktion med backup först.)
