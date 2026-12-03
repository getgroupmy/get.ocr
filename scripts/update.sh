#!/bin/bash
# Update get.ocr on the Mac mini to the latest main and restart it.
#   ./scripts/update.sh
set -euo pipefail
CDPATH= cd -- "$(dirname "$0")/.."
WHO=./scripts/who_answers.sh  # says which service answers on a port: this one, another, or nothing
[ -f "$WHO" ] || { echo "No $WHO: this checkout is incomplete (see: git status)."; exit 1; }
PORT="$(bash "$WHO" --port)" || exit 1  # OCR_PORT, else the port it is installed on, else 8090
git fetch origin main
git checkout main
git merge --ff-only origin/main
.venv/bin/pip install -q -r requirements.txt
./scripts/get_models.sh | grep -v "^Done" || echo "! the optional models could not be fetched; the service runs without them"
echo "Restarting (asks for your Mac password)…"
sudo launchctl kickstart -k system/my.getride.ocr
# Only this service's own answer counts: another service on the port would answer too, and say all is well.
# Another answer is no reason to stop waiting: on a Mac a program of the same user that listens on every address
# with the same port number can run beside get.ocr, and answers on 127.0.0.1 for as long as get.ocr is still starting.
began=$SECONDS; ans=2; said=""; other=""
for _ in $(seq 1 30); do
  ans=0; said="$(bash "$WHO" "$PORT")" || ans=$?  # 0 get.ocr, 1 another service, 2 nothing
  case "$ans" in
    0)
      curl -q -s --noproxy 127.0.0.1 "127.0.0.1:$PORT/health" || true; echo
      if [ -n "$other" ]; then
        echo "! While get.ocr was starting, this was seen on port $PORT:"
        echo "$other"
        echo "  It listens on the same port number as get.ocr. Give one of the two a port of its own."
      fi
      echo "✓ Updated to $(git log --oneline -1)"; exit 0 ;;
    1) other="$said" ;;
  esac
  sleep 2
done
if [ "$ans" = 1 ]; then
  echo "$said"
  echo "✗ The code is at $(git log --oneline -1) and get.ocr was restarted, but after $((SECONDS - began)) s"
  echo "  it is still not get.ocr that answers on port $PORT. If the log below says the address is already in use,"
  echo "  another service holds the port: give one of the two a port of its own."
else
  echo "✗ The server has not answered after $((SECONDS - began)) s."
fi
echo "Last lines of server.log:"; tail -20 server.log; exit 1
