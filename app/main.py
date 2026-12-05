import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.config import get_settings
from app.db import init_db
from app.ratelimit import reset_local_rate_limits
from app.routes import analytics, shortener

logger = logging.getLogger(__name__)


async def flush_clicks_periodically(interval_seconds: int) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            flushed = await asyncio.to_thread(analytics.flush_buffered_clicks)
            if flushed:
                logger.info("Automatically flushed %s click events", flushed)
        except Exception:
            logger.exception("Automatic click analytics flush failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup/shutdown logic."""
    # Startup
    reset_local_rate_limits()
    init_db()
    flush_task = asyncio.create_task(
        flush_clicks_periodically(get_settings().analytics_flush_interval_seconds)
    )
    try:
        yield
    finally:
        flush_task.cancel()
        try:
            await flush_task
        except asyncio.CancelledError:
            pass


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        debug=settings.debug,
        lifespan=lifespan,
    )

    # CORS for frontend integration
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.debug else [settings.public_base_url],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Routes
    app.include_router(shortener.router)
    app.include_router(analytics.router)

    # Health check
    @app.get("/health")
    def health_check():
        return {"status": "ok", "service": settings.app_name}

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def frontend():
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=get_settings().port)
