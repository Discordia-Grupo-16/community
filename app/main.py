from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import channels, roles, servers
from app.routers.invitations import join_router as invitations_join_router
from app.routers.invitations import router as invitations_router

app = FastAPI(title="Discordia — Community Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(servers.router)
app.include_router(roles.router)
app.include_router(channels.router)
app.include_router(channels.channel_router)
app.include_router(invitations_router)
app.include_router(invitations_join_router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
