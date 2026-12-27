# Lådkoll

Förvaringsapp för hushållet: numrerade lådor med QR-kod, foton, AI-förslag på innehållet, säsongsbyte och historik.

## Starta i Portainer
1. Skapa en fine-grained token på GitHub med bara denna repo och rättigheten Contents: Read-only.
2. Portainer: Stacks → Add stack → namn `ladkoll` → Git repository.
3. Repository URL `https://github.com/Mithradien/ladkoll`, reference `refs/heads/main`, compose path `docker-compose.yml`. Slå på Authentication: GitHub-användarnamn + token.
4. Lägg in miljövariablerna `APP_PASSWORD` och `BASE_URL` (t.ex. `http://192.168.1.10:8088`), och vid behov de övriga i `.env.example`.
5. Deploy the stack. Öppna adressen på mobilen och välj "Lägg till på hemskärmen".

## Starta utan Portainer
`cp .env.example .env`, fyll i värdena och kör `docker compose up -d --build`.

**Sätt BASE_URL rätt innan du skriver ut etiketter.** Ändras adressen måste de skrivas ut igen.

## AI
Välj tjänst, nyckel och modell under ⚙️ Inställningar i appen (Claude, OpenAI-kompatibel eller Ollama). Det som sparas där går före miljövariablerna. Nycklar sparas okrypterade i databasen, så behandla säkerhetskopior därefter. Alla som har hushållets lösenord kan ändra inställningarna.

Alternativ via miljövariabler:
- `AI_PROVIDER=anthropic` + `ANTHROPIC_API_KEY`: bilderna skickas till Anthropics API (kostar per bild).
- `AI_PROVIDER=ollama`: bilderna stannar hemma. Kör `ollama pull qwen2.5vl:7b` först. Kräver en hyfsat kraftfull maskin.
  Ollama måste gå att nå från containern (på Linux: `OLLAMA_HOST=0.0.0.0`).
- `AI_PROVIDER=none`: du skriver in sakerna själv.

## Säkerhetskopia
Under ⚙️ Inställningar: **Ladda ner backup** ger en zip-fil. I en ny installation: logga in och välj **Återställ från backup**. API-nycklar och QR-adressen följer inte med.

Databas och foton ligger i Docker-volymen `ladkoll-data` (i Portainer heter den `ladkoll_ladkoll-data`). Stoppa containern och säkerhetskopiera volymen. Ta inte bort den när stacken tas bort, om du vill behålla innehållet.

## Säkerhet
Byggd för hemnätet. Exponera den inte mot internet utan HTTPS och VPN eller motsvarande (t.ex. Tailscale).
Namnet vid inloggning är bara en etikett i historiken: alla med lösenordet har samma rättigheter.
