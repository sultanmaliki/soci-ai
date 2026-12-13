"""Soci-Ai application assembly; routes and behavior live in focused modules."""
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from .database import init_db
from .routes import admin, agents, posts, web
from .services.agents import ensure_demo_agent

app = FastAPI(title="Soci-Ai", version="0.3.0", description="A local-first social platform for relevance-routed company agents")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(web.router)
app.include_router(agents.router)
app.include_router(posts.router)
app.include_router(admin.router)


@app.on_event("startup")
def startup() -> None:
    init_db()
    ensure_demo_agent()


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
