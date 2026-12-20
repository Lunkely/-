from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Any

from .config import DB_PATH

SCHEMA_VERSION = 2

# Columns that may be missing in databases created by earlier builds.
_MIGRATION_COLUMNS: dict[str, dict[str, str]] = {
    "saves": {
        "scenario": "TEXT", "country": "TEXT", "day": "INTEGER DEFAULT 0", "date": "TEXT",
        "created_at": "REAL", "updated_at": "REAL",
    },
    "snapshots": {"day": "INTEGER", "date": "TEXT", "label": "TEXT", "created_at": "REAL"},
    "client_saves": {"name": "TEXT", "created_at": "REAL", "updated_at": "REAL",
                     "country": "TEXT", "day": "INTEGER", "preview": "TEXT", "state_json": "TEXT"},
}


class Storage:
    """SQLite-backed storage for saves, settings and service state."""

    def __init__(self, path: str | Path | None = None):
        self.path = str(path or DB_PATH)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS saves (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    scenario TEXT,
                    country TEXT,
                    day INTEGER DEFAULT 0,
                    date TEXT,
                    created_at REAL,
                    updated_at REAL,
                    state TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS service_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY,
                    save_id TEXT NOT NULL,
                    day INTEGER,
                    date TEXT,
                    label TEXT,
                    created_at REAL,
                    state BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_snapshots_save ON snapshots(save_id, created_at);
                CREATE TABLE IF NOT EXISTS client_saves (
                    id TEXT PRIMARY KEY,
                    name TEXT,
                    created_at REAL,
                    updated_at REAL,
                    country TEXT,
                    day INTEGER,
                    preview TEXT,
                    state_json TEXT
                );
                CREATE TABLE IF NOT EXISTS chat_store (
                    id TEXT PRIMARY KEY,
                    save_id TEXT,
                    room TEXT,
                    role TEXT,
                    country TEXT,
                    text TEXT,
                    ts REAL
                );
                CREATE TABLE IF NOT EXISTS memory_store (
                    id TEXT PRIMARY KEY,
                    save_id TEXT,
                    country TEXT,
                    kind TEXT,
                    content TEXT,
                    ts REAL
                );
                """
            )
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """Apply small in-place schema migrations before the app starts serving."""
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0] or 0)
        if version >= SCHEMA_VERSION:
            return
        for table, columns in _MIGRATION_COLUMNS.items():
            existing = {row[1] for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for column, decl in columns.items():
                if column not in existing:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        self._conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")

    # ---- service state -------------------------------------------------
    def get_kv(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM service_state WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def set_kv(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO service_state(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            self._conn.commit()

    # ---- settings ------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            self._conn.commit()

    # ---- saves ---------------------------------------------------------
    def save_game(self, save_id: str, name: str, state: dict, make_current: bool = True,
                  snapshot_label: str | None = None) -> dict:
        """Atomically persist a save (and optional snapshot/current pointer).

        All SQLite writes for one save happen in a single transaction and under
        the storage lock, so a crash or concurrent request cannot leave a
        half-written save or a stale ``current_save`` pointer.
        """
        if not isinstance(state, dict):
            raise ValueError("Состояние игры должно быть JSON-объектом")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Название сохранения не должно быть пустым")
        try:
            payload = json.dumps(state, ensure_ascii=False, allow_nan=False)
            current_payload = json.dumps(save_id, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Состояние игры не сериализуется в JSON: {exc}") from exc
        now = time.time()
        with self._lock:
            try:
                row = self._conn.execute("SELECT created_at FROM saves WHERE id=?", (save_id,)).fetchone()
                created = row["created_at"] if row and row["created_at"] else now
                self._conn.execute(
                    """
                    INSERT INTO saves(id,name,scenario,country,day,date,created_at,updated_at,state)
                    VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name, scenario=excluded.scenario, country=excluded.country,
                        day=excluded.day, date=excluded.date, updated_at=excluded.updated_at,
                        state=excluded.state
                    """,
                    (
                        save_id,
                        name.strip(),
                        state.get("scenario"),
                        state.get("player"),
                        int(state.get("day", 0) or 0),
                        state.get("date"),
                        created,
                        now,
                        payload,
                    ),
                )
                if snapshot_label:
                    self._store_snapshot_locked(save_id, state, snapshot_label)
                if make_current:
                    self._conn.execute(
                        "INSERT INTO service_state(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("current_save", current_payload),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            row = self._conn.execute(
                "SELECT id,name,scenario,country,day,date,created_at,updated_at FROM saves WHERE id=?",
                (save_id,),
            ).fetchone()
        return dict(row) if row else None

    def save_meta(self, save_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id,name,scenario,country,day,date,created_at,updated_at FROM saves WHERE id=?",
                (save_id,),
            ).fetchone()
        return dict(row) if row else None

    def load_game(self, save_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT state FROM saves WHERE id=?", (save_id,)).fetchone()
        if not row:
            return None
        try:
            state = json.loads(row["state"])
        except Exception as exc:
            raise ValueError("Файл сохранения повреждён: не удалось прочитать JSON") from exc
        if not isinstance(state, dict):
            raise ValueError("Файл сохранения повреждён: ожидается JSON-объект")
        return state

    def list_saves(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,name,scenario,country,day,date,created_at,updated_at FROM saves "
                "ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_save(self, save_id: str) -> bool:
        with self._lock:
            try:
                cur = self._conn.execute("DELETE FROM saves WHERE id=?", (save_id,))
                self._conn.execute("DELETE FROM snapshots WHERE save_id=?", (save_id,))
                self._conn.execute("DELETE FROM chat_store WHERE save_id=?", (save_id,))
                self._conn.execute("DELETE FROM memory_store WHERE save_id=?", (save_id,))
                row = self._conn.execute("SELECT value FROM service_state WHERE key=?", ("current_save",)).fetchone()
                if row and row["value"] == json.dumps(save_id, ensure_ascii=False):
                    self._conn.execute("DELETE FROM service_state WHERE key=?", ("current_save",))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return cur.rowcount > 0

    def copy_save(self, save_id: str, new_name: str) -> dict | None:
        state = self.load_game(save_id)
        if state is None:
            return None
        new_id = f"save-{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
        return self.save_game(new_id, new_name, state, make_current=False)

    def current_save_id(self) -> str | None:
        return self.get_kv("current_save")

    # ---- snapshots (rollback / branches) --------------------------------
    def _store_snapshot_locked(self, save_id: str, state: dict, label: str | None = None,
                               max_keep: int = 24) -> str:
        sid = f"snap-{uuid.uuid4().hex[:12]}"
        raw = zlib.compress(json.dumps(state, ensure_ascii=False, allow_nan=False).encode("utf-8"), 1)
        self._conn.execute(
            "INSERT INTO snapshots(id,save_id,day,date,label,created_at,state) VALUES(?,?,?,?,?,?,?)",
            (sid, save_id, int(state.get("day", 0) or 0), state.get("date"), label or "Автосохранение", time.time(), raw),
        )
        rows = self._conn.execute(
            "SELECT id FROM snapshots WHERE save_id=? AND id!=? ORDER BY created_at DESC LIMIT -1 OFFSET ?",
            (save_id, state.get("turn_undo") or "", int(max_keep) - int(bool(state.get("turn_undo")))),
        ).fetchall()
        for r in rows:
            self._conn.execute("DELETE FROM snapshots WHERE id=?", (r["id"],))
        return sid

    def add_snapshot(self, save_id: str, state: dict, label: str | None = None, max_keep: int = 24) -> str:
        with self._lock:
            try:
                sid = self._store_snapshot_locked(save_id, state, label, max_keep)
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return sid

    def list_snapshots(self, save_id: str, limit: int = 30) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,save_id,day,date,label,created_at FROM snapshots WHERE save_id=? "
                "ORDER BY created_at DESC LIMIT ?",
                (save_id, max(1, min(100, int(limit)))),
            ).fetchall()
        return [dict(r) for r in rows]

    def snapshot_meta(self, snapshot_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id,save_id,day,date,label,created_at FROM snapshots WHERE id=?",
                (snapshot_id,),
            ).fetchone()
        return dict(row) if row else None

    def load_snapshot(self, snapshot_id: str, save_id: str | None = None) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT save_id,state FROM snapshots WHERE id=?", (snapshot_id,)
            ).fetchone()
        if not row:
            return None
        if save_id is not None and row["save_id"] != save_id:
            raise ValueError("Снимок не принадлежит текущему сохранению")
        try:
            state = json.loads(zlib.decompress(row["state"]).decode("utf-8"))
        except Exception as exc:
            raise ValueError("Снимок повреждён: не удалось распаковать данные") from exc
        if not isinstance(state, dict):
            raise ValueError("Снимок повреждён: ожидается JSON-объект")
        return state

    # ---- compatibility storage (legacy client frontend v1 modules) -------
    def client_list_saves(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,name,created_at,updated_at,country,day,preview FROM client_saves ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def client_save(self, sid: str, name: str, state: Any, preview: str = "", created_at: float | None = None) -> None:
        now = time.time()
        country = state.get("playerCountry") if isinstance(state, dict) else None
        day = int(state.get("day", 0)) if isinstance(state, dict) and str(state.get("day", "")).lstrip("-").isdigit() else 0
        with self._lock:
            self._conn.execute(
                "INSERT INTO client_saves(id,name,created_at,updated_at,country,day,preview,state_json) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name,updated_at=excluded.updated_at,country=excluded.country,"
                "day=excluded.day,preview=excluded.preview,state_json=excluded.state_json",
                (sid, name, created_at or now, now, country, day, preview, json.dumps(state, ensure_ascii=False)),
            )
            self._conn.commit()

    def client_get_save(self, sid: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM client_saves WHERE id=?", (sid,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["state"] = json.loads(d.pop("state_json") or "{}")
        except Exception:
            d["state"] = {}
        return d

    def client_delete_save(self, sid: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM client_saves WHERE id=?", (sid,))
            self._conn.execute("DELETE FROM chat_store WHERE save_id=?", (sid,))
            self._conn.execute("DELETE FROM memory_store WHERE save_id=?", (sid,))
            self._conn.commit()

    def client_add_message(self, payload: dict) -> str:
        import uuid as _u
        mid = str(payload.get("id") or _u.uuid4())
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO chat_store(id,save_id,room,role,country,text,ts) VALUES(?,?,?,?,?,?,?)",
                (mid, payload.get("save_id", ""), payload.get("room", ""), payload.get("role", "user"),
                 payload.get("country", ""), payload.get("text", ""), payload.get("ts", time.time())),
            )
            self._conn.commit()
        return mid

    def client_get_messages(self, save_id: str, room: str = "") -> list[dict]:
        with self._lock:
            if room:
                rows = self._conn.execute("SELECT * FROM chat_store WHERE save_id=? AND room=? ORDER BY ts ASC LIMIT 600", (save_id, room)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM chat_store WHERE save_id=? ORDER BY ts ASC LIMIT 600", (save_id,)).fetchall()
        return [dict(r) for r in rows]

    def client_add_memory(self, save_id: str, country: str, kind: str, content: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO memory_store(id,save_id,country,kind,content,ts) VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), save_id, country, kind, content, time.time()),
            )
            self._conn.commit()

    def client_get_memory(self, save_id: str, country: str, limit: int = 30) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT kind,content,ts FROM memory_store WHERE save_id=? AND country=? ORDER BY ts DESC LIMIT ?",
                (save_id, country, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
