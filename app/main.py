from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from discordia_pubsub import connect, load_config
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.config import settings
from app.core.error import setup_exception_handlers
from app.core.logging import setup_logging
from app.database import engine
from app.domains.banned_words.routers import router as banned_words_router
from app.domains.staff.routers import router as staff_router
from app.events import BusEventPublisher, DisabledEventPublisher
from app.integrations.cloudinary import init_cloudinary
from app.routers import (
    audit_log,
    bans,
    categories,
    channels,
    files,
    members,
    mutes,
    reports,
    roles,
    servers,
)
from app.routers.invitations import join_router as invitations_join_router
from app.routers.invitations import router as invitations_router
from app.routers.ownership import me_router as ownership_me_router
from app.routers.ownership import router as ownership_router

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_cloudinary()
    bus_client = None
    if settings.event_bus_enabled:
        config = load_config({"RABBITMQ_URL": settings.rabbitmq_url, "SERVICE_NAME": "community"})
        bus_client = await connect(config)
        app.state.event_publisher = BusEventPublisher(bus_client)
    else:
        app.state.event_publisher = DisabledEventPublisher()
    app.state.bus_client = bus_client
    yield
    if bus_client is not None:
        await bus_client.close()


app = FastAPI(title="Discordia — Community Service", lifespan=lifespan)

setup_exception_handlers(app)

app.include_router(servers.router)
app.include_router(banned_words_router)
app.include_router(roles.router)
app.include_router(members.router)
app.include_router(bans.router)
app.include_router(mutes.router)
app.include_router(reports.router)
app.include_router(audit_log.router)
app.include_router(channels.router)
app.include_router(categories.router)
app.include_router(invitations_router)
app.include_router(invitations_join_router)
app.include_router(ownership_router)
app.include_router(ownership_me_router)
app.include_router(staff_router)
app.include_router(files.router)


@app.get("/livez")
def livez():
    return {"status": "ok"}


@app.get("/readyz")
def readyz(request: Request):
    checks: dict[str, str] = {}

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["db"] = "ok"
    except Exception:
        checks["db"] = "fail"

    if settings.event_bus_enabled:
        bus_client = getattr(request.app.state, "bus_client", None)
        try:
            if bus_client is None or not bus_client.is_connected:
                raise RuntimeError("bus not connected")
            checks["bus"] = "ok"
        except Exception:
            checks["bus"] = "fail"

    if any(v == "fail" for v in checks.values()):
        return JSONResponse(status_code=503, content={"status": "fail", "checks": checks})
    return {"status": "ok", "checks": checks}
