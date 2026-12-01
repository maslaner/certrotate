"""Machine-readable API errors: {"detail": <English text>, "code": <stable id>, "params": {...}}.

Every error response carries a `code`: those raised by handlers (ApiError), request validation (`validation.failed`), router-level
HTTP errors such as an unknown path or method (`common.*`) and unexpected failures (`common.internal_error`, no internals leaked).
The catalogue is docs/api-error-codes.md."""
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("certrotate.api")

# Status -> stable code for errors that no handler raised on purpose (router 404/405, body too large, ...).
GENERIC = {400: "common.bad_request", 401: "auth.required", 403: "common.forbidden", 404: "common.not_found", 405: "common.method_not_allowed", 406: "common.not_acceptable",
           408: "common.timeout", 409: "common.conflict", 413: "common.too_large", 415: "common.unsupported_media_type", 429: "common.too_many_requests", 501: "common.not_implemented",
           502: "common.bad_gateway", 503: "common.unavailable", 504: "common.gateway_timeout"}


def generic_code(status):
    return GENERIC.get(status) or ("common.server_error" if status >= 500 else "common.error")


class ApiError(HTTPException):
    def __init__(self, status_code, code, detail=None, headers=None, **params):
        super().__init__(status_code, detail if detail is not None else code, headers=headers)
        self.code = code
        self.params = params

    @classmethod
    def from_engine(cls, e):
        return cls(e.code, e.key, str(e), **e.params)


def install(app: FastAPI):
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        body = {"detail": exc.detail, "code": exc.code}
        if exc.params:
            body["params"] = exc.params
        return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        # ApiError subclasses fastapi's HTTPException and is handled above; this catches the framework's own (unknown path, wrong method, ...).
        return JSONResponse({"detail": exc.detail if isinstance(exc.detail, str) else str(exc.detail), "code": generic_code(exc.status_code)}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "internal error", "code": "common.internal_error"}, status_code=500)

    from fastapi.exceptions import RequestValidationError
    from fastapi.encoders import jsonable_encoder

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        return JSONResponse({"detail": jsonable_encoder(exc.errors()), "code": "validation.failed"}, status_code=422)
