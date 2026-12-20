from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MERIDIAN_DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("MERIDIAN_DB", DATA_DIR / "meridian.db"))
SERVER_DATA_DIR = ROOT / "server" / "data"

HOTSEAT_COUNTRY = "DE"
DEFAULT_DATE = "2026-01-01"
DEFAULT_OLLAMA_URL = os.environ.get("MERIDIAN_OLLAMA_URL", "http://127.0.0.1:11435")
MAX_ADVANCE_DAYS = 15000
FALLBACK_OLLAMA_URLS = ["http://127.0.0.1:11435", "http://127.0.0.1:11434"]

# Chat replies must land well before the player perceives a pause.  The model
# gets this whole budget (queue wait included); anything slower is replaced by
# the deterministic country-aware reply instead of stalling the conversation.
MESSAGE_BUDGET_SECONDS = 8.5
ADVISOR_BUDGET_SECONDS = 600.0
MESSAGE_MODEL_TIMEOUT_SECONDS = 8.0

DEFAULT_AI_SETTINGS = {
    "url": DEFAULT_OLLAMA_URL,
    "model": "qwen3.5:latest",
    "advisor_model": "",
    "events_model": "",
    "diplomacy_model": "",
    "think": False,
    "stream": True,
    "num_ctx": 16384,
    "temperature": 0.7,
    "num_predict": 512,
    "timeout": 240,
    "retries": 1,
    "mode": "balanced",
    "ai_enabled": True,
}

DIFFICULTY = {
    "very_easy": {"label": "Очень легко", "growth": 0.25, "crisis": 0.5, "stability": 8, "recovery": 1.35},
    "easy": {"label": "Легко", "growth": 0.12, "crisis": 0.75, "stability": 4, "recovery": 1.2},
    "normal": {"label": "Нормально", "growth": 0.0, "crisis": 1.0, "stability": 0, "recovery": 1.0},
    "hard": {"label": "Сложно", "growth": -0.12, "crisis": 1.3, "stability": -4, "recovery": 0.85},
    "expert": {"label": "Эксперт", "growth": -0.25, "crisis": 1.65, "stability": -8, "recovery": 0.7},
}
