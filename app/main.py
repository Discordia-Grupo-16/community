from fastapi import FastAPI

from app.routers import servers, roles

app = FastAPI(title="Discordia — Community Service")

app.include_router(servers.router)
app.include_router(roles.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
