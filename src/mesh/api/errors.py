"""Canonical API error codes and centralized exception-to-response mapping."""

from __future__ import annotations

from enum import StrEnum

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from mesh.orchestrator import (
    ApprovalRequiredError,
    BudgetExceededError,
    InvalidInputURLError,
    InvalidPdfError,
    InvalidTransitionError,
    OverlayTransitionError,
    OverlayValidationError,
    PdfIntakeError,
    PdfPageLimitError,
    PdfParseTimeoutError,
    PdfTooLargeError,
    PublicConfirmationRequiredError,
)


class ApiErrorCode(StrEnum):
    """Canonical machine-readable error codes returned by the mesh API."""

    NOT_PDF = "NOT_PDF"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    NOT_ARXIV = "NOT_ARXIV"
    INVALID_URL = "INVALID_URL"
    NO_TEXT_LAYER = "NO_TEXT_LAYER"
    PDF_PARSE_FAILED = "PDF_PARSE_FAILED"
    UPLOAD_DISABLED = "UPLOAD_DISABLED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    EXECUTE_DISABLED = "EXECUTE_DISABLED"
    BAD_STATE = "BAD_STATE"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    PDF_ENCRYPTED = "PDF_ENCRYPTED"
    PDF_PAGE_LIMIT = "PDF_PAGE_LIMIT"
    HASH_MISMATCH = "HASH_MISMATCH"
    NO_REPO = "NO_REPO"
    PRIVATE_REPO = "PRIVATE_REPO"
    RATE_LIMITED = "RATE_LIMITED"
    NO_CLAIMS_SELECTED = "NO_CLAIMS_SELECTED"
    PUBLIC_CONFIRMATION_REQUIRED = "PUBLIC_CONFIRMATION_REQUIRED"


ERROR_HTTP_STATUS: dict[ApiErrorCode, int] = {
    ApiErrorCode.NOT_PDF: 400,
    ApiErrorCode.FILE_TOO_LARGE: 413,
    ApiErrorCode.NOT_ARXIV: 400,
    ApiErrorCode.INVALID_URL: 400,
    ApiErrorCode.NO_TEXT_LAYER: 400,
    ApiErrorCode.PDF_PARSE_FAILED: 400,
    ApiErrorCode.UPLOAD_DISABLED: 403,
    ApiErrorCode.BUDGET_EXCEEDED: 422,
    ApiErrorCode.EXECUTE_DISABLED: 403,
    ApiErrorCode.BAD_STATE: 409,
    ApiErrorCode.JOB_NOT_FOUND: 404,
    ApiErrorCode.PDF_ENCRYPTED: 400,
    ApiErrorCode.PDF_PAGE_LIMIT: 400,
    ApiErrorCode.HASH_MISMATCH: 400,
    ApiErrorCode.NO_REPO: 400,
    ApiErrorCode.PRIVATE_REPO: 403,
    ApiErrorCode.RATE_LIMITED: 429,
    ApiErrorCode.NO_CLAIMS_SELECTED: 400,
    ApiErrorCode.PUBLIC_CONFIRMATION_REQUIRED: 400,
}

# Stage 1 / LLM exceptions matched by class name so mesh.api stays decoupled from
# Stage 1 internals and offline tests never need optional Stage 1 imports.
_MRO_ERROR_CODE_MAP: dict[str, ApiErrorCode] = {
    "PdfScannedError": ApiErrorCode.NO_TEXT_LAYER,
    "PdfEncryptedError": ApiErrorCode.PDF_ENCRYPTED,
    "PdfPageLimitError": ApiErrorCode.PDF_PAGE_LIMIT,
    "PdfHashMismatchError": ApiErrorCode.HASH_MISMATCH,
    "PdfTooLargeError": ApiErrorCode.FILE_TOO_LARGE,
    "InvalidPdfFileError": ApiErrorCode.NOT_PDF,
    "PdfParseTimeoutError": ApiErrorCode.PDF_PARSE_FAILED,
    "PdfMemoryLimitError": ApiErrorCode.PDF_PARSE_FAILED,
    "PdfGuardError": ApiErrorCode.PDF_PARSE_FAILED,
    "InvalidGitHubRepoError": ApiErrorCode.INVALID_URL,
    "PrivateRepoError": ApiErrorCode.PRIVATE_REPO,
    "GitHubRateLimitError": ApiErrorCode.RATE_LIMITED,
    "LLMRateLimitError": ApiErrorCode.RATE_LIMITED,
    "NoRepoError": ApiErrorCode.NO_REPO,
}

_MRO_RAW_ERROR_MAP: dict[str, tuple[str, int]] = {
    "MissingDependencyError": ("MISSING_DEPENDENCY", 503),
    "LLMAuthError": ("LLM_AUTH_ERROR", 502),
    "LLMConfigError": ("LLM_CONFIG_ERROR", 500),
    "LLMError": ("LLM_ERROR", 502),
    "FetchError": ("FETCH_ERROR", 502),
}

_STATUS_FALLBACK_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: ApiErrorCode.BAD_STATE.value,
    413: ApiErrorCode.FILE_TOO_LARGE.value,
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: ApiErrorCode.RATE_LIMITED.value,
    500: "INTERNAL_ERROR",
}


class ApiErrorResponse(BaseModel):
    """Standard error envelope returned on every non-2xx API response."""

    code: str
    detail: str


class ApiError(Exception):
    """Structured API error carrying a canonical code, detail message, and HTTP status."""

    def __init__(
        self,
        code: ApiErrorCode | str,
        detail: str,
        *,
        status_code: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.code = code.value if isinstance(code, ApiErrorCode) else str(code)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        elif isinstance(code, ApiErrorCode):
            self.status_code = ERROR_HTTP_STATUS[code]
        else:
            self.status_code = 400


def _is_non_arxiv_host_message(message: str) -> bool:
    lowered = message.lower()
    return (
        "only public arxiv.org urls are allowed, got host" in lowered
        or "not an arxiv" in lowered
        or ("arxiv.org" in lowered and "got host" in lowered)
    )


def map_exception_to_api_error(exc: Exception) -> ApiError:
    """Map an internal domain, Stage 1, or orchestrator exception to an ApiError."""
    if isinstance(exc, ApiError):
        return exc

    message = str(exc)

    if isinstance(exc, BudgetExceededError):
        return ApiError(ApiErrorCode.BUDGET_EXCEEDED, message)

    if isinstance(exc, PublicConfirmationRequiredError):
        return ApiError(ApiErrorCode.PUBLIC_CONFIRMATION_REQUIRED, message)

    if isinstance(exc, PdfTooLargeError):
        return ApiError(ApiErrorCode.FILE_TOO_LARGE, message)

    if isinstance(exc, PdfPageLimitError):
        return ApiError(ApiErrorCode.PDF_PAGE_LIMIT, message)

    if isinstance(exc, PdfParseTimeoutError):
        return ApiError(ApiErrorCode.PDF_PARSE_FAILED, message)

    if isinstance(exc, InvalidPdfError):
        lowered = message.lower()
        if "magic bytes" in lowered or ("not a valid pdf" in lowered and "read" not in lowered):
            if "pdfreaderror" in lowered or "corrupt" in lowered or "broken" in lowered:
                return ApiError(ApiErrorCode.PDF_PARSE_FAILED, message)
            if "%pdf" in lowered or "magic bytes" in lowered:
                return ApiError(ApiErrorCode.NOT_PDF, message)
            return ApiError(ApiErrorCode.PDF_PARSE_FAILED, message)
        return ApiError(ApiErrorCode.PDF_PARSE_FAILED, message)

    if isinstance(exc, PdfIntakeError):
        return ApiError(ApiErrorCode.PDF_PARSE_FAILED, message)

    if isinstance(exc, InvalidInputURLError):
        if _is_non_arxiv_host_message(message):
            return ApiError(ApiErrorCode.NOT_ARXIV, message)
        return ApiError(ApiErrorCode.INVALID_URL, message)

    if isinstance(exc, (InvalidTransitionError, OverlayTransitionError, ApprovalRequiredError)):
        return ApiError(ApiErrorCode.BAD_STATE, message)

    if isinstance(exc, OverlayValidationError):
        return ApiError("INVALID_OVERLAY", message, status_code=400)

    if isinstance(exc, KeyError):
        lowered_key = message.lower()
        if "job" in lowered_key or "overlay" in lowered_key or "not found" in lowered_key:
            return ApiError(ApiErrorCode.JOB_NOT_FOUND, message.strip("'\""))
        return ApiError("INTERNAL_ERROR", f"Unexpected lookup error: {message}", status_code=500)

    mro_names = [cls.__name__ for cls in type(exc).__mro__]
    for name in mro_names:
        if name == "InvalidArxivInputError":
            code = (
                ApiErrorCode.NOT_ARXIV
                if _is_non_arxiv_host_message(message)
                else ApiErrorCode.INVALID_URL
            )
            return ApiError(code, message)
        mapped = _MRO_ERROR_CODE_MAP.get(name)
        if mapped is not None:
            return ApiError(mapped, message)
        raw_mapped = _MRO_RAW_ERROR_MAP.get(name)
        if raw_mapped is not None:
            raw_code, raw_status = raw_mapped
            return ApiError(raw_code, message, status_code=raw_status)

    if isinstance(exc, RuntimeError):
        return ApiError(ApiErrorCode.BAD_STATE, message)

    return ApiError("INTERNAL_ERROR", message, status_code=500)


def error_json_response(err: ApiError) -> JSONResponse:
    """Serialize an ApiError to the canonical {code, detail} JSON response."""
    return JSONResponse(
        status_code=err.status_code,
        content=ApiErrorResponse(code=err.code, detail=err.detail).model_dump(),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach centralized handlers so every non-2xx API error emits {code, detail}."""

    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return error_json_response(exc)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        _request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        if isinstance(exc.detail, dict) and "code" in exc.detail and "detail" in exc.detail:
            return JSONResponse(
                status_code=exc.status_code,
                content={"code": str(exc.detail["code"]), "detail": str(exc.detail["detail"])},
            )
        code = _STATUS_FALLBACK_CODES.get(exc.status_code, "HTTP_ERROR")
        return error_json_response(ApiError(code, str(exc.detail), status_code=exc.status_code))

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg', 'invalid')}"
            for err in exc.errors()
        )
        return error_json_response(
            ApiError("VALIDATION_ERROR", detail or str(exc), status_code=422)
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_exception(
        _request: Request,
        _exc: Exception,
    ) -> JSONResponse:
        return error_json_response(
            ApiError("INTERNAL_ERROR", "An unexpected server error occurred.", status_code=500)
        )
