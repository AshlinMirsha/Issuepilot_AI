from fastapi import FastAPI
from fastapi.responses import FileResponse
from pathlib import Path

from app.config import settings
from app.routes.chat import router as chat_router
from app.routes.copilot import router as copilot_router
from app.routes.issues import router as issues_router

app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    debug=False,
    docs_url="/docs" if settings.APP_ENV == "development" else None,
    redoc_url=None,
    openapi_url="/openapi.json"
    if settings.APP_ENV == "development"
    else None
)
app.include_router(issues_router)
app.include_router(chat_router)
app.include_router(copilot_router)


@app.get("/")
def home():
    return FileResponse(
        Path(__file__).parent / "static" / "index.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
