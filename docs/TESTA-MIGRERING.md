# Testa en uppgradering på en kopia

Så provar du en ny version på en kopia av dina data innan du uppdaterar den skarpa installationen.
Testet körs i en egen teststack med egna volymer, portar och imagenamn. Den skarpa fortsätter att köra, du läser bara från den.

Vill du bara prova funktionerna räcker steg 1, logga in med testlösenordet och gå till steg 5.

Du behöver Portainer och en terminal (SSH) på servern. Byt `MIN-STACK` mot namnet på din skarpa stack.

## 1. Skapa teststacken i Portainer
Finns `stowhaus-test` kvar sedan förra testet: ta bort stacken **och dess två volymer** först (se steg 6).
Stacks, Add stack:

- Name: `stowhaus-test`
- Build method: Repository (samma adress som för den skarpa)
- Repository reference: `refs/heads/main`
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
STACK=MIN-STACK
PROD=$(docker ps -q  --filter label=com.docker.compose.project=$STACK)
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

Har den nya versionen en nyare databas ska du se två rader av den här typen, där N är den version du hade:

```
Sparade en kopia före migrering: /data/fore-migrering-vN.db
Databasen har nu version M (tidigare N)
```

Är databasversionen densamma visas ingen av raderna. Det ska aldrig stå `Error` eller `Traceback`.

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
Öppna `https://SERVERNS-IP:8449` och logga in.

1. Öppna några lådor och inventarier. Foton och bilagor ska visas.
2. Prova det som är nytt i versionen.
3. Ta bort något och återställ det från papperskorgen.
4. Ta en säkerhetskopia, ändra något och återställ.
5. Logga in med ett barnkonto och kontrollera att det inte kan ändra mer än väntat.

Går något fel: titta i `docker logs`.

## 6. Städa

- Portainer: ta bort stacken `stowhaus-test`.
- Volumes: ta bort `stowhaus-test_ladkoll-data` och `stowhaus-test_stowhaus-backups`.
  Rör inte den skarpa stackens volymer.
- Terminalen: `rm -rf ~/stowhaus-test` (kopian innehåller era konton).

## När du sedan går skarpt
1. Spara en kopia i appen under Inställningar.
2. Gör "Pull and redeploy" på din skarpa stack.
3. Loggen ska visa samma rader som i steg 3.
4. Kör `docker exec "$PROD" python -m app.migrate` en gång (hämta `PROD` på nytt som i steg 2). Sista raden: `RESULTAT: OK`.

**Återgång:** en databas som har uppgraderats kan inte läsas av en tidigare version, som då vägrar starta.
Vill du tillbaka: stoppa containern, lägg `/data/fore-migrering-vN.db` (den version loggen visade)
på `/data/ladkoll.db` och bygg den tidigare versionen. Det som lagts in efter uppgraderingen försvinner då.
En säkerhetskopia tagen med den nya versionen kan inte heller återställas i en tidigare version.
