"""The web interface as one ASGI app: pages, sign-in, and the API behind it."""

from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from viewer.auth import COOKIE, SESSION_SECONDS, Authenticator, TooManyAttempts

FRONTEND = Path(__file__).parent / "frontend" / "dist"

_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


# What works before signing in; everything else needs the password
_PUBLIC = ("/", "/health")
_PUBLIC_FOLDERS = ("/assets/", "/api/auth/")


class SignInRequest(BaseModel):
    password: str


def _is_https(request: Request) -> bool:
    """Whether the browser uses HTTPS, also behind a reverse proxy."""
    forwarded = request.headers.get("x-forwarded-proto", "")
    return "https" in (request.url.scheme, forwarded.split(",")[0].strip())


def _is_foreign(request: Request) -> bool:
    """Whether another website makes this request through the user's browser."""
    origin = request.headers.get("origin")
    if origin is None:
        return False
    # Ports are not compared, as proxies often leave them out of the Host header
    host = urlsplit(f"//{request.headers.get('host', '')}").hostname
    return urlsplit(origin).hostname != host


def create_site(
    api: FastAPI,
    authenticator: Optional[Authenticator],
    frontend: Path = FRONTEND,
) -> FastAPI:
    """Combine the pages and the API. Without authenticator there is no login."""

    def signed_in(request: Request) -> bool:
        return authenticator is None or authenticator.is_valid(
            request.cookies.get(COOKIE)
        )

    site = FastAPI(
        lifespan=api.router.lifespan_context,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @site.middleware("http")
    async def guard(request: Request, call_next) -> Response:
        path = request.url.path
        if request.method not in ("GET", "HEAD", "OPTIONS") and _is_foreign(request):
            response: Response = JSONResponse(
                {"detail": "This request came from another website"}, 403
            )
        elif not (
            path in _PUBLIC or path.startswith(_PUBLIC_FOLDERS) or signed_in(request)
        ):
            response = JSONResponse({"detail": "Sign in first"}, 401)
        else:
            response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        return response

    @site.get("/api/auth/status")
    def status(request: Request) -> dict:
        return {
            "login_required": authenticator is not None,
            "signed_in": signed_in(request),
        }

    @site.post("/api/auth/sign-in")
    async def sign_in(
        body: SignInRequest, request: Request, response: Response
    ) -> dict:
        if authenticator is None:
            return {"signed_in": True}
        try:
            token = await run_in_threadpool(authenticator.sign_in, body.password)
        except TooManyAttempts:
            raise HTTPException(
                429, "Too many wrong passwords. Try again in five minutes."
            )
        if token is None:
            raise HTTPException(403, "That password isn't right.")
        response.set_cookie(
            COOKIE,
            token,
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=_is_https(request),
        )
        return {"signed_in": True}

    @site.post("/api/auth/sign-out")
    def sign_out(response: Response) -> dict:
        response.delete_cookie(COOKIE, httponly=True, samesite="strict")
        return {"signed_in": False}

    @site.get("/")
    def page() -> Response:
        index = frontend / "index.html"
        if not index.is_file():
            return JSONResponse(
                {
                    "detail": "The pages are not built yet: run "
                    "'npm ci && npm run build' in viewer/frontend"
                },
                503,
            )
        # Always ask for the current page; the files it uses have unique names
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    site.mount(
        "/assets",
        StaticFiles(directory=frontend / "assets", check_dir=False),
        name="assets",
    )
    site.mount("/", api)
    return site
