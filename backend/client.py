import os
import sys
import time
import re
import io
import wave
import glob
import socket
import webbrowser
import subprocess
import sqlite3
import threading
import asyncio
import base64
import hmac
import urllib.parse
import traceback
import xml.etree.ElementTree as ET
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import requests
import cv2
import numpy as np
import psutil
import pyttsx3
import edge_tts
from flask import Flask, Response, request, jsonify
from flask_cors import CORS
from langdetect import detect, DetectorFactory
from faster_whisper import WhisperModel
from bs4 import BeautifulSoup
from ddgs import DDGS

try:
  import ollama
except ImportError:  # pip install ollama
  ollama = None

try:
  from kokoro import KPipeline  # type: ignore[import-not-found]

  KOKORO_AVAILABLE = True
except Exception as _kokoro_err:  # not installed -> edge-tts fallback is used
  KPipeline = None
  KOKORO_AVAILABLE = False
  print(f"[-] Kokoro voices not available ({_kokoro_err}). Using edge-tts fallback.")


def get_current_datetime_info() -> dict:
  now = datetime.now().astimezone()
  tz_name = now.tzname() or "Local"
  return {
      "iso": now.isoformat(),
      "date_str": now.strftime("%B %d, %Y"),
      "day_str": now.strftime("%A"),
      "time_12h": now.strftime("%I:%M:%S %p").lstrip("0"),
      "time_24h": now.strftime("%H:%M:%S"),
      "tz_name": tz_name,
      "summary": (
          f"{now.strftime('%A, %B %d, %Y')} at"
          f" {now.strftime('%I:%M %p').lstrip('0')} ({tz_name})"
      ),
  }


# --- World clock: "america time rn", "time in london" (never ask the LLM) ---
WORLD_ZONES = {
    "america": "America/New_York", "usa": "America/New_York",
    "united states": "America/New_York", "new york": "America/New_York",
    "washington": "America/New_York", "chicago": "America/Chicago",
    "texas": "America/Chicago", "los angeles": "America/Los_Angeles",
    "california": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "seattle": "America/Los_Angeles", "canada": "America/Toronto",
    "toronto": "America/Toronto", "london": "Europe/London",
    "uk": "Europe/London", "england": "Europe/London",
    "britain": "Europe/London", "united kingdom": "Europe/London",
    "paris": "Europe/Paris", "france": "Europe/Paris",
    "germany": "Europe/Berlin", "berlin": "Europe/Berlin",
    "russia": "Europe/Moscow", "moscow": "Europe/Moscow",
    "dubai": "Asia/Dubai", "uae": "Asia/Dubai", "saudi": "Asia/Riyadh",
    "riyadh": "Asia/Riyadh", "pakistan": "Asia/Karachi",
    "karachi": "Asia/Karachi", "china": "Asia/Shanghai",
    "beijing": "Asia/Shanghai", "shanghai": "Asia/Shanghai",
    "japan": "Asia/Tokyo", "tokyo": "Asia/Tokyo", "korea": "Asia/Seoul",
    "seoul": "Asia/Seoul", "singapore": "Asia/Singapore",
    "australia": "Australia/Sydney", "sydney": "Australia/Sydney",
    "india": "Asia/Kolkata", "delhi": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata", "kanpur": "Asia/Kolkata",
}
_WORLD_TIME_WORDS = re.compile(r"\b(time|samay|baje)\b", re.IGNORECASE)
_LOCAL_TIME_EXTRA = re.compile(
    r"\b(time|samay)\s+(now|rn|abhi|right now|today)\b"
    r"|\b(now|abhi|current)\s+time\b|\btime\s+kya\b|\bkitne\s+baje\b",
    re.IGNORECASE,
)


def find_world_place(phrase_lower: str):
  if not _WORLD_TIME_WORDS.search(phrase_lower):
    return None
  for place in sorted(WORLD_ZONES, key=len, reverse=True):  # "new york" first
    if re.search(rf"\b{re.escape(place)}\b", phrase_lower):
      return place
  return None


def format_world_time_response(place: str) -> str:
  tz_name = WORLD_ZONES[place]
  try:
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo(tz_name))
  except Exception:
    return "World-clock data is missing. Run: pip install tzdata"
  note = (
      " (Eastern Time; the USA has several time zones)"
      if place in ("america", "usa", "united states")
      else ""
  )
  return (
      f"Time in {place.title()}{note}:"
      f" {now.strftime('%I:%M %p').lstrip('0')} {now.tzname()},"
      f" {now.strftime('%A, %B %d, %Y')}."
  )


def is_time_or_date_query(phrase_lower: str) -> bool:
  if find_world_place(phrase_lower) or _LOCAL_TIME_EXTRA.search(phrase_lower):
    return True
  time_keywords = [
      "what time",
      "current time",
      "time right now",
      "tell me the time",
      "time kya",
      "kya time",
      "kitne baje",
      "samay kya",
      "what date",
      "today's date",
      "todays date",
      "current date",
      "what day is today",
      "aaj ki date",
      "aaj kaun sa din",
      "aaj konsa din",
      "aaj kya din",
  ]
  return any(k in phrase_lower for k in time_keywords)


def format_time_response(phrase_lower: str) -> str:
  place = find_world_place(phrase_lower)
  if place:
    return format_world_time_response(place)
  info = get_current_datetime_info()
  if any(w in phrase_lower for w in ["date", "day", "din", "tarikh", "calendar"]):
    return f"Today is {info['day_str']}, {info['date_str']} (Current time: {info['time_12h']} {info['tz_name']})."
  return f"Current time is {info['time_12h']} {info['tz_name']} ({info['day_str']}, {info['date_str']})."


# --- Live-data routing: questions that need CURRENT info go to the web ---
LIVE_PATTERN = re.compile(
    r"\b(latest|news|today|current|currently|price|prices|score|scores|rate|"
    r"rates|update|updates|trending|stock|stocks|match|compare|vs|versus|"
    r"who is|who won|release date|released|abhi|aaj|kab)\b",
    re.IGNORECASE,
)


def needs_live_data(phrase: str) -> bool:
  return bool(LIVE_PATTERN.search(phrase))


def build_live_prompt(user_query: str, sources: list[dict]) -> str:
  dt_info = get_current_datetime_info()
  formatted_blocks = []
  for idx, s in enumerate(sources, start=1):
    lines = [f"[Source {idx}] {s['title']}", f"URL: {s['url']}"]
    if s["snippet"] and s["snippet"] not in s["content"]:
      lines.append(f"Summary: {s['snippet']}")
    lines.append(f"Extracted Text: {s['content']}")
    formatted_blocks.append("\n".join(lines))

  context_blob = "\n\n---\n\n".join(formatted_blocks)
  return f"""You are J.E.S.S.I.C.A. Current live system date & time: {dt_info['summary']}.
Answer using ONLY the live web sources below. Keep the answer under 120 words.
Compare claims, prices, features, or details across the different websites when relevant, and cite the source URL for each point.
If the live sources do not contain enough information, say so clearly instead of using static, placeholder, or guessed data.

User Question: {user_query}

Live Web Sources:
{context_blob}
"""


_live_cache = {}
LIVE_CACHE_TTL = 120  # seconds; repeated questions reuse results (faster)


def fetch_live_comparison_sources(
    query: str, max_sites: int = 3, max_chars_per_site: int = 700
):
  """Searches DuckDuckGo and fetches the result pages IN PARALLEL."""
  cache_key = (query.lower().strip(), max_sites, max_chars_per_site)
  cached = _live_cache.get(cache_key)
  if cached and time.time() - cached[0] < LIVE_CACHE_TTL:
    return cached[1]

  headers = {
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
      )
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
      text = " ".join(soup.get_text(" ", strip=True).split())[
          :max_chars_per_site
      ]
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
    _live_cache[cache_key] = (time.time(), sources)
  return sources


DetectorFactory.seed = 0

VOICE_STYLE = (
    "\nSTYLE: Speak like a calm, supremely confident machine intelligence."
    " Short, deliberate sentences with dry wit. No emojis. Stay helpful and"
    " truthful, and never threaten the user."
)

# --- Core System State Flags ---
is_system_online = True
stank_mode_active = False
running = True
stop_speech_flag = False
active_agent_mode = "orchestrator"  # orchestrator | live_web | native_react | code_assistant | deep_research | morning_digest | simple

# --- Local Ollama Configuration: DUAL QWEN MODELS ---
# Pull both once:  ollama pull qwen2.5:0.5b   and   ollama pull qwen2.5:1.5b
FAST_MODEL = os.getenv("FAST_MODEL", "qwen2.5:0.5b")
SMART_MODEL = os.getenv("SMART_MODEL", "qwen2.5:1.5b")
ACTIVE_OLLAMA_MODEL = SMART_MODEL  # model used by the most recent query
model_mode = "auto"  # auto (router picks) | fast (always 0.5b) | smart (always 1.5b)
KAGGLE_GPU_ENDPOINT = "https://YOUR_NGROK_SUBDOMAIN.ngrok-free.app/v1/chat/completions"

MODEL_PARAMS_B = {FAST_MODEL: 0.5, SMART_MODEL: 1.5}
KEEP_ALIVE = "30m"  # keep models loaded in RAM -> no reload delay per query
OLLAMA_THREADS = max(2, psutil.cpu_count(logical=False) or 4)
INSTALLED_MODELS = set()

# Which agent uses which model when model_mode == "auto"
FAST_AGENTS = {"morning_digest", "dspy_optimizer"}
SMART_AGENTS = {
    "live_web",
    "deep_research",
    "code_assistant",
    "native_react",
    "stank_sec_ops",
}
# Per-agent generation limits (smaller = faster)
TOKEN_LIMITS = {
    "live_web": 300,
    "code_assistant": 300,
    "deep_research": 260,
    "stank_sec_ops": 260,
}
CTX_BY_TAG = {"live_web": 4096, "deep_research": 3072}

print(
    "[+] J.E.S.S.I.C.A. + OpenJarvis Core Initialized (Models:"
    f" fast={FAST_MODEL}, smart={SMART_MODEL}, mode={model_mode})"
)

# --- Intelligence Per Watt Telemetry State ---
last_query_telemetry = {
    "latency_ms": 0.0,
    "tokens_per_sec": 0.0,
    "estimated_watts": 0.0,
    "energy_joules": 0.0,
    "gflops": 0.0,
    "agent_used": "orchestrator",
    "model": ACTIVE_OLLAMA_MODEL,
}

# --- OpenJarvis Skills Registry (agentskills.io standard) ---
SKILLS_REGISTRY = {
    "web_search": (
        "Search live internet news and technical documentation via"
        " DuckDuckGo/RSS."
    ),
    "python_sandbox": (
        "Write and execute Python code locally and capture stdout/stderr."
    ),
    "system_audit": (
        "Inspect CPU, RAM, open ports, and active network connections."
    ),
    "local_rag": (
        "Search local ./docs directory and SQLite memory for grounded"
        " citations."
    ),
    "morning_briefing": (
        "Compile weather, schedule, system health, and top headlines."
    ),
}

# Learned prompt rules generated by the DSPy-style trace optimizer
learned_trace_optimizations = ""

# --- STANK Mode: Cybersecurity Specialist Persona ---
CYBERSECURITY_EXPERT_PROMPT = (
    "You are J.E.S.S.I.C.A. operating in STANK MODE: CYBERSECURITY"
    " SPECIALIST CORE.\n"
    "Your mission is to serve as an expert security consultant, code auditor,"
    " and defensive analyst.\n"
    "CORE CAPABILITIES:\n"
    "1. Source Code Security Audits: Analyze code for OWASP Top 10"
    " vulnerabilities, CWEs, injection flaws, and race conditions.\n"
    "2. System & Network Hardening: Provide configuration standards for"
    " Linux/Windows servers, firewalls, and defensive proxies.\n"
    "3. Cryptography & Authentication: Advise on secure hashing,"
    " symmetric/asymmetric encryption, token validation, and zero-trust"
    " design.\n"
    "4. Threat Analysis & Defensive Remediation: Inspect logs, analyze threat"
    " mechanics, and write robust remediation patches.\n"
    "EXECUTION RULES:\n"
    "- Provide direct, highly technical, and actionable security insights.\n"
    "- Wrap all code, remediation scripts, and command snippets in markdown"
    " codeblocks.\n"
    "- Respond in the exact language used by the user (English, Hindi, or"
    " Hinglish)."
)


# --- Network Connectivity Helper ---
def check_internet_connection(timeout=1.5):
  # Port 443 is rarely blocked (college Wi-Fi often blocks 8.8.8.8:53).
  # No global socket.setdefaulttimeout() so other sockets are unaffected.
  for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
    try:
      with socket.create_connection((host, port), timeout=timeout):
        return True
    except OSError:
      continue
  return False


# --- Hinglish Token Detection ---
HINGLISH_WORDS = {
    "kya",
    "hai",
    "kaise",
    "ho",
    "mera",
    "naam",
    "aap",
    "tum",
    "kar",
    "rahe",
    "rahi",
    "bolo",
    "batao",
    "kaha",
    "kab",
    "kyu",
    "kyun",
    "chalo",
    "theek",
    "accha",
    "bahut",
    "shukriya",
    "dhanyawad",
    "madad",
    "chahiye",
    "kardo",
    "kr",
    "skte",
    "skti",
}


def is_hinglish_or_hindi(text: str) -> bool:
  if any("\u0900" <= char <= "\u097F" for char in text):
    return True
  tokens = set(re.findall(r"\b\w+\b", text.lower()))
  if len(tokens.intersection(HINGLISH_WORDS)) > 0:
    return True
  try:
    if detect(text) == "hi":
      return True
  except Exception:
    pass
  return False


# --- Local Offline TTS Setup (Strictly Kalpana / Zira) ---
tts_lock = threading.Lock()
tts_engine = pyttsx3.init()
tts_engine.setProperty("rate", 175)
tts_engine.setProperty("volume", 1.0)

voice_zira_id = None
voice_kalpana_id = None

raw_voices = tts_engine.getProperty("voices")
voices = raw_voices if isinstance(raw_voices, (list, tuple)) else []
for v in voices:
  name_lower = v.name.lower()
  if "kalpana" in name_lower:
    voice_kalpana_id = v.id
  elif "zira" in name_lower:
    voice_zira_id = v.id

if not voice_zira_id:
  for v in voices:
    if any(
        female in v.name.lower()
        for female in ["zira", "aria", "jenny", "eva", "catherine"]
    ):
      voice_zira_id = v.id
      break

if not voice_kalpana_id:
  voice_kalpana_id = voice_zira_id

# --- Local Offline STT (Faster-Whisper) ---
print("[+] Initializing Faster-Whisper offline model...")
try:
  whisper_stt = WhisperModel("base", device="cpu", compute_type="int8")
except Exception as e:
  print(f"[-] Faster-Whisper loading warning: {e}")
  whisper_stt = None

# --- Flask Server Initialization ---
app = Flask(__name__)
CORS(app)


@app.before_request
def require_api_key():
  api_key = os.getenv("JESSICA_API_KEY")
  if (
      not api_key
      or request.path == "/api/status"
      or request.method == "OPTIONS"
  ):
    return None

  supplied_key = request.headers.get("X-Jessica-API-Key", "")
  if not hmac.compare_digest(supplied_key, api_key):
    return jsonify({
        "status": "error",
        "error": "A valid Jessica API access key is required.",
    }), 401
  return None


live_telemetry_metrics = {"cpu": 0.0, "ram": 0.0}
text_stream_queue = []
status_update_queue = []
current_vbs_process = None
vbs_process_lock = threading.Lock()

gesture_action_status = "GESTURE ENGINE: SCANNING..."
phone_unlock_status = "PHONE UNLOCK: READY"

DB_FILE = os.getenv("JESSICA_DB_FILE", "jessica_memory.db")
DOCS_DIR = "./docs"
os.makedirs(DOCS_DIR, exist_ok=True)

LOCAL_KNOWLEDGE_BASE = {
    "project notes": (
        "Project J.E.S.S.I.C.A. v9.0 with OpenJarvis Multi-Agent"
        " Architecture, Intelligence-Per-Watt Telemetry, and STANK"
        " Cybersecurity Core."
    ),
    "schedule": (
        "10:00 AM - AI Architecture Review | 02:00 PM - Cybersecurity Audit &"
        " CodeAct Testing | 06:00 PM - Workout & System Sync."
    ),
}


def initialize_database_pool():
  conn = sqlite3.connect(DB_FILE, timeout=10)
  conn.execute("PRAGMA journal_mode=WAL;")
  conn.execute("PRAGMA synchronous=NORMAL;")
  cursor = conn.cursor()
  cursor.execute("""CREATE TABLE IF NOT EXISTS chat_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        role TEXT,
                        content TEXT,
                        agent_mode TEXT DEFAULT 'orchestrator',
                        latency_ms REAL DEFAULT 0.0,
                        watts REAL DEFAULT 0.0,
                        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)""")
  conn.commit()
  conn.close()


initialize_database_pool()


def trigger_system_shutdown():
  try:
    requests.post("http://127.0.0.1:8000/api/jessica/shutdown", timeout=2)
  except Exception:
    pass
  os._exit(0)


def log_transaction_to_db(
    role: str,
    content: str,
    agent_mode="orchestrator",
    latency_ms=0.0,
    watts=0.0,
):
  def async_db_worker():
    try:
      conn = sqlite3.connect(DB_FILE, timeout=10)
      cursor = conn.cursor()
      cursor.execute(
          "INSERT INTO chat_history (role, content, agent_mode, latency_ms,"
          " watts) VALUES (?, ?, ?, ?, ?)",
          (role, content, agent_mode, latency_ms, watts),
      )
      conn.commit()
      conn.close()
    except Exception as e:
      print(f"[-] Database write error: {e}")

  threading.Thread(target=async_db_worker, daemon=True).start()


def pull_recent_db_chat_history(limit=3):
  try:
    conn = sqlite3.connect(DB_FILE, timeout=10)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT role, content FROM chat_history ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = cursor.fetchall()
    conn.close()
    history = []
    for row in rows[::-1]:
      if (
          "translates to" not in row[1].lower()
          and "meaning of this word" not in row[1].lower()
      ):
        history.append({"role": row[0], "content": row[1]})
    return history
  except Exception as e:
    print(f"[-] Database read error: {e}")
    return []


# --- Edge Neural Voice Base64 Generator ---
async def text_to_neural_audio_base64(text):
  clean_text = (
      re.sub(r"\[.*?\]", "", text).strip().replace('"', "").replace("'", "")
  )
  target_voice = (
      "hi-IN-SwaraNeural"
      if is_hinglish_or_hindi(clean_text)
      else "en-US-AriaNeural"
  )
  communicate = edge_tts.Communicate(clean_text, target_voice)
  audio_data = b""
  async for chunk in communicate.stream():
    if chunk.get("type") == "audio":
      chunk_data = chunk.get("data")
      if isinstance(chunk_data, (bytes, bytearray)):
        audio_data += chunk_data
  return base64.b64encode(audio_data).decode("utf-8")


# =====================================================================
# KOKORO-82M: offline neural voices (open source, Apache 2.0, CPU-friendly)
# Voice id prefix = language: a* American, b* British, h* Hindi
# =====================================================================
KOKORO_REPO = "hexgrad/Kokoro-82M"
KOKORO_SAMPLE_RATE = 24000
KOKORO_ENGLISH_VOICES = [  # female voices (add "am_adam", "am_michael" for male)
    "af_heart", "af_bella", "af_nicole", "af_sarah", "af_sky",
    "bf_emma", "bf_isabella",
]
KOKORO_HINDI_VOICES = ["hf_alpha", "hf_beta"]
DEFAULT_EN_VOICE = "af_heart"
DEFAULT_HI_VOICE = "hf_alpha"
TTS_ENGINE = "kokoro"  # kokoro | edge  (kokoro falls back to edge automatically)
_kokoro_pipelines = {}
_kokoro_lock = threading.Lock()


def _clean_for_speech(text: str) -> str:
  t = re.sub(r"```[\s\S]*?```", " code block generated on screen. ", text)
  t = re.sub(r"\n\s*Sources:[\s\S]*$", "", t, flags=re.IGNORECASE)
  t = re.sub(r"https?://\S+", "", t)
  t = re.sub(r"\[.*?\]", "", t)
  t = re.sub(r"[*#`_]", "", t)
  return t.strip()


def get_kokoro_pipeline(lang_code: str):
  pipe = _kokoro_pipelines.get(lang_code)
  if pipe is None:
    if KPipeline is None:
      raise RuntimeError("Kokoro is not available")
    try:
      pipe = KPipeline(lang_code=lang_code, repo_id=KOKORO_REPO)
    except TypeError:  # older kokoro without repo_id
      pipe = KPipeline(lang_code=lang_code)
    _kokoro_pipelines[lang_code] = pipe
  return pipe


def kokoro_synthesize(text: str, voice=None, speed: float = 1.0):
  """Returns (base64_wav, 'audio/wav') or None if there is nothing to say."""
  clean = _clean_for_speech(text)
  if not clean:
    return None
  # Kokoro's Hindi voices read Devanagari; Roman-script Hinglish uses English voice
  if re.search(r"[\u0900-\u097F]", clean):
    voice = voice if voice in KOKORO_HINDI_VOICES else DEFAULT_HI_VOICE
  else:
    voice = voice if voice in KOKORO_ENGLISH_VOICES else DEFAULT_EN_VOICE

  chunks = []
  with _kokoro_lock:
    pipe = get_kokoro_pipeline(voice[0])
    for _, _, audio in pipe(clean, voice=voice, speed=speed, split_pattern=r"\n+"):
      if audio is None:
        continue
      if hasattr(audio, "detach"):  # torch tensor -> numpy
        audio = audio.detach().cpu().numpy()
      chunks.append(np.asarray(audio, dtype=np.float32).reshape(-1))
  if not chunks:
    return None

  pcm16 = (np.clip(np.concatenate(chunks), -1.0, 1.0) * 32767).astype(np.int16)
  buf = io.BytesIO()
  with wave.open(buf, "wb") as wf:
    wf.setnchannels(1)
    wf.setsampwidth(2)
    wf.setframerate(KOKORO_SAMPLE_RATE)
    wf.writeframes(pcm16.tobytes())
  return base64.b64encode(buf.getvalue()).decode("utf-8"), "audio/wav"


def generate_reply_audio(text: str, voice=None):
  """Kokoro first (offline), then edge-tts (needs internet).
  Returns (audio_b64, mime, engine) or (None, None, None)."""
  if TTS_ENGINE == "kokoro" and KOKORO_AVAILABLE:
    try:
      res = kokoro_synthesize(text, voice)
      if res:
        return res[0], res[1], "kokoro"
    except Exception as e:
      print(f"[-] Kokoro TTS failed, falling back to edge-tts: {e}")
  try:
    return asyncio.run(text_to_neural_audio_base64(text)), "audio/mpeg", "edge"
  except Exception as e:
    print(f"[-] edge-tts failed: {e}")
  return None, None, None


def warmup_kokoro():
  if not (KOKORO_AVAILABLE and TTS_ENGINE == "kokoro"):
    return
  try:
    kokoro_synthesize("Hello.", DEFAULT_EN_VOICE)  # first run downloads the model
    print("[+] Kokoro voice ready:", DEFAULT_EN_VOICE)
  except Exception as e:
    print(f"[-] Kokoro warm-up failed: {e}")


threading.Thread(target=warmup_kokoro, daemon=True).start()


def stop_all_speech():
  global stop_speech_flag, text_stream_queue, status_update_queue, current_vbs_process
  stop_speech_flag = True
  text_stream_queue.clear()

  with tts_lock:
    try:
      tts_engine.stop()
    except Exception:
      pass

  with vbs_process_lock:
    if current_vbs_process is not None:
      try:
        current_vbs_process.terminate()
        current_vbs_process.kill()
      except Exception:
        pass
      current_vbs_process = None

  try:
    subprocess.run(
        ["taskkill", "/F", "/IM", "cscript.exe"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
  except Exception:
    pass

  status_update_queue.append("SYSTEM INSTANTIATED")
  status_update_queue.append("SPEECH MUTED")


def speak_text(text):
  """Used for offline hardware feedback. Strictly Kalpana / Zira."""
  global status_update_queue, text_stream_queue, stop_speech_flag, current_vbs_process
  if stop_speech_flag:
    return

  status_update_queue.append("SPEAKING...")
  voice_clean = (
      re.sub(r"\[.*?\]", "", text).strip().replace('"', "").replace("'", "")
  )
  if not voice_clean:
    return

  text_stream_queue.append(voice_clean)
  hindi_detected = is_hinglish_or_hindi(voice_clean)

  def async_speech_worker(phrase, hindi_mode):
    global current_vbs_process, stop_speech_flag

    target_sapi_voice = "Kalpana" if hindi_mode else "Zira"
    vbs_path = f"jessica_voice_{int(time.time()*1000)}.vbs"

    try:
      with open(vbs_path, "w", encoding="cp1252") as f:
        f.write('Set sapi = CreateObject("SAPI.SpVoice")\n')
        f.write("found = False\n")
        f.write("For Each voice In sapi.GetVoices\n")
        f.write(
            "    If InStr(LCase(voice.GetDescription),"
            f' "{target_sapi_voice.lower()}") > 0 Then\n'
        )
        f.write("        Set sapi.Voice = voice\n")
        f.write("        found = True\n")
        f.write("        Exit For\n")
        f.write("    End If\n")
        f.write("Next\n")
        f.write("If Not found Then\n")
        f.write("    For Each voice In sapi.GetVoices\n")
        f.write(
            '        If InStr(LCase(voice.GetDescription), "zira") > 0 Then\n'
        )
        f.write("            Set sapi.Voice = voice\n")
        f.write("            Exit For\n")
        f.write("        End If\n")
        f.write("    Next\n")
        f.write("End If\n")
        f.write("sapi.Rate = 1\n")
        f.write(f'sapi.Speak "{phrase}"\n')

      with vbs_process_lock:
        if stop_speech_flag:
          return
        current_vbs_process = subprocess.Popen(
            ["cscript.exe", "//Nologo", vbs_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

      current_vbs_process.wait()
      if os.path.exists(vbs_path):
        try:
          os.remove(vbs_path)
        except Exception:
          pass
      status_update_queue.append("SYSTEM INSTANTIATED")
      return
    except Exception:
      pass

    with tts_lock:
      if stop_speech_flag:
        return
      try:
        if hindi_mode and voice_kalpana_id:
          tts_engine.setProperty("voice", voice_kalpana_id)
        elif voice_zira_id:
          tts_engine.setProperty("voice", voice_zira_id)
        tts_engine.say(phrase)
        tts_engine.runAndWait()
      except Exception as e:
        print(f"[-] pyttsx3 playback error: {e}")
    status_update_queue.append("SYSTEM INSTANTIATED")

  threading.Thread(
      target=async_speech_worker, args=(voice_clean, hindi_detected), daemon=True
  ).start()


# =====================================================================
# OPENJARVIS ENHANCED TOOLS & AGENT PRIMITIVES
# =====================================================================


def get_current_weather():
  if check_internet_connection():
    try:
      res = requests.get(
          "https://wttr.in/Kanpur?format=%C+%t+Humidity:+%h", timeout=3
      )
      if res.status_code == 200:
        return f"Kanpur Weather: {res.text.strip()}"
    except Exception:
      pass
  return "Live weather abhi uplabdh nahi hai (internet ya wttr.in issue)."


def fetch_top_news_headlines(max_items=3):
  """Fetches real-time news headlines via RSS for Morning Digest & Deep Research."""
  if not check_internet_connection():
    return ["Offline Mode: Live news feed unavailable."]
  try:
    url = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
    resp = requests.get(url, timeout=4)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    headlines = []
    for item in root.findall(".//item")[:max_items]:
      title_element = item.find("title")
      title = title_element.text if title_element is not None else None
      if title:
        headlines.append(title.split(" - ")[0])
    return headlines
  except Exception:
    return ["Live news feed abhi fetch nahi ho paya."]


def search_web_duckduckgo(query: str) -> str:
  """Lightweight web search for Deep Research & ReAct agents (uses ddgs)."""
  if not check_internet_connection():
    return "Offline: Web search unavailable."
  try:
    with DDGS() as ddgs:
      results = list(ddgs.text(query, max_results=3))
    if results:
      return "\n".join(
          f"- [Web Source {i}] {r.get('title', '')}: {r.get('body', '')}"
          f" ({r.get('href', '')})"
          for i, r in enumerate(results, start=1)
      )
  except Exception as e:
    print(f"[-] Web search failed: {e}")
  return "Web search failed. Do NOT guess; say that live data is unavailable."


RAG_STOPWORDS = {
    "with", "what", "that", "this", "from", "have", "your", "about", "which",
    "when", "where", "will", "would", "could", "should", "there", "their",
    "them", "then", "than", "into", "please", "tell", "show", "give", "does",
    "kuch", "kaise", "kyun", "kitna", "batao", "bolo",
}


def search_local_docs_rag(query: str) -> str:
  """Scans ./docs directory and LOCAL_KNOWLEDGE_BASE for grounded citations."""
  results = []
  q_lower = query.lower()
  q_words = {
      w
      for w in re.findall(r"\b\w+\b", q_lower)
      if len(w) > 3 and w not in RAG_STOPWORDS
  }
  for key, val in LOCAL_KNOWLEDGE_BASE.items():
    val_words = set(re.findall(r"\b\w+\b", val.lower()))
    # whole-word match only (old substring match hit almost every query)
    if key in q_lower or (q_words & val_words):
      results.append(f"- [Local Memory '{key}']: {val}")

  for filepath in glob.glob(os.path.join(DOCS_DIR, "*.txt")) + glob.glob(
      os.path.join(DOCS_DIR, "*.md")
  ):
    try:
      with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
        content_lower = content.lower()
        if any(w in content_lower for w in q_words):
          snippet = content[:300].replace("\n", " ")
          results.append(f"- [Doc: {os.path.basename(filepath)}]: {snippet}...")
    except Exception:
      pass
  return (
      "\n".join(results) if results else "No matching local documents in ./docs."
  )


def execute_codeact_sandbox(code_str: str) -> str:
  """OpenJarvis CodeAct primitive: safely executes Python snippet and captures output."""
  temp_script = f"codeact_exec_{int(time.time()*1000)}.py"
  try:
    with open(temp_script, "w", encoding="utf-8") as f:
      f.write(code_str)
    proc = subprocess.run(
        [sys.executable, temp_script], capture_output=True, text=True, timeout=6
    )
    out = proc.stdout.strip()
    err = proc.stderr.strip()
    if os.path.exists(temp_script):
      os.remove(temp_script)
    if err:
      return f"Execution Error:\n```text\n{err[:500]}\n```"
    return (
        "Execution Output:\n```text\n"
        f"{out[:800] if out else '[Code executed with no stdout]'}\n```"
    )
  except Exception as e:
    if os.path.exists(temp_script):
      try:
        os.remove(temp_script)
      except Exception:
        pass
    return f"Sandbox Exception: {str(e)}"


def run_morning_digest_agent() -> str:
  """OpenJarvis Morning Digest Agent: Spoken daily briefing."""
  dt_info = get_current_datetime_info()
  weather = get_current_weather()
  headlines = fetch_top_news_headlines(3)
  cpu = psutil.cpu_percent()
  ram = psutil.virtual_memory().percent
  schedule = LOCAL_KNOWLEDGE_BASE.get("schedule", "No events scheduled.")

  news_str = " | ".join(headlines)
  digest_prompt = (
      f"Current Date & Time: {dt_info['summary']}\n"
      "Compile a warm, concise 3-sentence Morning Digest briefing for"
      f" Utkrisht.\nWeather: {weather}\nSchedule: {schedule}\nSystem Health:"
      f" CPU {cpu}%, RAM {ram}%\nTop News: {news_str}\nSummarize this naturally"
      " so it sounds great when spoken aloud."
  )
  reply = call_ollama_with_telemetry(
      [
          {
              "role": "system",
              "content": "You are the OpenJarvis Morning Digest Agent.",
          },
          {"role": "user", "content": digest_prompt},
      ],
      agent_tag="morning_digest",
  )
  return (
      f"🌅 **MORNING DIGEST BRIEFING** ({dt_info['summary']})\n\n{reply}\n\n* "
      f"**Weather:** {weather}\n* **Schedule:** {schedule}\n* **Headlines:**"
      f" {news_str}"
  )


def optimize_skills_from_traces() -> str:
  """OpenJarvis DSPy-style learning loop: inspects local SQLite trace history to refine prompt rules."""
  global learned_trace_optimizations
  history = pull_recent_db_chat_history(10)
  if not history:
    return "Not enough local trace data yet to run DSPy skill optimization."

  user_queries = [h["content"] for h in history if h["role"] == "user"]
  joined_q = " | ".join(user_queries[-5:])

  opt_prompt = (
      "Analyze these recent user queries from local trace history:"
      f" {joined_q}\nWrite a 1-sentence behavioral optimization rule to serve"
      " this user better (e.g., preferred language, conciseness, or technical"
      " depth)."
  )
  rule = call_ollama_with_telemetry(
      [
          {"role": "system", "content": "You are a DSPy Prompt Optimizer."},
          {"role": "user", "content": opt_prompt},
      ],
      agent_tag="dspy_optimizer",
  )
  learned_trace_optimizations = f"\n[DSPy Learned Trace Rule]: {rule}"
  return f"⚡ **DSPy Trace Optimization Complete**\nLearned Rule Applied: *{rule}*"


def refresh_installed_models():
  """Reads which Ollama models are pulled on this machine."""
  global INSTALLED_MODELS
  if ollama is None:
    return INSTALLED_MODELS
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
  """Falls back to the other Qwen model if the preferred one isn't pulled."""
  if not INSTALLED_MODELS or preferred in INSTALLED_MODELS:
    return preferred
  for alt in (SMART_MODEL, FAST_MODEL):
    if alt in INSTALLED_MODELS:
      return alt
  return preferred


def pick_model(agent_tag: str, user_phrase: str = "") -> str:
  """Router: 0.5b for quick simple replies, 1.5b when quality matters."""
  if model_mode == "fast":
    return FAST_MODEL
  if model_mode == "smart":
    return SMART_MODEL
  if agent_tag in SMART_AGENTS:
    return SMART_MODEL
  if agent_tag in FAST_AGENTS:
    return FAST_MODEL
  # Default chat: short plain-English -> fast; long or Hindi/Hinglish -> smart
  if len(user_phrase.split()) > 12 or is_hinglish_or_hindi(user_phrase):
    return SMART_MODEL
  return FAST_MODEL


def call_ollama_with_telemetry(
    messages_payload,
    agent_tag="orchestrator",
    temperature=0.3,
    max_tokens=None,
    model=None,
    num_ctx=None,
) -> str:
  """
    Executes local Ollama inference while measuring Intelligence Per Watt metrics:
    Latency (ms), Tokens/sec, CPU Power Draw (Watts), Energy (Joules), and GFLOPs.
    """
  global last_query_telemetry, ACTIVE_OLLAMA_MODEL
  if ollama is None:
    raise RuntimeError(
        "Python package 'ollama' is not installed. Run: pip install ollama"
    )

  chosen = resolve_model(model or pick_model(agent_tag))
  max_tokens = max_tokens or TOKEN_LIMITS.get(agent_tag, 180)
  num_ctx = num_ctx or CTX_BY_TAG.get(agent_tag, 2048)
  repeat_penalty = 1.1 if agent_tag in ("live_web", "deep_research") else 1.25

  t_start = time.perf_counter()
  cpu_start = psutil.cpu_percent(interval=None)

  response = ollama.chat(
      model=chosen,
      messages=messages_payload,
      keep_alive=KEEP_ALIVE,
      options={
          "temperature": temperature,
          "num_ctx": num_ctx,
          "num_thread": OLLAMA_THREADS,
          "repeat_penalty": repeat_penalty,
          "num_predict": max_tokens,
      },
  )

  t_end = time.perf_counter()
  cpu_end = psutil.cpu_percent(interval=None)

  elapsed_s = max(t_end - t_start, 0.01)
  latency_ms = round(elapsed_s * 1000, 1)

  reply = response["message"]["content"].strip()
  out_tokens = response.get("eval_count", max(len(reply.split()), 1))
  tps = round(out_tokens / elapsed_s, 1)

  # Intelligence Per Watt Estimation (15W base + 30W dynamic CPU load scaling)
  avg_cpu = max((cpu_start + cpu_end) / 2.0, 15.0)
  est_watts = round(12.0 + (avg_cpu / 100.0) * 28.0, 1)
  energy_joules = round(est_watts * elapsed_s, 2)
  # ~2 GFLOPs per parameter-billion per generated token
  gflops = round(
      (out_tokens * 2.0 * MODEL_PARAMS_B.get(chosen, 1.5)) / elapsed_s, 1
  )

  ACTIVE_OLLAMA_MODEL = chosen
  last_query_telemetry = {
      "latency_ms": latency_ms,
      "tokens_per_sec": tps,
      "estimated_watts": est_watts,
      "energy_joules": energy_joules,
      "gflops": gflops,
      "agent_used": agent_tag,
      "model": chosen,
  }
  print(f"[LLM] {chosen} | {agent_tag} | {latency_ms} ms | {tps} tok/s")
  return reply


def warmup_models():
  """Loads both Qwen models into RAM at startup so the first query is fast."""
  if ollama is None:
    print("[-] 'ollama' package missing. Run: pip install ollama")
    return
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
# HARDWARE & MULTIMODAL HELPERS
# =====================================================================


def unlock_nearby_phone():
  global phone_unlock_status
  phone_unlock_status = "PHONE UNLOCK: CONNECTING VIA WIFI..."
  try:
    phone_ip = "10.182.205.212"
    subprocess.run(
        ["adb", "connect", f"{phone_ip}:5555"],
        capture_output=True,
        text=True,
        timeout=3,
    )
    subprocess.run(
        ["adb", "-s", f"{phone_ip}:5555", "shell", "input", "keyevent", "224"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(0.4)
    subprocess.run(
        [
            "adb",
            "-s",
            f"{phone_ip}:5555",
            "shell",
            "input",
            "swipe",
            "500",
            "1500",
            "500",
            "500",
            "200",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    reply = "Wi-Fi ADB executed: screen awakened and swipe sent."
    speak_text(reply)
    phone_unlock_status = "PHONE UNLOCK: WIFI SWIPE SENT"
    return reply
  except Exception as e:
    phone_unlock_status = "PHONE UNLOCK: ERROR"
    return f"Unlock failed: {str(e)}"


def generate_ai_image(prompt_text):
  # Cleans up common trigger words to extract the core subject
  clean_prompt = re.sub(
      r"\b(generate|create|make|draw|show|me|an|image|picture|of|photo|banao|tasveer)\b",
      "",
      prompt_text,
      flags=re.IGNORECASE,
  ).strip()
  if not clean_prompt:
    clean_prompt = "cyberpunk futuristic holographic AI core glowing cyan neon"

  encoded_prompt = urllib.parse.quote(clean_prompt)
  seed = int(time.time())
  # Utilizing Pollinations AI free flux/stable-diffusion endpoint for instant image rendering
  image_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&seed={seed}&nologo=true&model=flux"

  reply = f"Image generated for: '{clean_prompt}'."
  return {"text": reply, "image_url": image_url}


def hand_gesture_tracking_worker():
  global gesture_action_status, running
  try:
    import mediapipe as mp  # type: ignore[import-not-found]

    mp_hands = mp.solutions.hands
    hands = mp_hands.Hands(
        min_detection_confidence=0.7, min_tracking_confidence=0.7
    )
    cap = cv2.VideoCapture(1)
    if not cap.isOpened():
      cap = cv2.VideoCapture(0)
    last_gesture_time = 0
    while running and cap.isOpened():
      ret, frame = cap.read()
      if not ret:
        time.sleep(0.1)
        continue
      frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
      results = hands.process(frame_rgb)
      if results.multi_hand_landmarks:
        for hand_landmarks in results.multi_hand_landmarks:
          lm = hand_landmarks.landmark
          if (
              lm[4].y < lm[3].y
              and lm[8].y > lm[5].y
              and lm[12].y > lm[9].y
          ):
            current_time = time.time()
            if current_time - last_gesture_time > 4.0:
              last_gesture_time = current_time
              gesture_action_status = "GESTURE: THUMBS UP DETECTED"
              unlock_nearby_phone()
      time.sleep(0.05)
    cap.release()
  except Exception:
    gesture_action_status = "GESTURE ENGINE: INACTIVE"


threading.Thread(target=hand_gesture_tracking_worker, daemon=True).start()


# --- Conversational Live Loop Engine ---
def run_live_conversation(user_phrase):
  phrase_clean = user_phrase.strip()
  phrase_lower = phrase_clean.lower()
  if not phrase_clean:
    return "Haan, main sun rahi hoon."

  if is_time_or_date_query(phrase_lower):
    reply = format_time_response(phrase_lower)
    log_transaction_to_db("user", phrase_clean, "live_voice_clock")
    log_transaction_to_db("assistant", reply, "live_voice_clock", 0.0, 0.0)
    return reply

  dt_info = get_current_datetime_info()

  if stank_mode_active:
    live_system_instruction = (
        "You are J.E.S.S.I.C.A. in STANK MODE (CYBERSECURITY SPECIALIST"
        " CORE).\n"
        f"Current live system date & time: {dt_info['summary']}.\n"
        "Respond as an expert security engineer in 1-2 spoken sentences. Match"
        " the user's language."
    )
  else:
    live_system_instruction = (
        "You are J.E.S.S.I.C.A., an intelligent virtual assistant in a live"
        " voice conversation with Utkrisht.\n"
        f"Current live system date & time: {dt_info['summary']}.\n"
        "Answer directly in 1 short spoken sentence. If Hinglish, reply in"
        " conversational Hinglish."
    )

  raw_history = pull_recent_db_chat_history(2)
  live_mode = False
  if needs_live_data(phrase_lower):
    live_sources = fetch_live_comparison_sources(
        phrase_clean, max_sites=2, max_chars_per_site=500
    )
    if live_sources:
      live_mode = True
      raw_history = []  # old replies may be stale
      live_system_instruction += (
          "\nUse ONLY these live web results to answer in 1-2 spoken"
          " sentences:\n"
          + "\n".join(
              f"- {s['title']}: {s['content'] or s['snippet']}"
              for s in live_sources
          )
      )
  messages_payload = (
      [{"role": "system", "content": live_system_instruction + VOICE_STYLE}]
      + raw_history
      + [{"role": "user", "content": phrase_clean}]
  )

  try:
    reply = call_ollama_with_telemetry(
        messages_payload,
        agent_tag="live_voice",
        temperature=0.2 if stank_mode_active else 0.5,
        max_tokens=110 if live_mode else 90,
        model=pick_model("live_web" if live_mode else "live_voice", phrase_clean),
        num_ctx=3072 if live_mode else 2048,
    )
    log_transaction_to_db("user", phrase_clean, "live_voice")
    log_transaction_to_db(
        "assistant",
        reply,
        "live_voice",
        last_query_telemetry["latency_ms"],
        last_query_telemetry["estimated_watts"],
    )
    return reply
  except Exception as e:
    print(f"[-] Live loop error: {e}")
    return "Main sun rahi hoon, boliye."


# =====================================================================
# MAIN MULTI-AGENT HYBRID INFERENCE DISPATCHER
# =====================================================================


def run_hybrid_inference(user_phrase, speak_locally=False):
  global is_system_online, stank_mode_active, active_agent_mode, model_mode
  phrase_lower = user_phrase.lower().strip()
  dt_info = get_current_datetime_info()

  # --- Vyuh Automation Trigger ---
  if any(
      phrase in phrase_lower
      for phrase in ["activate vyuh", "open vyuh", "launch vyuh", "activate view"]
  ):
    target_url = "https://vyuh-threat-detection.vercel.app/"
    webbrowser.open(target_url)
    reply = (
        "Vyuh threat detection platform activated and launched in your"
        " browser."
    )
    log_transaction_to_db("user", user_phrase, "vyuh_automation")
    log_transaction_to_db("assistant", reply, "vyuh_automation", 0.0, 0.0)
    return {"text": reply, "image_url": None}

  # 1. System State Commands
  if any(
      cmd in phrase_lower
      for cmd in ["go offline", "sleep mode", "standby mode", "turn off", "so jao"]
  ):
    is_system_online = False
    reply = (
        "J.E.S.S.I.C.A. offline mode me ja rahi hai. Jagane ke liye 'wake up'"
        " bole."
    )
    if speak_locally:
      speak_text(reply)
    return {"text": reply, "image_url": None}

  if any(
      cmd in phrase_lower
      for cmd in [
          "wake up",
          "go online",
          "turn on",
          "activate system",
          "hello jessica",
          "jaago",
      ]
  ):
    is_system_online = True
    reply = (
        "Systems initialized. J.E.S.S.I.C.A. online hai aur taiyar hai."
    )
    if speak_locally:
      speak_text(reply)
    return {"text": reply, "image_url": None}

  if not is_system_online:
    return {
        "text": (
            "System abhi OFFLINE hai. 'wake up' bole ya dashboard par click"
            " kare."
        ),
        "image_url": None,
    }

  # Model switching by text/voice: auto | fast | smart
  for _cmd, _mode in (
      ("use fast model", "fast"),
      ("use smart model", "smart"),
      ("use auto model", "auto"),
  ):
    if _cmd in phrase_lower:
      model_mode = _mode
      reply = (
          f"Model mode set to {_mode.upper()} (fast={FAST_MODEL},"
          f" smart={SMART_MODEL})."
      )
      if speak_locally:
        speak_text(reply)
      return {"text": reply, "image_url": None}

  # Direct deterministic time/date response using host system clock
  if is_time_or_date_query(phrase_lower):
    reply = format_time_response(phrase_lower)
    if speak_locally:
      speak_text(reply)
    log_transaction_to_db("user", user_phrase, "system_clock")
    log_transaction_to_db("assistant", reply, "system_clock", 0.0, 0.0)
    return {"text": reply, "image_url": None}

  # 2. Direct OpenJarvis Preset / Skill Triggers
  if any(
      k in phrase_lower
      for k in [
          "morning digest",
          "daily briefing",
          "subah ki khabar",
          "morning briefing",
      ]
  ):
    reply = run_morning_digest_agent()
    return {"text": reply, "image_url": None}

  if any(
      k in phrase_lower
      for k in ["optimize skills", "dspy optimize", "learn from traces"]
  ):
    reply = optimize_skills_from_traces()
    return {"text": reply, "image_url": None}

  if any(
      k in phrase_lower
      for k in [
          "generate image",
          "create image",
          "draw an image",
          "picture of",
          "photo banao",
          "tasveer",
      ]
  ):
    return generate_ai_image(user_phrase)

  if any(
      keyword in phrase_lower
      for keyword in ["weather", "forecast", "temperature", "mausam"]
  ):
    w_rep = get_current_weather()
    return {"text": w_rep, "image_url": None}

  if any(
      cmd in phrase_lower
      for cmd in ["shutdown", "exit", "quit jessica", "power down"]
  ):
    speak_text("Powering down system modules. Alvida.")
    time.sleep(1.8)
    trigger_system_shutdown()

  elif any(
      cmd in phrase_lower
      for cmd in ["unlock phone", "unlock device", "open the phone", "phone kholo"]
  ):
    return {"text": unlock_nearby_phone(), "image_url": None}

  elif any(
      silent_cmd in phrase_lower
      for silent_cmd in ["shut up", "stop talking", "be quiet", "silence", "chup"]
  ):
    stop_all_speech()
    return {"text": "Speech muted.", "image_url": None}

  elif (
      "youtube" in phrase_lower
      or "play" in phrase_lower
      or "chalao" in phrase_lower
  ):
    if check_internet_connection():
      video_query = (
          re.sub(
              r"\b(jessica|play|search|for|on|youtube|song|bgm|track|video|chalao|bajao|gana)\b",
              "",
              phrase_lower,
          ).strip()
          or "music"
      )
      webbrowser.open(
          "https://www.youtube.com/results?search_query="
          f"{urllib.parse.quote(video_query)}"
      )
      reply = f"YouTube par '{video_query}' play kiya ja raha hai."
    else:
      reply = "Network connection uplabdh nahi hai."
    return {"text": reply, "image_url": None}

  # 3. STANK Mode Toggle
  if any(
      cmd in phrase_lower
      for cmd in ["stank mode on", "activate stank mode", "turn on stank"]
  ):
    stank_mode_active = True
    reply = (
        "S.T.A.N.K. Mode active. Cybersecurity Specialist Core online. Ready"
        " for vulnerability auditing and defense."
    )
    return {"text": reply, "image_url": None}

  if any(
      cmd in phrase_lower
      for cmd in ["stank mode off", "deactivate stank mode", "turn off stank"]
  ):
    stank_mode_active = False
    reply = (
        "S.T.A.N.K. Mode deactivated. Returning to OpenJarvis multi-agent"
        " mode."
    )
    return {"text": reply, "image_url": None}

  # 4. Determine Effective OpenJarvis Agent Mode
  effective_agent = active_agent_mode
  if effective_agent == "orchestrator":
    if any(
        w in phrase_lower
        for w in ["run code", "execute python", "script", "calculate", "codeact"]
    ):
      effective_agent = "code_assistant"
    elif any(
        w in phrase_lower
        for w in ["research", "citations", "search web", "deep dive", "document"]
    ):
      effective_agent = "deep_research"
    elif needs_live_data(phrase_lower):
      effective_agent = "live_web"  # current info -> real web, not stored data
    elif any(
        w in phrase_lower for w in ["step by step", "reason", "analyze", "react"]
    ):
      effective_agent = "native_react"

  # 5. Build Context & Execute Selected Agent Pipeline
  raw_history = pull_recent_db_chat_history(2)
  rag_context = search_local_docs_rag(user_phrase)
  time_header = f"[Current System Date & Time: {dt_info['summary']}]\n"
  live_sources = []

  try:
    if stank_mode_active:
      sys_prompt = (
          f"{time_header}{CYBERSECURITY_EXPERT_PROMPT}{learned_trace_optimizations}"
      )
      tag = "stank_sec_ops"
      user_content = (
          f"{user_phrase}\n\n[System Telemetry: CPU {psutil.cpu_percent()}%, RAM"
          f" {psutil.virtual_memory().percent}%]"
      )

    elif effective_agent == "morning_digest":
      return {"text": run_morning_digest_agent(), "image_url": None}

    elif effective_agent == "deep_research":
      web_results = search_web_duckduckgo(user_phrase)
      sys_prompt = (
          f"{time_header}You are the OpenJarvis Deep Research Agent. Synthesize"
          " findings across the provided Web Sources and Local Docs. Always"
          " cite sources inline like [Web Source 1] or [Local Memory]."
          + VOICE_STYLE + learned_trace_optimizations
      )
      user_content = (
          f"Query: {user_phrase}\n\nWeb Evidence:\n{web_results}\n\nLocal"
          f" Docs:\n{rag_context}"
      )
      tag = "deep_research"

    elif effective_agent == "live_web":
      live_sources = fetch_live_comparison_sources(
          user_phrase, max_sites=3, max_chars_per_site=700
      )
      if not live_sources:
        return {
            "text": (
                "Live web se data nahi mil paya (internet ya search issue)."
                " Purana stored data use nahi kar rahi hoon."
            ),
            "image_url": None,
        }
      sys_prompt = (
          f"{time_header}You are J.E.S.S.I.C.A. Answer ONLY from the live web"
          " sources in the user message. Be brief. If the sources lack the"
          " answer, say so. Match the user's language (English/Hinglish)."
      )
      user_content = build_live_prompt(user_phrase, live_sources)
      raw_history = []  # earlier replies may be stale; don't feed them back
      tag = "live_web"

    elif effective_agent == "code_assistant":
      sys_prompt = (
          f"{time_header}You are the OpenJarvis CodeAct Agent. Write a clean,"
          " self-contained Python snippet inside ```python ... ``` to solve the"
          " user's request, followed by a 1-sentence explanation."
          + learned_trace_optimizations
      )
      user_content = user_phrase
      tag = "code_assistant"

    elif effective_agent == "native_react":
      sys_prompt = (
          f"{time_header}You are the OpenJarvis ReAct Agent. Format your"
          " response strictly as:\n**Thought:** (your reasoning)\n**Action:**"
          " (skill/tool used from: web_search, local_rag,"
          " system_audit)\n**Answer:** (final concise answer matching the"
          " user's language: English/Hinglish)." + learned_trace_optimizations
      )
      user_content = f"{user_phrase}\n\nAvailable Context:\n{rag_context}"
      tag = "native_react"

    else:
      sys_prompt = (
          f"{time_header}You are J.E.S.S.I.C.A., an AI personal assistant"
          " developed by Utkrisht Verma, enhanced with OpenJarvis.\nRULES:\n1."
          " Respond directly in 1-2 natural, concise sentences.\n2. If the user"
          " writes in Hinglish (e.g., 'tum kya kr skti ho'), reply"
          " conversationally in fluent Hinglish.\n3. NEVER act as a"
          " dictionary. Wrap code in markdown codeblocks."
          + learned_trace_optimizations
      )
      user_content = (
          f"{user_phrase}\n{rag_context if 'No matching' not in rag_context else ''}"
      )
      tag = effective_agent

    messages_payload = (
        [{"role": "system", "content": sys_prompt}]
        + raw_history
        + [{"role": "user", "content": user_content}]
    )
    reply = call_ollama_with_telemetry(
        messages_payload,
        agent_tag=tag,
        temperature=0.2 if stank_mode_active else 0.4,
        max_tokens=TOKEN_LIMITS.get(tag, 220),
        model=pick_model(tag, user_phrase),
        num_ctx=CTX_BY_TAG.get(tag, 2048),
    )

    # If CodeAct agent generated Python code and user asked to run/execute it, run in sandbox
    if effective_agent == "code_assistant" and any(
        k in phrase_lower for k in ["run", "execute", "calculate", "output"]
    ):
      code_match = re.search(r"```python\n(.*?)```", reply, re.DOTALL)
      if code_match:
        sandbox_out = execute_codeact_sandbox(code_match.group(1))
        reply = f"{reply}\n\n{sandbox_out}"

    if speak_locally:
      speak_text(reply)

    if tag == "live_web" and live_sources:
      reply += "\n\nSources:\n" + "\n".join(f"- {s['url']}" for s in live_sources)

    log_transaction_to_db("user", user_phrase, tag)
    log_transaction_to_db(
        "assistant",
        reply,
        tag,
        last_query_telemetry["latency_ms"],
        last_query_telemetry["estimated_watts"],
    )
    return {"text": reply, "image_url": None}

  except Exception as e:
    traceback.print_exc()
    fallback_msg = (
        f"Inference notice: {e}. Ensure 'ollama serve' is running with"
        f" {ACTIVE_OLLAMA_MODEL}."
    )
    return {"text": fallback_msg, "image_url": None}


def telemetry_metrics_worker():
  global live_telemetry_metrics, running
  while running:
    try:
      live_telemetry_metrics["cpu"] = psutil.cpu_percent(interval=1)
      live_telemetry_metrics["ram"] = psutil.virtual_memory().percent
    except Exception:
      pass
    time.sleep(1)


threading.Thread(target=telemetry_metrics_worker, daemon=True).start()

# =====================================================================
# FLASK API ENDPOINTS
# =====================================================================


@app.route("/")
def home():
  dt_info = get_current_datetime_info()
  return jsonify({
      "status": "ONLINE" if is_system_online else "OFFLINE",
      "system": "J.E.S.S.I.C.A. + OpenJarvis Local-First Stack",
      "current_datetime": dt_info["summary"],
      "active_model": ACTIVE_OLLAMA_MODEL,
      "model_mode": model_mode,
      "fast_model": FAST_MODEL,
      "smart_model": SMART_MODEL,
      "active_agent": active_agent_mode,
      "stank_mode": stank_mode_active,
      "skills": list(SKILLS_REGISTRY.keys()),
      "telemetry": last_query_telemetry,
  })


@app.route("/api/tts", methods=["POST"])
def api_tts():
  """Deep voice for the orb. The metallic effect is added in the browser."""
  text = _clean_for_speech((request.get_json(silent=True) or {}).get("text", ""))[:1500]
  if not text:
    return jsonify({"error": "No text"}), 400
  voice = "hi-IN-MadhurNeural" if is_hinglish_or_hindi(text) else "en-US-ChristopherNeural"

  async def synth():
    audio = bytearray()
    async for chunk in edge_tts.Communicate(text, voice, pitch="-22Hz", rate="-10%").stream():
      if chunk.get("type") == "audio":
        audio.extend(chunk["data"])
    return bytes(audio)

  try:
    return Response(asyncio.run(synth()), mimetype="audio/mpeg")
  except Exception as e:
    return jsonify({"error": f"TTS failed: {e}"}), 502


@app.route("/api/command", methods=["POST"])
def handle_command():
  global is_system_online, stank_mode_active, active_agent_mode, model_mode
  data = request.json or {}
  user_query = data.get("command", "").strip()

  if "is_online" in data:
    is_system_online = bool(data["is_online"])
  if "stank_mode" in data:
    stank_mode_active = bool(data["stank_mode"])
  if "agent_mode" in data and data["agent_mode"]:
    active_agent_mode = data["agent_mode"]
  if data.get("model_mode") in ("auto", "fast", "smart"):
    model_mode = data["model_mode"]

  if not user_query:
    return jsonify(
        {"status": "error", "response": "Empty command received."}
    ), 400

  print(
      f"[+] Command: '{user_query}' | Agent: {active_agent_mode} | STANK:"
      f" {stank_mode_active}"
  )
  result = run_hybrid_inference(user_query, speak_locally=False)

  if isinstance(result, str):
    result = {"text": result, "image_url": None}

  audio_b64, audio_mime, tts_ms = None, None, 0.0
  if data.get("want_audio"):
    t_tts = time.perf_counter()
    audio_b64, audio_mime, _ = generate_reply_audio(
        result["text"], data.get("voice")
    )
    tts_ms = round((time.perf_counter() - t_tts) * 1000, 1)

  return jsonify({
      "status": "success",
      "audio_b64": audio_b64,
      "audio_mime": audio_mime,
      "tts_ms": tts_ms,
      "query": user_query,
      "response": result["text"],
      "image_url": result.get("image_url"),
      "is_system_online": is_system_online,
      "stank_mode_active": stank_mode_active,
      "active_agent": active_agent_mode,
      "model_mode": model_mode,
      "active_model": ACTIVE_OLLAMA_MODEL,
      "telemetry": last_query_telemetry,
  })


@app.route("/api/optimize", methods=["POST"])
def handle_optimize():
  msg = optimize_skills_from_traces()
  return jsonify({
      "status": "success",
      "response": msg,
      "telemetry": last_query_telemetry,
  })


@app.route("/api/call_free", methods=["POST"])
def handle_call_free():
  global is_system_online
  is_system_online = True
  data = request.json or {}
  user_prompt = data.get("prompt", "").strip()

  if not user_prompt:
    return jsonify(
        {"status": "error", "response": "Empty prompt received."}
    ), 400

  reply_text = run_live_conversation(user_prompt)

  audio_b64, audio_mime, _ = generate_reply_audio(
      reply_text, data.get("voice")
  )
  return jsonify({
      "status": "success" if audio_b64 else "partial",
      "reply": reply_text,
      "audio_b64": audio_b64,
      "audio_mime": audio_mime,
      "is_system_online": is_system_online,
      "telemetry": last_query_telemetry,
  })


@app.route("/api/status", methods=["GET"])
def get_status():
  dt_info = get_current_datetime_info()
  return jsonify({
      "status": "SYSTEM INSTANTIATED",
      "current_datetime": dt_info["summary"],
      "is_system_online": is_system_online,
      "internet_connected": check_internet_connection(),
      "stank_mode": stank_mode_active,
      "active_model": ACTIVE_OLLAMA_MODEL,
      "model_mode": model_mode,
      "fast_model": FAST_MODEL,
      "smart_model": SMART_MODEL,
      "active_agent": active_agent_mode,
      "voice_hindi": "Kalpana",
      "voice_english": "Microsoft Zira",
      "cpu": live_telemetry_metrics["cpu"],
      "ram": live_telemetry_metrics["ram"],
      "telemetry": last_query_telemetry,
  })


@app.route("/api/voices", methods=["GET", "POST"])
def handle_voices():
  """GET: list voices. POST {"engine": "kokoro"|"edge"}: switch engine."""
  global TTS_ENGINE
  if request.method == "POST":
    engine = str((request.json or {}).get("engine", TTS_ENGINE)).lower()
    if engine in ("kokoro", "edge"):
      TTS_ENGINE = engine
  return jsonify({
      "engine": TTS_ENGINE,
      "kokoro_available": KOKORO_AVAILABLE,
      "english": KOKORO_ENGLISH_VOICES,
      "hindi": KOKORO_HINDI_VOICES,
      "defaults": {"english": DEFAULT_EN_VOICE, "hindi": DEFAULT_HI_VOICE},
  })


@app.route("/api/voice_preview", methods=["POST"])
def handle_voice_preview():
  data = request.json or {}
  text = data.get("text") or "Hello, I am Jessica. This is my new voice."
  audio_b64, audio_mime, engine = generate_reply_audio(text, data.get("voice"))
  return jsonify({
      "status": "success" if audio_b64 else "error",
      "audio_b64": audio_b64,
      "audio_mime": audio_mime,
      "engine": engine,
      "voice": data.get("voice"),
  })


# --- Optional OpenVINO device detection (carried over from server.py) ---
try:
  import openvino as ov

  OV_DEVICES = list(ov.Core().available_devices)
except Exception:
  OV_DEVICES = []
TARGET_DEVICE = "NPU" if "NPU" in OV_DEVICES else "CPU"


@app.route("/api/npu-status", methods=["GET"])
def npu_status():
  # Detection only: Ollama inference itself runs on CPU/GPU, not on the NPU.
  return jsonify({
      "status": "online",
      "active_device": TARGET_DEVICE,
      "available_accelerators": OV_DEVICES,
  })


@app.route("/api/models", methods=["GET", "POST"])
def handle_models():
  """GET: model info. POST {"mode": "auto|fast|smart"}: switch routing mode."""
  global model_mode
  if request.method == "POST":
    data = request.json or {}
    mode = str(data.get("mode", model_mode)).lower()
    if mode in ("auto", "fast", "smart"):
      model_mode = mode
  refresh_installed_models()
  return jsonify({
      "status": "success",
      "model_mode": model_mode,
      "fast_model": FAST_MODEL,
      "smart_model": SMART_MODEL,
      "installed": sorted(INSTALLED_MODELS),
      "active_model": ACTIVE_OLLAMA_MODEL,
  })


if __name__ == "__main__":
  port = int(os.getenv("PORT", "5000"))
  print(
      "[+] J.E.S.S.I.C.A. OpenJarvis Server running on"
      f" http://0.0.0.0:{port}"
  )
  app.run(host="0.0.0.0", port=port, debug=False)