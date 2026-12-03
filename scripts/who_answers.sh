#!/bin/bash
# Which service answers on a port of this Mac, or at an address: get.ocr, another service, or nothing.
#
#   ./scripts/who_answers.sh                      the port get.ocr is installed on
#   ./scripts/who_answers.sh 8091
#   ./scripts/who_answers.sh https://ocr.example.com   (or the name alone)
#   ./scripts/who_answers.sh --word 8090          one word, for the other scripts: ours | other | none
#   ./scripts/who_answers.sh --port               only the port asked when none is given: OCR_PORT, else the one
#                                                 get.ocr is installed on, else 8090
#
# Several services run on the Mac mini, each on its own port. A script that only waits for "an answer" on a
# port takes another service's answer for its own and reports that all is well. get.ocr's /health begins with
# "service": "get.ocr"; the scripts here that wait for it (install_service.sh, update.sh, check_public.sh) ask
# this one, and take no other answer for it.
#
# Exit status without --word: 0 get.ocr answers, 1 another service does, 2 nothing does. (64: OCR_PORT is no port.)
#
# The answer is judged inside bash, with no here-string and no grep: the bash every Mac has (3.2) writes a
# here-string to a temporary file first, and with the disk full that fails and takes the test of the answer with it.
set -uo pipefail

word=0; only_port=0
case "${1:-}" in --word) word=1; shift ;; --port) only_port=1; shift ;; esac

# The port when none is given. A get.ocr installed on a port of its own is asked there, not on 8090.
port="${OCR_PORT:-}"
plist=/Library/LaunchDaemons/my.getride.ocr.plist  # the startup job install_service.sh writes
if [ -z "$port" ] && [ -r "$plist" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      *'<string>--port</string><string>'*)
        port="${line#*<string>--port</string><string>}"; port="${port%%<*}"; break ;;
    esac
  done < "$plist"
  case "$port" in *[!0-9]*) port="" ;; esac
fi
port="${port:-8090}"
case "$port" in
  *[!0-9]*) echo "OCR_PORT must be a port number, not: $port" >&2; exit 64 ;;
esac
if [ "$only_port" = 1 ]; then echo "$port"; exit 0; fi

at="${1:-$port}"
wait="${WHO_ANSWERS_TIMEOUT:-5}"
direct=""
case "$at" in
  http://*|https://*) url="${at%/}/health" ;;
  *[!0-9]*) url="https://${at%/}/health" ;;  # a name, as check_public.sh takes one: its public address
  *)
    # A port of this Mac, at the address get.ocr listens on. Not "localhost": that name also means ::1, where
    # another program may listen on the same port number without being in get.ocr's way. Never through a proxy.
    url="http://127.0.0.1:$at/health"; direct=1 ;;
esac
# What comes back is the answer and, on a last line of its own, its HTTP status (000 where there was none): an
# answer with nothing in it is still an answer. --no-include: the answer alone, whatever a curl settings file says.
out="$(curl -s --no-include ${direct:+--noproxy 127.0.0.1} -m "$wait" -w '\n%{http_code}' "$url" 2>/dev/null || true)"
nl='
'
body="$out"; code=""
case "$out" in
  *"$nl"[0-9][0-9][0-9]) code="${out##*$nl}"; body="${out%$nl*}" ;;
esac

# get.ocr's own answer begins with its name, and is written without spaces. Looking for the name anywhere in the
# answer would take a service that only mentions get.ocr (one that lists what it depends on) for get.ocr itself.
if [ -z "$body" ]; then
  case "$code" in
    ''|000) who=none ;;
    *) who=other ;;  # a status and nothing after it (a redirect, a 403): something answers, and it is not get.ocr
  esac
else
  case "$body" in
    '{"service":"get.ocr"'*) who=ours ;;
    '{"status":"ok","engine":"pp-ocr"'*|'{"status":"degraded","engine":"pp-ocr"'*) who=ours ;;  # before it named itself
    *) who=other ;;
  esac
fi

if [ "$word" = 1 ]; then echo "$who"; exit 0; fi
case "$who" in
  ours) echo "✓ get.ocr answers at $url"; exit 0 ;;
  none) echo "• Nothing answers at $url"; exit 2 ;;
  *)
    echo "✗ Another service answers at $url, not get.ocr. It says:"
    if [ -n "$body" ]; then echo "    $(printf '%s' "${body:0:200}" | LC_ALL=C tr '\n\r' '  ')"
    else echo "    (HTTP $code, with nothing after it)"; fi
    exit 1 ;;
esac
