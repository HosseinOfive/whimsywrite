from contextlib import asynccontextmanager
from fastapi import FastAPI
from .database import connect_db, disconnect_db, get_pool
from .routers import auth
from gateway.routers import games
from gateway.routers import narration

@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()      # runs once on startup
    yield
    await disconnect_db()   # runs once on shutdown


app = FastAPI(title="StoryForge 2.0 API", version="2.0.0", lifespan=lifespan)
app.include_router(auth.router, prefix="/auth", tags=["auth"])

@app.get("/health")
async def health_check():
    return {"status": "ok", "version": "2.0.0"}


@app.get("/db-test")
async def db_test():
    pool = get_pool()
    async with pool.acquire() as conn:
        result = await conn.fetchval("SELECT COUNT(*) FROM users")
    return {"database": "connected", "user_count": result}

app.include_router(games.router, prefix="/games", tags=["games"])
app.include_router(narration.router, prefix="/narrate", tags=["narration"])