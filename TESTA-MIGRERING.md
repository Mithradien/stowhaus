# Testa migreringen på en kopia av den riktiga databasen

Skarpa stacken `app-ladkoll` fortsätter att köra hela tiden. Du läser bara från den.
Teststacken får egna volymer, egna portar och ett eget imagenamn.

Du behöver Portainer och en terminal (SSH) på servern.

## 1. Skapa teststacken i Portainer
Stacks, Add stack:

- Name: `stowhaus-test`
- Build method: Repository (samma adress och inloggning som för den skarpa)
- Repository reference: `refs/heads/pr4-6-ha-todos`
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
for d in photos receipts pictures docs; do docker cp "$PROD":/data/$d . && docker cp $d "$TEST":/data/; done
docker start "$TEST"
sleep 8
docker logs "$TEST" 2>&1 | grep -E "Databasen|kopia|Error|Traceback"
```

Du ska se:

```
Sparade en kopia före migrering: /data/fore-migrering-v1.db
Databasen har nu version 2 (tidigare 1)
```

## 4. Kontrollera att inget ändrats

```bash
docker exec "$TEST" python -m app.migrate
```

Sista raden ska vara `RESULTAT: OK`. Skiljer sig bara `trash`, beror det oftast på att
poster äldre än 30 dagar rensades när testet startade.

## 5. Titta i appen
Öppna `https://SERVERNS-IP:8449` och logga in med era vanliga konton.
Inloggningen delas per serveradress, så du kan behöva logga in igen i den skarpa efteråt.

- **Att göra:** jämför raderna på översikten med den skarpa, för admin, vuxen och barn.
  Home Assistant-raderna (batterier) och notiserna finns bara i den skarpa, eftersom kopian rensats.
  Har ni gjort något i den skarpa efter kopieringen skiljer det sig förstås.
- **Knapparna:** bocka av en rad i testappen.

## 6. Testa saknade enheter
Lägg in adress och nyckel till Home Assistant i **testappen** (Inställningar) och hämta enheterna under Smart hem.
Appen läser bara från Home Assistant. Lägg in en enhet i inventarier.
Ta sedan tillfälligt bort eller inaktivera den enheten i Home Assistant (välj en oviktig) och hämta igen.
Den ska visas som "saknas sedan …" och vara kvar i inventarier. Aktivera den igen och hämta: märkningen försvinner.

## 7. Städa

- Portainer: ta bort stacken `stowhaus-test`.
- Volumes: ta bort `stowhaus-test_ladkoll-data` och `stowhaus-test_stowhaus-backups`.
  Rör inte volymerna som börjar med `app-ladkoll`.
- Terminalen: `rm -rf ~/stowhaus-test` (kopian innehåller era konton).

## När du sedan går skarpt
1. Spara en kopia i appen under Inställningar.
2. Slå ihop grenen med `main` och gör "Pull and redeploy" på `app-ladkoll`.
3. Loggen ska visa samma två rader som i steg 3.

**Återgång:** version 2 kan inte läsas av den tidigare versionen, som då vägrar starta.
Vill du tillbaka: stoppa containern, lägg `/data/fore-migrering-v1.db` på `/data/ladkoll.db`
och bygg den tidigare versionen. Det som lagts in efter uppgraderingen försvinner då.
En säkerhetskopia tagen med version 2 kan inte heller återställas i den tidigare versionen.
