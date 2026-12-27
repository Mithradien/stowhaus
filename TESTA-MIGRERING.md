# Testa kvitton, inköp och paket (databasversion 7)

Ändringen ligger på grenen `pr13-kvitton`, inte på `main`. Den innehåller även inköp och paket (`pr11-inkop`).
Testa den i en egen teststack (nedan). Den skarpa påverkas inte.

Vill ni bara prova funktionerna räcker steg 1, logga in med testlösenordet och gå till steg 5.
Vill ni även prova uppgraderingen av era data gör ni alla stegen.

Skarpa stacken `app-ladkoll` fortsätter att köra hela tiden. Du läser bara från den.
Teststacken får egna volymer, egna portar och ett eget imagenamn.

Du behöver Portainer och en terminal (SSH) på servern.

## 1. Skapa teststacken i Portainer
Finns `stowhaus-test` kvar sedan förra testet: ta bort stacken **och dess två volymer** först (se steg 9).
Stacks, Add stack:

- Name: `stowhaus-test`
- Build method: Repository (samma adress och inloggning som för den skarpa)
- Repository reference: `refs/heads/pr13-kvitton`
- Compose path: `docker-compose.yml`
- Environment variables (bara dessa):

```
APP_PASSWORD=valfritt-testlosenord
STOWHAUS_PORT=8090
STOWHAUS_HTTPS_PORT=8449
STOWHAUS_IMAGE=stowhaus:test
```

Sätt inte `BACKUP_PATH`, då skulle testet skriva i samma mapp som den skarpa.
Är en port upptagen, välj en annan. Låt automatisk uppdatering vara avstängd.

## 2. Kopiera databasen (i terminalen på servern)
Kopian rensas på notisadress, Home Assistant-token, AI-nycklar och QR-adress,
så att testet inte skickar notiser eller pratar med era tjänster.

```bash
mkdir -p ~/stowhaus-test && cd ~/stowhaus-test
PROD=$(docker ps -q  --filter label=com.docker.compose.project=app-ladkoll)
TEST=$(docker ps -aq --filter label=com.docker.compose.project=stowhaus-test)
echo "skarp: $PROD   test: $TEST"
```

Båda ska visa ett id, och de ska vara olika. Stanna annars här.

```bash
docker exec "$PROD" python -c '
import sqlite3
a = sqlite3.connect("file:/data/ladkoll.db?mode=ro", uri=True)
b = sqlite3.connect("/tmp/kopia.db")
a.backup(b)
b.execute("DELETE FROM settings WHERE key IN (\"notify_url\",\"ha_url\",\"ha_token\",\"anthropic_key\",\"openai_key\",\"base_url\")")
b.commit(); b.execute("VACUUM"); b.close()
print("Kopian klar")
'
docker cp "$PROD":/tmp/kopia.db .
docker exec "$PROD" rm /tmp/kopia.db
```

## 3. Lägg in kopian i testet och starta

```bash
docker stop "${TEST:?}"
docker cp kopia.db "$TEST":/data/ladkoll.db
for d in photos receipts pictures docs purchase_docs; do docker exec "$PROD" test -d /data/$d && docker cp "$PROD":/data/$d . && docker cp $d "$TEST":/data/; done
docker start "$TEST"
sleep 8
docker logs "$TEST" 2>&1 | grep -E "Databasen|kopia|Error|Traceback"
```

Du ska se:

```
Sparade en kopia före migrering: /data/fore-migrering-v5.db
Databasen har nu version 7 (tidigare 5)
```

Siffran efter `v` och `tidigare` är den version den skarpa har. Har ni inte gjort "Pull and redeploy" efter PR 9 är den lägre.

## 4. Kontrollera att inget ändrats

```bash
docker exec "$TEST" python -m app.migrate
```

Sista raden ska vara `RESULTAT: OK`. Raden `bilagor` visar att alla kvitton och dokument nu ligger i en tabell.

- `places` och `categories` jämförs som namn. Alla gamla ska finnas kvar.
  Står det `(tillagda: …)` är det platser som användes av en låda eller sak men saknades i listan,
  eller nivån ovanför en underplats. Titta igenom dem. Ser någon konstig ut kan du döpa om den i appen.
- Skiljer sig bara `trash`, beror det oftast på att poster äldre än 30 dagar rensades när testet startade.

## 5. Prova i appen
Öppna `https://SERVERNS-IP:8449` och logga in.

1. **Nytt paket:** Inventarier → 🧾 Inköp och paket → + Nytt paket. Skriv totalpris, datum och garanti,
   kryssa i en sak som finns och skriv två nya, en per rad.
2. **Kvitto:** lägg till en bild eller PDF på paketet. Öppna en av sakerna: samma kvitto och de andra sakerna ska synas där.
3. **Värdet:** notera totalsumman i försäkringsrapporten. Paketet ska räknas en gång och sakerna vara märkta
   "Ingår i …". Översiktens summa ska vara densamma.
4. **Koppla loss** en sak. Paketet ska finnas kvar, och sakens eget belopp räknas igen.
   Totalpriset ändras inte av sig självt.
5. **Papperskorgen:** ta bort paketet och återställ det. Sakerna och kvittot ska vara kopplade igen.
6. **Säkerhetskopia:** ta en, ändra något i paketet och återställ kopian.
7. **Barnkonto:** paketen ska gå att titta på men inte ändra.
8. Ha mobilen i handen: går det att välja saker, ta kort på kvittot och läsa rapporten?

**Kvitton**

9. Öppna 🧾 Kvitton. Era gamla kvitton och dokument ska finnas där, kopplade till rätt sak. Öppna några filer.
10. **Fota kvitto** med mobilen. Det ska dyka upp utfällt. Koppla det till en pryl, sedan till en låda, sedan bara till en kategori.
11. Översiktens kort ska räkna de okopplade, och länken ska visa just dem.
12. Ta bort ett kvitto och återställ det ur papperskorgen.
13. Barnkonto: ingen Kvitton i menyn och inget kort.

## 6. Städa

- Portainer: ta bort stacken `stowhaus-test`.
- Volumes: ta bort `stowhaus-test_ladkoll-data` och `stowhaus-test_stowhaus-backups`.
  Rör inte volymerna som börjar med `app-ladkoll`.
- Terminalen: `rm -rf ~/stowhaus-test` (kopian innehåller era konton).

## När du sedan går skarpt
1. Säg till, så slår vi ihop `pr13-kvitton` med `main`.
2. Spara en kopia i appen under Inställningar.
3. Gör "Pull and redeploy" på `app-ladkoll`.
4. Loggen ska visa samma två rader som i steg 3.
5. Kör `docker exec "$PROD" python -m app.migrate` en gång (hämta `PROD` på nytt som i steg 2). Sista raden: `RESULTAT: OK`.

**Återgång:** version 7 kan inte läsas av en tidigare version, som då vägrar starta.
Vill du tillbaka: stoppa containern, lägg `/data/fore-migrering-v5.db` (eller den version loggen visade)
på `/data/ladkoll.db` och bygg den tidigare versionen (`1e5113c`). Det som lagts in efter uppgraderingen försvinner då.
En säkerhetskopia tagen med version 7 kan inte heller återställas i en tidigare version.
De gamla kvittofilerna ligger kvar i sina mappar så att återgången fungerar. Det som tagits bort för gott efter uppgraderingen är dock borta.
