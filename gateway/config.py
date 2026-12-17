import os
from dotenv import load_dotenv
load_dotenv()

class Settings:
    POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
    POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
    POSTGRES_PORT = os.getenv("POSTGRES_PORT", "5432")
    POSTGRES_DB = os.getenv("POSTGRES_DB", "storyforge")

    JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", "24"))
    JWT_SECRET = os.getenv("JWT_SECRET", "dev_secret_change_me")
    POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "storyforge_dev_pw_2026")
    STORY_TOOLS_URL = os.getenv("STORY_TOOLS_URL", "http://127.0.0.1:9001/mcp")
    CHARACTER_TOOLS_URL = os.getenv("CHARACTER_TOOLS_URL", "http://127.0.0.1:9003/mcp")
    KNOWLEDGE_TOOLS_URL = os.getenv("KNOWLEDGE_TOOLS_URL", "http://127.0.0.1:9002/mcp")
    AUDIO_TOOLS_URL = os.getenv("AUDIO_TOOLS_URL", "http://127.0.0.1:9004/mcp")
    WORLD_BUILDER_URL = os.getenv("WORLD_BUILDER_URL", "http://127.0.0.1:8001")
    NARRATIVE_DIRECTOR_URL = os.getenv("NARRATIVE_DIRECTOR_URL", "http://127.0.0.1:8003")
    ENDING_EVALUATOR_URL = os.getenv("ENDING_EVALUATOR_URL", "http://127.0.0.1:8004")
    CHARACTER_DIRECTOR_URL = os.getenv("CHARACTER_DIRECTOR_URL", "http://127.0.0.1:8002")
    # Not published to the host, so this default only matters for host-side runs,
    # where it fails -> the turn lock fails open (by design).
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # Grafana is never exposed to the browser directly: it is reached only through
    # the admin-gated proxy in routers/admin.py. GRAFANA_SUBPATH must equal the
    # path in the container's GF_SERVER_ROOT_URL, because Grafana runs with
    # serve_from_sub_path=true and therefore expects that prefix on every request.
    GRAFANA_URL = os.getenv("GRAFANA_URL", "http://grafana:3000")
    GRAFANA_SUBPATH = "/api/admin/grafana"
    COOKIE_SECURE: bool = False  # True in production: cookie is only sent over HTTPS
    @property
    def database_url(self):
        return f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

settings = Settings()