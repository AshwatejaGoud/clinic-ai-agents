"""App settings, read from environment variables (.env supported)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Tiny .env loader so we don't need an extra dependency."""
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")

# MOCK mode runs the whole system without an API key (rule-based LLM + local embeddings).
MOCK_MODE = os.getenv("MOCK_MODE", "").lower() in ("1", "true", "yes") or not GEMINI_API_KEY

DB_PATH = Path(os.getenv("DB_PATH", BASE_DIR / "data" / "clinic_v3.db"))
KNOWLEDGE_DIR = BASE_DIR / "data" / "knowledge"

CHUNK_SIZE = 500        # characters per chunk
CHUNK_OVERLAP = 80      # characters shared between neighbouring chunks
TOP_K = 3               # chunks returned by retrieval
MAX_AGENT_STEPS = 5     # max tool-calling rounds per agent (stops infinite loops)
