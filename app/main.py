"""FastAPI application factory.

All error paths leave through one envelope:
``{"error": {"code": ..., "message": ..., "details": ...}}``.
"""

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.config import get_settings
from app.errors import AppError
from app.models import now_utc
from app.routers import match
from app.schemas import HealthResponse, iso_utc

logger = logging.getLogger("match_review")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="供需匹配复核接口",
        version="1.0.0",
        description="候选列表（分项得分 / 惩罚 / 理由）与复核动作（采纳 / 驳回 / 稍后）。",
    )
    app.include_router(match.router)

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "loc": [str(part) for part in item.get("loc", ())],
                "msg": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
            for item in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "request_validation_failed",
                    "message": "请求参数校验失败。",
                    "details": details,
                }
            },
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning("integrity error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=409,
            content={"error": {"code": "data_conflict", "message": "数据冲突，请刷新后重试。", "details": None}},
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.exception("database error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "database_unavailable", "message": "数据库暂时不可用。", "details": None}},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "服务内部错误。", "details": None}},
        )

    @app.get("/healthz", response_model=HealthResponse, tags=["ops"])
    def healthz() -> HealthResponse:
        return HealthResponse(status="ok", service=settings.app_name, time=now_utc())

    return app


app = create_app()
