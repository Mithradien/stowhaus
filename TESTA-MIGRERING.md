# Testa avläsning av kvitton (databasversion 8)

Ändringen ligger på grenen `pr14-avlasning`, inte på `main`. Kvitton, inköp och paket finns redan på `main` (version 7).
Testa den i en egen teststack (nedan). Den skarpa påverkas inte.

Första bygget tar längre tid än vanligt, för nu installeras OCR-programmet Tesseract.
Vill ni bara prova funktionerna räcker steg 1, logga in med testlösenordet och gå till steg 5.
Vill ni även prova uppgraderingen av era data gör ni alla stegen.

Skarpa stacken `app-ladkoll` fortsätter att köra hela tiden. Du läser bara från den.
Teststacken får egna volymer, egna portar och ett eget imagenamn.

Du behöver Portainer och en terminal (SSH) på servern.

## 1. Skapa teststacken i Portainer
Finns `stowhaus-test` kvar sedan förra testet: ta bort stacken **och dess två volymer** först (se steg 6).
Stacks, Add stack:

- Name: `stowhaus-test`
- Build method: Repository (samma adress och inloggning som för den skarpa)
- Repository reference: `refs/heads/pr14-avlasning`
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
Sparade en kopia före migrering: /data/fore-migrering-v7.db
Databasen har nu version 8 (tidigare 7)
```

Siffran efter `v` och `tidigare` är den version den skarpa har. Ligger den skarpa efter `main` är den lägre.

## 4. Kontrollera att inget ändrats

```bash
docker exec "$TEST" python -m app.migrate
```

Sista raden ska vara `RESULTAT: OK`.

- `places` och `categories` jämförs som namn. Alla gamla ska finnas kvar.
  Står det `(tillagda: …)` är det platser som användes av en låda eller sak men saknades i listan,
  eller nivån ovanför en underplats. Titta igenom dem. Ser någon konstig ut kan du döpa om den i appen.
- Skiljer sig bara `trash`, beror det oftast på att poster äldre än 30 dagar rensades när testet startade.

## 5. Prova i appen
Öppna `https://SERVERNS-IP:8449` och logga in. Gå till 🧾 Kvitton.

1. **Fota ett riktigt kvitto** med mobilen, rakt uppifrån i bra ljus. Öppna **Utlästa rader** → **Läs av raderna**.
   Jämför namn, antal och pris mot kvittot. Summa och moms ska inte vara med.
2. **PDF:** ladda upp ett digitalt kvitto och läs av det.
3. **Inget skapas av sig självt:** titta i Inventarier före godkännandet.
4. **Godkänn:** kryssa i en ny sak, koppla en rad till en sak som redan finns, hoppa över en. Öppna sakerna:
   kvittot ska synas där, märkt "från kvitto".
5. **Inköp:** kryssa "Samla dem i ett inköp" på ett okopplat kvitto. Värdet ska räknas en gång per sak.
6. **Papperskorgen:** ta bort en godkänd sak och återställ den. Kopplingen till raden ska komma tillbaka.
7. **Säkerhetskopia:** ta en, ändra något och återställ. Raderna ska vara med.
8. Barnkonto: ingen Kvitton i menyn.

Läser den inget alls: titta i meddelandet under knapparna och i `docker logs`.

## 6. Städa

- Portainer: ta bort stacken `stowhaus-test`.
- Volumes: ta bort `stowhaus-test_ladkoll-data` och `stowhaus-test_stowhaus-backups`.
  Rör inte volymerna som börjar med `app-ladkoll`.
- Terminalen: `rm -rf ~/stowhaus-test` (kopian innehåller era konton).

## När du sedan går skarpt
1. Säg till, så slår vi ihop `pr14-avlasning` med `main`.
2. Spara en kopia i appen under Inställningar.
3. Gör "Pull and redeploy" på `app-ladkoll`.
4. Loggen ska visa samma två rader som i steg 3.
5. Kör `docker exec "$PROD" python -m app.migrate` en gång (hämta `PROD` på nytt som i steg 2). Sista raden: `RESULTAT: OK`.

**Återgång:** version 8 kan inte läsas av en tidigare version, som då vägrar starta.
Vill du tillbaka: stoppa containern, lägg `/data/fore-migrering-v7.db` (eller den version loggen visade)
på `/data/ladkoll.db` och bygg den tidigare versionen (`5c4cc8f`). Det som lagts in efter uppgraderingen försvinner då.
En säkerhetskopia tagen med version 8 kan inte heller återställas i en tidigare version.
