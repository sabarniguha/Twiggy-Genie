"""ASGI entry point: REST API, /mcp, and the built frontend, served by one process."""
import asyncio
import contextlib
import json
import logging
import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from . import api, auth, commerce, db, geo
from .config import ROOT, settings
from .mcp_server import build_mcp
from .safety import CommerceError

log = logging.getLogger("twiggy")
DIST = ROOT / "frontend" / "dist"


def _seed_demo_account():
    """Hosts without a disk wipe the database on every deploy; recreate one login from the environment."""
    email, password = os.getenv("DEMO_EMAIL", "").strip(), os.getenv("DEMO_PASSWORD", "")
    if not email or len(password) < 8:
        return
    try:
        auth.create_user(email, password, name="Demo", city="Bengaluru", diet="veg", budget=1000,
                         require_approval=1)
    except CommerceError as e:
        if e.code != "email_taken":  # already there (a disk kept it)
            raise


async def _simulate():
    while True:
        try:
            await asyncio.to_thread(commerce.advance_orders)
        except Exception:
            log.exception("order simulator failed")
        await asyncio.sleep(max(0.5, min(settings.step_seconds / 2, 5)))


def create_app():
    mcp_server, mcp_asgi = build_mcp()

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        counts = await asyncio.to_thread(db.init_db)
        geo.city_centres.cache_clear()
        await asyncio.to_thread(_seed_demo_account)
        log.info("dataset loaded: %s", counts)
        async with mcp_server.session_manager.run():
            task = asyncio.create_task(_simulate())
            try:
                yield
            finally:
                task.cancel()

    app = FastAPI(title="Twiggy Genie", lifespan=lifespan)

    @app.exception_handler(CommerceError)
    async def commerce_error(_request: Request, e: CommerceError):
        return JSONResponse({"error": e.code, "message": e.message}, status_code=e.status)

    @app.get("/health")
    def health():
        with db.read() as c:
            return {"status": "ok",
                    "restaurants": c.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0],
                    "dishes": c.execute("SELECT COUNT(*) FROM dishes").fetchone()[0],
                    "llm": "groq" if settings.groq_api_key else "deterministic"}

    app.include_router(api.router)

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path.startswith("api/"):
            return JSONResponse({"error": "not_found"}, status_code=404)
        candidate = (DIST / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(DIST.resolve()):
            return FileResponse(candidate)
        if (DIST / "index.html").exists():
            return FileResponse(DIST / "index.html")
        return JSONResponse({"service": "Twiggy Genie API", "docs": "/docs", "mcp": "/mcp"})

    async def root(scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            headers = dict(scope["headers"])
            try:
                await asyncio.to_thread(auth.user_from_header, headers.get(b"authorization", b"").decode("latin-1"),
                                        mcp=True)
            except CommerceError as e:
                body = json.dumps({"error": e.code, "message": e.message}).encode()
                await send({"type": "http.response.start", "status": 401, "headers": [
                    (b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": body})
                return
            await mcp_asgi({**scope, "path": "/mcp", "raw_path": b"/mcp"}, receive, send)
            return
        await app(scope, receive, send)

    return CORSMiddleware(root, allow_origins=settings.cors_origins, allow_methods=["*"],
                          allow_headers=["*"], expose_headers=["mcp-session-id"])


app = create_app()
