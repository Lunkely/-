"""Background batch generation of country memory summaries (queue priority 6).

Jobs run one country at a time, validate the model's JSON output, write the
result into ``GameState["ai_memory"]`` under the game lock and commit the save.
The model never mutates game state directly.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from .ollama import OllamaCancelled
from .prompts import extract_json, memory_messages


class BatchManager:
    MAX_COUNTRIES = 12

    def __init__(self, ai: Any, game: Any) -> None:
        self.ai = ai
        self.game = game
        self._jobs: list[dict] = []
        self._tasks: dict[str, asyncio.Task] = {}
        self._seq = 0

    @staticmethod
    def _view(job: dict) -> dict:
        out = {}
        for k, v in job.items():
            if k == "cancel_requested":
                continue
            if isinstance(v, list):
                out[k] = [dict(x) if isinstance(x, dict) else x for x in v]
            else:
                out[k] = v
        return out

    @property
    def active(self) -> dict | None:
        for job in reversed(self._jobs):
            if job.get("status") == "running":
                return job
        return None

    def status(self) -> dict:
        active = self.active
        return {
            "active": self._view(active) if active else None,
            "jobs": [self._view(j) for j in self._jobs[-8:]],
            "count": len(self._jobs),
        }

    def start(self, ccs: Any = None, limit: Any = None) -> dict:
        settings = self.ai.settings()
        if not settings.get("ai_enabled", True):
            raise ValueError("ИИ отключён в настройках")
        if self.active is not None:
            raise ValueError("Фоновая генерация уже выполняется")
        st = self.game.require_state()
        player = st["player"]
        countries = st.get("countries", {})
        if ccs is not None:
            if not isinstance(ccs, list) or any(not isinstance(c, str) for c in ccs):
                raise ValueError("ccs: ожидается список кодов стран")
            picked: list[str] = []
            for raw in ccs:
                cc = raw.strip().upper()
                if not cc or cc not in countries:
                    raise ValueError(f"Неизвестная страна: {raw}")
                if cc not in picked:
                    picked.append(cc)
            if not picked:
                raise ValueError("Пустой список стран")
            picked = picked[: self.MAX_COUNTRIES]
        else:
            max_n = self.MAX_COUNTRIES
            if limit is not None:
                if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                    raise ValueError("limit: целое число от 1")
                max_n = min(self.MAX_COUNTRIES, limit)
            rels = (countries.get(player) or {}).get("relations") or {}
            others = [cc for cc in countries if cc != player]
            others.sort(key=lambda cc: (-float(rels.get(cc, 50.0) or 0.0), cc))
            picked = ([player] + others)[:max_n]
        self._seq += 1
        job = {
            "id": f"batch-{self._seq}",
            "kind": "memory",
            "status": "running",
            "save_id": self.game.save_id,
            "revision": getattr(self.game, "revision", None),
            "total": len(picked),
            "done": 0,
            "failed": 0,
            "current": None,
            "items": picked,
            "results": [],
            "errors": [],
            "request_id_prefix": f"batch-{self._seq}-",
            "active_request_id": None,
            "cancel_requested": False,
            "started_at": round(time.time(), 3),
            "finished_at": None,
            "day": st.get("day", 0),
        }
        self._jobs.append(job)
        self._tasks[job["id"]] = asyncio.create_task(self._run(job))
        return self._view(job)

    async def _run(self, job: dict) -> None:
        chosen_model = None
        try:
            for cc in job["items"]:
                if job["cancel_requested"]:
                    job["status"] = "cancelled"
                    break
                if self.game.save_id != job["save_id"]:
                    job["errors"].append("Игра изменилась — фоновая задача остановлена")
                    job["status"] = "cancelled"
                    break
                job["current"] = cc
                req_id = f"{job['request_id_prefix']}{cc}"
                job["active_request_id"] = req_id
                try:
                    st = self.game.require_state()
                    name = (st.get("countries", {}).get(cc) or {}).get("name", cc)
                    messages = memory_messages(st, cc)
                    chosen_model = self.ai.role_model("memory")
                    res = await self.ai.chat(
                        messages, model=chosen_model, priority=6, request_id=req_id,
                        label=f"Память: {name}", options={"temperature": 0.4, "num_predict": 320},
                    )
                    parsed = extract_json(res.get("content", ""))
                    if not isinstance(parsed, dict):
                        raise ValueError("Модель вернула некорректный JSON")
                    summary = str(parsed.get("summary") or "").strip()[:800]
                    if len(summary) < 8:
                        raise ValueError("Пустая сводка памяти")
                    points: list[str] = []
                    raw_points = parsed.get("key_points")
                    if isinstance(raw_points, list):
                        points = [str(x).strip()[:220] for x in raw_points
                                  if isinstance(x, (str, int, float)) and str(x).strip()][:5]
                    with self.game.lock:
                        if self.game.save_id != job["save_id"] or getattr(self.game, "revision", None) != job["revision"]:
                            raise ValueError("Игра изменилась — результат отброшен")
                        cur = self.game.require_state()
                        entry = {
                            "summary": summary,
                            "key_points": points,
                            "day": cur.get("day", 0),
                            "date": cur.get("date", ""),
                            "model": res.get("model") or chosen_model,
                            "source": "background",
                            "updated_at": round(time.time(), 3),
                        }
                        mem = cur.get("ai_memory")
                        if not isinstance(mem, dict):
                            mem = {}
                            cur["ai_memory"] = mem
                        mem[cc] = entry
                        self.game.commit()
                    job["done"] += 1
                    job["results"].append({"cc": cc, "status": "ok", "summary": summary[:140]})
                except OllamaCancelled:
                    job["cancel_requested"] = True
                    job["results"].append({"cc": cc, "status": "cancelled"})
                    job["status"] = "cancelled"
                    break
                except Exception as exc:
                    job["failed"] += 1
                    job["results"].append({"cc": cc, "status": "error", "error": str(exc)[:200]})
                    job["errors"].append(f"{cc}: {str(exc)[:200]}")
            if job["status"] == "running":
                if job["done"] > 0:
                    job["status"] = "done"
                else:
                    job["status"] = "error"
        except asyncio.CancelledError:
            job["status"] = "cancelled"
            if not job["errors"]:
                job["errors"].append("Задача остановлена")
        finally:
            job["current"] = None
            job["active_request_id"] = None
            job["finished_at"] = round(time.time(), 3)
            self._tasks.pop(job["id"], None)

    def cancel(self, job_id: Any = None) -> dict:
        if job_id is not None:
            if not isinstance(job_id, str) or not job_id.strip():
                raise ValueError("job_id: ожидается строка")
            target = next((j for j in self._jobs if j["id"] == job_id.strip()), None)
            if target is None:
                raise ValueError("Фоновая задача не найдена")
            if target["status"] != "running":
                return {"cancelled": False, "job": self._view(target),
                        "message": "Задача уже завершена"}
        else:
            target = self.active
            if target is None:
                return {"cancelled": False, "job": None}
        target["cancel_requested"] = True
        rid = target.get("active_request_id")
        if rid:
            self.ai.cancel(rid)
        return {"cancelled": True, "job": self._view(target)}

    def cancel_all(self, reason: str = "") -> int:
        count = 0
        for job in self._jobs:
            if job.get("status") == "running":
                job["cancel_requested"] = True
                if reason and not job["errors"]:
                    job["errors"].append(reason)
                rid = job.get("active_request_id")
                if rid:
                    self.ai.cancel(rid)
                count += 1
        return count

    async def shutdown(self) -> None:
        self.cancel_all("Сервер остановлен")
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
