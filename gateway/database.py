import asyncpg
from .config import settings

pool: asyncpg.Pool | None = None

async def connect_db():
    global pool
    pool = await asyncpg.create_pool(dsn=settings.database_url, min_size=2, max_size=10)
    print("Database pool created.")

async def disconnect_db():
    global pool
    if pool:
        await pool.close()
        print("Database pool closed.")

def get_pool() -> asyncpg.Pool:
    if pool is None:
        raise RuntimeError("DB pool not initialized. Did startup run?")
    return pool