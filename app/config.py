"""Configuration, read from environment variables (see config.example.env)."""
import os
import sys
from pathlib import Path

# Packaged (PyInstaller) build: keep data next to the exe, not in the temp unpack dir.
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.environ.get("POLICY_INDEX_DATA", BASE_DIR / "data")).expanduser()
DB_PATH = DATA_DIR / "index.sqlite3"
DOCS_DIR = DATA_DIR / "docs"          # stored copies of the original files
UPLOAD_TMP_DIR = DATA_DIR / "tmp"

HOST = os.environ.get("POLICY_INDEX_HOST", "127.0.0.1")   # local only by default
PORT = int(os.environ.get("POLICY_INDEX_PORT", "8765"))

# Embedding provider: local Ollama only. No cloud endpoint, no API key.
EMBED_PROVIDER = os.environ.get("POLICY_INDEX_EMBED_PROVIDER", "ollama")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
EMBED_MODEL = os.environ.get("POLICY_INDEX_EMBED_MODEL", "bge-m3")
EMBED_BATCH = int(os.environ.get("POLICY_INDEX_EMBED_BATCH", "16"))

# Chunking
MAX_CHUNK_CHARS = int(os.environ.get("POLICY_INDEX_MAX_CHUNK_CHARS", "900"))
CHUNK_OVERLAP = int(os.environ.get("POLICY_INDEX_CHUNK_OVERLAP", "60"))

# Search
TOP_K = int(os.environ.get("POLICY_INDEX_TOP_K", "10"))
MIN_SIMILARITY = float(os.environ.get("POLICY_INDEX_MIN_SIMILARITY", "0.35"))
CANDIDATES = 50

ALLOWED_EXT = {".pdf", ".docx", ".txt", ".md"}


def ensure_dirs() -> None:
    for d in (DATA_DIR, DOCS_DIR, UPLOAD_TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)
