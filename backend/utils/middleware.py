import logging
import uuid
import contextvars
from hmac import compare_digest
from time import monotonic
from fastapi import Request
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import JSONResponse
from schemas.response_schema import error_response
from utils.exceptions import DomainException
from settings import app_environment, configured_values, hosted

# Context var to hold the request ID globally
request_id_context_var = contextvars.ContextVar("request_id", default=None)
logger = logging.getLogger(__name__)


class AccessLogPrivacyFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5 and isinstance(record.args[2], str):
            address, method, target, version, status = record.args
            path = target.partition("?")[0]
            prefix = "/prescriptions/verify/"
            if path.startswith(prefix) and path[len(prefix):] not in ("generate", "revoke", ""):
                path = prefix + "[redacted]"
            record.args = (address, method, path, version, status)
        return True


class AuthRateLimitMiddleware(BaseHTTPMiddleware):
    """Bound authentication traffic for the single hosted API worker."""

    enrollment = {"/register", "/register/doctor", "/register-doctor", "/register-hospital",
                  "/register-pharmacy", "/register-gov-authority", "/register-lab"}
    verification = {"/verify-email", "/verify-email-otp", "/resend-email-otp", "/correct-verification-email", "/resend-verification-email",
                    "/doctor/send-reset-otp", "/doctor/verify-reset-otp", "/doctor/reset-password",
                    "/validate-setup-token", "/complete-setup-password", "/application-status",
                    "/organizations/invitations/validate"}

    def __init__(self, app):
        super().__init__(app)
        self.clients = {}
        self.minute = -1
        self.requests = 0
        self.codes = tuple(code.encode("utf-8") for code in configured_values("STAGING_ENROLLMENT_CODES"))

    async def dispatch(self, request: Request, call_next):
        path = request.url.path.rstrip("/")
        limited = (path in self.enrollment or path in self.verification or path.startswith("/login")
                   or path in {"/admin/login", "/admin/login/google", "/admin/google/link", "/admin/google/unlink", "/lab/login"}
                   or path in {"/account/google", "/account/password", "/account/link/google", "/account/unlink/google", "/account/link/phone",
                               "/account/branch-invitation", "/account/change-password"}
                   or path.startswith(("/validate/", "/auth/patient/", "/auth/password-reset/"))
                   or (path.startswith("/admin/governance/registrations/") and path.endswith(("/resend", "/resend-notice")))
                   or (path.startswith("/api/v1/organizations/") and path.endswith(("/verify-creation-otp", "/resend-creation-otp"))))
        if not limited or request.method == "OPTIONS":
            return await call_next(request)
        minute = int(monotonic() / 60)
        if minute != self.minute:
            self.clients.clear()
            self.minute, self.requests = minute, 0
        address = request.client.host if request.client else "unknown"
        hits = self.clients.get(address, 0)
        if hits >= 20 or self.requests >= 180:
            return JSONResponse({"detail": "Try again in a minute"}, status_code=429,
                                headers={"Retry-After": "60", "Cache-Control": "private, no-store"})
        self.clients[address] = hits + 1
        self.requests += 1
        if app_environment() == "staging" and path in self.enrollment | {"/application-status", "/account/branch-invitation"}:
            code = request.headers.get("X-Staging-Code", "").encode("utf-8")
            matches = [compare_digest(code, allowed) for allowed in self.codes]
            if not any(matches):
                return JSONResponse({"detail": "An approved staging access code is required"}, status_code=403,
                                    headers={"Cache-Control": "private, no-store"})
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        return response


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        path = scope["path"].rstrip("/")
        limit_mib = {"/register-doctor": 21, "/register-hospital": 51}.get(path, 11)
        limit = limit_mib * 1024 * 1024
        seen = 0

        async def limited_receive():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(status_code=413, detail="Request exceeds the upload limit")
            return message

        try:
            length = int(dict(scope.get("headers", ())).get(b"content-length", b"0"))
        except ValueError:
            length = -1
        if length < 0 or length > limit:
            response = JSONResponse({"detail": "Request exceeds the upload limit"}, status_code=413)
            return await response(scope, receive, send)
        return await self.app(scope, limited_receive, send)


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Retrieve or generate request ID
        request_id = str(uuid.uuid4()) if hosted() else request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        
        # Set context var for non-request scopes (like services)
        token = request_id_context_var.set(request_id)
        
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            if "authorization" in request.headers:
                response.headers["Cache-Control"] = "private, no-store"
            return response
        except Exception as exc:
            logger.error("Request processing failed (%s)", type(exc).__name__)
            
            return JSONResponse(
                status_code=500,
                content=error_response(message="An unexpected error occurred.", request_id=request_id),
                headers={"Cache-Control": "private, no-store"},
            )
        finally:
            request_id_context_var.reset(token)

def get_current_request_id() -> str:
    """Helper to get current request ID from context."""
    return request_id_context_var.get()

async def domain_exception_handler(request: Request, exc: DomainException):
    """Global exception handler for all DomainExceptions to format standard API responses."""
    request_id = getattr(request.state, "request_id", None)
    return JSONResponse(
        status_code=exc.status_code,
        content=error_response(message=exc.detail, request_id=request_id)
    )

async def generic_exception_handler(request: Request, exc: Exception):
    """Fallback exception handler to format standard API responses."""
    request_id = getattr(request.state, "request_id", None)
    
    logger.error("Unhandled application error (%s)", type(exc).__name__)
        
    return JSONResponse(
        status_code=500,
        content=error_response(message="An unexpected error occurred.", request_id=request_id)
    )

