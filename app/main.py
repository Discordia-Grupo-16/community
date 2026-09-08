from fastapi import FastAPI

from app.routers import servers, roles, channels, invitations

app = FastAPI(title="Discordia — Community Service")

app.include_router(servers.router)
app.include_router(roles.router)
app.include_router(channels.router)
app.include_router(invitations.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
