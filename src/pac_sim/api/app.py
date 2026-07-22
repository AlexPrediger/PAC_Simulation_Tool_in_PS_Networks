"""FastAPI application wiring the browser UI to the simulation runtime."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Annotated, cast

from fastapi import APIRouter, Depends, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pac_sim.api.schemas import (
    CreateGateway,
    CreateGooseDevice,
    CreateModbusDevice,
    ModbusWrite,
    PoisonGoose,
    SetSignal,
    SpoofGoose,
)
from pac_sim.simulation.gateway import ModbusTable
from pac_sim.simulation.runtime import (
    DeviceError,
    GatewayMapping,
    Json,
    Signal,
    SimulationRuntime,
)
from pac_sim.simulation.scenarios import SCENARIOS, load_scenario

_STATIC_DIR = Path(__file__).parent / "static"
_INDEX = _STATIC_DIR / "index.html"

router = APIRouter()


def get_runtime(request: Request) -> SimulationRuntime:
    """Return the process-wide `SimulationRuntime` held on the app state."""
    return cast(SimulationRuntime, request.app.state.runtime)


RuntimeDep = Annotated[SimulationRuntime, Depends(get_runtime)]


@router.get("/", response_class=HTMLResponse)
async def index() -> str:
    """Serve the single-page web UI."""
    return _INDEX.read_text(encoding="utf-8")


@router.get("/api/devices", response_model=None)
async def list_devices(runtime: RuntimeDep) -> list[dict[str, Json]]:
    """List every device currently in the runtime as UI snapshots."""
    return runtime.snapshot()


@router.get("/api/events", response_model=None)
async def list_events(runtime: RuntimeDep) -> list[dict[str, Json]]:
    """Return the recorded communication/lifecycle event history, oldest first."""
    return [event.to_dict() for event in runtime.events.history()]


@router.get("/api/scenarios", response_model=None)
async def list_scenarios() -> list[dict[str, Json]]:
    """List the preset scenarios available to load, with id/name/description."""
    return [{"id": s.id, "name": s.name, "description": s.description} for s in SCENARIOS.values()]


@router.post("/api/scenarios/{scenario_id}", response_model=None)
async def load_scenario_endpoint(runtime: RuntimeDep, scenario_id: str) -> dict[str, Json]:
    """Clear the runtime and build the named preset scenario, starting it live."""
    await load_scenario(runtime, scenario_id)
    return {"ok": True}


@router.post("/api/reset", response_model=None)
async def reset(runtime: RuntimeDep) -> dict[str, Json]:
    """Tear down every device and clear the runtime back to empty."""
    await runtime.reset()
    return {"ok": True}


@router.post("/api/devices/goose", response_model=None)
async def create_goose(runtime: RuntimeDep, body: CreateGooseDevice) -> dict[str, Json]:
    """Create a GOOSE device from its signals and subscriptions; return its id."""
    signals = [Signal(s.name, s.kind, s.value) for s in body.signals]
    device_id = runtime.create_goose_device(body.name, signals, body.subscribes_to)
    return {"id": device_id}


@router.post("/api/devices/modbus", response_model=None)
async def create_modbus(runtime: RuntimeDep, body: CreateModbusDevice) -> dict[str, Json]:
    """Create a Modbus TCP device bound to the given host/port; return its id."""
    device_id = runtime.create_modbus_device(body.name, body.host, body.port)
    return {"id": device_id}


@router.post("/api/devices/gateway", response_model=None)
async def create_gateway(runtime: RuntimeDep, body: CreateGateway) -> dict[str, Json]:
    """Create a Modbus<->GOOSE gateway wiring two existing devices; return its id."""
    mappings = [
        GatewayMapping(m.direction, m.signal, ModbusTable(m.table), m.address)
        for m in body.mappings
    ]
    device_id = runtime.create_gateway(
        body.name, body.goose_id, body.modbus_id, mappings, body.poll_interval_ms
    )
    return {"id": device_id}


@router.delete("/api/devices/{device_id}", response_model=None)
async def delete_device(runtime: RuntimeDep, device_id: str) -> dict[str, Json]:
    """Stop and remove a device by id."""
    await runtime.delete_device(device_id)
    return {"ok": True}


@router.post("/api/devices/{device_id}/start", response_model=None)
async def start_device(runtime: RuntimeDep, device_id: str) -> dict[str, Json]:
    """Start a device — bind its Modbus socket or begin gateway polling."""
    await runtime.start_device(device_id)
    return {"ok": True}


@router.post("/api/devices/{device_id}/stop", response_model=None)
async def stop_device(runtime: RuntimeDep, device_id: str) -> dict[str, Json]:
    """Stop a device without removing it (it can be started again)."""
    await runtime.stop_device(device_id)
    return {"ok": True}


@router.post("/api/devices/goose/{device_id}/signal", response_model=None)
async def set_signal(runtime: RuntimeDep, device_id: str, body: SetSignal) -> dict[str, Json]:
    """Set a GOOSE device's named signal to a new value (published on next step)."""
    runtime.set_signal(device_id, body.name, body.value)
    return {"ok": True}


@router.post("/api/devices/goose/{device_id}/publish", response_model=None)
async def publish(runtime: RuntimeDep, device_id: str) -> dict[str, Json]:
    """Publish the GOOSE device's current dataset now."""
    await runtime.publish(device_id)
    return {"ok": True}


@router.post("/api/devices/goose/{device_id}/spoof", response_model=None)
async def spoof_goose(runtime: RuntimeDep, device_id: str, body: SpoofGoose) -> dict[str, Json]:
    """Inject a forged GOOSE frame that overrides chosen signals (false-data injection)."""
    await runtime.spoof_goose(device_id, body.overrides, st_num=body.st_num)
    return {"ok": True}


@router.post("/api/devices/goose/{device_id}/poison", response_model=None)
async def poison_goose(runtime: RuntimeDep, device_id: str, body: PoisonGoose) -> dict[str, Json]:
    """Hold a high-``stNum`` forged frame that masks the genuine publisher's updates."""
    await runtime.poison_goose(device_id, st_num=body.st_num)
    return {"ok": True}


@router.post("/api/devices/gateway/{device_id}/pump", response_model=None)
async def pump_gateway(runtime: RuntimeDep, device_id: str) -> dict[str, Json]:
    """Run one gateway poll cycle (Modbus -> GOOSE) immediately."""
    await runtime.pump_gateway(device_id)
    return {"ok": True}


@router.post("/api/devices/modbus/{device_id}/write", response_model=None)
async def modbus_write(runtime: RuntimeDep, device_id: str, body: ModbusWrite) -> dict[str, Json]:
    """Write values into a Modbus table at a starting address."""
    await runtime.modbus_write(device_id, ModbusTable(body.table), body.address, body.values)
    return {"ok": True}


@router.get("/api/devices/modbus/{device_id}/read", response_model=None)
async def modbus_read(
    runtime: RuntimeDep, device_id: str, table: str, address: int, count: int = 1
) -> dict[str, list[int]]:
    """Read ``count`` values from a Modbus table starting at ``address``."""
    values = await runtime.modbus_read(device_id, ModbusTable(table), address, count)
    return {"values": values}


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    """Drain the receive channel so a client close / server shutdown is noticed."""
    with contextlib.suppress(WebSocketDisconnect):
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return


@router.websocket("/ws")
async def events_ws(websocket: WebSocket) -> None:
    """Stream events over a WebSocket: replay the history, then push live events."""
    runtime = cast(SimulationRuntime, websocket.app.state.runtime)
    await websocket.accept()
    with runtime.events.subscribe() as queue:
        for event in runtime.events.history():
            await websocket.send_json(event.to_dict())
        # Race the next event against a disconnect/shutdown so we never block
        # the server's graceful shutdown on an idle connection.
        disconnect = asyncio.ensure_future(_wait_for_disconnect(websocket))
        try:
            while True:
                nxt = asyncio.ensure_future(queue.get())
                done, _ = await asyncio.wait({nxt, disconnect}, return_when=asyncio.FIRST_COMPLETED)
                if disconnect in done:
                    nxt.cancel()
                    break
                event = nxt.result()
                if event is None:  # stop sentinel from EventBus.close()
                    break
                await websocket.send_json(event.to_dict())
        finally:
            disconnect.cancel()
            with contextlib.suppress(RuntimeError):
                await websocket.close()


async def _device_error_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


def create_app() -> FastAPI:
    """Build the FastAPI app: a fresh `SimulationRuntime`, the routes, and static files."""
    runtime = SimulationRuntime()

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        yield
        await runtime.shutdown()

    app = FastAPI(title="pac-sim", lifespan=lifespan)
    app.state.runtime = runtime
    app.add_exception_handler(DeviceError, _device_error_handler)
    app.include_router(router)
    # Serve the static asset directory (add favicon/images/extra JS here).
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
    return app


app = create_app()
