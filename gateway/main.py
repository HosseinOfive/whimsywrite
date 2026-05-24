from fastapi import FastAPI

app = FastAPI(title="StoryForge 2.0 API", version="2.0.0")


@app.get("/health")
async def health_check():
    return {"status": "ok", "version": "2.0.0"}