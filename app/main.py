from fastapi import FastAPI

from app.routers import roles, servers

app = FastAPI(title="Discordia — Community Service")

app.include_router(servers.router)
app.include_router(roles.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
