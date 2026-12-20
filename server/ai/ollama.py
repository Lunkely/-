"""Ollama client: availability detection, request queue with priorities, streaming, cancellation."""
from __future__ import annotations

import asyncio
import heapq
import json
import time
from typing import Any, AsyncIterator

import httpx

from ..config import DEFAULT_AI_SETTINGS, FALLBACK_OLLAMA_URLS
from ..storage import Storage


# Keep the single message model resident.  Swapping models in and out costs
# ~50 s on this machine, which is incompatible with a 10 s reply budget.
KEEP_ALIVE = -1

# Compact options for chat replies.  Long contexts and long generations are
# for batch work, not for an interactive conversation.
QUICK_OPTIONS = {"num_ctx": 2048, "num_predict": 220}


class OllamaError(RuntimeError):
    pass


class OllamaCancelled(OllamaError):
    """Raised when an in-flight or queued AI request was explicitly cancelled."""


class AIQueue:
    """Priority gate: one heavy generation at a time with inspectable status."""

    def __init__(self) -> None:
        self._heap: list[tuple[int, int, dict]] = []
        self._seq = 0
        self._busy = False
        self._active: dict | None = None

    def _activate(self, info: dict) -> None:
        now = time.time()
        out = {
            k: v for k, v in info.items()
            if k not in ("fut", "enqueued_at", "seq", "cancelled", "state", "started_at", "waited")
        }
        out["started_at"] = now
        if "enqueued_at" in info:
            out["waited"] = round(max(0.0, now - float(info["enqueued_at"])), 2)
        self._busy = True
        self._active = out

    async def acquire(self, priority: int = 5, meta: dict | None = None) -> None:
        try:
            pr = max(1, min(6, int(priority)))
        except Exception:
            pr = 5
        info = dict(meta or {})
        info["priority"] = pr
        if not self._busy:
            self._activate(info)
            return
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._seq += 1
        entry = {**info, "enqueued_at": time.time(), "seq": self._seq, "fut": fut, "cancelled": False}
        heapq.heappush(self._heap, (pr, self._seq, entry))
        try:
            await fut
        except asyncio.CancelledError:
            entry["cancelled"] = True
            if fut.done() and not fut.cancelled() and fut.exception() is None:
                # The token was already handed to this waiter: pass it to the next one.
                self.release()
            elif not fut.done():
                fut.cancel()
            raise

    def release(self) -> None:
        while self._heap:
            _, _, entry = heapq.heappop(self._heap)
            fut = entry["fut"]
            if fut.done():
                continue
            self._activate(entry)
            fut.set_result(None)
            return
        self._busy = False
        self._active = None

    def snapshot(self) -> dict:
        now = time.time()
        queued: list[dict] = []
        for _, _, e in sorted(self._heap, key=lambda x: (x[0], x[1])):
            if e["fut"].done():
                continue
            queued.append({
                "priority": e["priority"],
                "label": e.get("label", ""),
                "request_id": e.get("request_id", ""),
                "model": e.get("model", ""),
                "waiting": round(max(0.0, now - float(e.get("enqueued_at", now))), 2),
            })
        active = None
        if self._active is not None:
            active = dict(self._active)
            if active.get("started_at") is not None:
                active["elapsed"] = round(max(0.0, now - float(active["started_at"])), 2)
                active["started_at"] = round(float(active["started_at"]), 3)
        return {"busy": self._busy, "active": active, "waiting": len(queued), "queue": queued[:20]}

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def waiting(self) -> int:
        return sum(1 for _, _, e in self._heap if not e["fut"].done())


class OllamaClient:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self.queue = AIQueue()
        self._detected_url: str | None = None
        self._last_check = 0.0
        self._reachable: list[str] = []
        self._bad_until: dict[str, float] = {}
        self._bad_reason: dict[str, str] = {}
        self._cancels: dict[str, asyncio.Event] = {}
        self._auto_req = 0
        self.stats = {
            "requests": 0, "errors": 0, "cancelled": 0, "retries": 0,
            "last_error": None, "last_duration": 0.0, "tokens": 0,
        }

    # -- settings --------------------------------------------------------
    def settings(self) -> dict:
        saved = self.storage.get_setting("ai", {}) or {}
        out = dict(DEFAULT_AI_SETTINGS)
        out.update({k: v for k, v in saved.items() if k in DEFAULT_AI_SETTINGS})
        return out

    def update_settings(self, patch: dict) -> dict:
        cur = self.settings()
        for k, v in patch.items():
            if k not in DEFAULT_AI_SETTINGS:
                continue
            if k in ("think", "stream", "ai_enabled"):
                cur[k] = bool(v)
            elif k in ("num_ctx", "num_predict"):
                try:
                    cur[k] = max(64, min(200000, int(v)))
                except Exception:
                    pass
            elif k == "timeout":
                try:
                    cur[k] = max(5, min(3600, int(float(v))))
                except Exception:
                    pass
            elif k == "retries":
                try:
                    cur[k] = max(0, min(3, int(v)))
                except Exception:
                    pass
            elif k == "temperature":
                try:
                    cur[k] = max(0.0, min(2.0, float(v)))
                except Exception:
                    pass
            elif k in ("url", "model", "advisor_model", "events_model", "diplomacy_model", "mode"):
                cur[k] = str(v)
        self.storage.set_setting("ai", cur)
        if "url" in patch:
            self._detected_url = None
            self._last_check = 0.0
            self._bad_until.clear()
            self._bad_reason.clear()
        return cur

    def role_model(self, role: str) -> str:
        s = self.settings()
        key = {"advisor": "advisor_model", "events": "events_model", "diplomacy": "diplomacy_model"}.get(role)
        if key and s.get(key):
            return s[key]
        return s.get("model") or "qwen3.5:latest"

    # -- discovery -------------------------------------------------------
    async def _get(self, url: str, path: str, timeout: float = 3.0) -> Any:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            r = await client.get(url.rstrip("/") + path)
            r.raise_for_status()
            return r.json()

    def _mark_bad(self, url: str, reason: str = "") -> None:
        self._bad_until[url] = time.time() + 300.0
        if reason:
            self._bad_reason[url] = reason[:300]
        if self._detected_url == url:
            self._detected_url = None

    def _is_bad(self, url: str) -> bool:
        until = self._bad_until.get(url, 0.0)
        if until > time.time():
            return True
        if until:
            self._bad_until.pop(url, None)
            self._bad_reason.pop(url, None)
        return False

    def candidate_urls(self) -> list[str]:
        s = self.settings()
        configured = (s.get("url") or DEFAULT_AI_SETTINGS["url"]).rstrip("/")
        urls = [configured] + [u.rstrip("/") for u in FALLBACK_OLLAMA_URLS if u.rstrip("/") != configured]
        for u in self._reachable:
            if u not in urls:
                urls.append(u)
        return urls

    async def detect_url(self, force: bool = False) -> str | None:
        """Pick the best reachable Ollama endpoint.

        Prefers an endpoint with already loaded models, then the configured URL.
        Endpoints that failed to start a model recently are skipped for 5 minutes.
        """
        now = time.time()
        if not force and self._detected_url and now - self._last_check < 5 and not self._is_bad(self._detected_url):
            return self._detected_url
        s = self.settings()
        configured = (s.get("url") or DEFAULT_AI_SETTINGS["url"]).rstrip("/")
        urls = [configured] + [u.rstrip("/") for u in FALLBACK_OLLAMA_URLS if u.rstrip("/") != configured]
        best: str | None = None
        best_score = -1.0
        reachable: list[str] = []
        for url in urls:
            if self._is_bad(url):
                continue
            try:
                await self._get(url, "/api/tags", timeout=1.5)
            except Exception:
                continue
            reachable.append(url)
            loaded = 0
            try:
                ps = await self._get(url, "/api/ps", timeout=1.5)
                loaded = len(ps.get("models") or [])
            except Exception:
                pass
            score = loaded * 10.0 + (2.0 if url == configured else 0.0)
            if score > best_score:
                best_score = score
                best = url
        self._reachable = reachable
        if best is None:
            # Everything marked bad: clear markers and retry configured URL as a last resort.
            if self._bad_until:
                self._bad_until.clear()
                self._bad_reason.clear()
                return configured
            return None
        self._detected_url = best
        self._last_check = now
        return best

    def queue_status(self) -> dict:
        """Cheap snapshot of the generation queue (no Ollama network calls)."""
        q = self.queue.snapshot()
        return {
            "queue": q, "busy": q["busy"], "waiting": q["waiting"],
            "active": q.get("active"),
            "stats": dict(self.stats),
            "active_requests": len(self._cancels),
            "cancellable": sorted(self._cancels.keys())[:50],
        }

    async def status(self) -> dict:
        url = await self.detect_url(force=True)
        settings = self.settings()
        qs = self.queue_status()
        base = {"settings": settings, **qs}
        if not url:
            return {
                "available": False, "url": settings.get("url"), "models": [], "loaded": [],
                "error": "Ollama недоступен ни по одному локальному адресу",
                "endpoints": [], **base,
            }
        try:
            tags = await self._get(url, "/api/tags", timeout=4.0)
            ps = await self._get(url, "/api/ps", timeout=4.0)
            models = [
                {
                    "name": m.get("name"), "size": m.get("size"), "family": (m.get("details") or {}).get("family"),
                    "params": (m.get("details") or {}).get("parameter_size"),
                    "quant": (m.get("details") or {}).get("quantization_level"),
                    "modified": m.get("modified_at"),
                }
                for m in tags.get("models", [])
            ]
            loaded = [{"name": m.get("name"), "size_vram": m.get("size_vram"), "size": m.get("size")} for m in ps.get("models", [])]
            return {
                "available": True, "url": url, "models": models, "loaded": loaded,
                "default_model_present": any(m["name"] == settings.get("model") for m in models),
                "endpoints": [{"url": u, "bad": self._is_bad(u), "reason": self._bad_reason.get(u)} for u in self.candidate_urls()],
                **base,
            }
        except Exception as e:
            return {
                "available": False, "url": url, "models": [], "loaded": [],
                "error": f"Ошибка обращения к Ollama: {e}",
                "endpoints": [{"url": u, "bad": self._is_bad(u), "reason": self._bad_reason.get(u)} for u in self.candidate_urls()],
                **base,
            }

    async def preload(self, model: str | None = None, timeout: float = 120.0) -> dict:
        """Warm the configured chat model so the first player reply is fast.

        Deliberately bypasses the generation queue: cold model loading can take
        ~50 s and must not block an interactive request.  Endpoints that cannot
        start the model are marked bad for the usual cooldown period.
        """
        settings = self.settings()
        model = model or self.role_model("diplomacy")
        # Only the configured endpoint: a test/sandbox URL must never trigger
        # model loading on a real local server.
        urls = [(settings.get("url") or DEFAULT_AI_SETTINGS["url"]).rstrip("/")]
        body = {
            "model": model,
            "messages": [{"role": "user", "content": "получилось"}],
            "stream": False,
            "think": False,
            "keep_alive": KEEP_ALIVE,
            "options": {"num_ctx": QUICK_OPTIONS["num_ctx"], "num_predict": 1, "temperature": 0.0},
        }
        last_error = ""
        for url in urls:
            if self._is_bad(url):
                continue
            try:
                async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                    r = await client.post(url.rstrip("/") + "/api/chat", json=body)
                if r.status_code >= 400:
                    detail = r.text[:300]
                    self._mark_bad(url, detail)
                    last_error = detail
                    continue
                self._detected_url = url
                return {"ok": True, "url": url, "model": model}
            except Exception as e:
                self._mark_bad(url, str(e))
                last_error = str(e)
        return {"ok": False, "model": model, "error": last_error or "Ollama недоступен"}

    # -- cancellation ----------------------------------------------------
    def _register_cancel(self, request_id: str | None) -> tuple[str, asyncio.Event]:
        if request_id:
            key = str(request_id).strip()[:80] or f"auto-{self._auto_req}"
        else:
            self._auto_req += 1
            key = f"auto-{self._auto_req}"
        if key in self._cancels:
            self._auto_req += 1
            key = f"{key[:70]}-{self._auto_req}"
        ev = asyncio.Event()
        self._cancels[key] = ev
        return key, ev

    def _unregister_cancel(self, key: str, ev: asyncio.Event) -> None:
        if self._cancels.get(key) is ev:
            self._cancels.pop(key, None)

    def cancel(self, request_id: str | None = None) -> dict:
        """Request cancellation of one request (by id) or all active/queued requests."""
        cancelled: list[str] = []
        if request_id:
            rid = str(request_id).strip()[:80]
            ev = self._cancels.get(rid)
            if ev is not None:
                ev.set()
                cancelled.append(rid)
        else:
            for key, ev in list(self._cancels.items()):
                ev.set()
                cancelled.append(key)
        return {"cancelled": len(cancelled), "request_ids": cancelled, "found": bool(cancelled)}

    async def _await_or_cancel(self, coro: Any, cancel_event: asyncio.Event) -> Any:
        if cancel_event.is_set():
            if asyncio.iscoroutine(coro):
                coro.close()
            raise OllamaCancelled("Генерация отменена")
        task = asyncio.ensure_future(coro)
        wait_cancel = asyncio.create_task(cancel_event.wait())
        try:
            done, _ = await asyncio.wait({task, wait_cancel}, return_when=asyncio.FIRST_COMPLETED)
            if task in done:
                return task.result()
            task.cancel()
            try:
                await task
            except BaseException:
                pass
            raise OllamaCancelled("Генерация отменена")
        finally:
            if not wait_cancel.done():
                wait_cancel.cancel()
            if not task.done():
                task.cancel()

    async def _sleep_or_cancel(self, delay: float, cancel_event: asyncio.Event) -> None:
        try:
            await asyncio.wait_for(cancel_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            return
        raise OllamaCancelled("Генерация отменена")

    # -- chat ------------------------------------------------------------
    def _options(self, overrides: dict | None = None) -> dict:
        s = self.settings()
        opts = {
            "num_ctx": int(s.get("num_ctx", 16384)),
            "temperature": float(s.get("temperature", 0.7)),
            "num_predict": int(s.get("num_predict", 512)),
        }
        if overrides:
            opts.update({k: v for k, v in overrides.items() if v is not None})
        return opts

    def _is_start_failure(self, status_code: int, detail: str) -> bool:
        low = (detail or "").lower()
        return status_code >= 500 or "llama-server" in low or "error starting" in low or "failed to" in low

    def _attempts(self, retries: int | None) -> int:
        s = self.settings()
        if retries is None:
            raw = s.get("retries", 1)
        else:
            raw = retries
        try:
            n = max(0, min(3, int(raw)))
        except Exception:
            n = 1
        return 1 + n

    def _candidates(self, first: str) -> list[str]:
        candidates = [first] + [u for u in self._reachable if u != first and not self._is_bad(u)]
        for u in self.candidate_urls():
            if u not in candidates and not self._is_bad(u):
                candidates.append(u)
        return candidates

    async def chat(self, messages: list[dict], model: str | None = None, priority: int = 3,
                   options: dict | None = None, think: bool | None = None, timeout: float | None = None,
                   request_id: str | None = None, label: str = "", retries: int | None = None,
                   response_schema: dict | None = None) -> dict:
        s = self.settings()
        key, cancel_ev = self._register_cancel(request_id)
        t0 = time.time()
        got_queue = False
        try:
            if not s.get("ai_enabled", True):
                raise OllamaError("ИИ отключён в настройках")
            first = await self._await_or_cancel(self.detect_url(), cancel_ev)
            if not first:
                raise OllamaError("Ollama недоступен. Запустите службу Ollama или проверьте адрес в настройках ИИ.")
            model = model or s.get("model") or "qwen3.5:latest"
            timeout = float(timeout or s.get("timeout", 240))
            attempts = self._attempts(retries)
            body = {
                "model": model,
                "messages": messages,
                "stream": False,
                "think": bool(s.get("think", False) if think is None else think),
                "keep_alive": KEEP_ALIVE,
                "options": self._options(options),
            }
            if response_schema is not None:
                body["format"] = response_schema
            candidates = self._candidates(first)
            await self._await_or_cancel(
                self.queue.acquire(priority, {"request_id": key, "label": label or "chat", "model": model}),
                cancel_ev,
            )
            got_queue = True
            self.stats["requests"] += 1
            last_err: OllamaError | None = None
            last_detail = ""
            last_status = 0
            for url in candidates:
                for attempt in range(attempts):
                    if cancel_ev.is_set():
                        raise OllamaCancelled("Генерация отменена")
                    if attempt > 0:
                        self.stats["retries"] += 1
                    try:
                        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                            r = await self._await_or_cancel(
                                client.post(url.rstrip("/") + "/api/chat", json=body), cancel_ev)
                        if r.status_code >= 400:
                            detail = r.text[:500]
                            last_detail, last_status = detail, r.status_code
                            if self._is_start_failure(r.status_code, detail):
                                self._mark_bad(url, detail)
                                last_err = OllamaError(f"Ollama не смог запустить модель на {url}: {detail}")
                                break
                            self.stats["errors"] += 1
                            self.stats["last_error"] = detail
                            raise OllamaError(f"Ollama вернул ошибку {r.status_code}: {detail}")
                        data = r.json()
                        msg = data.get("message") or {}
                        content = msg.get("content") or ""
                        duration = time.time() - t0
                        self.stats["last_duration"] = round(duration, 2)
                        self.stats["tokens"] += int(data.get("eval_count") or 0)
                        self._detected_url = url
                        return {
                            "content": content,
                            "thinking": msg.get("thinking") or "",
                            "model": data.get("model", model),
                            "eval_count": data.get("eval_count", 0),
                            "prompt_eval_count": data.get("prompt_eval_count", 0),
                            "duration": round(duration, 2),
                            "done_reason": data.get("done_reason"),
                            "url": url,
                            "attempts": attempt + 1,
                        }
                    except OllamaCancelled:
                        raise
                    except OllamaError:
                        raise
                    except httpx.TimeoutException:
                        last_err = OllamaError(f"Превышено время ожидания ответа модели ({timeout:.0f} с)")
                        if attempt < attempts - 1:
                            await self._sleep_or_cancel(0.2, cancel_ev)
                            continue
                        break
                    except Exception as e:
                        last_err = OllamaError(f"Ошибка подключения к Ollama ({url}): {e}")
                        if attempt < attempts - 1:
                            await self._sleep_or_cancel(0.2, cancel_ev)
                            continue
                        self._mark_bad(url, str(e))
                        break
            self.stats["errors"] += 1
            self.stats["last_error"] = str(last_err) if last_err else last_detail
            raise last_err or OllamaError(f"Ollama вернул ошибку {last_status}: {last_detail}")
        except OllamaCancelled:
            self.stats["cancelled"] += 1
            raise
        finally:
            if got_queue:
                self.queue.release()
            self._unregister_cancel(key, cancel_ev)

    async def _stream_once(self, url: str, body: dict, timeout: float, out: asyncio.Queue) -> None:
        client = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5.0), trust_env=False)
        try:
            async with client.stream("POST", url.rstrip("/") + "/api/chat", json=body) as r:
                if r.status_code >= 400:
                    raw = await r.aread()
                    detail = raw.decode("utf-8", "replace")[:500]
                    out.put_nowait({"type": "_http_error", "status": r.status_code, "detail": detail})
                    return
                out.put_nowait({"type": "_connected"})
                async for line in r.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue
                    if "error" in data:
                        out.put_nowait({"type": "_error", "error": str(data["error"])})
                        return
                    msg = data.get("message") or {}
                    content = msg.get("content") or ""
                    thinking = msg.get("thinking") or ""
                    if content:
                        out.put_nowait({"type": "token", "content": content})
                    if thinking:
                        out.put_nowait({"type": "thinking", "content": thinking})
                    if data.get("done"):
                        out.put_nowait({"type": "_done", "eval_count": data.get("eval_count", 0)})
                        return
                out.put_nowait({"type": "_ended"})
        except httpx.TimeoutException:
            out.put_nowait({"type": "_timeout"})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            out.put_nowait({"type": "_connect_error", "error": str(e)})
        finally:
            try:
                await client.aclose()
            except BaseException:
                pass

    async def stream(self, messages: list[dict], model: str | None = None, priority: int = 2,
                     options: dict | None = None, think: bool | None = None,
                     timeout: float | None = None, request_id: str | None = None,
                     label: str = "", retries: int | None = None) -> AsyncIterator[dict]:
        """Yield {'type': 'token'|'thinking'|'done'|'error'|'cancelled', ...} events, with fallback."""
        s = self.settings()
        key, cancel_ev = self._register_cancel(request_id)
        t0 = time.time()
        got_queue = False
        try:
            if not s.get("ai_enabled", True):
                yield {"type": "error", "error": "ИИ отключён в настройках"}
                return
            first = await self._await_or_cancel(self.detect_url(), cancel_ev)
            if not first:
                yield {"type": "error", "error": "Ollama недоступен"}
                return
            model = model or s.get("model") or "qwen3.5:latest"
            timeout = float(timeout or s.get("timeout", 240))
            attempts = self._attempts(retries)
            body = {
                "model": model,
                "messages": messages,
                "stream": True,
                "think": bool(s.get("think", False) if think is None else think),
                "keep_alive": KEEP_ALIVE,
                "options": self._options(options),
            }
            candidates = self._candidates(first)
            await self._await_or_cancel(
                self.queue.acquire(priority, {"request_id": key, "label": label or "stream", "model": model}),
                cancel_ev,
            )
            got_queue = True
            self.stats["requests"] += 1
            last_err: str | None = None
            for url in candidates:
                for attempt in range(attempts):
                    if cancel_ev.is_set():
                        raise OllamaCancelled("Генерация отменена")
                    if attempt > 0:
                        self.stats["retries"] += 1
                    out: asyncio.Queue = asyncio.Queue()
                    producer = asyncio.create_task(self._stream_once(url, body, timeout, out))
                    started = False
                    retry_same = False
                    try:
                        while True:
                            ev = await self._await_or_cancel(out.get(), cancel_ev)
                            t = ev.get("type")
                            if t == "_connected":
                                started = True
                                self._detected_url = url
                                continue
                            if t in ("token", "thinking"):
                                yield ev
                                continue
                            if t == "_done":
                                self.stats["last_duration"] = round(time.time() - t0, 2)
                                self.stats["tokens"] += int(ev.get("eval_count") or 0)
                                yield {"type": "done", "eval_count": ev.get("eval_count", 0),
                                       "duration": round(time.time() - t0, 2), "url": url}
                                return
                            if t == "_ended":
                                yield {"type": "done", "eval_count": 0,
                                       "duration": round(time.time() - t0, 2), "url": url}
                                return
                            if t == "_http_error":
                                detail = str(ev.get("detail") or "")
                                status = int(ev.get("status") or 0)
                                if self._is_start_failure(status, detail):
                                    self._mark_bad(url, detail)
                                    last_err = f"Ollama не смог запустить модель на {url}: {detail}"
                                    break
                                last_err = f"Ollama вернул ошибку {status}: {detail}"
                                self.stats["errors"] += 1
                                self.stats["last_error"] = last_err
                                yield {"type": "error", "error": last_err}
                                return
                            if t == "_error":
                                last_err = str(ev.get("error"))
                                self.stats["errors"] += 1
                                self.stats["last_error"] = last_err
                                yield {"type": "error", "error": last_err}
                                return
                            if t == "_timeout":
                                last_err = f"Превышено время ожидания ответа модели ({timeout:.0f} с)"
                                if started:
                                    self.stats["errors"] += 1
                                    self.stats["last_error"] = last_err
                                    yield {"type": "error", "error": last_err}
                                    return
                                if attempt < attempts - 1:
                                    retry_same = True
                                break
                            if t == "_connect_error":
                                err = str(ev.get("error"))
                                last_err = f"Ошибка подключения к Ollama ({url}): {err}"
                                if started:
                                    self.stats["errors"] += 1
                                    self.stats["last_error"] = last_err
                                    yield {"type": "error", "error": last_err}
                                    return
                                if attempt < attempts - 1:
                                    retry_same = True
                                else:
                                    self._mark_bad(url, err)
                                break
                    finally:
                        if not producer.done():
                            producer.cancel()
                        try:
                            await producer
                        except BaseException:
                            pass
                    if retry_same:
                        await self._sleep_or_cancel(0.2, cancel_ev)
                        continue
                    break
            self.stats["errors"] += 1
            self.stats["last_error"] = last_err or "Ollama недоступен"
            yield {"type": "error", "error": last_err or "Ollama недоступен"}
        except OllamaCancelled:
            self.stats["cancelled"] += 1
            yield {"type": "cancelled", "error": "Генерация отменена"}
        finally:
            if got_queue:
                self.queue.release()
            self._unregister_cancel(key, cancel_ev)
