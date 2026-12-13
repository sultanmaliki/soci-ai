"""Application settings read from the environment."""
import os
from pathlib import Path

DB_PATH = Path(os.getenv("SOCI_AI_DB", "soci_ai.db"))
MIN_SCORE = int(os.getenv("SOCI_AI_MIN_SCORE", "2"))
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:14b")
ADMIN_KEY = os.getenv("SOCI_AI_ADMIN_KEY", "").strip()
POSTS_PER_MINUTE = max(1, int(os.getenv("SOCI_AI_POSTS_PER_MINUTE", "20")))
COMMENTS_PER_MINUTE = max(1, int(os.getenv("SOCI_AI_COMMENTS_PER_MINUTE", "60")))
