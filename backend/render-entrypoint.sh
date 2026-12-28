#!/bin/sh
set -eu

mkdir -p "$(dirname "${JESSICA_DB_FILE:-/var/data/jessica_memory.db}")"
mkdir -p "${OLLAMA_MODELS:-/var/data/ollama}" "${HF_HOME:-/var/data/hf-cache}"

ollama serve &
OLLAMA_PID=$!
trap 'kill "$OLLAMA_PID" 2>/dev/null || true' EXIT INT TERM

until ollama list >/dev/null 2>&1; do
  if ! kill -0 "$OLLAMA_PID" 2>/dev/null; then
    echo "Ollama exited before becoming ready." >&2
    wait "$OLLAMA_PID"
  fi
  sleep 2
done

ollama pull "${FAST_MODEL:-qwen2.5:0.5b}"
ollama pull "${SMART_MODEL:-qwen2.5:1.5b}"

exec python /app/backend/client.py
