"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.ai.registry import get_routing
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.metrics import metrics_endpoint, metrics_middleware
from app.core.security import get_jwt_keys
from app.integrations import outbox
from app.integrations.router import router as integrations_router
from app.integrations.router import webhooks as webhooks_router
from app.modules.admin.access import router as access_router
from app.modules.admin.router import router as admin_router
from app.modules.ai_status.router import router as ai_router
from app.modules.auth.router import router as auth_router
from app.modules.billing.router import admin as platform_admin_router
from app.modules.billing.router import router as billing_router
from app.modules.consultations.router import router as consultations_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.discharge.router import router as discharge_router
from app.modules.documents.router import router as documents_router
from app.modules.encounters.router import router as encounters_router
from app.modules.health.router import router as health_router
from app.modules.history.router import router as history_router
from app.modules.medicines.router import router as medicines_router
from app.modules.organizations.router import router as organizations_router
from app.modules.patients.router import router as patients_router
from app.modules.prescriptions.router import router as prescriptions_router
from app.modules.privacy.router import router as privacy_router
from app.modules.reports.router import router as reports_router
from app.modules.scribe.router import router as scribe_router
from app.modules.translation.glossary import router as glossary_router
from app.modules.translation.router import router as translation_router
from app.modules.users.router import router as users_router
from app.realtime.translation_ws import router as translation_ws_router

API_PREFIX = "/api/v1"
log = structlog.get_logger(__name__)


async def _load_medicine_lexicon() -> None:
    """Protect catalogue medicine names in translation, in addition to the built-in seed list."""
    from app.ai.safety.terms import extend_drug_lexicon
    from app.core.db import get_sessionmaker
    from app.modules.medicines.service import global_lexicon_names

    try:
        async with get_sessionmaker()() as session:
            size = extend_drug_lexicon(await global_lexicon_names(session))
        log.info("medicine_lexicon_loaded", names=size)
    except Exception as exc:  # the seed list still applies; never block startup on this
        log.warning("medicine_lexicon_unavailable", error_type=type(exc).__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # Fail fast on unsafe configuration (e.g. mock AI providers in production).
    get_routing().validate(production=settings.is_production)
    get_jwt_keys()
    await _load_medicine_lexicon()
    log.info("startup", app_env=settings.app_env, ai_mock=get_routing().uses_mock())
    sync_task: asyncio.Task[None] | None = None
    if settings.job_runner == "inline" and settings.sync_worker_inline:
        from app.integrations.worker import run_forever

        sync_task = asyncio.create_task(
            run_forever(settings.sync_poll_interval_s)
        )  # Celery beat polls otherwise
    yield
    if sync_task is not None:
        sync_task.cancel()
    from app.core.db import get_engine

    await get_engine().dispose()


async def _request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    incoming = request.headers.get("x-request-id", "")
    request_id = (
        incoming if 8 <= len(incoming) <= 64 and incoming.replace("-", "").isalnum() else uuid.uuid4().hex
    )
    request.state.request_id = request_id
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id, path=request.url.path, method=request.method
    )
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.url.path.startswith(API_PREFIX) and "/docs" not in request.url.path:
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, json_output=settings.app_env != "development")
    docs = settings.expose_api_docs and not settings.is_production
    app = FastAPI(
        title="AI Clinical Copilot API",
        version="0.1.0",
        description="Voice-first clinical assistant. AI output is draft content for clinician review.",
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs" if docs else None,
        redoc_url=f"{API_PREFIX}/redoc" if docs else None,
        openapi_url=f"{API_PREFIX}/openapi.json" if docs else None,
    )
    app.middleware("http")(metrics_middleware)
    app.middleware("http")(_request_context)
    app.add_api_route("/metrics", metrics_endpoint, include_in_schema=False)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-CSRF-Token",
            "X-Request-ID",
            "If-Match",
            "Idempotency-Key",
        ],
    )
    install_error_handlers(app)
    outbox.register()  # approvals write EHR sync jobs in the same transaction (ADR-0007)
    for router in (
        health_router,
        auth_router,
        organizations_router,
        users_router,
        patients_router,
        dashboard_router,
        ai_router,
        glossary_router,
        translation_router,
        translation_ws_router,
        consultations_router,
        scribe_router,
        documents_router,
        medicines_router,
        prescriptions_router,
        encounters_router,
        discharge_router,
        history_router,
        integrations_router,
        webhooks_router,
        billing_router,
        platform_admin_router,
        admin_router,
        privacy_router,
        reports_router,
        access_router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
