import hmac
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.settings import get_settings
from app.database import init_db
from app.routers.notifications import router as notifications_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

settings = get_settings()

app = FastAPI(
    title=settings.APP_NAME,
    description="CLI-only notification service: send WhatsApp/SMS/Email messages and track delivery status.",
    version="1.0.0",
)

# Paths that never require an API key (health probes, interactive docs).
_PUBLIC_PATHS = {"/health", "/docs", "/redoc", "/openapi.json"}


@app.middleware("http")
async def api_key_auth(request: Request, call_next):
    if settings.AUTH_ENABLED and request.url.path not in _PUBLIC_PATHS:
        provided = request.headers.get("X-API-Key", "")
        if not settings.AUTH_API_KEY or not hmac.compare_digest(provided, settings.AUTH_API_KEY):
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing X-API-Key header."})
    return await call_next(request)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    if settings.AUTH_ENABLED and (not settings.AUTH_API_KEY or "change-me" in settings.AUTH_API_KEY):
        logging.getLogger("app").warning(
            "AUTH_ENABLED=true but AUTH_API_KEY is unset/placeholder - set a real secret in .env"
        )


@app.exception_handler(Exception)
def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logging.getLogger("app").exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


@app.get("/health", summary="Health check")
def health() -> dict:
    return {"status": "ok", "mock_mode": settings.MOCK_MODE}


app.include_router(notifications_router)
