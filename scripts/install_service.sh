#!/bin/bash
# Run get.ocr as a macOS startup service (Mac mini), without Docker.
#
#   ./scripts/install_service.sh              install / reinstall
#   ./scripts/install_service.sh --uninstall  remove (back to starting it by hand)
#
# It starts at boot, before anyone logs in, runs as you (not root), and is
# restarted by macOS if it ever stops. Asks for your Mac password once (sudo).
# Port: 8090, so it sits beside get.ekyc (8080), or the one it is already installed on. Change with OCR_PORT=… in front.
set -euo pipefail

[ "$(uname)" = Darwin ] || { echo "This is for macOS (the Mac mini)."; exit 1; }
[ "$(id -u)" != 0 ] || { echo "Run it as yourself, not with sudo: it asks for the password itself."; exit 1; }

REPO="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
ME="$(id -un)"
APP=my.getride.ocr
DIR="/Library/LaunchDaemons"
WHO="$REPO/scripts/who_answers.sh"  # says which service answers on a port: this one, another, or nothing

stop() {
  sudo launchctl bootout "system/$APP" 2>/dev/null || true
  # bootout returns before the job is gone; bootstrapping too soon fails with error 5
  for _ in $(seq 1 20); do sudo launchctl print "system/$APP" >/dev/null 2>&1 || break; sleep 0.5; done
  sudo rm -f "$DIR/$APP.plist"
}

if [ "${1:-}" = "--uninstall" ]; then
  sudo -v
  stop
  echo "Removed. Start the server by hand again (see the README)."
  exit 0
fi

[ -x "$REPO/.venv/bin/uvicorn" ] || { echo "No $REPO/.venv/bin/uvicorn: set up the virtualenv first (README, Mac mini)."; exit 1; }
[ -f "$REPO/.env" ] || { echo "No $REPO/.env: create it first (README, Mac mini)."; exit 1; }
grep -q '^OCR_DATA_DIR=' "$REPO/.env" || { echo "Add OCR_DATA_DIR=./data to $REPO/.env first (README, Mac mini)."; exit 1; }
[ -f "$WHO" ] || { echo "No $WHO: this checkout is incomplete (see: git status)."; exit 1; }
PORT="$(bash "$WHO" --port)" || exit 1  # OCR_PORT, else the port it is installed on, else 8090

# Several services run on this Mac, each on its own port. Where another one answers on this port, say so
# before anything is changed, rather than install get.ocr there and wait for an answer.
ans=0; said="$(bash "$WHO" "$PORT")" || ans=$?  # 0 get.ocr, 1 another service, 2 nothing
if [ "$ans" = 1 ]; then
  echo "$said"
  free=""
  for p in 8091 8092 8093 8094 8095 8096 8097 8098 8099; do
    if [ "$(bash "$WHO" --word "$p")" = none ]; then free="$p"; break; fi
  done
  echo "Nothing was changed. Each service needs a port of its own: move the other one to another port, or install"
  echo "get.ocr on a free one${free:+, for example: OCR_PORT=$free ./scripts/install_service.sh}"
  echo "(and point the public hostname in Cloudflare at that port)."
  exit 1
fi

echo "Asking for your Mac password to install the startup service…"
sudo -v

TMP="$(mktemp)"
cat > "$TMP" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$APP</string>
  <key>UserName</key><string>$ME</string>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>ProgramArguments</key><array>
    <string>$REPO/.venv/bin/uvicorn</string><string>app.main:app</string>
    <string>--host</string><string>127.0.0.1</string><string>--port</string><string>$PORT</string>
    <string>--proxy-headers</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>HOME</key><string>$HOME</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$REPO/server.log</string>
  <key>StandardErrorPath</key><string>$REPO/server.log</string>
</dict></plist>
PLIST
plutil -lint "$TMP" >/dev/null
stop
sudo install -o root -g wheel -m 644 "$TMP" "$DIR/$APP.plist"
rm -f "$TMP"
for _ in 1 2 3 4 5; do
  sudo launchctl bootstrap system "$DIR/$APP.plist" 2>/dev/null && break
  sleep 2
done
sudo launchctl print "system/$APP" >/dev/null 2>&1 || sudo launchctl bootstrap system "$DIR/$APP.plist"  # shows the error
echo "✓ get.ocr installed as a startup service ($APP) on port $PORT"

# A server should come back after a power cut and not go to sleep.
sudo pmset -a autorestart 1 sleep 0 >/dev/null && echo "✓ Mac set to restart after a power failure and never sleep (display sleep unchanged)"
if fdesetup isactive >/dev/null 2>&1; then
  echo "! FileVault is on: after a reboot the Mac waits for your password at the login screen before anything starts."
fi

# Only this service's own answer counts: another service on the port would answer too, and say all is well.
# Another answer is no reason to stop waiting: on a Mac a program of the same user that listens on every address
# with the same port number can run beside get.ocr, and answers on 127.0.0.1 for as long as get.ocr is still starting.
printf "Waiting for the server"
began=$SECONDS; ans=2; said=""; other=""
for _ in $(seq 1 30); do
  ans=0; said="$(bash "$WHO" "$PORT")" || ans=$?
  case "$ans" in
    0)
      echo; curl -q -s --noproxy 127.0.0.1 "127.0.0.1:$PORT/health" || true; echo
      if [ -n "$other" ]; then
        echo "! While get.ocr was starting, this was seen on port $PORT:"
        echo "$other"
        echo "  It listens on the same port number as get.ocr. Give one of the two a port of its own."
      fi
      echo "✓ Running. It now starts by itself at boot and restarts if it stops."
      exit 0 ;;
    1) other="$said" ;;
  esac
  printf "."; sleep 2
done
echo
if [ "$ans" = 1 ]; then
  echo "$said"
  echo "✗ get.ocr is installed, but after $((SECONDS - began)) s it is still not get.ocr that answers on port $PORT. If the log"
  echo "  below says the address is already in use, another service holds the port: give one of the two a port of"
  echo "  its own (for get.ocr: OCR_PORT=… in front of this command), then run this again."
else
  echo "✗ The server has not answered after $((SECONDS - began)) s."
fi
echo "Last lines of $REPO/server.log:"; tail -20 "$REPO/server.log"
exit 1
