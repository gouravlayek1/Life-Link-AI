"""HTTP + WebSocket API.

Handlers are `async` on purpose: they run on the same event loop as the
simulation ticker, so world state is never touched from two threads at once.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .data import CITIES
from .models import (
    AutopilotRequest, CancelRequest, DispatchRequest, Incident, IncidentCreate, NoteRequest,
    SimControl, Snapshot,
)
from .scenarios import catalogue
from .world import ApiError, World

TICK_SECONDS = 0.5
FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


def create_app(world: World | None = None, run_ticker: bool = True) -> FastAPI:
    world = world or World(os.environ.get("LIFELINK_CITY", "hyderabad"))
    clients: set[WebSocket] = set()

    async def ticker() -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(TICK_SECONDS)
            now = time.monotonic()
            world.tick(now - last)
            last = now
            if clients:
                payload = world.snapshot().model_dump_json()
                for ws in list(clients):
                    try:
                        await ws.send_text(payload)
                    except Exception:
                        clients.discard(ws)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(ticker()) if run_ticker else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="LIFE-LINK AI", version="0.1.0", lifespan=lifespan,
                  description="Accident detection and emergency-response decision support (simulated dispatch).")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    app.state.world = world

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    # ------------------------------------------------------------------ reads
    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True, "simulated_dispatch": True, "city": world.city.key}

    @app.get("/api/config")
    async def config() -> dict:
        c = world.city
        return {"city": {"key": c.key, "label": c.label, "lat": c.lat, "lon": c.lon, "zoom": c.zoom},
                "cities": sorted(CITIES), "scenarios": catalogue(c), "simulated_dispatch": True}

    @app.get("/api/state", response_model=Snapshot)
    async def state() -> Snapshot:
        return world.snapshot()

    @app.get("/api/incidents/{iid}", response_model=Incident)
    async def get_incident(iid: str) -> Incident:
        return world.get(iid)

    # ----------------------------------------------------------------- writes
    @app.post("/api/incidents", response_model=Incident, status_code=201)
    async def create_incident(req: IncidentCreate) -> Incident:
        return world.create_incident(req)

    @app.post("/api/incidents/{iid}/confirm", response_model=Incident)
    async def confirm(iid: str) -> Incident:
        return world.confirm(iid, "reporter")

    @app.post("/api/incidents/{iid}/cancel", response_model=Incident)
    async def cancel(iid: str, req: CancelRequest | None = None) -> Incident:
        return world.cancel(iid, req or CancelRequest())

    @app.post("/api/incidents/{iid}/dispatch", response_model=Incident)
    async def dispatch(iid: str, req: DispatchRequest | None = None) -> Incident:
        return world.dispatch(iid, req or DispatchRequest())

    @app.post("/api/incidents/{iid}/notes", response_model=Incident)
    async def note(iid: str, req: NoteRequest) -> Incident:
        return world.add_note(iid, req.text, req.by)

    @app.post("/api/dispatch/approve-plan")
    async def approve_plan(req: DispatchRequest | None = None) -> dict:
        done = world.approve_plan((req or DispatchRequest()).operator)
        return {"approved": [i.id for i in done]}

    # ------------------------------------------------------------- simulation
    @app.post("/api/sim/control")
    async def sim_control(req: SimControl) -> dict:
        if req.speed is not None:
            world.speed = req.speed
        if req.paused is not None:
            world.paused = req.paused
        return {"speed": world.speed, "paused": world.paused}

    @app.post("/api/sim/autopilot")
    async def autopilot(req: AutopilotRequest) -> dict:
        world.autopilot = req.enabled
        return {"autopilot": world.autopilot}

    @app.post("/api/sim/reset")
    async def reset() -> dict:
        world.reset()
        return {"ok": True}

    @app.post("/api/sim/scenarios/{key}")
    async def scenario(key: str) -> dict:
        sc = world.run_scenario(key)
        return {"scenario": sc.key, "incidents": len(sc.spawns)}

    @app.post("/api/sim/random-incident", response_model=Incident)
    async def random_incident() -> Incident:
        return world.random_incident()

    # -------------------------------------------------------------- websocket
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        clients.add(ws)
        try:
            await ws.send_text(world.snapshot().model_dump_json())
            while True:
                await ws.receive_text()   # keep-alive; the server pushes
        except WebSocketDisconnect:
            pass
        finally:
            clients.discard(ws)

    # ------------------------------------------------------------ static files
    (world.data_dir / "snapshots").mkdir(parents=True, exist_ok=True)
    app.mount("/snapshots", StaticFiles(directory=world.data_dir / "snapshots"), name="snapshots")

    if FRONTEND_DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            if path.startswith(("api/", "ws", "snapshots/")):
                raise HTTPException(404)
            candidate = (FRONTEND_DIST / path).resolve()
            if path and candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")

    return app


app = create_app()
