"""Game manager: current state, persistence, checkpoints, rollback and branches."""
from __future__ import annotations

import copy
import logging
import math
import re
import threading
import time
import uuid
from typing import Any

from .config import DIFFICULTY, MAX_ADVANCE_DAYS
from .lifecycle import add_journal, date_str
from .simulation import advance as sim_advance
from .storage import Storage
from .validation import ensure_compatible_snapshot, validate_state
from .world import WorldData, build_new_state
from . import scenarios as scenario_system, production

VALID_SCENARIOS = ("world2026", "world2024", "world2027")
_PLAYER_RE = re.compile(r"^[A-Z]{2,6}$")
_MAX_NAME = 160
_log = logging.getLogger("meridian.game")


def fuzzy_number(value: Any) -> float | None:
    """Parse a legacy numeric value (spaces/commas allowed), rejecting garbage/NaN."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        x = float(value)
        return x if math.isfinite(x) else None
    if not isinstance(value, str):
        return None
    raw = value.replace("\u00a0", "").replace("\u202f", "").strip().replace(" ", "")
    if not raw:
        return None
    if "," in raw and "." in raw:
        raw = raw.replace(",", "")
    else:
        raw = raw.replace(",", ".")
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", raw):
        return None
    try:
        x = float(raw)
    except Exception:
        return None
    return x if math.isfinite(x) else None


def _clean_name(name: Any, *, context: str = "название", required: bool = False) -> str | None:
    if name is None:
        if required:
            raise ValueError(f"{context}: укажите непустую строку")
        return None
    if not isinstance(name, str):
        raise ValueError(f"{context}: ожидается строка")
    value = name.strip()
    if not value:
        if required:
            raise ValueError(f"{context}: строка не должна быть пустой")
        return None
    if len(value) > _MAX_NAME:
        raise ValueError(f"{context}: не длиннее {_MAX_NAME} символов")
    return value


def _clean_rules(rules: Any) -> dict[str, Any] | None:
    if rules is None:
        return None
    if not isinstance(rules, dict):
        raise ValueError("rules: ожидается объект правил мира")
    out: dict[str, Any] = {}
    for key, value in rules.items():
        if key not in scenario_system.ALLOWED_RULES:
            raise ValueError(f"rules.{key}: неизвестное правило")
        typ, lo, hi = scenario_system.ALLOWED_RULES[key]
        if typ is bool:
            if not isinstance(value, bool):
                raise ValueError(f"rules.{key}: ожидается true или false")
            out[key] = value
            continue
        if isinstance(value, bool):
            raise ValueError(f"rules.{key}: ожидается число от {lo} до {hi}")
        try:
            num = float(value)
        except Exception as exc:
            raise ValueError(f"rules.{key}: ожидается число от {lo} до {hi}") from exc
        if not math.isfinite(num) or num < lo or num > hi:
            raise ValueError(f"rules.{key}: число от {lo} до {hi}")
        out[key] = num
    return out


class GameManager:
    def __init__(self, storage: Storage, world: WorldData):
        self.storage = storage
        self.world = world
        self.lock = threading.RLock()
        self._state: dict | None = None
        self.revision = uuid.uuid4().hex
        self._save_id: str | None = None
        self._dirty = False
        self._load_error: str | None = None
        self._cancel_event = threading.Event()

    # -- lifecycle --------------------------------------------------------
    @property
    def save_id(self) -> str | None:
        return self._save_id

    def state(self) -> dict | None:
        with self.lock:
            if self._state is None:
                sid = self.storage.current_save_id()
                if sid:
                    try:
                        st = self.storage.load_game(sid)
                        if st is not None:
                            self.revision = uuid.uuid4().hex
                            self._state = validate_state(st, repair=True, context="загрузка сохранения")
                            self._save_id = sid
                            self._load_error = None
                    except Exception as exc:
                        self._load_error = str(exc)
                        _log.error("Не удалось загрузить активное сохранение %s: %s", sid, exc)
            return self._state

    def require_state(self) -> dict:
        st = self.state()
        if st is None:
            if self._load_error:
                raise ValueError(f"Не удалось загрузить сохранение: {self._load_error}")
            raise ValueError("Нет активной игры. Создайте новую игру или загрузите сохранение.")
        return st

    @staticmethod
    def _new_save_id() -> str:
        return f"save-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"

    def new_game(self, player: str, scenario: str = "world2026", difficulty: str = "normal",
                 name: str | None = None, rules: dict | None = None, settings: dict | None = None) -> dict:
        with self.lock:
            cc = str(player if player is not None else "").strip().upper()
            if not _PLAYER_RE.match(cc):
                raise ValueError("player: код страны игрока — 2–6 латинских букв")
            scenario = str(scenario if scenario is not None else "world2026").strip().lower()
            if not scenario_system.SLUG_RE.match(scenario):
                raise ValueError("scenario: некорректный идентификатор сценария")
            if difficulty not in DIFFICULTY:
                raise ValueError("difficulty: допустимые значения — " + ", ".join(DIFFICULTY))
            clean_name = _clean_name(name, context="name")
            clean_rules = _clean_rules(rules)
            if settings is not None and not isinstance(settings, dict):
                raise ValueError("settings: ожидается объект настроек")
            custom = None
            if scenario not in VALID_SCENARIOS:
                custom = scenario_system.get_custom(self.storage, scenario)
                if custom is None:
                    raise ValueError(f"Сценарий не найден: {scenario}")
            custom_ccs = set((custom.get("countries") or {}).keys()) if custom else set()
            if cc not in self.world.countries and cc not in custom_ccs:
                raise ValueError(f"Неизвестная страна: {player}")
            if custom is not None:
                st = scenario_system.build_state_from_scenario(
                    self.world, custom, cc, difficulty, copy.deepcopy(settings or {}), rules=clean_rules)
            else:
                st = build_new_state(self.world, cc, scenario, difficulty, copy.deepcopy(settings or {}))
                if clean_rules:
                    for key, value in clean_rules.items():
                        if key in st["rules"]:
                            st["rules"][key] = value
            production.initialize_country_reserves(st)
            sid = self._new_save_id()
            p = st["countries"][cc]
            save_name = clean_name or f"{p['name']} · {st['date']}"
            self.storage.save_game(sid, save_name, st, make_current=True, snapshot_label="Старт сценария")
            self.revision = uuid.uuid4().hex
            self._state = st
            self._save_id = sid
            self._dirty = False
            self._load_error = None
            return self.meta(sid)

    def meta(self, sid: str | None = None) -> dict | None:
        sid = sid or self._save_id
        if not sid:
            return None
        m = self.storage.save_meta(sid)
        if m and self._save_id == sid and self._state is not None:
            m["player"] = self._state.get("player")
            m["player_name"] = self._state["countries"][self._state["player"]]["name"]
        return m

    def list_saves(self) -> list[dict]:
        out = []
        for s in self.storage.list_saves():
            st = None
            # do not load full state for huge lists; meta fields suffice, enrich with cached state for current
            s["current"] = (s["id"] == self._save_id)
            if s["id"] == self._save_id and self._state is not None:
                st = self._state
            if st:
                s["player_name"] = st["countries"][st["player"]]["name"]
                s["population"] = round(st["countries"][st["player"]]["population"])
                s["gdp_usd"] = round(st["countries"][st["player"]]["gdp_usd"], 1)
            out.append(s)
        return out

    def load(self, sid: str) -> dict:
        with self.lock:
            sid = str(sid or "").strip()
            if not sid:
                raise ValueError("Не указан идентификатор сохранения")
            st = self.storage.load_game(sid)
            if st is None:
                raise ValueError("Сохранение не найдено")
            st = validate_state(st, repair=True, context="загрузка сохранения")
            self.revision = uuid.uuid4().hex
            self._state = st
            self._save_id = sid
            self._dirty = False
            self._load_error = None
            self.storage.set_kv("current_save", sid)
            return st

    def delete(self, sid: str) -> None:
        with self.lock:
            sid = str(sid or "").strip()
            if not sid:
                raise ValueError("Не указан идентификатор сохранения")
            self.storage.delete_save(sid)
            if sid == self._save_id:
                self.revision = uuid.uuid4().hex
                self._state = None
                self._save_id = None
                self._load_error = None

    def save(self, name: str | None = None, checkpoint: bool = False, label: str | None = None) -> dict:
        with self.lock:
            st = self.require_state()
            clean_name = _clean_name(name, context="name")
            if not self._save_id:
                self._save_id = self._new_save_id()
            cur = self.storage.save_meta(self._save_id)
            nm = clean_name or (cur["name"] if cur else f"{st['countries'][st['player']]['name']} · {st['date']}")
            snapshot = (label or f"Ход до {st['date']}") if checkpoint else None
            meta = self.storage.save_game(self._save_id, nm, st, make_current=True, snapshot_label=snapshot)
            self._dirty = False
            return meta

    def rename(self, name: str) -> dict:
        with self.lock:
            clean = _clean_name(name, context="name", required=True)
            self.require_state()
            return self.save(name=clean)

    def commit(self, checkpoint: bool = False, label: str | None = None) -> None:
        if self._save_id and self._state is not None:
            self.save(checkpoint=checkpoint, label=label)

    def save_as(self, name: str) -> dict:
        """Create a new independent save copy of the current state."""
        with self.lock:
            clean = _clean_name(name, context="Название нового сохранения", required=True)
            st = copy.deepcopy(self.require_state())
            sid = self._new_save_id()
            self.storage.save_game(sid, clean, st, make_current=True, snapshot_label="Ответвление")
            self.revision = uuid.uuid4().hex
            self._state = st
            self._save_id = sid
            self._dirty = False
            self._load_error = None
            return self.meta(sid)

    # -- time -------------------------------------------------------------
    def advance(self, days: int = 1, stop: list[str] | None = None, target_date: str | None = None,
                stop_event_importance: int = 4, operation_id=None, revision=None, save_id=None) -> dict:
        with self.lock:
            if isinstance(days, bool) or not isinstance(days, int):
                raise ValueError("days: ожидается целое число дней")
            if days <= 0 or days > MAX_ADVANCE_DAYS:
                raise ValueError(f"days: число дней должно быть от 1 до {MAX_ADVANCE_DAYS}")
            st = self.require_state()
            if operation_id and operation_id in st.get("turn_ids", []):
                raise ValueError("Этот ход уже проведён")
            if (revision and revision != self.revision) or (save_id and save_id != self.save_id):
                raise ValueError("Кампания изменилась. Обновите игру")
            self._cancel_event.clear()  # Keep cancellation requests made during snapshot compression.
            # Checkpoint before advancing so the player can undo any jump (even within the same day).
            undo_id = None
            if self._save_id:
                undo_id = self.storage.add_snapshot(self._save_id, st, f"Перед ходом · {st['date']}")
            backup = copy.deepcopy(st)
            try:
                summary = sim_advance(st, days=days, stop=stop, target_date=target_date,
                                      stop_event_importance=stop_event_importance, cancel_event=self._cancel_event,
                                      world=self.world)
            except Exception:
                # Keep the in-memory state consistent with the last saved state if
                # an unexpected simulation error interrupts the jump.
                st.clear()
                st.update(backup)
                raise
            if operation_id:
                st["turn_ids"] = (st.get("turn_ids", []) + [operation_id])[-512:]
            self.revision = uuid.uuid4().hex
            st["summary"] = {
                key: summary.get(key) for key in (
                    "plan_results", "days", "from_day", "to_day", "from_date", "to_date", "from_label", "to_label",
                    "stop_reason", "stop_detail", "delta", "snapshot", "stats", "operations",
                )
            }
            if summary["days"] and undo_id:
                st["turn_undo"] = undo_id
            st["summary"]["projects"] = list(summary.get("projects") or [])[-100:]
            st["summary"]["events"] = list(summary.get("events") or [])[:30]
            st["summary"]["new_news"] = list(summary.get("new_news") or [])[:80]
            st["summary"]["new_journal"] = list(summary.get("new_journal") or [])[:80]
            if self._save_id:
                meta = self.save(checkpoint=True, label=f"Ход {summary['days']} дн. · {st['date']}")
                summary["save"] = meta
                summary["snapshots"] = self.storage.list_snapshots(self._save_id, limit=12)
            return summary

    def cancel_advance(self) -> None:
        self._cancel_event.set()

    def snapshots(self, limit: int = 20) -> list[dict]:
        if not self._save_id:
            return []
        return self.storage.list_snapshots(self._save_id, limit=limit)

    def _snapshot_for_rollback(self, snapshot_id: str | None, steps: int | None) -> dict:
        if not self._save_id:
            raise ValueError("Нет активного сохранения")
        if snapshot_id is not None:
            if not isinstance(snapshot_id, str) or not snapshot_id.strip():
                raise ValueError("snapshot_id: ожидается идентификатор снимка")
            meta = self.storage.snapshot_meta(snapshot_id.strip())
            if not meta or meta.get("save_id") != self._save_id:
                raise ValueError("Точка отката не найдена в текущем сохранении")
            return meta
        snaps = self.storage.list_snapshots(self._save_id, limit=30)
        if steps is None:
            raise ValueError("Укажите снимок или число шагов отката")
        if isinstance(steps, bool) or not isinstance(steps, int) or steps < 1 or steps >= len(snaps):
            raise ValueError("Некорректное число шагов отката")
        return snaps[steps]

    def rollback(self, snapshot_id: str | None = None, steps: int | None = None, *, last_turn=False) -> dict:
        with self.lock:
            cur = self.require_state()
            if not self._save_id:
                raise ValueError("Нет сохранения")
            if last_turn:
                snapshot_id = cur.get("turn_undo")
                if not snapshot_id:
                    raise ValueError("Нет хода для отмены")
            target = self._snapshot_for_rollback(snapshot_id, steps)
            loaded = self.storage.load_snapshot(target["id"], save_id=self._save_id)
            if loaded is None:
                raise ValueError("Снимок не найден")
            st = ensure_compatible_snapshot(loaded, cur, context="снимок")
            st.pop("turn_undo", None)
            add_journal(st, f"Откат к {target.get('date')} ({target.get('label')})", kind="time")
            save_name = (self.storage.save_meta(self._save_id) or {}).get("name") or "Игра"
            self.storage.save_game(self._save_id, save_name, st, make_current=True)
            self.revision = uuid.uuid4().hex
            self._state = st
            self._dirty = False
            self._load_error = None
            return {"snapshot": target, "day": st["day"], "date": st["date"]}

    def branch(self, snapshot_id: str | None = None, name: str | None = None) -> dict:
        with self.lock:
            cur = self.require_state()
            clean_name = _clean_name(name, context="Название ветви")
            if snapshot_id is not None:
                if not isinstance(snapshot_id, str) or not snapshot_id.strip():
                    raise ValueError("snapshot_id: ожидается идентификатор снимка")
                meta = self.storage.snapshot_meta(snapshot_id.strip())
                if not meta or meta.get("save_id") != self._save_id:
                    raise ValueError("Снимок не найден в текущем сохранении")
                loaded = self.storage.load_snapshot(meta["id"], save_id=self._save_id)
                if loaded is None:
                    raise ValueError("Снимок не найден")
                st = ensure_compatible_snapshot(loaded, cur, context="снимок")
            else:
                st = copy.deepcopy(cur)
            old_sid = self._save_id
            sid = self._new_save_id()
            st.setdefault("rules", {})["alternate_history"] = True
            st["branch_info"] = {"from_save": old_sid, "from_day": st.get("day", 0), "created": date_str(st)}
            st.setdefault("journal", []).insert(0, {
                "id": f"j-branch-{sid}", "day": st.get("day", 0), "date": date_str(st),
                "date_label": date_str(st), "kind": "time",
                "text": "Создана альтернативная ветвь истории",
            })
            nm = clean_name or f"{st['countries'][st['player']]['name']} · ветвь {st['date']}"
            self.storage.save_game(sid, nm, st, make_current=True, snapshot_label="Начало ветви")
            self.revision = uuid.uuid4().hex
            self._state = st
            self._save_id = sid
            self._dirty = False
            self._load_error = None
            return self.meta(sid)

    # -- import / export / legacy -----------------------------------------
    def export_state(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.require_state())

    def import_state(self, data: dict, name: str | None = None) -> dict:
        with self.lock:
            if not isinstance(data, dict):
                raise ValueError("Некорректный файл сохранения Meridian: ожидается JSON-объект")
            clean_name = _clean_name(name, context="name")
            st = validate_state(data, repair=True, context="импорт сохранения")
            sid = self._new_save_id()
            nm = clean_name or f"Импорт · {st['countries'][st['player']]['name']} · {st.get('date', '')}"
            self.storage.save_game(sid, nm, st, make_current=True, snapshot_label="Импорт сохранения")
            self.revision = uuid.uuid4().hex
            self._state = st
            self._save_id = sid
            self._dirty = False
            self._load_error = None
            return self.meta(sid)

    def import_legacy(self, legacy: dict, name: str = "Импорт v0.11") -> dict:
        with self.lock:
            if not isinstance(legacy, dict):
                raise ValueError("Ожидается JSON-объект сохранения v0.11")
            clean_name = _clean_name(name, context="name") or "Импорт v0.11"
            warnings: list[str] = []
            cc = str(legacy.get("playerCountry") or "DE").strip().upper()
            if cc not in self.world.countries:
                warnings.append(f"playerCountry «{cc}» не найден, выбрана Германия (DE)")
                cc = "DE"
            st = build_new_state(self.world, cc, "world2026", "normal", {})
            production.initialize_country_reserves(st)
            cs = st["countries"][cc]
            pol_raw = legacy.get("policy")
            if pol_raw is not None and not isinstance(pol_raw, dict):
                warnings.append("policy: ожидался объект, поле проигнорировано")
                pol = {}
            else:
                pol = pol_raw or {}
            cash = fuzzy_number(legacy.get("cash"))
            if legacy.get("cash") is not None:
                if cash is None:
                    warnings.append("cash: некорректное число, поле проигнорировано")
                else:
                    cs["cash"] = round(max(-10000.0, min(1e9, cash)), 2)
            if pol:
                for field in ("tax", "def", "social", "health", "edu"):
                    if pol.get(field) is None:
                        continue
                    v = fuzzy_number(pol.get(field))
                    if v is None:
                        warnings.append(f"policy.{field}: некорректное число, поле проигнорировано")
                        continue
                    if field == "tax":
                        cs["tax"] = round(max(10.0, min(70.0, v)), 2)
                    else:
                        cs["spending"][field] = round(max(0.0, min(40.0, v)), 2)
                for key, dst, lo, hi in (("stability", "stability", 5, 98), ("vote", "gov_support", 3, 97),
                                         ("life", "life", 35, 90), ("gdp", "gdp", 1, 1e7)):
                    if pol.get(key) is None:
                        continue
                    v = fuzzy_number(pol.get(key))
                    if v is None:
                        warnings.append(f"policy.{key}: некорректное число, поле проигнорировано")
                        continue
                    cs[dst] = round(max(lo, min(hi, v)), 2)
                if cs["gdp"] > 0:
                    cs["debt_pct"] = round(max(0.0, min(400.0, cs["debt"] / max(1.0, cs["gdp"]) * 100.0)), 1)
                if pol.get("party"):
                    if not isinstance(pol["party"], str):
                        warnings.append("policy.party: ожидается строка, поле проигнорировано")
                    else:
                        party_names = [p["name"] for p in cs.get("parties", [])]
                        if pol["party"] in party_names:
                            cs["government"] = pol["party"]
            day_raw = legacy.get("day")
            if day_raw is not None:
                day_num = fuzzy_number(day_raw)
                if day_num is None or day_num != int(day_num) or not (0 <= int(day_num) <= 3650):
                    warnings.append("day: ожидается целое число от 0 до 3650, поле проигнорировано")
                else:
                    d = int(day_num)
                    if d > 0:
                        sim_advance(st, days=d, world=self.world)
                    st["legacy"] = {"imported_from": "0.11", "legacy_day": d, "warnings": warnings}
            if "legacy" not in st:
                st["legacy"] = {"imported_from": "0.11", "legacy_day": 0, "warnings": warnings}
            st = validate_state(st, repair=True, context="импорт v0.11")
            sid = self._new_save_id()
            self.storage.save_game(sid, clean_name, st, make_current=True, snapshot_label="Импорт v0.11")
            self.revision = uuid.uuid4().hex
            self._state = st
            self._save_id = sid
            self._dirty = False
            self._load_error = None
            return self.meta(sid)
