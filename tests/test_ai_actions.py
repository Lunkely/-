"""Tests for package 4: Ollama queue/cancel/retry, background memory batch and free actions.

A local fake Ollama HTTP server (threaded) lets the tests exercise the real
``OllamaClient`` code paths deterministically: priority queue ordering,
cancellation of active and queued requests, streaming cancellation, retries,
timeouts, broken JSON fallbacks and the background batch memory generation.
AI is enabled only while a test uses the ``ai_env`` fixture and disabled again
afterwards; no real Ollama instance or network is touched.
"""
from __future__ import annotations

import asyncio
import copy
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import new_game


# ---------------------------------------------------------------------------
# Fake Ollama HTTP server
# ---------------------------------------------------------------------------
class FakeOllama:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.chat_count = 0
        self.requests: list[dict] = []
        self.respond = lambda body, n: {"content": "ok"}
        self.url = ""
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "FakeOllama":
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self._server.fake = self  # type: ignore[attr-defined]
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def bodies(self) -> list[dict]:
        with self.lock:
            return copy.deepcopy(self.requests)


class _FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args) -> None:  # noqa: D401 - silence test output
        pass

    def _send_json(self, payload: dict, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
            self.wfile.flush()
        except Exception:
            pass

    def do_GET(self) -> None:
        if self.path == "/api/tags":
            self._send_json({"models": [{
                "name": "qwen3.5:latest", "size": 1,
                "details": {"family": "qwen", "parameter_size": "3B", "quantization_level": "Q4"},
            }]})
        elif self.path == "/api/ps":
            self._send_json({"models": []})
        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:
        fake: FakeOllama = self.server.fake  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        if not self.path.startswith("/api/chat"):
            self._send_json({"error": "not found"}, status=404)
            return
        with fake.lock:
            fake.chat_count += 1
            idx = fake.chat_count
            fake.requests.append(body)
        try:
            res = fake.respond(body, idx) or {}
        except Exception as exc:  # pragma: no cover - defensive
            res = {"status": 500, "content": f"fake error: {exc}"}
        if res.get("delay"):
            time.sleep(float(res["delay"]))
        if res.get("drop"):
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                self.connection.close()
            except Exception:
                pass
            return
        status = int(res.get("status", 200))
        if status >= 400:
            data = str(res.get("content") or "fake error").encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except Exception:
                pass
            return
        model = body.get("model") or "qwen3.5:latest"
        if body.get("stream"):
            chunks = res.get("stream_chunks")
            if chunks is None:
                content = str(res.get("content", ""))
                chunks = [content[i:i + 16] for i in range(0, len(content), 16)] or [""]
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            for chunk in chunks:
                line = json.dumps({"model": model, "message": {"content": chunk}, "done": False},
                                  ensure_ascii=False) + "\n"
                try:
                    self.wfile.write(line.encode("utf-8"))
                    self.wfile.flush()
                except Exception:
                    return
                if res.get("chunk_delay"):
                    time.sleep(float(res["chunk_delay"]))
            done = json.dumps({"model": model, "message": {"content": ""}, "done": True,
                               "eval_count": 7})
            try:
                self.wfile.write((done + "\n").encode("utf-8"))
                self.wfile.flush()
            except Exception:
                pass
            return
        if res.get("raw") is not None:
            payload = res["raw"]
        else:
            payload = {
                "model": model,
                "message": {"content": str(res.get("content", "")),
                            "thinking": str(res.get("thinking", ""))},
                "done": True, "done_reason": "stop", "eval_count": int(res.get("eval_count", 5)),
            }
        self._send_json(payload)


@pytest.fixture
def fake_ollama(monkeypatch):
    import server.ai.ollama as ollama_mod
    fake = FakeOllama().start()
    # Isolate from any real Ollama on localhost:11434/11435.
    monkeypatch.setattr(ollama_mod, "FALLBACK_OLLAMA_URLS", [])
    yield fake
    fake.stop()


def _reset_ai(ai) -> None:
    ai._detected_url = None
    ai._last_check = 0.0
    ai._bad_until.clear()
    ai._bad_reason.clear()
    ai._reachable = []


@pytest.fixture
def ai_env(client, fake_ollama):
    """Enable the app's AI client against the fake server for one test."""
    import server.main as main_mod
    ai = main_mod.ai
    ai.cancel()
    _reset_ai(ai)
    ai.update_settings({
        "url": fake_ollama.url, "ai_enabled": True, "retries": 0,
        "timeout": 6, "stream": True,
    })
    _reset_ai(ai)
    yield fake_ollama
    try:
        main_mod.batch_jobs.cancel_all("Тест завершён")
    except Exception:
        pass
    deadline = time.time() + 3.0
    while main_mod.batch_jobs.active is not None and time.time() < deadline:
        time.sleep(0.03)
    ai.cancel()
    ai.update_settings({
        "ai_enabled": False, "url": "http://127.0.0.1:9", "retries": 1, "timeout": 240,
    })
    _reset_ai(ai)


def _standalone(tmp_path, url: str, **overrides):
    from server.ai.ollama import OllamaClient
    from server.storage import Storage
    c = OllamaClient(Storage(tmp_path / "standalone_ai.db"))
    settings = {"url": url, "ai_enabled": True, "timeout": 5, "retries": 0, "stream": True}
    settings.update(overrides)
    c.update_settings(settings)
    return c


def _state(client) -> dict:
    r = client.get("/api/game/state")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _raw(client) -> dict:
    r = client.get("/api/game/export")
    assert r.status_code == 200, r.text[:300]
    return r.json()


def _first_region(st: dict) -> dict:
    assert st.get("regions"), "player state has no regions"
    return next(iter(st["regions"].values()))


def _pick_feasible_build(client, st: dict):
    region = _first_region(st)
    caps = client.get("/api/actions/capabilities").json()
    assert caps["ok"] is True
    for b in caps["buildings"]:
        pv = client.post("/api/actions/preview", json={
            "actions": [{"action": "build", "building_type": b["type"],
                         "region": region["id"], "count": 1}],
        }).json()
        if pv.get("ok") and pv["preview"] and pv["preview"][0]["status"] == "ok":
            return b, region, pv["preview"][0]
    raise AssertionError("No feasible building found in test state")


def _wait_until(pred, timeout: float = 8.0, interval: float = 0.05, what: str = "condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(interval)
    raise AssertionError(f"Timed out waiting for {what}")


# ---------------------------------------------------------------------------
# Sanitising, validation and priorities
# ---------------------------------------------------------------------------
def test_normalize_sanitize_and_state_validation(client):
    from server.ai.actions import normalize_action, sanitize_actions
    from server.ai.service import normalize_ai_actions
    from server.validation import validate_state

    new_game(client, "DE")
    full_state = _raw(client)

    # Alias mapping, priority preservation and extra-field stripping.
    parsed = {"actions": [
        {"action": "build", "type": "больница", "region_name": "Бавария",
         "count": 2, "priority": "high", "evil": "drop"},
        {"action": "budget", "field": "edu", "value": 0.5, "mode": "delta", "priority": "low"},
        {"action": "produce", "category": "tank", "quantity": 3},
        {"action": "diplomacy", "country": "Франция", "message": "Привет"},
        {"action": "cancel_build", "query": "школа"},
        {"action": "none", "reason": "непонятно"},
        {"action": "rm -rf /", "priority": "high"},
        "not a dict",
    ]}
    clean = normalize_ai_actions(parsed, full_state)
    assert [a["action"] for a in clean] == ["build", "budget", "produce", "diplomacy", "cancel_build", "none"]
    assert clean[0]["building_type"] == "hospital" and clean[0]["priority"] == "high"
    assert clean[0]["count"] == 2 and "evil" not in clean[0] and "type" not in clean[0]
    assert clean[0]["region"] in full_state["regions"]
    assert clean[1]["priority"] == "low" and clean[1]["mode"] == "delta"
    assert clean[2]["priority"] == "normal" and clean[2]["recipe"] == "tank"
    assert clean[3]["country"] == "FR"
    assert normalize_ai_actions({"actions": [{"action": "hack"}]}) == []
    assert normalize_ai_actions("nope") == []
    assert normalize_ai_actions({"action": "budget", "field": "edu", "value": 1})[0]["field"] == "edu"

    # Direct sanitising clamps values and converts invalid entries to explicit errors.
    raw = [{"action": "budget", "field": "edu", "value": 9999, "mode": "weird", "x": 1},
           {"action": "build", "building_type": "school", "count": 99},
           {"action": "unknown"}]
    clean2 = sanitize_actions(raw, keep_invalid=True)
    assert clean2[0]["value"] == 50.0 and clean2[0]["mode"] == "delta" and "x" not in clean2[0]
    assert clean2[1]["count"] == 5
    assert clean2[2]["action"] == "none"
    assert normalize_action({"action": "budget", "value": "nan"}, None)["value"] == 0.0

    # A real state without the new containers is repaired when loaded as legacy/older save.
    base = copy.deepcopy(_raw(client))
    assert base["action_drafts"] == [] and base["ai_memory"] == {}
    broken = copy.deepcopy(base)
    del broken["action_drafts"]
    del broken["ai_memory"]
    with pytest.raises(ValueError):
        validate_state(broken, repair=False)
    repaired = validate_state(broken, repair=True)
    assert repaired["action_drafts"] == [] and repaired["ai_memory"] == {}


def test_drafts_validation_and_legacy_repair(client):
    from server.validation import validate_state
    new_game(client, "DE")
    base = copy.deepcopy(_raw(client))
    del base["action_drafts"]
    del base["ai_memory"]
    st = validate_state(base, repair=True)
    assert st["action_drafts"] == [] and st["ai_memory"] == {}

    st["action_drafts"] = [{
        "id": "d1", "title": "Черновик", "text": "Постройте школу",
        "actions": [{"action": "budget", "field": "edu", "value": 1, "mode": "delta",
                     "priority": "high"}],
        "day": 0, "created_day": 0, "updated_day": 0,
    }]
    st["ai_memory"] = {"DE": {"summary": "Краткая сводка", "key_points": ["пункт"], "day": 0}}
    ok = validate_state(st, repair=False)
    assert ok["action_drafts"][0]["id"] == "d1"

    # Extra fields, bad priority, duplicates and bad ai_memory are rejected.
    bad_extra = copy.deepcopy(st)
    bad_extra["action_drafts"][0]["actions"][0]["shell"] = "x"
    with pytest.raises(ValueError):
        validate_state(bad_extra, repair=False)

    bad_priority = copy.deepcopy(st)
    bad_priority["action_drafts"][0]["actions"][0]["priority"] = "urgent"
    with pytest.raises(ValueError):
        validate_state(bad_priority, repair=False)

    dup = copy.deepcopy(st)
    dup["action_drafts"].append(copy.deepcopy(dup["action_drafts"][0]))
    with pytest.raises(ValueError):
        validate_state(dup, repair=False)

    bad_mem = copy.deepcopy(st)
    bad_mem["ai_memory"]["DE"]["summary"] = 123
    with pytest.raises(ValueError):
        validate_state(bad_mem, repair=False)

    too_many = copy.deepcopy(st)
    too_many["action_drafts"] = [
        {"id": f"d{i}", "title": "x", "text": "", "actions": []} for i in range(41)
    ]
    with pytest.raises(ValueError):
        validate_state(too_many, repair=False)


# ---------------------------------------------------------------------------
# Actions: preview, priority, cumulative funds, alternatives, explain
# ---------------------------------------------------------------------------
def test_preview_priority_cumulative_cash_and_alternatives(client, game_module):
    new_game(client, "DE")
    st = _state(client)
    region = _first_region(st)
    # Pick a building feasible for this country with plenty of cash.
    with game_module.game.lock:
        raw = game_module.game.require_state()
        raw["countries"][raw["player"]]["cash"] = 100000.0
        game_module.game.commit()
    building, region, one = _pick_feasible_build(client, _state(client))
    unit_cost = float(one["details"]["cost"])
    assert unit_cost > 0 and one["details"]["days"] >= 1
    assert one["order"] == 0 and one["priority"] == "normal"

    # Leave only enough cash for one object of two -> second is rejected with alternatives.
    with game_module.game.lock:
        raw = game_module.game.require_state()
        raw["countries"][raw["player"]]["cash"] = round(unit_cost * 1.5, 3)
        game_module.game.commit()
    act = {"action": "build", "building_type": building["type"],
           "region": region["id"], "count": 1, "priority": "normal"}
    pv = client.post("/api/actions/preview", json={"actions": [act, dict(act)]}).json()
    assert pv["ok"] is True
    rows = pv["preview"]
    assert rows[0]["status"] == "ok" and rows[1]["status"] == "error"
    assert "Недостаточно средств" in rows[1]["message"]
    alt = rows[1]["alternative"]
    assert "Накопите" in alt or "Не хватает" in alt or "Уменьшите количество" in alt
    assert "Часть средств уже занята" in alt
    assert rows[0]["details"]["cost"] > 0 and rows[0]["details"]["days"] >= 1

    # Priority sorting: high runs first, original index preserved.
    actions = [
        {"action": "budget", "field": "edu", "value": 0.5, "mode": "delta", "priority": "low"},
        {"action": "budget", "field": "science", "value": 0.5, "mode": "delta", "priority": "high"},
        {"action": "budget", "field": "health", "value": 0.5, "mode": "delta", "priority": "normal"},
    ]
    pv2 = client.post("/api/actions/preview", json={"actions": actions}).json()
    assert pv2["ok"] is True
    by_index = {p["index"]: p for p in pv2["preview"]}
    assert by_index[1]["priority"] == "high" and by_index[1]["order"] == 0
    assert by_index[2]["priority"] == "normal" and by_index[2]["order"] == 1
    assert by_index[0]["priority"] == "low" and by_index[0]["order"] == 2
    assert "ограничено" not in by_index[2]["message"]

    # Out-of-range budget values are clamped in preview with an explicit note.
    clamp = client.post("/api/actions/preview", json={"actions": [
        {"action": "budget", "field": "edu", "value": 999, "mode": "delta"},
    ]}).json()
    assert clamp["ok"] and clamp["preview"][0]["status"] == "ok"
    assert clamp["preview"][0]["details"]["clamped"] is True
    assert "ограничено" in clamp["preview"][0]["message"]

    # Unknown building and bad budget field give actionable alternatives.
    bad = client.post("/api/actions/preview", json={"actions": [
        {"action": "build", "building_type": "космодром", "region": region["id"], "count": 1},
        {"action": "budget", "field": "nonsense", "value": 1, "mode": "delta"},
    ]}).json()
    assert bad["ok"] is True
    assert [p["status"] for p in bad["preview"]] == ["error", "error"]
    assert "Доступные объекты" in bad["preview"][0]["alternative"]
    assert "Допустимые статьи" in bad["preview"][1]["alternative"]


def test_execute_priority_partial_failure_and_explain(client):
    new_game(client, "DE")
    st = _state(client)
    building, region, _ = _pick_feasible_build(client, st)
    edu0 = float(st["player_country"]["spending"].get("edu", 0.0))
    sci0 = float(st["player_country"]["spending"].get("science", 0.0))
    n0 = len(st["buildings"])

    actions = [
        {"action": "budget", "field": "edu", "value": 0.5, "mode": "delta", "priority": "low"},
        {"action": "build", "building_type": building["type"], "region": region["id"],
         "count": 1, "priority": "normal"},
        {"action": "budget", "field": "science", "value": 0.5, "mode": "delta", "priority": "high"},
        {"action": "build", "building_type": "космодром", "region": region["id"],
         "count": 1, "priority": "normal"},
    ]
    explained = client.post("/api/actions/explain", json={"actions": actions}).json()
    assert explained["ok"] is True
    assert explained["feasible"] is False
    assert explained["total_days"] >= 1 and explained["total_cost"] >= 0
    assert len(explained["items"]) == 4
    assert explained["warnings"] and "Доступные объекты" in " ".join(explained["warnings"])
    by_idx = {i["index"]: i for i in explained["items"]}
    assert by_idx[2]["order"] == 0 and by_idx[2]["consequence"]
    assert by_idx[3]["status"] == "error" and by_idx[3]["alternative"]
    assert "Действий: 4" in explained["summary"]

    ex = client.post("/api/actions/execute", json={
        "actions": actions, "day": st["day"], "request_id": "pkg4-exec-1",
    }).json()
    assert not ex["ok"]
    assert not _state(client)["plans"]
    ex = client.post("/api/actions/execute", json={"actions": actions[:3]}).json()
    assert [r["order"] for r in ex["preview"]] == [2, 1, 0]
    assert len(ex["state"]["buildings"]) == n0
    turn = client.post("/api/game/advance", json={"days": 1}).json()
    assert [r["status"] for r in turn["summary"]["plan_results"]] == ["done"] * 3
    st2 = _state(client)
    assert abs(float(st2["player_country"]["spending"]["edu"]) - (edu0 + 0.5)) < 0.02
    assert abs(float(st2["player_country"]["spending"]["science"]) - (sci0 + 0.5)) < 0.02
    assert len(st2["buildings"]) == n0 + 1
    # Journal is newest-first: the high-priority science change was executed before edu.
    journal = st2["journal"]
    sci_j = next((i for i, j in enumerate(journal) if "Бюджет: science" in j.get("text", "")), -1)
    edu_j = next((i for i, j in enumerate(journal) if "Бюджет: edu" in j.get("text", "")), -1)
    assert sci_j >= 0 and edu_j >= 0 and sci_j > edu_j

    # A single action exceeding cash explains the shortfall and alternatives.
    cash = float(st2["player_country"]["cash"])
    # Build 5 units of the most expensive available type or cheapest to test error alternative.
    if cash < 1e6:
        over = client.post("/api/actions/preview", json={"actions": [
            {"action": "build", "building_type": building["type"], "region": region["id"], "count": 5},
        ]}).json()
        row = over["preview"][0]
        if row["status"] == "error":
            assert row["alternative"]
        else:
            assert row["status"] == "ok"
    # "none" action reports an alternative on execute too.
    none_ex = client.post("/api/actions/execute", json={
        "actions": [{"action": "none", "reason": "Неоднозначный приказ"}],
    }).json()
    assert not none_ex["ok"]


def test_clarification_ideas_refine_split_api(client):
    new_game(client, "DE")
    st = _state(client)
    region = _first_region(st)

    # Unusual orders go to deliberation, without example orders or instant benefits.
    amb = client.post("/api/actions/parse", json={
        "text": "Сделай что-нибудь полезное", "use_ai": False,
    }).json()
    assert amb["ok"] is True and amb["parser"] == "rules"
    assert amb["actions"][0]["action"] == "initiative"
    assert amb["preview"][0]["details"] == {"days": 3, "power": 8}
    assert not amb["clarification_options"]

    # Building without a region gets a default-region note and region options.
    no_reg = client.post("/api/actions/parse", json={
        "text": "Постройте больницу", "use_ai": False,
    }).json()
    assert no_reg["ok"] and no_reg["actions"][0]["action"] == "build"
    assert no_reg["actions"][0]["region"] == ""
    assert no_reg["clarification"] and "Регион" in no_reg["clarification"]
    assert region["name"] in no_reg["clarification_options"]

    # Explicit region -> no clarification.
    with_reg = client.post("/api/actions/parse", json={
        "text": f"Постройте больницу в регионе «{region['name']}»", "use_ai": False,
    }).json()
    assert with_reg["ok"] and with_reg["actions"][0]["action"] == "build"
    assert with_reg["actions"][0]["region"] == region["id"]
    assert not with_reg.get("clarification")

    # Ideas are deterministic, bounded and parseable by the rule pipeline.
    ideas = client.get("/api/actions/ideas?limit=6").json()
    assert ideas["ok"] and 1 <= len(ideas["ideas"]) <= 6
    for idea in ideas["ideas"]:
        assert idea["text"] and idea["reason"] and idea["category"]
        parsed = client.post("/api/actions/parse", json={"text": idea["text"], "use_ai": False}).json()
        assert parsed["ok"] and all(a["action"] != "none" for a in parsed["actions"]), idea
    ideas2 = client.post("/api/actions/ideas", json={"limit": 2}).json()
    assert ideas2["ok"] and len(ideas2["ideas"]) <= 2

    # Rule-based refinement canonicalises wording and is stable on repeat.
    ref = client.post("/api/actions/refine", json={
        "text": f"постройте больницу в {region['name']}", "use_ai": False,
    }).json()
    assert ref["ok"] and ref["parser"] == "rules" and ref["changed"] is True
    assert ref["text"].startswith("Постройте объект «Больница»")
    assert "в регионе" in ref["text"]
    assert ref["actions"] and ref["actions"][0]["building_type"] == "hospital"
    ref2 = client.post("/api/actions/refine", json={"text": ref["text"], "use_ai": False}).json()
    assert ref2["ok"] and ref2["changed"] is False and ref2["text"] == ref["text"]
    empty = client.post("/api/actions/refine", json={"text": "   ", "use_ai": False}).json()
    assert empty["ok"] is False

    # Split multi-unit build into elementary actions.
    sp = client.post("/api/actions/split", json={"actions": [
        {"action": "build", "building_type": "school", "region": region["id"],
         "count": 3, "priority": "low"},
    ]}).json()
    assert sp["ok"] and sp["split"] is True and sp["truncated"] is False
    assert len(sp["actions"]) == 3 and all(a["count"] == 1 for a in sp["actions"])
    assert all(a["priority"] == "low" for a in sp["actions"])
    assert len(sp["preview"]) == 3 and sp["text"].count("Постройте") == 3
    # Text-based split of a large order respects MAX_ACTIONS=20.
    sp2 = client.post("/api/actions/split", json={"text": "Закажите 25 танков"}).json()
    assert sp2["ok"] and sp2["split"] is True and sp2["truncated"] is True
    assert len(sp2["actions"]) == 20 and len(sp2["preview"]) == 20
    # Elementary action is left untouched.
    sp3 = client.post("/api/actions/split", json={"actions": [
        {"action": "budget", "field": "edu", "value": 1, "mode": "delta"},
    ]}).json()
    assert sp3["ok"] and sp3["split"] is False and len(sp3["actions"]) == 1

    # Explain endpoint also accepts raw text.
    ex = client.post("/api/actions/explain", json={"text": "Увеличьте расходы на науку на 0.5"}).json()
    assert ex["ok"] and ex["feasible"] is True and ex["items"]
    assert ex["items"][0]["consequence"] and "образован" not in ex["items"][0]["message"].lower()


def test_action_drafts_crud_save_load_rollback_and_legacy(client):
    new_game(client, "DE")
    reg = _first_region(_state(client))
    assert client.get("/api/action-drafts").json()["drafts"] == []

    # Snapshot for rollback before any draft exists.
    snap_res = client.post("/api/game/snapshot", json={"label": "до черновика"}).json()
    assert snap_res["ok"] is True
    snap = next(s for s in client.get("/api/game/snapshots").json()["snapshots"]
                if s.get("label") == "до черновика")

    # Reject empty/malformed/oversized drafts before creating anything.
    assert client.post("/api/action-drafts", json={"text": "", "actions": []}).json()["ok"] is False
    assert client.post("/api/action-drafts", json={"text": "x", "actions": "nope"}).json()["ok"] is False
    too_many = [{"action": "budget", "field": "edu", "value": 0.1, "mode": "delta"}] * 25
    assert client.post("/api/action-drafts", json={"text": "many", "actions": too_many}).json()["ok"] is False
    assert client.post("/api/action-drafts", json={"id": "d999", "text": "x"}).json()["ok"] is False

    # Create: sanitised actions (extra field dropped, default priority added).
    created = client.post("/api/action-drafts", json={
        "text": "Постройте школу",
        "actions": [{"action": "build", "building_type": "school", "region": reg["id"],
                     "count": 2, "evil": "rm"}],
    }).json()
    assert created["ok"] is True
    draft = created["draft"]
    did = draft["id"]
    assert did.startswith("d") and draft["title"] and draft["day"] == 0
    assert draft["actions"][0]["priority"] == "normal" and "evil" not in draft["actions"][0]
    assert "school" == draft["actions"][0]["building_type"]
    assert len(_state(client)["action_drafts"]) == 1
    assert client.get("/api/action-drafts").json()["drafts"][0]["id"] == did

    # Update existing draft in place.
    upd = client.post("/api/action-drafts", json={
        "id": did, "text": "Увеличьте науку", "title": "Мой черновик",
        "actions": [{"action": "budget", "field": "science", "value": 1,
                     "mode": "delta", "priority": "high"}],
    }).json()
    assert upd["ok"] and upd["draft"]["id"] == did and upd["draft"]["title"] == "Мой черновик"
    assert upd["draft"]["actions"][0]["priority"] == "high"
    assert len(upd["drafts"]) == 1

    # Invalid imported state with an extra action field is rejected; current state intact.
    exported = _raw(client)
    assert exported["action_drafts"] and exported["action_drafts"][0]["id"] == did
    bad = copy.deepcopy(exported)
    bad["action_drafts"][0]["actions"][0]["shell"] = "x"
    imp_bad = client.post("/api/game/import", json={"state": bad, "name": "Плохой импорт"}).json()
    assert imp_bad["ok"] is False
    assert _state(client)["action_drafts"][0]["id"] == did

    # Save/load roundtrip through a save copy preserves drafts.
    old_save = _state(client)["save_id"]
    sa = client.post("/api/game/save_as", json={"name": "Черновик-копия"}).json()
    assert sa["ok"] is True and sa["state"]["save_id"] != old_save
    copy_save = sa["state"]["save_id"]
    assert len(sa["state"]["action_drafts"]) == 1
    deleted_in_copy = client.delete(f"/api/action-drafts/{did}").json()
    assert deleted_in_copy["ok"] and deleted_in_copy["removed"]["id"] == did
    assert _state(client)["action_drafts"] == []
    assert client.delete(f"/api/action-drafts/{did}").json()["ok"] is False
    loaded = client.post("/api/game/load", json={"id": old_save}).json()
    assert loaded["ok"] is True and loaded["state"]["save_id"] == old_save
    assert len(loaded["state"]["action_drafts"]) == 1
    assert loaded["state"]["action_drafts"][0]["id"] == did
    client.post("/api/game/delete", json={"id": copy_save})

    # Rollback to the snapshot taken before the draft removes it.
    rb = client.post("/api/game/rollback", json={"snapshot_id": snap["id"]}).json()
    assert rb["ok"] is True and rb["state"]["action_drafts"] == []
    assert client.get("/api/action-drafts").json()["drafts"] == []

    # Legacy save import is repaired with empty new containers.
    leg = client.post("/api/game/import_legacy", json={
        "state": {"playerCountry": "FR", "cash": 12.5, "day": 0, "policy": {"tax": 25}},
        "name": "Легаси без черновиков",
    }).json()
    assert leg["ok"] is True
    assert leg["state"]["action_drafts"] == [] and leg["state"]["ai_memory"] == {}
    new_game(client, "DE")


# ---------------------------------------------------------------------------
# Ollama queue, priorities, cancellation, retry, timeout, streaming
# ---------------------------------------------------------------------------
def test_ollama_queue_priorities_and_waiting_cancel(fake_ollama, tmp_path):
    fake = fake_ollama
    ai = _standalone(tmp_path, fake.url, timeout=5, retries=0)
    gate = threading.Event()
    started = threading.Event()
    starts: list[str] = []

    def respond(body, n):
        msg = body["messages"][-1]["content"]
        with fake.lock:
            starts.append(msg)
        if n == 1:
            started.set()
            gate.wait(5)
        return {"content": "reply:" + msg}

    fake.respond = respond

    async def scenario():
        t_active = asyncio.create_task(ai.chat(
            [{"role": "user", "content": "active"}], priority=1, request_id="active-1", label="active"))
        assert await asyncio.to_thread(started.wait, 3)
        snap = ai.queue.snapshot()
        assert snap["busy"] and snap["active"]["priority"] == 1
        assert snap["active"]["request_id"] == "active-1"

        t_low = asyncio.create_task(ai.chat(
            [{"role": "user", "content": "low"}], priority=6, request_id="low-1", label="low"))
        t_high = asyncio.create_task(ai.chat(
            [{"role": "user", "content": "high"}], priority=2, request_id="high-1", label="high"))
        for _ in range(150):
            if ai.queue.waiting == 2:
                break
            await asyncio.sleep(0.02)
        snap = ai.queue.snapshot()
        assert snap["busy"] and snap["waiting"] == 2
        assert [q["priority"] for q in snap["queue"]] == [2, 6]
        assert [q["request_id"] for q in snap["queue"]] == ["high-1", "low-1"]
        assert ai.queue_status()["waiting"] == 2

        # Cancel the queued low-priority request while the active request still runs.
        cancel_res = ai.cancel("low-1")
        assert cancel_res["found"] is True and cancel_res["cancelled"] == 1
        assert cancel_res["request_ids"] == ["low-1"]
        from server.ai.ollama import OllamaCancelled
        with pytest.raises(OllamaCancelled):
            await asyncio.wait_for(t_low, 3)
        for _ in range(150):
            if ai.queue.waiting == 1:
                break
            await asyncio.sleep(0.02)
        assert [q["request_id"] for q in ai.queue.snapshot()["queue"]] == ["high-1"]
        assert ai.cancel("does-not-exist")["found"] is False

        gate.set()
        r1, rh = await asyncio.wait_for(asyncio.gather(t_active, t_high), 5)
        assert r1["content"] == "reply:active" and rh["content"] == "reply:high"
        assert starts == ["active", "high"]
        assert not ai.queue.busy and ai.queue.waiting == 0
        assert ai.stats["cancelled"] >= 1

        # Queue is usable again after cancellations/completions.
        r2 = await ai.chat([{"role": "user", "content": "next"}], priority=3)
        assert r2["content"] == "reply:next"
        assert not ai.queue.busy

    asyncio.run(scenario())


def test_ai_queue_releases_token_when_waiter_cancelled_after_handoff():
    from server.ai.ollama import AIQueue

    async def scenario():
        q = AIQueue()
        await q.acquire(1, {"label": "holder"})
        waiter = asyncio.create_task(q.acquire(3, {"label": "waiter"}))
        for _ in range(20):
            if q.waiting == 1:
                break
            await asyncio.sleep(0)
        assert q.waiting == 1
        # Hand off the token and cancel the waiter before it resumes: the token
        # must be passed back instead of leaving the queue permanently busy.
        q.release()
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert not q.busy, "queue stayed busy after cancelled waiters token handoff"
        assert q.waiting == 0
        await q.acquire(2, {"label": "next"})
        assert q.busy and q.snapshot()["active"]["label"] == "next"
        q.release()
        assert not q.busy

    asyncio.run(scenario())


def test_ollama_stream_cancel_and_success(fake_ollama, tmp_path):
    fake = fake_ollama
    ai = _standalone(tmp_path, fake.url, timeout=5, retries=0)

    async def scenario():
        fake.respond = lambda body, n: {
            "stream_chunks": ["a", "b", "c", "d", "e", "f", "g", "h"], "chunk_delay": 0.08,
        }
        events = []
        async for ev in ai.stream([{"role": "user", "content": "hi"}], priority=2,
                                  request_id="stream-cancel", label="stream"):
            events.append(ev)
            if ev["type"] == "token":
                ai.cancel("stream-cancel")
        assert any(e["type"] == "cancelled" for e in events), events
        assert not ai.queue.busy and ai.queue.waiting == 0
        assert ai.stats["cancelled"] >= 1

        fake.respond = lambda body, n: {"stream_chunks": ["раз ", "два"], "chunk_delay": 0}
        events2 = [ev async for ev in ai.stream([{"role": "user", "content": "ok"}],
                                                priority=2, request_id="stream-ok", label="stream")]
        token_text = "".join(e.get("content", "") for e in events2 if e["type"] == "token")
        assert token_text == "раз два"
        assert any(e["type"] == "done" for e in events2)
        assert not ai.queue.busy

    asyncio.run(scenario())


def test_ollama_retry_on_timeout_and_dropped_connection(fake_ollama, tmp_path):
    fake = fake_ollama
    ai = _standalone(tmp_path, fake.url, timeout=0.25, retries=1)

    async def scenario():
        # First attempt times out, retry succeeds.
        fake.respond = lambda body, n: (
            {"delay": 0.6, "content": "late"} if n == 1 else {"content": "recovered"})
        res = await asyncio.wait_for(ai.chat(
            [{"role": "user", "content": "retry-timeout"}], priority=2,
            request_id="retry-1", timeout=0.25), 5)
        assert res["content"] == "recovered" and res["attempts"] == 2
        assert fake.chat_count == 2 and ai.stats["retries"] >= 1
        assert not ai.queue.busy

        # First attempt drops the connection, retry succeeds.
        before = fake.chat_count
        def respond(body, n):
            local = n - before
            return {"drop": True} if local == 1 else {"content": "after-drop"}
        fake.respond = respond
        res2 = await asyncio.wait_for(ai.chat(
            [{"role": "user", "content": "retry-drop"}], priority=2,
            request_id="retry-2", timeout=0.25), 5)
        assert res2["content"] == "after-drop" and res2["attempts"] == 2
        assert not ai.queue.busy

        # No retries left -> timeout error surfaces and queue is released.
        from server.ai.ollama import OllamaError
        fake.respond = lambda body, n: {"delay": 0.5, "content": "too late"}
        t0 = time.time()
        with pytest.raises(OllamaError) as exc:
            await asyncio.wait_for(ai.chat(
                [{"role": "user", "content": "timeout"}], priority=2,
                request_id="timeout-1", retries=0, timeout=0.15), 5)
        assert "время ожидания" in str(exc.value).lower()
        assert time.time() - t0 < 2.5
        assert not ai.queue.busy and ai.queue.waiting == 0

        # HTTP error from model startup is reported clearly and does not hang the queue.
        fake.respond = lambda body, n: {"status": 500, "content": "error starting llama-server"}
        with pytest.raises(OllamaError) as exc2:
            await ai.chat([{"role": "user", "content": "boom"}], priority=2, retries=0)
        assert "Ollama" in str(exc2.value)
        assert not ai.queue.busy

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# AI endpoints: parse/refine/advisor/diplomat fallbacks, queue/cancel, batch
# ---------------------------------------------------------------------------
def test_ai_parse_refine_broken_json_and_alias_paths(client, ai_env):
    fake = ai_env
    new_game(client, "DE")
    st = _state(client)
    reg = _first_region(st)

    # Broken JSON from the model -> rule parser fallback with notice.
    fake.respond = lambda body, n: {"content": "это не JSON и не приказ"}
    parsed_bad = client.post("/api/actions/parse", json={
        "text": "Постройте школу в " + reg["name"], "use_ai": True, "request_id": "parse-bad",
    }).json()
    assert parsed_bad["ok"] and parsed_bad["parser"] == "rules"
    assert parsed_bad["actions"][0]["action"] == "build"
    assert "по правилам игры" in (parsed_bad.get("notice") or "")

    # Broken JSON on refine -> rule refinement with notice, never mutates state.
    ref_bad = client.post("/api/actions/refine", json={
        "text": "постройте школу", "use_ai": True, "request_id": "refine-bad",
    }).json()
    assert ref_bad["ok"] and ref_bad["parser"] == "rules"
    assert "непригодную" in (ref_bad.get("notice") or "")
    assert ref_bad["text"].startswith("Постройте объект")
    assert _state(client)["buildings"] == st["buildings"]

    # Valid AI JSON with aliases, extra fields and priority is sanitised and preserved.
    ai_payload = {"actions": [
        {"action": "build", "type": "школа", "region_name": reg["name"], "count": 2,
         "priority": "high", "evil": "drop"},
        {"action": "budget", "field": "edu", "value": 0.5, "mode": "delta", "priority": "low"},
        {"action": "hack", "payload": "x"},
    ]}
    fake.respond = lambda body, n: {"content": json.dumps(ai_payload, ensure_ascii=False)}
    invalid = client.post("/api/actions/parse", json={"text":"Постройте школу", "use_ai":True}).json()
    assert invalid["parser"] == "rules" and len(invalid["actions"]) == 1
    ai_payload["actions"].pop()
    parsed = client.post("/api/actions/parse", json={
        "text": f"Постройте две школы в {reg['name']} и увеличьте образование",
        "use_ai": True, "request_id": "parse-ai",
    }).json()
    assert parsed["ok"] and parsed["parser"] == "ai"
    assert len(parsed["actions"]) == 2
    a0 = parsed["actions"][0]
    assert a0["action"] == "build" and a0["building_type"] == "school"
    assert a0["region"] == reg["id"] and a0["count"] == 2 and a0["priority"] == "high"
    assert "evil" not in a0 and "type" not in a0
    assert parsed["actions"][1]["priority"] == "low"
    assert parsed["preview"][0]["priority"] == "high"
    assert parsed["preview"][0]["order"] == 0
    assert parsed["preview"][1]["priority"] == "low"
    assert parsed["preview"][1]["order"] == 1

    # Valid AI refinement returns model text and parsed actions.
    fake.respond = lambda body, n: {"content": json.dumps(
        {"text": f"Постройте объект «Больница» в регионе «{reg['name']}»"}, ensure_ascii=False)}
    ref_ai = client.post("/api/actions/refine", json={
        "text": "построй больницу", "use_ai": True, "request_id": "refine-ai",
    }).json()
    assert ref_ai["ok"] and ref_ai["parser"] == "ai" and ref_ai["changed"] is True
    assert ref_ai["actions"] and ref_ai["actions"][0]["action"] == "build"

    # Fake server actually received the requests (proves fake path, not rules-only).
    assert fake.chat_count >= 4
    bodies = fake.bodies()
    assert all("messages" in b for b in bodies)


def test_ai_cancel_queue_status_and_refine_priority(client, ai_env):
    fake = ai_env
    new_game(client, "DE")
    reg = _first_region(_state(client))
    gate = threading.Event()
    started = threading.Event()

    def slow_json(body, n):
        started.set()
        gate.wait(5)
        return {"content": "Постройте школу"}

    fake.respond = slow_json

    # Invalid cancel payloads are rejected cleanly.
    assert client.post("/api/ai/cancel", json={"request_id": 123}).json()["ok"] is False
    miss = client.post("/api/ai/cancel", json={"request_id": "unknown"}).json()
    assert miss["ok"] and miss["found"] is False

    result: dict = {}

    def run_parse():
        result["parse"] = client.post("/api/actions/parse", json={
            "text": f"Постройте школу в {reg['name']}", "use_ai": True,
            "request_id": "cancel-api-1",
        }).json()

    th = threading.Thread(target=run_parse)
    th.start()
    assert started.wait(3)
    qinfo = _wait_until(lambda: (lambda q: q if q.get("busy") else None)(
        client.get("/api/ai/queue").json()), 3, what="busy queue status")
    assert qinfo["active"]["request_id"] == "cancel-api-1"
    assert qinfo["active"]["priority"] == 3
    assert qinfo["active"]["label"] == "Разбор приказа"
    assert qinfo["stats"]["requests"] >= 1
    st = client.get("/api/ai/status").json()
    assert st["ok"] is True and st["busy"] is True and "batch" in st
    ostatus = client.get("/api/ollama/status").json()
    assert ostatus["ok"] is True and ostatus["queue"]["busy"] is True and "batch" in ostatus

    cancel = client.post("/api/ai/cancel", json={"request_id": "cancel-api-1"}).json()
    assert cancel["ok"] and cancel["found"] is True and cancel["cancelled"] == 1
    th.join(timeout=6)
    assert not th.is_alive(), "parse request did not stop after cancel"
    res = result["parse"]
    assert res["ok"] is True and res["cancelled"] is True
    assert res["parser"] == "rules" and res["actions"][0]["action"] == "build"
    assert "отменена" in (res.get("notice") or "").lower()
    _wait_until(lambda: not client.get("/api/ai/queue").json()["busy"], 3, what="queue release")
    gate.set()

    # Refine uses priority 3 per the prompt priority table; cancel falls back to rules.
    gate.clear()
    started.clear()
    fake.respond = lambda body, n: (started.set(), gate.wait(5), {"content": "x"})[2]
    ref_out: dict = {}

    def run_refine():
        ref_out["refine"] = client.post("/api/actions/refine", json={
            "text": "постройте школу", "use_ai": True, "request_id": "cancel-refine-1",
        }).json()

    th2 = threading.Thread(target=run_refine)
    th2.start()
    assert started.wait(3)
    q2 = _wait_until(lambda: (lambda q: q if q.get("busy") else None)(
        client.get("/api/ai/queue").json()), 3, what="refine queue status")
    assert q2["active"]["request_id"] == "cancel-refine-1"
    assert q2["active"]["priority"] == 3
    assert "Улучшение" in q2["active"]["label"]
    c2 = client.post("/api/ai/cancel", json={"request_id": "cancel-refine-1"}).json()
    assert c2["found"] is True
    th2.join(timeout=6)
    assert not th2.is_alive()
    rr = ref_out["refine"]
    assert rr["ok"] and rr["cancelled"] is True and rr["parser"] == "rules"
    assert "отменена" in (rr.get("notice") or "").lower()
    assert rr["text"].startswith("Постройте объект")
    gate.set()
    _wait_until(lambda: not client.get("/api/ai/queue").json()["busy"], 3, what="queue release 2")


def test_advisor_and_diplomat_streaming_ai_and_cancel(client, ai_env):
    import server.ai.service as ai_service
    import server.main as main_mod
    fake = ai_env
    new_game(client, "DE")
    st = copy.deepcopy(main_mod.game.require_state())

    # Advisor streaming success: tokens are delivered and stored in isolated advisor.
    fake.respond = lambda body, n: {"stream_chunks": ["Совет: ", "берегите бюджет."], "chunk_delay": 0}
    # The endpoint returns a streaming NDJSON response; use the service directly for both paths.
    async def advisor_ok():
        events = []
        async for ev in ai_service.advisor_reply(
                main_mod.ai, st, "Что делать с бюджетом?", stream=True, request_id="adv-ok"):
            events.append(ev)
        return events

    events = asyncio.run(advisor_ok())
    assert any(e["type"] == "token" for e in events)
    assert events[-1]["type"] == "done" and events[-1]["text"] == "Совет: берегите бюджет."
    assert st["advisor"]["messages"][-1]["role"] == "assistant"

    # Advisor streaming cancel: no partial reply appended, cancellation recorded.
    fake.respond = lambda body, n: {
        "stream_chunks": [f"часть {i} " for i in range(30)], "chunk_delay": 0.05,
    }

    async def advisor_cancel():
        evs = []
        async for ev in ai_service.advisor_reply(
                main_mod.ai, st, "Долгий вопрос", stream=True, request_id="adv-cancel"):
            evs.append(ev)
            if ev["type"] == "token":
                main_mod.ai.cancel("adv-cancel")
        return evs

    evs = asyncio.run(advisor_cancel())
    assert any(e["type"] == "cancelled" for e in evs)
    last = st["advisor"]["messages"][-1]
    assert last["role"] == "assistant" and last["meta"].get("cancelled") is True
    assert not main_mod.ai.queue.busy

    # Diplomat reply with valid JSON via streaming endpoint.
    chat_res = client.post("/api/chats/create", json={"participants": ["FR"]}).json()
    assert chat_res["ok"]
    chat_id = chat_res["chat"]["id"]
    fake.respond = lambda body, n: {"stream_chunks": [
        '{"reply": "Франция готова к торговле.", ', '"relation_delta": 1.0, "memory_note": "контакт"}',
    ], "chunk_delay": 0}
    r = client.post(f"/api/chats/{chat_id}/reply", json={
        "responder": "FR", "stream": True, "request_id": "reply-stream-1",
    })
    assert r.status_code == 200
    lines = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert any(ev["type"] == "done" for ev in lines)
    done = next(ev for ev in lines if ev["type"] == "done")
    msg = done["message"]
    assert msg["role"] == "country" and "Франция готова" in msg["text"]
    assert msg["meta"].get("fallback") is False

    # Diplomat streaming cancel via service leaves the chat without a partial reply.
    chat2 = client.post("/api/chats/create", json={"participants": ["PL"]}).json()["chat"]
    st2 = copy.deepcopy(main_mod.game.require_state())
    before_msgs = next(c for c in st2["chats"] if c["id"] == chat2["id"])["messages"]
    before_count = len(copy.deepcopy(before_msgs))
    fake.respond = lambda body, n: {
        "stream_chunks": [f"кусок {i} " for i in range(30)], "chunk_delay": 0.05,
    }

    async def diplomat_cancel():
        evs = []
        async for ev in ai_service.diplomat_reply(
                main_mod.ai, st2, chat2["id"], "PL", stream=True, request_id="reply-cancel-1"):
            evs.append(ev)
            if ev["type"] == "progress":
                main_mod.ai.cancel("reply-cancel-1")
        return evs

    evs2 = asyncio.run(diplomat_cancel())
    assert any(e["type"] == "cancelled" for e in evs2)
    chat_after = next(c for c in st2["chats"] if c["id"] == chat2["id"])
    assert len(chat_after["messages"]) == before_count
    assert not main_mod.ai.queue.busy


def test_batch_memory_generation(client, ai_env):
    fake = ai_env
    new_game(client, "DE")
    gate = threading.Event()
    started = threading.Event()

    def respond(body, n):
        started.set()
        gate.wait(5)
        return {"content": json.dumps({
            "summary": f"Сводка памяти номер {n}: стабильность, торговля и дипломатия.",
            "key_points": ["Пункт один", "Пункт два"],
        }, ensure_ascii=False)}

    fake.respond = respond

    # Invalid batch parameters are rejected before touching the queue.
    assert client.post("/api/ai/batch", json={"ccs": []}).json()["ok"] is False
    assert client.post("/api/ai/batch", json={"ccs": ["ZZ"]}).json()["ok"] is False
    assert client.post("/api/ai/batch", json={"limit": 0}).json()["ok"] is False
    assert client.post("/api/ai/batch", json={"limit": "two"}).json()["ok"] is False
    assert client.post("/api/ai/batch/cancel", json={"job_id": "batch-999"}).json()["ok"] is False

    started_batch = client.post("/api/ai/batch", json={"limit": 2}).json()
    assert started_batch["ok"] is True
    job = started_batch["job"]
    job_id = job["id"]
    assert job["status"] == "running" and job["total"] == 2
    items = job["items"]
    assert len(items) == 2 and items[0] == "DE" and items[1] in _state(client)["countries"]
    # Only one background batch may run at a time.
    again = client.post("/api/ai/batch", json={"limit": 1}).json()
    assert again["ok"] is False and "уже" in again["error"].lower()

    assert started.wait(4)
    q = client.get("/api/ai/queue").json()
    assert q["ok"] and q["busy"] is True
    assert q["active"]["priority"] == 6
    assert q["active"]["label"].startswith("Память:")
    assert q["batch"]["active"] and q["batch"]["active"]["id"] == job_id
    st = client.get("/api/ai/batch/status").json()
    assert st["ok"] and st["active"]["id"] == job_id and st["active"]["done"] == 0
    assert st["active"]["current"] == items[0]

    gate.set()
    final = _wait_until(
        lambda: (lambda s: s if s.get("active") is None else None)(
            client.get("/api/ai/batch/status").json()),
        10, what="batch completion")
    finished = next(j for j in final["jobs"] if j["id"] == job_id)
    assert finished["status"] == "done" and finished["done"] == 2 and finished["failed"] == 0
    assert [r["cc"] for r in finished["results"]] == items
    assert all(r["status"] == "ok" for r in finished["results"])

    view = _state(client)
    mem = view["ai_memory"]
    assert set(items) <= set(mem)
    for cc in items:
        entry = mem[cc]
        assert entry["source"] == "background" and len(entry["summary"]) >= 8
        assert entry["key_points"] == ["Пункт один", "Пункт два"]
        assert entry["day"] == view["day"] and entry["model"] == "qwen3.5:latest"
    # Persisted raw state validates strictly and queue is free again.
    from server.validation import validate_state
    validate_state(_raw(client), repair=False)
    assert not client.get("/api/ai/queue").json()["busy"]


def test_batch_cancel_save_change_rollback_and_disabled(client, ai_env):
    import server.main as main_mod
    fake = ai_env

    # Disabled AI -> batch start refused.
    client.post("/api/ai/settings", json={"settings": {"ai_enabled": False}})
    disabled = client.post("/api/ai/batch", json={"limit": 1}).json()
    assert disabled["ok"] is False and "отключ" in disabled["error"].lower()
    client.post("/api/ai/settings", json={"settings": {"ai_enabled": True}})
    _reset_ai(main_mod.ai)

    new_game(client, "DE")
    gate = threading.Event()
    started = threading.Event()

    def respond(body, n):
        started.set()
        gate.wait(5)
        return {"content": json.dumps({
            "summary": "Эта сводка не должна сохраниться после отмены или смены игры.",
            "key_points": [],
        }, ensure_ascii=False)}

    fake.respond = respond

    # Cancel by job_id while the first country is being generated.
    r = client.post("/api/ai/batch", json={"ccs": ["DE", "FR", "PL"]}).json()
    assert r["ok"] and r["job"]["total"] == 3 and r["job"]["items"] == ["DE", "FR", "PL"]
    job_id = r["job"]["id"]
    assert started.wait(4)
    c = client.post("/api/ai/batch/cancel", json={"job_id": job_id}).json()
    assert c["ok"] and c["cancelled"] is True and c["job"]["id"] == job_id
    final = _wait_until(
        lambda: (lambda s: s if s.get("active") is None else None)(
            client.get("/api/ai/batch/status").json()),
        8, what="batch cancellation")
    cancelled_job = next(j for j in final["jobs"] if j["id"] == job_id)
    assert cancelled_job["status"] == "cancelled"
    assert cancelled_job["done"] == 0
    assert cancelled_job["results"][0]["status"] == "cancelled"
    assert _state(client)["ai_memory"] == {}
    gate.set()
    # Cancel with no active job is a clean no-op.
    noop = client.post("/api/ai/batch/cancel", json={}).json()
    assert noop["ok"] and noop["cancelled"] is False

    # Starting a batch then switching/creating a game cancels it and discards results.
    gate.clear()
    started.clear()
    fake.respond = respond
    r2 = client.post("/api/ai/batch", json={"ccs": ["DE", "FR"]}).json()
    assert r2["ok"] and r2["job"]["id"] != job_id
    assert started.wait(4)
    # Waiting status is exposed through /api/ai/queue and /api/ai/batch/status.
    q = client.get("/api/ai/queue").json()
    assert q["busy"] and q["batch"]["active"]["done"] == 0
    switched = client.post("/api/game/new", json={"player": "DE", "scenario": "world2026"}).json()
    assert switched["ok"] is True
    final2 = _wait_until(
        lambda: (lambda s: s if s.get("active") is None else None)(
            client.get("/api/ai/batch/status").json()),
        8, what="batch stopped on game switch")
    stopped = next(j for j in final2["jobs"] if j["id"] == r2["job"]["id"])
    assert stopped["status"] == "cancelled"
    assert any("Игра изменена" in e for e in stopped["errors"])
    assert _state(client)["ai_memory"] == {}
    gate.set()

    # Batch data lives in GameState snapshot: rollback removes it.
    gate.clear()
    started.clear()
    fake.respond = lambda body, n: (
        started.set(), gate.wait(5),
        {"content": json.dumps({"summary": "Сводка для отката", "key_points": ["a"]},
                               ensure_ascii=False)})[2]
    base_view = _state(client)
    snap_res = client.post("/api/game/snapshot", json={"label": "до памяти"}).json()
    assert snap_res["ok"] is True
    snap = next(s for s in client.get("/api/game/snapshots").json()["snapshots"]
                if s.get("label") == "до памяти")
    r3 = client.post("/api/ai/batch", json={"ccs": ["DE"]}).json()
    assert r3["ok"] and r3["job"]["total"] == 1
    assert started.wait(4)
    gate.set()
    _wait_until(lambda: (lambda s: s.get("active") is None)(
        client.get("/api/ai/batch/status").json()), 8, what="single memory batch")
    assert "DE" in _state(client)["ai_memory"]
    rb = client.post("/api/game/rollback", json={"snapshot_id": snap["id"]}).json()
    assert rb["ok"] is True
    assert rb["state"]["ai_memory"] == base_view["ai_memory"] == {}
    assert rb["state"]["save_id"] == base_view["save_id"]


def test_refine_order_priority_in_service_contract(client, ai_env):
    """Direct contract check that refine_order uses priority 3 and returns rules fallback."""
    import copy as _copy
    import server.ai.service as ai_service
    import server.main as main_mod

    new_game(client, "DE")
    st = _copy.deepcopy(main_mod.game.require_state())
    fake = ai_env
    fake.respond = lambda body, n: {"content": '{"text": "Постройте школу в Баварии"}'}

    async def run():
        return await ai_service.refine_order(main_mod.ai, st, "построй школу в баварии",
                                             use_ai=True, request_id="svc-refine-1")

    out = asyncio.run(run())
    assert out["parser"] == "ai" and out["changed"] is True
    assert out["text"] == "Постройте школу в Баварии"
    assert out["actions"] and out["actions"][0]["action"] == "build"
    assert st["buildings"] == main_mod.game.require_state()["buildings"]


def test_truncated_diplomacy_json_keeps_the_model_reply(client, ai_env):
    """A reply cut off mid-JSON must not be thrown away by the 10s fast path."""
    import server.ai.service as ai_service
    import server.main as main_mod

    new_game(client, "DE")
    chat = client.post("/api/chats/create", json={"participants": ["FR"]}).json()["chat"]
    st = copy.deepcopy(main_mod.game.require_state())
    truncated = '{"reply": "Франция, мы готовы обсудить поставки, но наш приоритет — стабильные цены", "relation_delta": 1, "memory_note": "диалог", "proposal":'
    ai_env.respond = lambda body, n: {"content": truncated}

    async def run():
        events = []
        async for ev in ai_service.diplomat_reply(main_mod.ai, st, chat["id"], "FR", stream=False):
            events.append(ev)
        return events

    done = next(e for e in asyncio.run(run()) if e["type"] == "done")["message"]
    assert done["meta"]["fallback"] is False
    assert "Франция" in done["text"]
    assert "стабильные цены" in done["text"]


def test_chat_reply_uses_quick_token_budget(client, ai_env):
    """Interactive replies get enough tokens for a complete JSON object."""
    import server.main as main_mod

    main_mod.ai.update_settings({"num_predict": 120})
    new_game(client, "DE")
    chat = client.post("/api/chats/create", json={"participants": ["FR"]}).json()["chat"]
    client.post(f"/api/chats/{chat['id']}/message", json={"text": "Привет"})
    ai_env.respond = lambda body, n: {
        "content": '{"reply": "Привет! Что обсудим?", "relation_delta": 0, "proposal": null}'}
    r = client.post(f"/api/chats/{chat['id']}/reply",
                    json={"responder": "FR", "stream": False, "request_id": "quick-budget"})
    assert r.status_code == 200, r.text[:300]
    bodies = ai_env.bodies()
    assert bodies, "model was not called"
    assert bodies[-1]["options"]["num_predict"] >= 200


def test_country_messages_are_grounded_in_the_responder(client, ai_env):
    """Prompts and fallbacks must speak from the responding country's position."""
    import server.ai.prompts as prompts
    import server.ai.service as ai_service
    import server.main as main_mod

    new_game(client, "DE")
    st = copy.deepcopy(main_mod.game.require_state())
    cs = st["countries"]["FR"]
    chat = {
        "id": "country-test",
        "participants": ["DE", "FR"],
        "messages": [{"role": "player", "sender": "DE", "text": "Предлагаем поставки газа"}],
    }

    prompt = "\n".join(m["content"] for m in prompts.diplomat_messages(st, chat, "FR"))
    assert "Франция" in prompt
    assert str(cs.get("government") or "") in prompt
    assert "национальные приоритеты" in prompt
    assert "поставки газа" in prompt

    fallback = ai_service.fallback_diplomat_reply(st, chat, "FR")
    assert "Франция" in fallback["reply"]
    assert fallback["fallback"] is True
    assert fallback["proposal"] is None


def test_diplomat_reply_uses_fast_fallback_within_budget(client, ai_env, monkeypatch):
    import server.ai.service as ai_service

    monkeypatch.setattr(ai_service, "MESSAGE_BUDGET_SECONDS", 0.4)
    new_game(client, "DE")
    chat = client.post("/api/chats/create", json={"participants": ["FR"]}).json()["chat"]
    ai_env.respond = lambda body, n: {"delay": 2.0, "content": '{"reply": "слишком поздно"}'}

    started = time.time()
    response = client.post(
        f"/api/chats/{chat['id']}/reply",
        json={"responder": "FR", "stream": False, "request_id": "slow-country-reply"},
    )
    elapsed = time.time() - started
    assert response.status_code == 200, response.text[:300]
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    done = next(ev for ev in events if ev["type"] == "done")
    message = done["message"]
    assert message["meta"]["fallback"] is True
    assert message["meta"]["timeout"] is True
    assert "Франция" in message["text"]
    assert elapsed < 3.0, elapsed
    assert not client.get("/api/ai/queue").json()["busy"]


def test_advisor_reply_falls_back_within_budget(client, ai_env, monkeypatch):
    import server.ai.service as ai_service

    monkeypatch.setattr(ai_service, "ADVISOR_BUDGET_SECONDS", 0.4)
    new_game(client, "DE")
    ai_env.respond = lambda body, n: {"delay": 2.0, "content": "длинный совет"}

    started = time.time()
    response = client.post("/api/advisor/ask", json={"question": "Что делать с бюджетом?", "stream": False})
    elapsed = time.time() - started
    assert response.status_code == 200, response.text[:300]
    done = json.loads(response.text.strip().splitlines()[-1])
    assert done["type"] == "done"
    assert done["meta"]["fallback"] is True
    assert done["meta"]["timeout"] is True
    assert elapsed < 3.0, elapsed


def test_unsupported_idea_gets_a_bounded_event(client, ai_env):
    new_game(client, "DE")
    text = "Объявить год настольных игр"
    ai_env.respond = lambda body, n: {"content": '[{"action":"none","reason":"не удалось разобрать приказ"}]'}
    result = client.post('/api/actions/parse', json={"text": text, "use_ai": True}).json()
    assert result["actions"][0]["action"] == "initiative"
    assert result["preview"][0]["status"] == "ok" and "не удалось" not in str(result).lower()
    ai_env.respond = lambda body, n: {"content": json.dumps([{
        "action": "initiative", "category": "Общество", "topic": "Чужая тема",
        "pilot": "Открыть клуб при библиотеке", "dilemma": "Кто оплатит помещение?",
        "cash": 10**12, "effects": {"support": 100},
    }], ensure_ascii=False)}
    result = client.post('/api/actions/parse', json={"text": text, "use_ai": True}).json()
    action = result["actions"][0]
    assert result["parser"] == "ai" and action["topic"] == text
    assert "cash" not in action and "effects" not in action
    assert "библиотеке" in action["pilot"]
