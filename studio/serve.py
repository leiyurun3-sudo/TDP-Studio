"""Serve the built workstation and its file-backed API from one local origin."""

from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .backend.main import app


@app.middleware("http")
async def local_writes(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and request.method not in {"GET", "HEAD", "OPTIONS"}:
        if origin != f"{request.url.scheme}://{request.url.netloc}":
            return JSONResponse({"detail": "请在工作台页面提交修改"}, status_code=403)
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])


@app.get("/api/studio-info")
def studio_info():
    return {"application": "tdp-local-studio", "storage": "local-files"}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "frontend" / "dist", html=True), name="studio-ui")
