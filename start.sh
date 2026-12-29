#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$ROOT_DIR/backend/.env"
ENV_EXAMPLE="$ROOT_DIR/backend/.env.example"
PORT="${PORT:-8000}"
HOST_BIND="127.0.0.1"
OPEN_BROWSER=true
USE_DOCKER=false
LAN_MODE=false

for arg in "$@"; do
  case "$arg" in
    --docker) USE_DOCKER=true ;;
    --lan) LAN_MODE=true; HOST_BIND="0.0.0.0" ;;
    --no-open) OPEN_BROWSER=false ;;
    -h|--help)
      echo "Usage: ./start.sh [--lan] [--docker] [--no-open]"
      echo "  --lan      Bind to 0.0.0.0 so you can open TradeSense AI privately from your phone on Wi-Fi / Tailscale"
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
if [ "$LAN_MODE" = true ]; then
  LAN_IP=""
  if command -v ipconfig >/dev/null 2>&1; then
    LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"
  fi
  if [ -n "$LAN_IP" ]; then
    echo "📱 Private Wi-Fi Phone URL : http://${LAN_IP}:${PORT}"
  fi
  if command -v tailscale >/dev/null 2>&1; then
    TS_IP="$(tailscale ip -4 2>/dev/null | head -n 1 || true)"
    if [ -n "$TS_IP" ]; then
      echo "🔐 Tailscale VPN Phone URL : http://${TS_IP}:${PORT}"
    fi
  fi
  if ! grep -Eq '^WORKSTATION_PIN="?[^"]+' "$ENV_FILE" 2>/dev/null; then
    echo "💡 Tip: Set WORKSTATION_PIN in backend/.env to require a PIN when accessing from your phone."
  fi
fi

if [ "$OPEN_BROWSER" = true ] && command -v open >/dev/null 2>&1; then
  (sleep 2 && open "http://localhost:${PORT}") &
fi

cd "$ROOT_DIR"
PYTHONPATH="$ROOT_DIR/backend" exec "$UVICORN_BIN" app.main:app --host "$HOST_BIND" --port "$PORT" --reload
