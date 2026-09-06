from fastapi import FastAPI

from app.routers import servers

app = FastAPI(title="Discordia — Community Service")

app.include_router(servers.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "community"}
