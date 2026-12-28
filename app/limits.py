"""Gräns för hur mycket ett anrop får skicka, kontrollerad innan innehållet tas emot."""
from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

SMALL = 64 * 1024  # inloggning och vanliga formulär, kräver ingen uppslagning

class BodyLimit:
    def __init__(self, app, limit_for):
        """limit_for(scope) ger (gräns i byte, statuskod, meddelande) för just det anropet."""
        self.app, self.limit_for = app, limit_for

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        found = []

        def too_big(size: int):
            if size <= SMALL:
                return None
            if not found:
                found.append(self.limit_for(scope))
            limit, status, detail = found[0]
            return (status, detail) if size > limit else None

        length = Headers(scope=scope).get("content-length", "")
        refused = too_big(int(length)) if length.isdigit() else None
        if refused:
            return await JSONResponse({"detail": refused[1]}, refused[0], {"Connection": "close"})(scope, receive, send)

        received = 0

        async def counted():  # uppladdningar utan angiven längd räknas medan de kommer
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                refused = too_big(received)
                if refused:
                    raise HTTPException(*refused)
            return message

        await self.app(scope, counted, send)
