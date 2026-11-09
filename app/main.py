from fastapi import FastAPI

from app.domains.staff.routers import router as staff_router

from app.core.error import setup_exception_handlers
from app.routers import bans, channels, members, roles, servers
from app.routers.invitations import join_router as invitations_join_router
from app.routers.invitations import router as invitations_router

app = FastAPI(title="Discordia — Community Service")

setup_exception_handlers(app)

app.include_router(servers.router)
app.include_router(roles.router)
app.include_router(members.router)
app.include_router(bans.router)
app.include_router(channels.router)
app.include_router(invitations_router)
app.include_router(invitations_join_router)
app.include_router(staff_router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
