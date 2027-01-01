"""Local borrower and lender sandbox. No statement routes."""
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.api.verification import router as lender_router
from backend.api.borrower import router

app = FastAPI(title="MDLEV • Lender verification", redoc_url=None)
from backend import auth, policies

app.include_router(auth.router)
app.include_router(policies.router)
app.include_router(router)
app.include_router(lender_router)
app.mount("/assets", StaticFiles(directory=Path(__file__).resolve().parents[1] / "frontend/assets"), name="assets")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])


@app.middleware("http")
async def private(request, call_next):
    if int(request.headers.get("content-length") or 0) > 32768:
        from fastapi.responses import Response
        return Response(status_code=413)
    response = await auth.authorize(request, call_next)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
    return response
