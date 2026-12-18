from contextlib import asynccontextmanager
from copy import deepcopy

from fastapi import FastAPI, HTTPException, Request
from fastapi.openapi.utils import get_openapi
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .operational_logging import configure_api_logging
from .api.analyses import router as analyses_router
from .api.evidence_embedding_comparison import router as evidence_embedding_router
from .api.embedding_profiles import router as embedding_profiles_router
from .api.event_reviews import router as event_reviews_router
from .api.feedback import router as feedback_router
from .api.analysis_exports import router as analysis_exports_router
from .api.auth import router as auth_router
from .api.agent_settings import router as agent_settings_router
from .api.dashboard import router as dashboard_router
from .api.model_profiles import router as model_profiles_router
from .api.evaluation_labels import router as evaluation_labels_router
from .api.prompt_policies import router as prompt_policies_router
from .api.internal_egress import router as internal_egress_router
from .api.service_api_keys import router as service_api_keys_router
from .api.test_runs import router as test_runs_router
from .api.validation_datasets import router as validation_datasets_router
from .api.test_sessions import router as test_sessions_router
from .api.test_comparisons import router as test_comparisons_router
from .api.input_schemas import router as input_schemas_router
from .api.production_api import router as production_api_router
from .api.production_configurations import router as production_configurations_router
from .api.runtime import router as runtime_router
from .api.retention import router as retention_router
from .api.test_defaults import router as test_defaults_router
from .api.parsers import router as parsers_router
from .api.parser_workbench import router as parser_workbench_router
from .api.signature_explanations import router as signature_explanations_router
from .config import Settings, get_settings
from .browser_security import BrowserSecurityMiddleware
from .database import Base, build_engine, build_session_factory
from .services.crypto import CryptoService
from .services.input_schemas import InputSchemaError
from .services.signature_explanations import SignatureExplanationError
from .services.production_api import active_contract


class ValidationIssue(BaseModel):
    field: str
    type: str
    message: str


class APIErrorResponse(BaseModel):
    detail: str | list[ValidationIssue]


ANALYSIS_ERROR_RESPONSES = {
    401: {"model": APIErrorResponse, "description": "Missing or invalid service key / session"},
    403: {"model": APIErrorResponse, "description": "Required scope unavailable"},
    404: {"model": APIErrorResponse, "description": "Analysis missing or outside the caller's source system"},
    409: {"model": APIErrorResponse, "description": "Event or review identity reused with conflicting content"},
    413: {"model": APIErrorResponse, "description": "Payload or upload size limit exceeded"},
    422: {"model": APIErrorResponse, "description": "Invalid fields, query range, or upload format; raw input omitted"},
}


def create_app(settings: Settings | None = None, create_schema: bool = False) -> FastAPI:
    settings = settings or get_settings()
    engine = build_engine(settings.database_url)
    session_factory = build_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if create_schema:
            Base.metadata.create_all(engine)
        # Capture, never activate, the installation's existing configuration.
        # SQLite write locking makes simultaneous API starts idempotent.
        from .services.production_configurations import ensure_baseline
        if not create_schema:  # Metadata-only test databases keep lazy bootstrap.
            with session_factory() as db:
                ensure_baseline(db, _app.state.crypto, settings)
                db.commit()
        yield
        engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=(
            "WAF analysis ingestion, event lookup and feedback API. Service clients use X-API-Key. "
            "POST /api/v1/analyses uses the service key's Production/Test purpose. "
            "Test keys may group submissions with /api/v1/test-sessions. POST waits up to 300 seconds by default "
            "(wait_seconds=0..600); committed jobs continue after disconnection. Use event_id at "
            "GET /api/v1/analyses/by-event and POST /api/v1/reviews; internal IDs need not be managed. "
            "Check status (pending/processing/completed/failed), not only HTTP status. "
            "Live integration contract: GET /api/v1/production-api. "
            "Packaged template: backend/app/data/production_api.md in the project."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.crypto = CryptoService(settings.data_encryption_key, settings.encryption_key_version)
    app.add_middleware(BrowserSecurityMiddleware, public_origin=settings.public_origin)
    # Added last so the signed session is available to browser-write protection.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        max_age=settings.session_max_age_seconds,
        same_site="strict",
        https_only=settings.session_https_only,
        session_cookie="__Host-waf_session" if settings.session_https_only else "session",
    )
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(agent_settings_router, prefix="/api/v1")
    app.include_router(analyses_router, prefix="/api/v1", responses=ANALYSIS_ERROR_RESPONSES)
    app.include_router(evidence_embedding_router, prefix="/api/v1")
    app.include_router(embedding_profiles_router, prefix="/api/v1")
    app.include_router(event_reviews_router, prefix="/api/v1", responses=ANALYSIS_ERROR_RESPONSES)
    app.include_router(feedback_router, prefix="/api/v1")
    app.include_router(analysis_exports_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1", responses=ANALYSIS_ERROR_RESPONSES)
    app.include_router(model_profiles_router, prefix="/api/v1")
    app.include_router(evaluation_labels_router, prefix="/api/v1", responses=ANALYSIS_ERROR_RESPONSES)
    app.include_router(prompt_policies_router, prefix="/api/v1")
    app.include_router(internal_egress_router, prefix="/api/v1")
    app.include_router(service_api_keys_router, prefix="/api/v1")
    app.include_router(test_runs_router, prefix="/api/v1", responses=ANALYSIS_ERROR_RESPONSES)
    app.include_router(validation_datasets_router, prefix="/api/v1")
    app.include_router(test_sessions_router, prefix="/api/v1")
    app.include_router(test_comparisons_router, prefix="/api/v1", responses=ANALYSIS_ERROR_RESPONSES)
    app.include_router(input_schemas_router, prefix="/api/v1")
    app.include_router(production_api_router, prefix="/api/v1")
    app.include_router(production_configurations_router, prefix="/api/v1")
    app.include_router(runtime_router, prefix="/api/v1")
    app.include_router(retention_router, prefix="/api/v1")
    app.include_router(test_defaults_router, prefix="/api/v1")
    app.include_router(parsers_router, prefix="/api/v1")
    app.include_router(parser_workbench_router, prefix="/api/v1")
    app.include_router(signature_explanations_router, prefix="/api/v1")

    def live_openapi():
        # Cache only the static route contracts, never the active definition.
        # Separate API processes and rollbacks see the same database state.
        if app.openapi_schema is None:
            app.openapi_schema = get_openapi(title=app.title, version=app.version,
                openapi_version=app.openapi_version, description=app.description, routes=app.routes)
        with session_factory() as db:
            try:
                metadata, _fields, definition = active_contract(db, app.state.crypto)
                db.commit()
            except InputSchemaError as exc:
                db.rollback()
                raise HTTPException(exc.status_code, exc.code) from None
        document = deepcopy(app.openapi_schema)
        document["components"]["schemas"]["AnalysisInput"] = {"title": "AnalysisInput", **definition,
            "x-input-schema": metadata, "x-payload-max-bytes": settings.payload_max_bytes}
        from .services.production_api import request_contract
        document["components"]["schemas"]["AnalysisRequest"] = {**request_contract(definition),
            "x-input-schema": metadata, "x-payload-max-bytes": settings.payload_max_bytes}
        document["info"]["x-input-schema"] = metadata
        return document

    app.openapi = live_openapi

    @app.middleware("http")
    async def no_stale_openapi(request: Request, call_next):
        response = await call_next(request)
        if (request.url.path == app.openapi_url or request.url.path.startswith("/api/v1/validation-datasets")
                or request.url.path.startswith("/api/v1/test-runs")
                or request.url.path.startswith("/api/v1/test-sessions") or request.url.path.endswith("/evaluation-labels")
                or request.url.path.startswith("/api/v1/admin/parsers")
                or request.url.path.startswith("/api/v1/admin/signature-explanations")
                or (request.url.path.startswith("/api/v1/analyses/")
                    and request.url.path.endswith(("/agent-runs", "/single-test-template")))
                or request.url.path.startswith("/api/v1/admin/parser-workbench")):
            response.headers["Cache-Control"] = "no-store"
        return response

    from .result_contracts import StoredResultInvalid
    from .services.prompt_snapshots import PromptSnapshotError

    @app.exception_handler(StoredResultInvalid)
    async def invalid_stored_result(_request: Request, _exc: StoredResultInvalid) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "analysis_result_invalid"})

    @app.exception_handler(PromptSnapshotError)
    async def invalid_prompt_snapshot(_request: Request, exc: PromptSnapshotError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": exc.code}, headers={"Cache-Control": "no-store"})

    @app.exception_handler(SignatureExplanationError)
    async def invalid_signature_reference(_request: Request, exc: SignatureExplanationError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": exc.code}, headers={"Cache-Control": "no-store"})

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "field": ".".join(str(part) for part in error["loc"]),
                "type": error["type"],
                "message": error["msg"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"])
    def ready() -> dict[str, str]:
        with session_factory() as db:
            db.connection()
        return {"status": "ok"}

    return app


configure_api_logging()
app = create_app()
