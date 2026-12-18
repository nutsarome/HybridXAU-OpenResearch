import asyncio
import base64
import json
import secrets
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from jsonschema import ValidationError
from src.base import ROOT
from src.bridge.runtime import Runtime
from src.bridge.store import Conflict
from scripts.simulate import unique_keys


def error(code, msg, n, headers=None):
    return JSONResponse({"code": code, "message": msg}, status_code=n, headers=headers)


def create_app(cfg):
    engine = Runtime(cfg)
    secret = secrets.token_urlsafe(32)
    password = cfg.dashboard_key.get_secret_value()
    if cfg.mode == "demo" and len(password) < 16:
        raise ValueError("Set XAU_DASHBOARD_KEY (minimum 16 characters) for Demo")
    auth = "Basic " + base64.b64encode(("operator:" + password).encode()).decode()
    host = cfg.url.split("//")[1]

    @asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(engine.start)
        try:
            yield
        finally:
            await asyncio.to_thread(engine.shutdown)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def auth_guard(req: Request, call_next):
        if (
            req.headers.get("host") != host
            or req.headers.get("origin", cfg.url) != cfg.url
        ):
            return error("FORBIDDEN", "Loopback origin required", 403)
        if password and not secrets.compare_digest(
            req.headers.get("authorization", "").encode(), auth.encode()
        ):
            return error(
                "UNAUTHORIZED",
                "Operator login required",
                401,
                {"WWW-Authenticate": 'Basic realm="HybridXAU"'},
            )
        if req.url.path.startswith("/api/") and req.cookies.get("hybrid") != secret:
            return error("UNAUTHORIZED", "Reload dashboard", 401)
        if req.method != "GET" and (
            req.headers.get("origin") != cfg.url
            or req.headers.get("x-hybrid") != "v1"
            or req.headers.get("content-type") != "application/json"
        ):
            return error("FORBIDDEN", "Origin or header rejected", 403)
        resp = await call_next(req)
        resp.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; connect-src 'self' ws://"
                + host
                + "; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            }
        )
        return resp

    @app.get("/")
    def index():
        r = FileResponse(ROOT / "web/index.html")
        r.set_cookie("hybrid", secret, httponly=True, samesite="strict")
        return r

    @app.get("/api/v1/status")
    def status():
        return engine.snapshot()

    @app.get("/api/v1/market")
    def market():
        return engine.market()

    @app.post("/api/v1/control")
    async def control(req: Request):
        try:
            body = await req.body()
            if len(body) > 8192:
                raise ValueError()
            data = json.loads(body, object_pairs_hook=unique_keys)
            result = await asyncio.to_thread(engine.control, data)
            return JSONResponse(result, status_code=202)
        except Conflict:
            return error("CONFLICT", "Control state changed. Refresh.", 409)
        except (ValidationError, ValueError, TypeError):
            return error("INVALID", "Invalid control request", 422)
        except Exception:
            return error("UNAVAILABLE", "No confirmed delivery. Verify revision.", 503)

    @app.post("/api/v1/replay")
    async def replay(req: Request):
        if not engine.replay:
            return error("FORBIDDEN", "Playback only", 403)
        try:
            data = await req.json()
            if (
                type(data["paused"]) is not bool
                or type(data["speed"]) is not int
                or data["speed"] not in (1, 2, 4, 8)
            ):
                raise ValueError()
            with engine.lock:
                if not data["paused"] and engine.player.i == len(engine.player.d) - 1:
                    from src.bridge.engine import Replay

                    engine.player = Replay(engine.model)
                    engine.heartbeat = 0
                engine.paused = data["paused"]
                engine.speed = data["speed"]
                engine.advance = 1
            return {"ok": True}
        except (KeyError, ValueError, TypeError):
            return error("INVALID", "Invalid playback settings", 422)

    @app.websocket("/ws/v1/status")
    async def stream(ws: WebSocket):
        if (
            ws.headers.get("origin") != cfg.url
            or ws.headers.get("host") != host
            or ws.cookies.get("hybrid") != secret
        ):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            while True:
                await ws.send_json(await asyncio.to_thread(engine.snapshot))
                await asyncio.sleep(1)
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass

    app.mount("/assets", StaticFiles(directory=ROOT / "web"))
    return app
