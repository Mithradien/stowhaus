"""Säkerhetsrubriker på alla svar och Origin-kontroll för anrop som ändrar något."""
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}
# Bara på HTML: allt laddas från servern själv. style= sätts från JavaScript (därav unsafe-inline
# för stil, aldrig för skript) och blob: är förhandsvisningen av valda bilder.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers[name] = value
                if headers.get("content-type", "").startswith("text/html"):
                    headers["Content-Security-Policy"] = CSP
            await send(message)

        await self.app(scope, receive, with_headers)

def same_origin(headers: Headers) -> bool:
    """Webbläsare skickar alltid Origin när en annan sida gör ett ändrande anrop. Utan Origin
    är det inte en webbsida (curl, skript), och de har ingen annans kaka att låna."""
    origin = headers.get("origin")
    if origin is None or headers.get("sec-fetch-site") == "same-origin":  # sätts av webbläsaren, går inte att förfalska
        return True
    # porten räknas: en annan tjänst på samma server får samma kaka. X-Forwarded-Host kommer från
    # en reverse proxy, en främmande sida kan inte sätta den.
    hosts = [headers.get("host", ""), *headers.get("x-forwarded-host", "").split(",")]
    return urlsplit(origin).netloc.lower() in {h.strip().lower() for h in hosts if h.strip()}

class OriginCheck:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT", "PATCH", "DELETE") \
                and not same_origin(Headers(scope=scope)):
            refused = JSONResponse({"detail": "Anropet kom från en annan adress och stoppades"}, 403, {"Connection": "close"})
            return await refused(scope, receive, send)
        await self.app(scope, receive, send)
