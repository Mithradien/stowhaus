# Stowhaus

[English](README.md) · **Svenska**

**Hemmets inventarier, kvitton och ekonomi på din egen server.** Vet vad ni äger, var det ligger, vad det har kostat och vem som är skyldig vem.

Stowhaus började som en app för numrerade förvaringslådor med QR-kod och har vuxit till en app för hela hushållet. Den körs i Docker med SQLite och används från mobilen, surfplattan eller datorn.

## Det här kan den

- 📦 **Lådor** med nummer, QR-etiketter, foton, AI-förslag på innehållet, säsongsbyte, flyttläge och packlistor.
- 🧾 **Inventarier och kvitton:** läs av kvittorader med Tesseract (eller valfri AI), rabattrader dras av, godkänn det som ska bli inventarier och **Hoppa över resten**. Garantier, manualer, underhåll och försäkringsrapport.
- 💰 **Husbudget:** fasta kostnader, abonnemang, räkningar, lån & krediter med avläsning av avtal, årsöversikt med månadstrend och CSV-export.
- 🤝 **Delad ekonomi och sekretess:** Min budget eller Gemensam, 50/50, procent eller fast summa, **Vem är skyldig vem?** och privata poster och kvitton.
- 📈 **Koll framåt:** inkomster, **Kvar att leva på**, buffertkoll, radar och prishistorik, även för vardagsvaror från överhoppade kvittorader.
- 🛒 **Inköpslista** med självlärande varukatalog, butiksavdelningar och vanliga varor.
- 🏷️ **Verklig ägandekostnad (TCO)** på prylar som kopplats i Husbudget.
- 🏠 **Smart hem** från Home Assistant, förbrukningsvaror, utlåning och notiser.
- 🔒 **Självhostad och lokal-först:** roller för admin, vuxen och barn, papperskorg, nattlig säkerhetskopia och återställning.

Appens gränssnitt är på svenska. Inget moln krävs: AI är avstängt tills du väljer en tjänst. Väljer du Anthropic eller en OpenAI-kompatibel tjänst skickas det du ber den tolka dit.

**Innehåll:** [Installation](#installation) · [Konfiguration](#konfiguration) · [Funktioner](#funktioner) · [Säkerhet och data](#säkerhet-och-data) · [Utveckling](#utveckling)

## Installation

### Med Portainer

1. Portainer: Stacks → Add stack → namn `stowhaus` → Git repository.
2. Repository URL `https://github.com/Mithradien/stowhaus`, reference `refs/heads/main`, compose path `docker-compose.yml`. Ingen inloggning behövs.
3. Lägg in miljövariablerna `APP_PASSWORD` (minst 8 tecken) och `BASE_URL` (t.ex. `http://192.168.1.10:8088`), och vid behov de övriga i `.env.example`.
4. Deploy the stack. Öppna adressen på mobilen och välj "Lägg till på hemskärmen".

### Med Docker Compose

```bash
git clone https://github.com/Mithradien/stowhaus
cd stowhaus
cp .env.example .env    # fyll i APP_PASSWORD (minst 8 tecken) och BASE_URL
docker compose up -d --build
```

Öppna sedan `http://<serverns-IP>:8088`.

**Sätt BASE_URL rätt innan du skriver ut etiketter.** Ändras adressen måste de skrivas ut igen.

### Direktskanning (https)

Levande kamera kräver https. Öppna `https://<serverns-IP>:8448`. Certifikatet är självsignerat, så varje mobil visar en varning första gången som du får godkänna. Sätt gärna `BASE_URL` till https-adressen innan du skriver ut etiketter.

Vill du slippa varningen: kör t.ex. `tailscale serve` eller en reverse proxy med riktigt certifikat framför port 8088.

## Konfiguration

Sätts i `.env` eller som miljövariabler i Portainer. Se [.env.example](.env.example).

| Variabel | Standard | Beskrivning |
|---|---|---|
| `APP_PASSWORD` | (krävs) | Minst 8 tecken, annars startar inte appen. Används för första inloggningen och vid återställning av lösenord. |
| `BASE_URL` | tom | Adressen som telefonerna använder. Hamnar i QR-koderna. |
| `STOWHAUS_PORT` | `8088` | http-port på servern. |
| `STOWHAUS_HTTPS_PORT` | `8448` | https-port, behövs för direktskanning. |
| `TZ` | `Europe/Stockholm` | Tidszon för nattliga kopior och notiser. |
| `OCR_LANG` | `swe` | Språk för Tesseract. Docker-bilden har `swe` och `eng`, flera skrivs `swe+eng`. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Bara bakom reverse proxy: proxyns IP så som containern ser den. |
| `BACKUP_PATH` | egen volym | Mapp för nattliga säkerhetskopior, helst på en annan disk. |
| `AI_PROVIDER` | `none` | `none`, `anthropic` eller `ollama`. |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | tom, `claude-haiku-5-5` | För `anthropic`. |
| `OLLAMA_URL`, `OLLAMA_MODEL` | `http://host.docker.internal:11434`, `qwen2.5vl:7b` | För `ollama`. |

**Databas:** schema v20. Migreringar körs automatiskt vid start, med en kopia av databasen före uppgraderingen. En äldre version av appen vägrar starta mot en nyare databas. Testa gärna på en kopia först: [docs/TESTA-MIGRERING.md](docs/TESTA-MIGRERING.md).

### AI

Välj tjänst, nyckel och modell under ⚙️ Inställningar i appen (Claude, OpenAI-kompatibel eller Ollama). Det som sparas där går före miljövariablerna. Nycklar sparas okrypterade i databasen på servern, så skydda datavolymen. De följer inte med i appens säkerhetskopior. Bara admin kan se och ändra inställningarna.

Alternativ via miljövariabler:
- `AI_PROVIDER=anthropic` + `ANTHROPIC_API_KEY`: bilderna skickas till Anthropics API (kostar per bild).
- `AI_PROVIDER=ollama`: bilderna stannar hemma. Kör `ollama pull qwen2.5vl:7b` först. Kräver en hyfsat kraftfull maskin.
  Ollama måste gå att nå från containern (på Linux: `OLLAMA_HOST=0.0.0.0`).
- `AI_PROVIDER=none`: du skriver in sakerna själv.

## Funktioner

### Lådor och förråd

#### Översikten

Startsidan visar sök, skanning, klickbara nyckeltal, snabbknappar, att göra, värde per rum, säsong och senast hänt. Vuxna ser dessutom månadens utgifter, lån och krediter, det som ska betalas inom 30 dagar och en ringgraf över kostnadstyperna med hur stor del av inkomsten som går åt, för Gemensam eller Min budget. Under nyckeltalen dyker förfallna betalningar, krediter utan underlag, prishöjningar (senaste 90 dagarna) och papperskorgen upp när det finns något att se. Barnkonton ser bara förråd och inventarier. Den uppdateras själv en gång i minuten, så den går att ha framme på en surfplatta. Rubrikernas typsnitt är Space Grotesk (SIL OFL, se `app/static/spacegrotesk-LICENSE.txt`).

#### Lådnummer

En ny låda får det lägsta lediga numret, och numret visas innan du skapar den. Numret för en borttagen låda blir ledigt
först när papperskorgen inte längre har något från lådan, alltså när posterna raderas för gott eller efter 30 dagar.
Den gamla lådans historik tas då bort. **En gammal etikett eller länk med samma nummer leder till den nya lådan.**
Kasta den gamla etiketten eller återanvänd den på den nya lådan.

#### Sökning

Sökrutan på översikten letar i lådor, inventarier, förbrukningsvaror, öppna lån och Home Assistant-enheter.

#### Fråga AI

Vanlig sökning på översikten letar efter orden. Hittar den fel eller inget, tryck **✨ Fråga AI** (eller Enter): "något att ha på fötterna i snön" kan då hitta vinterkängorna. Kräver en AI-tjänst under ⚙️. När du frågar skickas namn, taggar, anteckningar, kategorier, tillverkare och modell till tjänsten, men inga foton, serienummer, priser eller lån.

Varje person kan fråga högst 15 gånger i timmen. Admin ändrar gränsen under ⚙️. Gränsen gäller bara Fråga AI, inte avläsning av foton och typskyltar.

#### Foton

Vid uppladdning skapas en miniatyr (`thumb_…`) som används i listorna. Bilder från tidigare versioner får miniatyrer när servern startar, eller med `python -m app.thumbs`. Vuxna kan ta bort ett lådfoto på lådans sida. Det raderas direkt och hamnar inte i papperskorgen.

#### Röstinmatning

I en låda: **🎤 Säg vad du lägger i**. Antal och saker tolkas ur meningen och ni godkänner listan före sparning. Egen mikrofonknapp kräver https-adressen och internet (webbläsaren skickar ljudet till sin taltjänst). Annars fungerar tangentbordets mikrofon.

#### Utlåning

Låna ut en sak från lådan (⋯), ett inventarium från dess sida, eller något annat under 🤝 Utlånat. Lån med återlämningsdatum dyker upp under Att göra en vecka innan.

#### Bortglömda lådor

Under Förråd → 🕰️ Bortglömda visas lådor där inget har ändrats på ett år. Efter ett år syns de även under Att göra.

#### Rensa ut

Märk saker som skänkes, säljes eller slängs (⋯ i lådan, eller på inventariets sida). Allt märkt samlas under 🧹 Rensa ut.

#### Värde i förrådet

Ge en sak i en låda ett värde under ⋯. Uppskattat värde under Förråd → Översikt räknar lådornas saker och de inventarier vars plats heter något med förråd, t.ex. Förrådet / Hylla 2. Lådornas saker syns även under Inventarier, där listan filtreras på Alla, Hemma eller Förråd.

#### Packlistor

Under Förråd → 🎒 Packlistor. Lägg till saker från lådor eller inventarier, en hel låda, eller egen text, och bocka av det ni plockat fram. Barnkonton kan bocka av.

#### Flyttläget

Under Förråd → 🚚 Flytt. Ge varje låda ett rum och markera den som packad, lastad, framme eller uppackad, även direkt efter skanning. Etiketter som skrivs ut under flytten visar rummet. När flytten avslutas kan lådorna få de nya rummen som plats. Skriver du in ett rum som inte finns läggs det till bland platserna direkt.

#### Platser och kategorier

Under ⚙️ kan du lägga till, byta namn på och ta bort. Byter du namn på ett rum följer underplatserna och allt som ligger där med.
Smart hem hämtar rumsnamnen från Home Assistant, så byt namn på båda ställena om de ska stämma.

### Inventarier och kvitton

#### Inventarier

Under fliken Inventarier lägger du in saker som inte ligger i lådor, med foto, märke, serienummer, pris, garanti, manualer och återkommande underhåll. Försäkringsrapporten skrivs ut eller sparas som PDF. Påminnelser visas i appen och kan även skickas som webhook-notiser, se Notiser.

#### Typskylt

I formuläret för en inventariesak kan AI:n läsa av typskylten och fylla i tillverkare, modell och serienummer. Ifyllda fält skrivs aldrig över. Kräver en AI-tjänst.

#### Kvitton

Under Inventarier → 🧾 Kvitton (vuxna och admin). Fota ett kvitto eller välj en bild eller PDF.
Ett kvitto kan höra till en pryl, en sak i en låda, en hel låda eller ett inköp, och kan dessutom få en kategori,
även utan sak. Bilagor som laddas upp direkt på en sak, låda eller ett paket syns här av sig själva.
Utan koppling och kategori räknas kvittot som **okopplat**, och översiktens kort säger till.

- Beloppet på ett kvitto är en anteckning. Det räknas inte in i inventariernas värde eller försäkringsrapporten.
- Barnkonton har ingen kvittovy, men ser som förut bilagorna på en sak, låda eller ett paket.
- Kvittot tolkas inte automatiskt. Butik, datum och belopp fyller ni i själva.
- Tas saken bort följer kvittot med till papperskorgen. Återställs bara kvittot, och saken är borta, blir det okopplat.

##### Utlästa rader
Öppna **Utlästa rader** på ett kvitto och tryck **Läs av raderna**. Raderna hamnar i en granskningslista.

- Rabattrader (minusbelopp, procent, ”Rabatt”, ”Avdrag”) dras av från varan närmast ovanför. Det står vid raden, så att
  du kan rätta priset. Går det inte att avgöra vad rabatten gäller hamnar den som en egen rad att kontrollera.
- Före OCR görs bilden gråskalig, skuggor jämnas ut och lätt sneda foton rätas upp. Originalet ändras inte.
Inget blir ett inventarium förrän du kryssat i raden och tryckt **Godkänn valda till inventarier**.

- Per rad: skapa nytt, koppla till något som redan finns (liknande namn föreslås) eller hoppa över.
  Vid koppling fylls bara tomt pris och inköpsdatum i.
- **Hoppa över resten** hoppar över alla rader du inte kryssat i, även lösa rabattrader. Inget inventarium skapas,
  men varorna räknas i Prishistoriken.
- Priset på en rad är radens summa. Är antalet större än 1 skrivs det i anteckningen.
- Hör kvittot till ett inköp hamnar sakerna där. Annars kan du välja **Samla dem i ett inköp**. Det får inget totalpris,
  så sakerna räknas med sina egna priser.
- Avläsningen sker på servern (textlagret i PDF:er, Tesseract för foton och skannade PDF:er, alla sidor, högst 30).
  Språket styrs med `OCR_LANG` (standard `swe`).
- **Läs av med AI** visas om en AI-tjänst är vald. Då skickas kvittot dit, och bara när du trycker på den knappen.
- Går avläsningen inte kan raderna skrivas in för hand. Kontrollera alltid namn och pris, OCR läser ibland fel.

#### Inköp och paket

Under Inventarier → 🧾 Inköp och paket. Saker som köpts tillsammans delar kvitto, garanti och totalpris.
Ett paket kan skapas från saker som redan finns eller med nya saker på en gång, och en sak kan kopplas loss utan att paketet försvinner.

**Så räknas värdet:** har paketet ett totalpris räknas det en gång, och sakernas egna inköpspris och ersättningsvärde räknas inte.
Saknar paketet pris räknas sakerna var för sig. Kopplar du loss en sak räknas paketpriset fortfarande fullt ut så länge
något är kvar i paketet, så ändra totalpriset om saken inte längre ingår i det.

#### Förbrukningsvaror

Under Inventarier → 🧴 Förbrukningsvaror: antal hemma och gräns för när det är dags att köpa. En vara kan kopplas till ett inventarium, till exempel filter till värmepumpen.

#### Excel (CSV)

Under ⚙️ → Excel (CSV) kan inventarier, lådor och förbrukningsvaror laddas ner. Inventarier och lådinnehåll kan också läsas in: ladda ner, lägg till rader under samma rubriker och spara som CSV. Inget befintligt ändras, och dubbletter hoppas över.

### Ekonomi och inköp

#### Husbudget

Egen flik och punkt i sidomenyn: 💰 Husbudget (bara admin och vuxen). Översikten visar månadens total, uppdelning per
kategori, abonnemangens kostnad per månad och år samt det som är obetalt. Under den finns bland annat Fasta kostnader (mottagarna)
och Räkningar & inköp (med fliken Löpande räkningar).

- Specifikation: på en räkning föreslås även en rad per tjänst och avgift (beskrivning, belopp, period och kategori).
  Rätta eller ta bort rader innan du godkänner. Radernas kategori påverkar inte budgetens summor.
  Har fakturan rubrikerna "Specifikation: <grupp>" ersätter gruppens rader den matchande raden i översikten, så att inget räknas två gånger.
- Fota eller ladda upp en räkning. Belopp, datum, förfallodatum och mottagare föreslås (Tesseract, eller AI-tjänsten om
  du väljer det). Inget sparas som budgetpost förrän du valt kategori och tryckt **Godkänn**.
- Filen sparas som en vanlig bilaga och syns även under Kvitton.
- En löpande räkning räknas den månad den förfaller. **✓ Betald** gör den till en post för just den månaden.
- **Återkommande** i *Kommande och obetalda* är en väntad betalning utan räkning. Den visas aldrig som förfallen. Du kan hoppa
  över månaden eller ändra beloppet för just den, utan att grunden ändras. En inskannad räkning för samma mottagare och
  månad tar dess plats. En mottagare med intervall men utan löpande räkning visas med senaste beloppet, men räknas inte
  in i några summor. OCR-numret läses av från räkningen och sparas på posten.
- **Mottagare:** sidan Fasta kostnader är en katalog över mottagare. Löpande räkningar och abonnemang ligger under Räkningar.
  Varje mottagare visar antal räkningar, den senaste och snittet, och har (andra namn, nyckelord,
  bankgiro/plusgiro, kundnummer, förväntat intervall och pristolerans). En inskannad räkning matchas först på nummer,
  namn och nyckelord och sedan på liknande namn, och formuläret förifylls. En kopplad räkning ersätter det väntade
  beloppet för perioden, även en månad som redan markerats betald utan underlag.
- **Autogiro** (på räkningen eller mottagaren) visas aldrig som förfallet. En mottagare med intervall kan varna när en väntad räkning uteblir. Översikten varnar när beloppet ligger utanför toleransen, eller när ingen
  PDF har kommit efter förfallodagen för en kostnad som haft en tidigare.
- Beloppen räknas aldrig in i inventariernas värde eller försäkringsrapporten.

##### Ägandekostnad
Välj **Hör till pryl** på en fast kostnad, ett abonnemang, en räkning eller ett inköp (kreditköp har redan valet).
Prylens sida visar då inköpspris, ränta och avgifter, övriga kostnader, totalen och kostnaden per månad sedan köpet.

- Inventariets inköpspris ändras inte, så värdet och försäkringsrapporten påverkas inte.
- Kreditköp räknas med hela avtalets ränta och avgifter. Vid förtida lösen räknas bara de betalningar som hann göras.
- Återkommande kostnader räknas till och med idag, med det betalda beloppet där en månad markerats betald.
- Ett inköp med samma belopp och datum som prylen räknas som själva köpet och läggs inte på en gång till.
- Beloppen är hushållets hela kostnad. Andras privata poster och kreditköp räknas aldrig med.

##### Delat och privat
- Överst väljer du **Min budget** (dina privata poster och din del av de delade) eller **Gemensam** (bara delade).
- En delad post som gäller en annan vuxen är inte med i din **Min budget**, varken i summorna eller i listorna, men räknas
  i Gemensam. Poster som gäller ett barn eller ingen särskild påverkas inte. Personfiltret visas bara i Gemensam.
- En **privat** post, dess bilaga och dess rad i papperskorgen visas bara för ägaren i appen, inte för andra admin.
  Det skyddar inte mot den som har tillgång till servern eller en säkerhetskopia, eller som som admin byter ditt lösenord.
- En delad post delas 50/50, efter lön, i procent eller med en fast summa för ägaren. **Vem är skyldig vem?** räknar
  månadens delade poster som markerats betalda.
- **Gemensam (delas inte upp)** är för det som betalas ur gemensamma pengar. Posten räknas med hela beloppet i Gemensam och
  inte i Min budget. Undantag: gäller posten en vuxen räknas den även med hela beloppet i den personens Min budget.
  Den har ingen betalare och skapar ingen skuld.
- Konton följer inte med i säkerhetskopior. Återställs en kopia på en ny server syns de privata posterna inte för någon.

##### Inkomster, kvar att leva på och buffert
- Under **Inkomster** lägger du in lön, barnbidrag och annat: varje månad, kvartal, år eller en gång, med valfritt slutdatum.
- **Kvar att leva på** är månadens inkomst minus fasta kostnader, abonnemang, kreditköp och räkningar & inköp.
- **Hushåll:** varje vuxen kan ha en lön (frivillig, syns för alla vuxna) och ett ekonomival: privat, gemensam, delad 50/50 eller gemensam ekonomi med en annan vuxen. En gemensam kostnad delas bara mellan de två: lika, efter lön, i procent, med fast summa eller inte alls (Gemensam). Poster som delas efter lön behåller fördelningen de sparades med, medan återkommande kostnader och kreditköp följer dagens löner. Saknas en lön delas det lika.
- Kostnader, räkningar, inköp och kreditköp kan gälla en **person** (även barn), och listorna går att filtrera på det.
- En privat inkomst syns bara för ägaren. En inkomst delas aldrig upp: i Min budget räknas den helt för den som lade
  in den, i Gemensam räknas de delade. Lägg därför in din egen inkomst själv.
- En lön under **Hushåll** finns också under **Inkomster**, och ändringar följer med åt båda hållen (tar du bort den på
  ena stället försvinner den från det andra). En inkomst du redan har kan kopplas till en lön. En lön som fylldes i före
  den här funktionen läggs in när du sparar personen igen.
- **Buffertkoll** slår ut årets kvartals- och årskostnader på tolv månader och visar de tre dyraste månaderna.
- Ett kreditköp med högst tre betalningar kvar visas med vad det frigör per månad.
- Inkomsterna finns inte med i årsöversikten eller CSV-exporten.

##### Årsöversikt och export
- **Årsöversikt** visar de senaste 12 månaderna eller ett valt kalenderår: fasta kostnader, abonnemang, lån & krediter,
  räkningar & inköp och total per månad, plus summa och snitt. Snittet delas alltid på 12.
- **Exportera CSV** finns för vald månad (på översikten) och för perioden i årsöversikten. En rad per belopp och månad.
  Summan av kolumnen **Belopp** är samma total som i appen. Köp som betalas via lån & krediter står i en egen kolumn.

##### Lån & krediter
- Varje lån har en typ: bostadslån, billån, privatlån/blancolån, studielån (CSN), SMS-lån/snabblån, kreditköp/delbetalning
  eller annat lån. Kreditköp som fanns sedan tidigare får typen **Kreditköp / Delbetalning**.
- Listan grupperas per typ, går att filtrera på typ och visar månadskostnad och återstående belopp per typ och totalt.
  I **Min budget** är det din andel.
- Budgetkategorierna **Lån** och **Kreditköp** är sammanslagna till **Lån & krediter**. Gamla bokmärken till Kreditköp leder dit.
- Lägg in för hand eller fota avtalet. Förslaget sparas först när du godkänt det.
- Korten är minimerade till namn, typ och månadskostnad. Pilen fäller ut ett kort, **Expandera alla** / **Minimera alla**
  gäller listan, och valet sparas per användare på enheten. Klicka på namnet för att ändra lånet.
- Pågående köp där du inte vet allt: kryssa i **Saknar inköpspris / första betalningsdatum**. Då räcker namn eller
  kreditgivare och belopp per månad, och eventuellt återstående månader eller sista betalningen. Månadskostnaden räknas i
  budgeten från månaden det lades in (eller från första betalningen, om den är ifylld). Ränta och avgifter gissas inte:
  översikten och kreditlistan varnar för att summan inte är komplett. När du fyller i det sista av inköpspris, första betalning och antal
  månader släcks krysset och köpet räknas som vanligt. Kryssar du i rutan på ett köp där alla tre redan är ifyllda ligger
  krysset kvar.
- Visar kostnad per månad, totalkostnad, vad köpet kostar utöver priset, kvarvarande betalningar och sista datum.
- Bara månadskostnaden belastar månaden. Koppla det inlagda köpet, eller en återkommande kostnad för samma sak,
  så räknas de inte en gång till.
- Uppläggningsavgiften ingår i totalkostnaden men inte i någon månad.
- Avläsningen tar även med effektiv ränta, och en första eller sista betalning med eget belopp.
- Under **Betalningar med annat belopp** kan du själv ange eller ändra beloppet för valfri betalning (utan aviavgift).
  Månaden, totalkostnaden och det som återstår räknas då på de beloppen.

##### Radar och prishistorik

- **Radar** högst upp på översikten: förfallodagar de närmaste 60 dagarna, kreditköp med högst tre betalningar kvar och
  garantier på inventarier som går ut inom 60 dagar.
- **Prishistorik**: styckpris över tid för varor med minst två köp. Godkända och överhoppade kvittorader räknas
  (inte väntande eller lösa rabattrader), och varorna grupperas på exakt namn utan hänsyn till versaler och extra blanksteg.

##### Löpande räkningar och prisändringar

- Välj **Löpande** på en räkning (månad, kvartal eller år) så räknas den med framåt, eller koppla den till en fast kostnad
  eller ett abonnemang. En kopplad räkning är periodens betalning och räknas aldrig utöver prognosen. Matchningen mot
  mottagarkatalogen går att ändra innan du sparar.
- Skiljer beloppet väljer du **ny nivå** (sparas i prishistoriken och gäller från den månaden) eller **tillfällig avgift**
  (nivån står kvar). Ändrar du beloppet för hand sparas det också, om du inte markerar det som en rättelse.
- Under **Prishistorik** syns varje kostnads ändringar och årets ökning i kronor och procent samt antal höjningar.
  Den senaste ändringen kan ångras.

#### Inköpslista

Egen flik: 🛒 Inköpslista. Skriv i snabbfältet eller tryck på en av **Vanliga varor**. Varorna grupperas per
butiksavdelning och bockas av med stora kryssrutor.

- Varje ny vara sparas i en gemensam varukatalog. Ju oftare den läggs till, desto högre upp bland förslagen.
  Samma vara en gång till höjer antalet på raden som redan väntar.
- **Rensa avbockade** flyttar raderna till papperskorgen. Katalogen behålls.
- Har varor ett pris per enhet visas en ungefärlig summa för det som är kvar. Inget bokförs i Husbudget.
- En **privat** rad visas bara för den som lade till den, och lär aldrig katalogen något. Samma begränsningar
  som för privata budgetposter gäller (se under Delat och privat).
- Barn kan se listan, lägga till på den delade listan och bocka av. De kan inte ändra, ta bort eller rensa.

### Hemmet och hushållet

#### Konton

Första inloggningen (namn + `APP_PASSWORD`) skapar adminkontot. Admin får göra allt, även inställningar, säkerhetskopior och konton. Admin lägger upp fler under ⚙️ → Konton: **vuxen** får hantera allt innehåll, **barn** får titta, söka, skanna, ta ut eller lägga tillbaka och använda inköpslistan. Konton följer inte med i säkerhetskopior.

Glömt lösenord: öppna konsolen för containern i Portainer och kör `python -m app.reset NAMN`. Då gäller `APP_PASSWORD` för det kontot.

Verkar en kommande månad vara betald fast den inte är det: kör `python -m app.future_paid` i containerns konsol. Det visar betalda poster framåt i tiden utan att ändra något. `python -m app.future_paid --unpaid 12 15` säkerhetskopierar först och sätter sedan post 12 och 15 till obetalda.

#### Smart hem

Under ⚙️ → Home Assistant anges adress och en långlivad åtkomstnyckel (från ett adminkonto i HA). Fliken **Smart hem** visar enheterna per rum med batteri och vilka som inte svarar, och de kan läggas in i inventarier. Listan uppdateras en gång i timmen. Stowhaus styr ingenting. Nyckeln följer inte med i säkerhetskopior.

#### Notiser

Under ⚙️ → Notiser till mobilen anges en webhook-adress. Appen skickar `{"title", "message", "count"}` dit högst en gång per dag, efter kl 08.

Home Assistant: skapa en automation med utlösaren **Webhook** (POST, endast lokalt nätverk) och kopiera dess ID till adressen `http://HA-ADRESS:8123/api/webhook/ID`. Åtgärden i YAML:

```yaml
action: notify.mobile_app_DIN_TELEFON
data:
  title: "{{ trigger.json.title }}"
  message: "{{ trigger.json.message }}"
```

#### Dator och mobil

Från 1024 px bredd ligger menyn fast till vänster. Smalare skärmar har flikarna överst.
Båda byggs ur `app/static/registry.js`: `registerTab` ger en flik, och `menu: '…'` i `registerPage` ger en rad under fliken i sidomenyn.

## Säkerhet och data

### Grundregler

Byggd för hemnätet. Exponera den inte mot internet utan HTTPS och VPN eller motsvarande (t.ex. Tailscale).
Var och en har ett eget konto. Servern kontrollerar rollen vid varje anrop, se Konton. Barnkonton kan läsa allt utom inställningar, konton, backuper, papperskorg och CSV-export, alltså även priser och serienummer.

### Inloggning och gränser

- Utloggning avslutar inloggningen på servern. Byte av lösenord loggar ut kontots alla enheter, och en enhet som inte använts på 90 dagar måste logga in igen.
- Efter 10 felaktiga försök på fem minuter spärras det kontot från den adressen i fem minuter.
- Bakom en reverse proxy: sätt `FORWARDED_ALLOW_IPS` till proxyns IP-adress, sådan den syns från containern. Annars ser alla ut att komma från samma adress, och vem som helst kan spärra ett konto för alla.
- Anrop utan inloggning får skicka högst 64 kB, uppladdningar högst 20 MB och återställning av säkerhetskopia högst 4 GB. Bilder får ha högst 40 megapixel.
- Lösenord ska ha minst 8 tecken, även `APP_PASSWORD`. Appen startar inte med ett kortare.
- Ändrande anrop från en annan adress (`Origin`) stoppas. Bakom en reverse proxy: behåll `Host` eller sätt `X-Forwarded-Host`.
- Appen kan inte bäddas in i en iframe (t.ex. en webbsidespanel i Home Assistant).

### Papperskorg

Borttagna lådor, saker, inventarier, dokument och underhåll ligger 30 dagar under ⚙️ → Papperskorgen och kan återställas.

### Säkerhetskopia

Varje natt efter kl 03 sparas en kopia, och de sju senaste behålls. Under ⚙️ kan du ladda ner dem, återställa från dem eller spara en kopia direkt. Kopiorna ligger i en egen volym, men på samma disk. Sätt `BACKUP_PATH` till en mapp på en annan disk eller en monterad NAS för att klara ett diskfel.

Under ⚙️ Inställningar: **Ladda ner backup** ger en zip-fil med databas, foton och kvitton. I en ny installation: logga in och välj **Återställ från backup**. API-nycklar och QR-adressen följer inte med.

Databas och foton ligger i Docker-volymen `ladkoll-data` (i Portainer heter den `<stacknamn>_ladkoll-data`). Stoppa containern och säkerhetskopiera volymen. Ta inte bort den när stacken tas bort, om du vill behålla innehållet.

Appen hette tidigare Lådkoll. Volymen `ladkoll-data` och databasfilen `ladkoll.db` har kvar sina namn så att befintliga installationer behåller sitt innehåll.

### Dubbletter mellan räkningar och lån

`python -m app.dedupe` listar räkningar som också är en betalning på ett lån, utan att ändra något. `python -m app.dedupe --apply` kopplar de säkra fallen och sparar först en kopia av databasen. I Docker: `docker exec <container> python -m app.dedupe`.

## Utveckling

Python (FastAPI), SQLite och vanlig JavaScript utan byggsteg. Nya moduler: [app/modules/README.md](app/modules/README.md). Planen: [ROADMAP.md](ROADMAP.md).

`pip install -r requirements-dev.txt` och sedan `pytest`. Testerna kommer inte med i Docker-bygget.

Så testar du en uppgradering på en kopia av dina data: [docs/TESTA-MIGRERING.md](docs/TESTA-MIGRERING.md).

## Licens

MIT, se [LICENSE](LICENSE). Medföljande [jsQR](app/static/jsQR-LICENSE.txt) är Apache-2.0, typsnittet [Space Grotesk](app/static/spacegrotesk-LICENSE.txt) är SIL OFL och ikonerna från [Lucide](app/static/lucide-LICENSE.txt) är ISC/MIT.
