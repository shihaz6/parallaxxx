"""FastAPI application entry point.

Run locally with:
    uvicorn app.main:app --reload
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.dependencies import get_browser_fetcher
from app.routers import research
from app.schemas import HealthResponse


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    # Shut down the headless browser, if one was started.
    browser = get_browser_fetcher()
    if browser is not None:
        await browser.close()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="Research Agent API",
        version="0.1.0",
        description="Starts research jobs that search the web and write a cited report.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(research.router)

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse()

    return app


app = create_app()
