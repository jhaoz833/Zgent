#!/bin/sh
set -e
cd "$(dirname "$0")"

printf '\n  Zgent Web - starting...\n\n'

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] python3 not found. Install Python 3.11+ first."
  exit 1
fi

if ! python3 -c "import httpx" >/dev/null 2>&1; then
  echo "Installing dependency httpx..."
  python3 -m pip install "httpx>=0.27"
fi

printf '\n  Open http://127.0.0.1:8765 in your browser.\n'
printf '  Keep this terminal open. Press Ctrl+C to stop.\n\n'
exec python3 -m zgent.server --port 8765
