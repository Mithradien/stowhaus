# Lådkoll

Förvaringsapp för hushållet: numrerade lådor med QR-kod, foton, AI-förslag på innehållet, säsongsbyte och historik.

## Starta
1. `cp .env.example .env`
2. Öppna `.env`, välj `APP_PASSWORD` och sätt `BASE_URL` till serverns fasta adress.
3. `docker compose up -d --build`
4. Öppna adressen på mobilen, logga in med ditt namn och lösenordet. Välj "Lägg till på hemskärmen".

**Sätt BASE_URL rätt innan du skriver ut etiketter.** Ändras adressen måste de skrivas ut igen.
Ge servern en fast IP eller ett lokalt namn.

## AI
- `AI_PROVIDER=anthropic` + `ANTHROPIC_API_KEY`: bilderna skickas till Anthropics API (kostar per bild).
- `AI_PROVIDER=ollama`: bilderna stannar hemma. Kör `ollama pull qwen2.5vl:7b` först. Kräver en hyfsat kraftfull maskin.
  Ollama måste gå att nå från containern (på Linux: `OLLAMA_HOST=0.0.0.0`).
- `AI_PROVIDER=none`: du skriver in sakerna själv.

## Säkerhetskopia
Allt (databas och foton) ligger i `data/`. Stoppa containern och kopiera mappen.

## Säkerhet
Byggd för hemnätet. Exponera den inte mot internet utan HTTPS och VPN eller motsvarande (t.ex. Tailscale).
Namnet vid inloggning är bara en etikett i historiken: alla med lösenordet har samma rättigheter.
