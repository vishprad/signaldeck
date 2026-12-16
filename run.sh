#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
port="${SIGNALDECK_PORT:-8123}"
ollama_pid=
app_pid=
cleanup() {
  if [[ -n "$app_pid" ]]; then kill "$app_pid" 2>/dev/null || true; fi
  if [[ -n "$ollama_pid" ]]; then kill "$ollama_pid" 2>/dev/null || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
if [[ ! -x .venv/bin/python ]]; then python3 -m venv .venv; fi
if ! .venv/bin/python -c 'import fastapi, uvicorn, multipart' >/dev/null 2>&1; then
  .venv/bin/python -m pip install -r requirements.txt
fi
if [[ ! -x frontend/node_modules/.bin/vite ]]; then
  npm --prefix frontend ci --no-audit --no-fund
fi
npm --prefix frontend run build
if command -v ollama >/dev/null && ! curl -fsS --max-time 1 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  mkdir -p .local
  OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 ollama serve > .local/ollama.log 2>&1 &
  ollama_pid=$!
fi
printf 'SignalDeck is available at http://127.0.0.1:%s\n' "$port"
.venv/bin/python -m uvicorn signaldeck.app:create_app --factory --host 127.0.0.1 --port "$port" &
app_pid=$!
wait "$app_pid"
