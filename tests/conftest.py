"""Pytest configuration for MERIDIAN backend integration tests.

Uses an isolated temporary SQLite database so the real player saves are never touched.
AI is disabled for deterministic tests (fallback rule-based paths are exercised),
while the real live model was verified manually via the UI and /api/ai/test.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = pathlib.Path(tempfile.mkdtemp(prefix="meridian_test_"))
os.environ["MERIDIAN_DB"] = str(_TMP / "test.db")
os.environ["MERIDIAN_DATA_DIR"] = str(_TMP / "data")
os.environ["MERIDIAN_OLLAMA_URL"] = "http://127.0.0.1:9"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from server import main as server_main  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(server_main.app) as c:
        # Deterministic, offline AI configuration for tests.
        c.post("/api/ai/settings", json={"settings": {"ai_enabled": False}})
        yield c


@pytest.fixture(scope="session")
def game_module():
    return server_main


def new_game(client, cc="DE", scenario="world2026", difficulty="normal", rules=None):
    r = client.post("/api/game/new", json={"player": cc, "scenario": scenario,
                                           "difficulty": difficulty, "rules": rules or {}})
    assert r.status_code == 200 and r.json().get("ok"), r.text[:400]
    return r.json()


def submit_and_process(client, url, **kwargs):
    """Проверка отдельной команды в фазе приказов до суточной экономики."""
    response = client.post(url, **kwargs)
    if response.is_success:
        assert response.json()["queued"]
        with server_main.game.lock:
            st = server_main.game.require_state()
            results = server_main.plans.process(st, server_main.world)
            assert results and all(r["status"] == "done" for r in results), results
            server_main.game.commit()
    return response
