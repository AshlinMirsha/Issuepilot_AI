from fastapi import FastAPI

from app.config import settings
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


@app.get("/")
def home():
    return {
        "message": "Welcome to IssuePilot AI"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
