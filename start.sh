#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$ROOT_DIR/backend/.env"
ENV_EXAMPLE="$ROOT_DIR/backend/.env.example"
PORT="${PORT:-8000}"
OPEN_BROWSER=true
USE_DOCKER=false

for arg in "$@"; do
  case "$arg" in
    --docker) USE_DOCKER=true ;;
    --no-open) OPEN_BROWSER=false ;;
    -h|--help)
      echo "Usage: ./start.sh [--docker] [--no-open]"
      echo "  --docker   Start FastAPI + Redis using docker compose"
      echo "  --no-open  Do not auto-open browser"
      exit 0
      ;;
  esac
done

if [ ! -f "$ENV_FILE" ] && [ -f "$ENV_EXAMPLE" ]; then
  cp "$ENV_EXAMPLE" "$ENV_FILE"
  echo "Created backend/.env from backend/.env.example"
fi

if [ "$USE_DOCKER" = true ]; then
  echo "Starting TradeSense AI (FastAPI + Redis) via Docker Compose..."
  cd "$ROOT_DIR"
  if [ "$OPEN_BROWSER" = true ] && command -v open >/dev/null 2>&1; then
    (sleep 3 && open "http://localhost:${PORT}") &
  fi
  exec docker compose up --build
fi

UVICORN_BIN="$ROOT_DIR/.venv/bin/uvicorn"
if [ ! -x "$UVICORN_BIN" ]; then
  echo "Error: Virtual environment uvicorn not found at $UVICORN_BIN"
  echo "Run: python3 -m venv .venv && ./.venv/bin/pip install -r backend/requirements.txt"
  exit 1
fi

echo "Starting TradeSense AI Personal Workstation at http://localhost:${PORT}"
if [ "$OPEN_BROWSER" = true ] && command -v open >/dev/null 2>&1; then
  (sleep 2 && open "http://localhost:${PORT}") &
fi

cd "$ROOT_DIR"
PYTHONPATH="$ROOT_DIR/backend" exec "$UVICORN_BIN" app.main:app --host 0.0.0.0 --port "$PORT" --reload
