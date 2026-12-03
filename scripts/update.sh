#!/bin/bash
# Update get.ocr on the Mac mini to the latest main and restart it.
#   ./scripts/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${OCR_PORT:-8090}"
WHO=./scripts/who_answers.sh  # says which service answers on a port: this one, another, or nothing
git fetch origin main
git checkout main
git merge --ff-only origin/main
.venv/bin/pip install -q -r requirements.txt
./scripts/get_models.sh | grep -v "^Done" || echo "! the optional models could not be fetched; the service runs without them"
echo "Restarting (asks for your Mac password)…"
sudo launchctl kickstart -k system/my.getride.ocr
# Only this service's own answer counts: another service on the port would answer too, and say all is well.
[ -f "$WHO" ] || { echo "No $WHO: this checkout is incomplete (see: git status)."; exit 1; }
for _ in $(seq 1 30); do
  case "$(bash "$WHO" --word "$PORT")" in
    ours) curl -s --noproxy 127.0.0.1 "127.0.0.1:$PORT/health"; echo; echo "✓ Updated to $(git log --oneline -1)"; exit 0 ;;
    other)
      bash "$WHO" "$PORT" || true
      echo "✗ The code is at $(git log --oneline -1), but get.ocr cannot take port $PORT: another service holds it."
      exit 1 ;;
  esac
  sleep 2
done
echo "✗ The server has not answered after 60 s. Last lines of server.log:"; tail -20 server.log; exit 1
