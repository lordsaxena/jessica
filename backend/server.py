"""
J.E.S.S.I.C.A. Mobile / NPU Gateway  (FastAPI, port 5001)

- client.py  = MAIN brain for the JarvisOrb UI   -> http://127.0.0.1:5000
- server.py  = lightweight gateway for your PHONE -> http://<PC-IP>:5001
  (same dual-Qwen routing + live web search, NPU/device status, YouTube action)

Run both at the same time; they use different ports and different DB files.
"""

import os
import re
import time
import sqlite3
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional

import ollama
import psutil
import requests
import uvicorn
from bs4 import BeautifulSoup
from ddgs import DDGS
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

# =====================================================================
# OPENVINO (device detection only - inference itself runs through Ollama)
# =====================================================================
try:
    import openvino as ov

    OV_DEVICES = list(ov.Core().available_devices)
except Exception as e:
    print(f"[-] OpenVINO unavailable: {e}")
    OV_DEVICES = []

TARGET_DEVICE = "NPU" if "NPU" in OV_DEVICES else "CPU"
print(f"OpenVINO available devices: {OV_DEVICES}")
print(f"J.E.S.S.I.C.A. Mobile Gateway detected device: {TARGET_DEVICE}")

# =====================================================================
# CONFIG: DUAL QWEN MODELS
# =====================================================================
# ollama pull qwen2.5:0.5b   and   ollama pull qwen2.5:1.5b
FAST_MODEL = "qwen2.5:0.5b"   # short plain-English chat
SMART_MODEL = "qwen2.5:1.5b"  # live web, long questions, Hindi/Hinglish
MODEL_PARAMS_B = {FAST_MODEL: 0.5, SMART_MODEL: 1.5}
model_mode = "auto"           # auto | fast | smart
KEEP_ALIVE = "30m"            # keep models in RAM -> no reload delay
OLLAMA_THREADS = max(2, psutil.cpu_count(logical=False) or 4)
INSTALLED_MODELS = set()

PORT = int(os.getenv("JESSICA_MOBILE_PORT", "5001"))
# Separate DB from client.py: the two files use different table columns.
DB_FILE = "jessica_mobile.db"

live_metrics = {"cpu": 0.0, "ram": 0.0}
last_telemetry = {
    "latency_ms": 0.0,
    "tokens_per_sec": 0.0,
    "estimated_watts": 0.0,
    "energy_joules": 0.0,
    "gflops": 0.0,
    "agent_used": "mobile",
    "model": SMART_MODEL,
}

# =====================================================================
# APP (created ONCE - the old file created it twice and lost /api/npu-status)
# =====================================================================
app = FastAPI(title="J.E.S.S.I.C.A. Mobile Gateway")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class CommandPayload(BaseModel):
    command: str
    model_mode: Optional[str] = None


# =====================================================================
# DATABASE
# =====================================================================
def initialize_database():
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS chat_history (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               role TEXT,
               content TEXT,
               timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)"""
    )
    conn.commit()
    conn.close()


initialize_database()


def log_transaction_to_db(role: str, content: str):
    def worker():
        try:
            conn = sqlite3.connect(DB_FILE, timeout=10)
            conn.execute(
                "INSERT INTO chat_history (role, content) VALUES (?, ?)",
                (role, content),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"[-] DB write error: {e}")

    threading.Thread(target=worker, daemon=True).start()


def pull_recent_db_chat_history(limit=4):
    try:
        conn = sqlite3.connect(DB_FILE, timeout=10)
        rows = conn.execute(
            "SELECT role, content FROM chat_history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        conn.close()
        return [{"role": r[0], "content": r[1]} for r in rows[::-1]]
    except Exception:
        return []


def telemetry_metrics_worker():
    while True:
        try:
            live_metrics["cpu"] = psutil.cpu_percent(interval=1)
            live_metrics["ram"] = psutil.virtual_memory().percent
        except Exception:
            time.sleep(1)


threading.Thread(target=telemetry_metrics_worker, daemon=True).start()

# =====================================================================
# HELPERS: time, routing patterns
# =====================================================================
TIME_KEYWORDS = [
    "what time", "current time", "time right now", "tell me the time",
    "time kya", "kya time", "kitne baje", "samay kya", "what date",
    "today's date", "todays date", "current date", "what day is today",
    "aaj ki date", "aaj kaun sa din", "aaj konsa din", "aaj kya din",
]

LIVE_PATTERN = re.compile(
    r"\b(latest|news|today|current|currently|price|prices|score|scores|rate|"
    r"rates|update|updates|trending|stock|stocks|match|compare|vs|versus|"
    r"who is|who won|release date|released|abhi|aaj|kab)\b",
    re.IGNORECASE,
)

HINGLISH_PATTERN = re.compile(
    r"[\u0900-\u097F]|\b(kya|hai|kaise|mera|naam|aap|tum|kar|rahe|chalo|"
    r"theek|batao|kardo|kr|skti|skte|bolo|kyun|kyu|accha|bahut)\b",
    re.IGNORECASE,
)

WEATHER_PATTERN = re.compile(r"\b(weather|mausam|forecast)\b", re.IGNORECASE)
YOUTUBE_PATTERN = re.compile(r"\b(youtube|play|chalao|bajao)\b", re.IGNORECASE)


def now_summary() -> str:
    now = datetime.now().astimezone()
    return (
        f"{now.strftime('%A, %B %d, %Y')} at "
        f"{now.strftime('%I:%M %p').lstrip('0')} ({now.tzname() or 'Local'})"
    )


def format_time_response(phrase_lower: str) -> str:
    now = datetime.now().astimezone()
    tz = now.tzname() or "Local"
    time_12 = now.strftime("%I:%M:%S %p").lstrip("0")
    if any(w in phrase_lower for w in ["date", "day", "din", "tarikh"]):
        return f"Today is {now.strftime('%A, %B %d, %Y')} (Current time: {time_12} {tz})."
    return f"Current time is {time_12} {tz} ({now.strftime('%A, %B %d, %Y')})."


# =====================================================================
# MODEL ROUTER + OLLAMA CALL
# =====================================================================
def refresh_installed_models():
    global INSTALLED_MODELS
    try:
        resp = ollama.list()
        models = (
            resp["models"] if isinstance(resp, dict) else getattr(resp, "models", [])
        )
        names = set()
        for m in models:
            if isinstance(m, dict):
                n = m.get("model") or m.get("name")
            else:
                n = getattr(m, "model", None) or getattr(m, "name", None)
            if n:
                names.add(n)
        INSTALLED_MODELS = names
    except Exception as e:
        print(f"[-] Could not list Ollama models: {e}")
    return INSTALLED_MODELS


def resolve_model(preferred: str) -> str:
    if not INSTALLED_MODELS or preferred not in INSTALLED_MODELS:
        refresh_installed_models()
    if not INSTALLED_MODELS or preferred in INSTALLED_MODELS:
        return preferred
    for alt in (SMART_MODEL, FAST_MODEL):
        if alt in INSTALLED_MODELS:
            return alt
    return preferred


def pick_model(phrase: str, live: bool = False) -> str:
    if model_mode == "fast":
        return FAST_MODEL
    if model_mode == "smart":
        return SMART_MODEL
    if live or len(phrase.split()) > 12 or HINGLISH_PATTERN.search(phrase):
        return SMART_MODEL
    return FAST_MODEL


def ask_llm(
    messages,
    model: str,
    agent_tag: str = "mobile",
    temperature: float = 0.3,
    max_tokens: int = 220,
    num_ctx: int = 2048,
    repeat_penalty: float = 1.2,
) -> str:
    global last_telemetry
    chosen = resolve_model(model)
    cpu_start = psutil.cpu_percent(interval=None)
    t0 = time.perf_counter()

    response = ollama.chat(
        model=chosen,
        messages=messages,
        keep_alive=KEEP_ALIVE,
        options={
            "temperature": temperature,
            "num_ctx": num_ctx,
            "num_thread": OLLAMA_THREADS,
            "repeat_penalty": repeat_penalty,
            "num_predict": max_tokens,
        },
    )

    elapsed = max(time.perf_counter() - t0, 0.01)
    cpu_end = psutil.cpu_percent(interval=None)
    text = response["message"]["content"].strip()
    tokens = response.get("eval_count", max(len(text.split()), 1))

    avg_cpu = max((cpu_start + cpu_end) / 2.0, 15.0)
    watts = round(12.0 + (avg_cpu / 100.0) * 28.0, 1)
    last_telemetry = {
        "latency_ms": round(elapsed * 1000, 1),
        "tokens_per_sec": round(tokens / elapsed, 1),
        "estimated_watts": watts,
        "energy_joules": round(watts * elapsed, 2),
        "gflops": round(tokens * 2.0 * MODEL_PARAMS_B.get(chosen, 1.5) / elapsed, 1),
        "agent_used": agent_tag,
        "model": chosen,
    }
    print(
        f"[LLM] {chosen} | {agent_tag} | {last_telemetry['latency_ms']} ms |"
        f" {last_telemetry['tokens_per_sec']} tok/s"
    )
    return text


def warmup_models():
    refresh_installed_models()
    for m in (FAST_MODEL, SMART_MODEL):
        if INSTALLED_MODELS and m not in INSTALLED_MODELS:
            print(f"[-] Model '{m}' not installed. Run: ollama pull {m}")
            continue
        try:
            ollama.chat(
                model=m,
                messages=[{"role": "user", "content": "hi"}],
                keep_alive=KEEP_ALIVE,
                options={"num_predict": 1},
            )
            print(f"[+] Model warmed up: {m}")
        except Exception as e:
            print(f"[-] Warm-up failed for {m}: {e}")


threading.Thread(target=warmup_models, daemon=True).start()

# =====================================================================
# LIVE WEB SEARCH (parallel page fetch + short cache)
# =====================================================================
_live_cache = {}
LIVE_CACHE_TTL = 120


def needs_live_data(phrase: str) -> bool:
    return bool(LIVE_PATTERN.search(phrase))


def fetch_live_sources(query: str, max_sites: int = 3, max_chars: int = 700):
    key = (query.lower().strip(), max_sites, max_chars)
    cached = _live_cache.get(key)
    if cached and time.time() - cached[0] < LIVE_CACHE_TTL:
        return cached[1]

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=max_sites * 2))
    except Exception as e:
        print(f"[-] Live search failed: {e}")
        return []
    if not results:
        return []

    def fetch_one(item):
        url = item.get("href") or item.get("link")
        if not url:
            return None
        snippet = item.get("body", "")
        page_text = snippet
        try:
            resp = requests.get(url, headers=headers, timeout=(3, 4))
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
                tag.decompose()
            text = " ".join(soup.get_text(" ", strip=True).split())[:max_chars]
            if text:
                page_text = text
        except Exception:
            pass
        return {
            "title": item.get("title", "Untitled"),
            "url": url,
            "snippet": snippet,
            "content": page_text,
        }

    with ThreadPoolExecutor(max_workers=len(results)) as pool:
        fetched = list(pool.map(fetch_one, results))

    sources = [s for s in fetched if s][:max_sites]
    if sources:
        _live_cache[key] = (time.time(), sources)
    return sources


def build_live_prompt(question: str, sources) -> str:
    blocks = []
    for i, s in enumerate(sources, start=1):
        lines = [f"[Source {i}] {s['title']}", f"URL: {s['url']}"]
        if s["snippet"] and s["snippet"] not in s["content"]:
            lines.append(f"Summary: {s['snippet']}")
        lines.append(f"Extracted Text: {s['content']}")
        blocks.append("\n".join(lines))
    return (
        f"Current live system date & time: {now_summary()}.\n"
        "Answer using ONLY the live web sources below. Keep the answer under"
        " 120 words and cite the source URL for each point. If the sources do"
        " not contain the answer, say so instead of guessing.\n\n"
        f"User Question: {question}\n\nLive Web Sources:\n"
        + "\n\n---\n\n".join(blocks)
    )


# =====================================================================
# MOBILE FALLBACK PAGE (used only if ./index.html does not exist)
# =====================================================================
FALLBACK_HTML = """<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>J.E.S.S.I.C.A. Mobile</title>
<style>
body{margin:0;background:#04070d;color:#9fe8ff;font-family:monospace;padding:16px}
h1{font-size:16px;letter-spacing:3px;color:#00e5ff}
#out{white-space:pre-wrap;min-height:120px;border:1px solid #0a4a7a;padding:12px;border-radius:8px;margin:12px 0}
input{width:100%;box-sizing:border-box;padding:12px;background:#07111f;color:#fff;border:1px solid #0a4a7a;border-radius:8px}
button{margin-top:8px;width:100%;padding:12px;background:#00e5ff;border:0;border-radius:8px;font-weight:bold}
small{color:#5d8bb0}
</style></head><body>
<h1>J.E.S.S.I.C.A. // MOBILE</h1>
<div id="out">Ready.</div>
<input id="q" placeholder="Ask in English / Hinglish..." autocomplete="off">
<button onclick="send()">EXEC</button>
<p><small id="tel"></small></p>
<script>
async function send(){
  const q=document.getElementById('q').value.trim(); if(!q) return;
  const out=document.getElementById('out'); out.textContent='Processing...';
  try{
    const r=await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command:q})});
    const d=await r.json();
    if(!r.ok) throw new Error(d.detail||d.error||'Request failed ('+r.status+').');
    out.textContent=d.response||'Done.';
    if(d.telemetry) document.getElementById('tel').textContent=d.telemetry.model+' | '+d.telemetry.latency_ms+' ms | '+d.telemetry.tokens_per_sec+' tok/s';
    if(d.action==='open_youtube'&&d.url) window.open(d.url,'_blank');
  }catch(e){ out.textContent=e.message||'Backend unreachable.'; }
  document.getElementById('q').value='';
}
document.getElementById('q').addEventListener('keydown',e=>{if(e.key==='Enter')send();});
</script></body></html>"""


# =====================================================================
# ROUTES
# =====================================================================
@app.get("/")
def serve_mobile_dashboard():
    if os.path.exists("index.html"):
        return FileResponse("index.html")
    return HTMLResponse(FALLBACK_HTML)


@app.get("/api/telemetry")
def get_telemetry():
    return {**live_metrics, **last_telemetry}


@app.get("/api/npu-status")
async def npu_status():
    # Detection only: Ollama inference runs on CPU/GPU, not on the NPU.
    return {
        "status": "online",
        "active_device": TARGET_DEVICE,
        "available_accelerators": OV_DEVICES,
    }


@app.get("/api/models")
def get_models():
    refresh_installed_models()
    return {
        "model_mode": model_mode,
        "fast_model": FAST_MODEL,
        "smart_model": SMART_MODEL,
        "installed": sorted(INSTALLED_MODELS),
    }


@app.post("/api/models")
def set_models(payload: dict):
    global model_mode
    mode = str(payload.get("mode", model_mode)).lower()
    if mode in ("auto", "fast", "smart"):
        model_mode = mode
    return get_models()


def _reply(text: str, **extra):
    return {"response": text, "telemetry": last_telemetry, **extra}


@app.post("/api/command")
def process_command(payload: CommandPayload):
    global model_mode
    if payload.model_mode in ("auto", "fast", "smart"):
        model_mode = payload.model_mode

    command = payload.command.strip()
    phrase = command.lower()
    if not command:
        return _reply("Empty command received.")

    # --- model switching by text/voice ---
    for cmd, mode in (
        ("use fast model", "fast"),
        ("use smart model", "smart"),
        ("use auto model", "auto"),
    ):
        if cmd in phrase:
            model_mode = mode
            return _reply(
                f"Model mode set to {mode.upper()} (fast={FAST_MODEL}, smart={SMART_MODEL})."
            )

    # --- deterministic clock (never ask an LLM for the time) ---
    if any(k in phrase for k in TIME_KEYWORDS):
        return _reply(format_time_response(phrase))

    # --- live weather (guarded: no crash, no fake data) ---
    if WEATHER_PATTERN.search(phrase):
        try:
            r = requests.get("https://wttr.in/Kanpur?format=%C+%t", timeout=4)
            r.raise_for_status()
            return _reply(f"Kanpur atmospheric reading: {r.text.strip()}.")
        except Exception:
            return _reply("Live weather abhi uplabdh nahi hai (internet ya wttr.in issue).")

    # --- YouTube: send the URL back so the PHONE opens it ---
    if YOUTUBE_PATTERN.search(phrase):
        video_query = re.sub(
            r"\b(jessica|play|search|for|on|youtube|song|video|chalao|bajao|gana)\b",
            "",
            phrase,
        ).strip() or "lofi music"
        url = (
            "https://www.youtube.com/results?search_query="
            f"{urllib.parse.quote(video_query)}"
        )
        return _reply(
            f"Opening YouTube search for {video_query} on your device.",
            action="open_youtube",
            url=url,
        )

    try:
        # --- live web answer (current data, not stored data) ---
        if needs_live_data(phrase):
            sources = fetch_live_sources(command)
            if not sources:
                return _reply(
                    "Live web se data nahi mil paya (internet ya search issue)."
                    " Purana stored data use nahi kar rahi hoon."
                )
            messages = [
                {
                    "role": "system",
                    "content": (
                        f"[Current System Date & Time: {now_summary()}]\n"
                        "You are J.E.S.S.I.C.A. Answer ONLY from the live web"
                        " sources in the user message. Match the user's"
                        " language (English/Hinglish)."
                    ),
                },
                {"role": "user", "content": build_live_prompt(command, sources)},
            ]  # no chat history: old replies may be stale
            text = ask_llm(
                messages,
                pick_model(command, live=True),
                agent_tag="live_web",
                temperature=0.2,
                max_tokens=300,
                num_ctx=4096,
                repeat_penalty=1.1,
            )
            text += "\n\nSources:\n" + "\n".join(f"- {s['url']}" for s in sources)
            log_transaction_to_db("user", command)
            log_transaction_to_db("assistant", text)
            return _reply(text)

        # --- normal chat ---
        history = pull_recent_db_chat_history(4)
        messages = (
            [
                {
                    "role": "system",
                    "content": (
                        f"[Current System Date & Time: {now_summary()}]\n"
                        "You are J.E.S.S.I.C.A., an advanced AI assistant."
                        " Respond in 1-2 short sentences. If the user writes"
                        " Hinglish, reply in conversational Hinglish."
                    ),
                }
            ]
            + history
            + [{"role": "user", "content": command}]
        )
        text = ask_llm(messages, pick_model(command), agent_tag="mobile_chat")
        log_transaction_to_db("user", command)
        log_transaction_to_db("assistant", text)
        return _reply(text)

    except Exception as e:
        print(f"[-] Inference error: {e}")
        raise HTTPException(
            status_code=503,
            detail=(
                "AI inference is unavailable. Verify Ollama is running and "
                f"the configured models are installed ({FAST_MODEL}, {SMART_MODEL})."
            ),
        ) from e


if __name__ == "__main__":
    # 0.0.0.0 lets your phone (same Wi-Fi) reach it. Use "127.0.0.1" if you
    # only need it on this PC. No reload=True: it spawned 2 processes that
    # kept the port busy after you "stopped" the server.
    uvicorn.run(app, host="0.0.0.0", port=PORT)