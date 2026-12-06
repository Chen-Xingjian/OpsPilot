"""A strict metric endpoint with no free-form SQL, actor selector or export."""

from fastapi import APIRouter, Request
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.analytics.contracts import AnalyticsUnavailable, MetricQuery
from app.analytics.service import AnalyticsService
from app.auth.config import AuthConfig
from app.auth.routes import SESSION_COOKIE, cookie_value, trusted_origin
from app.authz.routes import _error
from app.authz.service import AuthzError


def build_router(config: AuthConfig, service: AnalyticsService) -> APIRouter:
    router = APIRouter(tags=["bounded-analytics"])

    @router.get("/analytics/service-metrics")
    def metrics(request: Request) -> JSONResponse:
        if not trusted_origin(request, config):
            return _error(400, "INVALID_REQUEST", "The request parameters are invalid.")
        token = cookie_value(request, SESSION_COOKIE)
        if token is None:
            return _error(401, "UNAUTHENTICATED", "A valid session is required.")
        pairs = request.query_params.multi_items()
        if len(request.scope.get("query_string", b"")) > 1024 or len(
            dict(pairs)
        ) != len(pairs):
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        try:
            query = MetricQuery.model_validate(dict(pairs))
            result = service.metrics(token, query)
        except ValidationError:
            return _error(422, "INVALID_REQUEST", "The request parameters are invalid.")
        except AuthzError as error:
            return _error(error.status_code, error.code, error.message)
        except (AnalyticsUnavailable, SQLAlchemyError):
            return _error(503, "SERVICE_UNAVAILABLE", "The service is unavailable.")
        return JSONResponse(result)

    return router
