import json, os, sqlite3, time, uuid, glob, asyncio
from pathlib import Path
from typing import Optional, Any
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import httpx

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "meridian.db"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11435")
DEFAULT_MODEL = os.environ.get("MERIDIAN_MODEL", "qwen3.5:latest")

app = FastAPI(title="Meridian")
app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:3000","http://localhost:3000"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS saves(
        id TEXT PRIMARY KEY,
        name TEXT,
        created_at INTEGER,
        updated_at INTEGER,
        country TEXT,
        day INTEGER,
        preview TEXT,
        state_json TEXT
    );
    CREATE TABLE IF NOT EXISTS messages(
        id TEXT PRIMARY KEY,
        save_id TEXT,
        room TEXT,
        role TEXT,
        country TEXT,
        text TEXT,
        ts INTEGER
    );
    CREATE TABLE IF NOT EXISTS memory(
        id TEXT PRIMARY KEY,
        save_id TEXT,
        country TEXT,
        kind TEXT,
        content TEXT,
        ts INTEGER
    );
    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(save_id, room);
    CREATE INDEX IF NOT EXISTS idx_memory_country ON memory(save_id, country);
    """)
    con.commit(); con.close()

init_db()

@app.get("/api/health")
def health():
    return {"ok": True, "service": "meridian", "version": "1.0.0-dev"}

@app.get("/api/ollama/status")
async def ollama_status():
    try:
        async with httpx.AsyncClient(timeout=3.0) as c:
            r = await c.get(f"{OLLAMA}/api/tags")
            r.raise_for_status()
            data = r.json()
            models = [m.get("name") for m in data.get("models", [])]
            return {"ok": True, "url": OLLAMA, "models": models}
    except Exception as e:
        return {"ok": False, "url": OLLAMA, "error": str(e), "models": []}

@app.get("/api/ollama/tags")
async def ollama_tags():
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            r = await c.get(f"{OLLAMA}/api/tags")
            return JSONResponse(r.json(), status_code=r.status_code)
    except Exception as e:
        return JSONResponse({"models": [], "error": str(e)}, status_code=503)

@app.post("/api/ollama/chat")
async def ollama_chat(req: Request):
    body = await req.json()
    body.setdefault("model", DEFAULT_MODEL)
    body.setdefault("stream", False)
    body.setdefault("options", {})
    body["options"].setdefault("num_ctx", 16384)
    body["options"].setdefault("temperature", 0.7)
    body["options"].setdefault("num_predict", 512)
    # default: no thinking for speed unless requested
    if "think" not in body:
        body["think"] = False
    stream = bool(body.get("stream"))
    if not stream:
        try:
            async with httpx.AsyncClient(timeout=300.0) as c:
                r = await c.post(f"{OLLAMA}/api/chat", json=body)
                return JSONResponse(r.json(), status_code=r.status_code)
        except Exception as e:
            return JSONResponse({"error": str(e), "message": {"role":"assistant","content":""}}, status_code=503)
    async def gen():
        try:
            async with httpx.AsyncClient(timeout=None) as c:
                async with c.stream("POST", f"{OLLAMA}/api/chat", json=body) as r:
                    async for line in r.aiter_lines():
                        if line:
                            yield line + "\n"
        except Exception as e:
            yield json.dumps({"error": str(e), "done": True}) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson")

@app.post("/api/ollama/generate")
async def ollama_generate(req: Request):
    body = await req.json()
    body.setdefault("model", DEFAULT_MODEL)
    body.setdefault("stream", False)
    try:
        async with httpx.AsyncClient(timeout=300.0) as c:
            r = await c.post(f"{OLLAMA}/api/generate", json=body)
            return JSONResponse(r.json(), status_code=r.status_code)
    except Exception as e:
        return JSONResponse({"error": str(e), "response": ""}, status_code=503)

# --- Saves ---
@app.get("/api/saves")
def list_saves():
    con = db()
    rows = con.execute("SELECT id,name,created_at,updated_at,country,day,preview FROM saves ORDER BY updated_at DESC").fetchall()
    con.close()
    return {"saves": [dict(r) for r in rows]}

@app.post("/api/saves")
async def create_save(req: Request):
    body = await req.json()
    sid = body.get("id") or str(uuid.uuid4())
    now = int(time.time()*1000)
    name = body.get("name") or f"Сохранение {time.strftime('%Y-%m-%d %H:%M')}"
    state = body.get("state") or {}
    country = (state.get("playerCountry") or state.get("meta",{}).get("playerCountry") or "DE")
    day = int(state.get("day", 0))
    preview = body.get("preview") or ""
    con = db()
    con.execute("""INSERT INTO saves(id,name,created_at,updated_at,country,day,preview,state_json)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name,updated_at=excluded.updated_at,country=excluded.country,day=excluded.day,preview=excluded.preview,state_json=excluded.state_json""",
                (sid, name, body.get("created_at", now), now, country, day, preview, json.dumps(state, ensure_ascii=False)))
    con.commit(); con.close()
    return {"ok": True, "id": sid}

@app.get("/api/saves/{save_id}")
def get_save(save_id: str):
    con = db()
    row = con.execute("SELECT * FROM saves WHERE id=?", (save_id,)).fetchone()
    con.close()
    if not row: raise HTTPException(404, "save not found")
    d = dict(row)
    d["state"] = json.loads(d.pop("state_json") or "{}")
    return d

@app.delete("/api/saves/{save_id}")
def delete_save(save_id: str):
    con = db()
    con.execute("DELETE FROM saves WHERE id=?", (save_id,))
    con.execute("DELETE FROM messages WHERE save_id=?", (save_id,))
    con.execute("DELETE FROM memory WHERE save_id=?", (save_id,))
    con.commit(); con.close()
    return {"ok": True}

# --- Memory / messages (per save) ---
@app.get("/api/memory/{save_id}/{country}")
def get_memory(save_id: str, country: str, limit: int = 30):
    con = db()
    rows = con.execute("SELECT kind,content,ts FROM memory WHERE save_id=? AND country=? ORDER BY ts DESC LIMIT ?", (save_id,country,limit)).fetchall()
    con.close()
    return {"items": [dict(r) for r in rows]}

@app.post("/api/memory/{save_id}/{country}")
async def add_memory(save_id: str, country: str, req: Request):
    body = await req.json()
    con = db()
    con.execute("INSERT INTO memory(id,save_id,country,kind,content,ts) VALUES(?,?,?,?,?,?)",
                (str(uuid.uuid4()), save_id, country, body.get("kind","note"), body.get("content",""), int(time.time()*1000)))
    con.commit(); con.close()
    return {"ok": True}

@app.get("/api/messages/{save_id}")
def get_messages(save_id: str, room: str = ""):
    con = db()
    if room:
        rows = con.execute("SELECT * FROM messages WHERE save_id=? AND room=? ORDER BY ts ASC LIMIT 500", (save_id, room)).fetchall()
    else:
        rows = con.execute("SELECT * FROM messages WHERE save_id=? ORDER BY ts ASC LIMIT 500", (save_id,)).fetchall()
    con.close()
    return {"messages": [dict(r) for r in rows]}

@app.post("/api/messages/{save_id}")
async def add_message(save_id: str, req: Request):
    body = await req.json()
    con = db()
    mid = body.get("id") or str(uuid.uuid4())
    con.execute("INSERT INTO messages(id,save_id,room,role,country,text,ts) VALUES(?,?,?,?,?,?,?)",
                (mid, save_id, body.get("room",""), body.get("role","user"), body.get("country",""), body.get("text",""), body.get("ts", int(time.time()*1000))))
    con.commit(); con.close()
    return {"ok": True, "id": mid}

@app.get("/api/settings")
def get_settings():
    con = db()
    rows = con.execute("SELECT key,value FROM settings").fetchall()
    con.close()
    out = {}
    for r in rows:
        try: out[r["key"]] = json.loads(r["value"])
        except: out[r["key"]] = r["value"]
    return out

@app.post("/api/settings")
async def set_settings(req: Request):
    body = await req.json()
    con = db()
    for k,v in body.items():
        con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, json.dumps(v, ensure_ascii=False)))
    con.commit(); con.close()
    return {"ok": True}

# --- Static files ---
@app.get("/")
def root():
    return FileResponse(ROOT / "index.html")

# serve existing assets and src
app.mount("/", StaticFiles(directory=str(ROOT), html=False), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "3000")))
