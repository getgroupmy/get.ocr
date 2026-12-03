#!/bin/bash
# Check that the service is reachable from outside at its public address, and that the API and
# the console ask for a key and a token. Run on the Mac mini after adding the public hostname in Cloudflare.
#   ./scripts/check_public.sh ocr.getcdn.link
set -uo pipefail
HOST="${1:-}"; [ -n "$HOST" ] || { echo "Usage: $0 <public hostname>, for example: $0 ocr.getcdn.link"; exit 1; }
HOST="${HOST#https://}"; HOST="${HOST%%/*}"
WHO="$(CDPATH= cd -- "$(dirname "$0")" && pwd)/who_answers.sh"  # says which service answers: this one, another, or nothing
ok=1
say() { printf '%s %s\n' "$1" "$2"; }
# The HTTP status an address answers with; 000 where there is no answer. The settings file some keep for curl in
# their home folder is read here (it may name the proxy that leads outside), so two settings in it are undone: a
# redirect is not followed, and an error status is still told. (A file that sets head or dump-header still changes
# what is told here.)
status() {
  local code
  code="$(curl -s --no-location --no-fail -m 20 -o /dev/null -w '%{http_code}' "$@" || true)"
  echo "${code:-000}"
}
[ -f "$WHO" ] || { echo "No $WHO beside this script: run it from the checkout (./scripts/check_public.sh), not through a link or a copy."; exit 1; }
PORT="$(bash "$WHO" --port)" || exit 1  # OCR_PORT, else the port it is installed on, else 8090

# One try, with time for the slowest answer the service gives: its first after a pause, with the model server not answering.
case "$(WHO_ANSWERS_TIMEOUT=10 bash "$WHO" --word "$PORT")" in
  ours) say "✓" "The service answers on this Mac (port $PORT)." ;;
  other) say "✗" "Another service answers on this Mac at port $PORT, not get.ocr. See what it says: ./scripts/who_answers.sh $PORT"; exit 1 ;;
  *) say "✗" "The service does not answer on this Mac at port $PORT. Start it first: ./scripts/install_service.sh"; exit 1 ;;
esac

code="$(status "https://$HOST/health")"
if [ "$code" = 200 ] && [ "$(WHO_ANSWERS_TIMEOUT=20 bash "$WHO" --word "https://$HOST")" = ours ]; then say "✓" "https://$HOST/health answers from outside."
else
  ok=0; say "✗" "https://$HOST/health answered $code, not this service."
  echo "    In Cloudflare Zero Trust > Networks > Tunnels > the tunnel that runs on this Mac > Public Hostname,"
  echo "    add: subdomain '${HOST%%.*}', domain '${HOST#*.}', service HTTP, URL localhost:$PORT. Then run this again."
fi

code="$(status "https://$HOST/admin")"
api="$(status "https://$HOST/admin/api/clients")"
case "$code/$api" in
  200/401) say "✓" "The console is at https://$HOST/admin and asks for a token." ;;
  404/*|403/*|302/*) say "✓" "The console is not reachable from outside (https://$HOST/admin answers $code)." ;;
  200/200) ok=0; say "✗" "The console's data is readable from outside without a token. Stop the service and tell whoever maintains it." ;;
  *) say "•" "https://$HOST/admin answered $code, its API $api." ;;
esac

code="$(status "https://$HOST/openapi.json")"
if [ "$code" = 200 ]; then say "•" "The API documentation (https://$HOST/docs) is open to anyone. To close it, add a Cloudflare rule as in the README."
else say "✓" "The API documentation is not open from outside (answers $code)."; fi

code="$(status -X POST "https://$HOST/v1/ocr")"
if [ "$code" = 401 ]; then say "✓" "The API asks for a key (a call without one answers 401)."
elif [ "$ok" = 1 ]; then ok=0; say "✗" "A call without a key answered $code; 401 was expected."; fi

[ "$ok" = 1 ] && echo "Ready: give an app the address https://$HOST and an API key from the console (API clients > New)." || exit 1
