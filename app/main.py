from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from discordia_pubsub import connect, load_config
from fastapi import FastAPI

from app.config import settings
from app.core.error import setup_exception_handlers
from app.domains.staff.routers import router as staff_router
from app.events import BusEventPublisher, DisabledEventPublisher
from app.integrations.cloudinary import init_cloudinary
from app.routers import bans, categories, channels, files, members, mutes, roles, servers
from app.routers.invitations import join_router as invitations_join_router
from app.routers.invitations import router as invitations_router
from app.routers.ownership import me_router as ownership_me_router
from app.routers.ownership import router as ownership_router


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
    yield
    if bus_client is not None:
        await bus_client.close()


app = FastAPI(title="Discordia — Community Service", lifespan=lifespan)

setup_exception_handlers(app)

setup_exception_handlers(app)

app.include_router(servers.router)
app.include_router(roles.router)
app.include_router(members.router)
app.include_router(bans.router)
app.include_router(mutes.router)
app.include_router(channels.router)
app.include_router(categories.router)
app.include_router(invitations_router)
app.include_router(invitations_join_router)
app.include_router(ownership_router)
app.include_router(ownership_me_router)
app.include_router(staff_router)
app.include_router(files.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
