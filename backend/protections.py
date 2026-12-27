"""Política HTTP compartilhada pela API. Não abre conexões."""
import logging
import os
import re
from urllib.parse import urlsplit

from fastapi.exceptions import RequestValidationError
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse


def production_mode():
    return os.getenv("APP_ENV", "").lower() == "production" or os.getenv("RENDER") == "true"


def session_cookie():
    return "__Host-vorcel" if production_mode() else "vorcel_local"


def allowed_origins(production):
    values = [os.getenv("FRONTEND_URL", ""), *os.getenv("CORS_ORIGINS", "").split(",")]
    origins = set() if production else {"http://localhost:3000", "http://127.0.0.1:3000"}
    for value in values:
        origin = value.strip().rstrip("/")
        if not origin:
            continue
        url = urlsplit(origin)
        if (not url.hostname or url.username is not None or url.path or url.query or url.fragment
                or "*" in origin or url.scheme not in ("https", "http")
                or (production and url.scheme != "https")):
            raise RuntimeError("Origem inválida em FRONTEND_URL ou CORS_ORIGINS")
        origins.add(origin)
    if not origins:
        raise RuntimeError("Configure a origem HTTPS da interface em FRONTEND_URL ou CORS_ORIGINS")
    return sorted(origins)


class PrivateLogs(logging.Filter):
    def filter(self, record):
        # Uvicorn registra query strings também no handshake do WebSocket.
        if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, target, version, status = record.args
            record.args = (client, method, str(target).partition("?")[0], version, status)
        elif "?" in record.getMessage():
            record.msg = re.sub(r"\?[^\s\"]+", "?[omitido]", record.getMessage())
            record.args = ()
        return True


class ResponsePolicy:
    def __init__(self, app, production, origins):
        self.app = app
        self.production = production
        self.origins = origins

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            from starlette.datastructures import Headers
            if Headers(scope=scope).get("origin") not in self.origins:
                return await send({"type": "websocket.close", "code": 4403})
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        started = False

        async def protected_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Cache-Control"] = "private, no-store"
                headers["Content-Security-Policy"] = "frame-ancestors 'self' " + " ".join(self.origins)
                if self.production:
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        request = Request(scope)
        headers = request.headers
        if (scope["method"] not in {"GET", "HEAD", "OPTIONS"}
                and (request.cookies.get(session_cookie()) or scope["path"] == "/api/auth/login")
                and headers.get("origin") not in self.origins):
            return await JSONResponse({"detail": "Origem não autorizada."}, 403)(scope, receive, protected_send)
        try:
            await self.app(scope, receive, protected_send)
        except Exception as exc:
            if started:
                raise
            logging.getLogger(__name__).error("Erro interno na API (%s)", type(exc).__name__)
            await JSONResponse({"detail": "Erro interno do servidor."}, 500)(scope, receive, protected_send)


async def invalid_request(request, exc):
    # Nunca devolver input, contexto ou valores de campos sensíveis do Pydantic.
    return JSONResponse(status_code=422, content={"detail": [
        {"loc": error["loc"], "type": error["type"], "msg": "Valor inválido ou ausente."}
        for error in exc.errors()
    ]})


def configure_http(app):
    production = production_mode()
    if production and len(os.getenv("JWT_SECRET", "").strip().encode()) < 32:
        raise RuntimeError("Configure JWT_SECRET com pelo menos 32 bytes em produção")
    app.add_exception_handler(RequestValidationError, invalid_request)
    origins = allowed_origins(production)
    app.add_middleware(ResponsePolicy, production=production, origins=origins)
    app.add_middleware(CORSMiddleware, allow_origins=origins,
                       allow_credentials=True, allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"])
    for name in ("uvicorn.access", "uvicorn.error", "httpx"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, PrivateLogs) for f in logger.filters):
            logger.addFilter(PrivateLogs())
