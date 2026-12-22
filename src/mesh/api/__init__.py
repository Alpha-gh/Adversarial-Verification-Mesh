"""Thin FastAPI wrapper package for mesh."""

from mesh.api.app import API_PREFIX, API_VERSION, app, create_app
from mesh.api.errors import (
    ERROR_HTTP_STATUS,
    ApiError,
    ApiErrorCode,
    ApiErrorResponse,
    map_exception_to_api_error,
)

__all__ = [
    "API_PREFIX",
    "API_VERSION",
    "ERROR_HTTP_STATUS",
    "ApiError",
    "ApiErrorCode",
    "ApiErrorResponse",
    "app",
    "create_app",
    "map_exception_to_api_error",
]
