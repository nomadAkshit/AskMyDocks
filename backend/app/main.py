"""FastAPI application entrypoint with structured logging and global error handling."""

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.auth import router as auth_router
from app.api.conversations import router as conversations_router
from app.api.documents import router as documents_router
from app.core.config import get_settings
from app.core.database import Base, async_engine
from app.core.logging import configure_logging
from app.models import Chunk, Conversation, Document, Message, User  # noqa: F401
from app.services.embeddings import get_embedding_provider

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger("askmydocs.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize local SQLite tables and warm up local embeddings in background."""
    if settings.database_url.startswith("sqlite"):
        async with async_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    if settings.environment != "test":
        asyncio.create_task(
            asyncio.to_thread(lambda: get_embedding_provider().embed_query("warmup"))
        )
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="RAG web application for querying uploaded PDFs with page citations.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    """Attach a request ID and emit structured access logs."""
    request_id = str(uuid.uuid4())
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "HTTP request completed",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Return consistent JSON validation errors."""
    return JSONResponse(
        status_code=422,
        content={"detail": "Validation error", "errors": exc.errors()},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch unhandled exceptions without leaking internal stack traces."""
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


app.include_router(auth_router)
app.include_router(documents_router)
app.include_router(conversations_router)


@app.get("/health", tags=["health"])
async def health_check() -> dict[str, str]:
    """Liveness probe endpoint."""
    return {"status": "ok"}
