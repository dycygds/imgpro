#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

# Load .env if present
if [ -f .env ]; then
    set -a; source .env; set +a
fi

# Make sure data dir exists
mkdir -p data

echo "==> Installing dependencies..."
pip3 install --quiet --user -r requirements.txt 2>/dev/null || pip3 install --quiet -r requirements.txt

echo "==> Starting ImageOptim API..."
echo "    Docs:      http://localhost:${PORT:-8000}/docs"
echo "    Landing:   http://localhost:${PORT:-8000}/"

exec python3 main.py
