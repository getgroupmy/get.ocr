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
# Exit status without --word: 0 get.ocr answers, 1 another service does, 2 nothing does. (64: what was given for a
# port is no port number.)
#
# The answer is judged inside bash, with no here-string and no grep: the bash every Mac has (3.2) writes a
# here-string to a temporary file first, and with the disk full that fails and takes the test of the answer with it.
set -uo pipefail

word=0; only_port=0
case "${1:-}" in --word) word=1; shift ;; --port) only_port=1; shift ;; esac

# A whole number from 1 to 65535. A larger one is taken by no one for what was meant: curl refuses it, and the
# server would listen on another port.
is_port() {
  case "$1" in ''|*[!0-9]*|??????*) return 1 ;; esac
  [ "$1" -ge 1 ] && [ "$1" -le 65535 ]
}

# The port when none is given. A get.ocr installed on a port of its own is asked there, not on 8090.
port="${OCR_PORT:-}"
plist="/Library/LaunchDaemons/my.getride.ocr.plist"  # the startup job install_service.sh writes
unread=""
if [ -z "$port" ] && [ -e "$plist" ]; then
  # What follows --port among the job's arguments: on the same line, as install_service.sh writes it, or on the
  # next, as a tool that writes the file anew lays it out.
  after=0
  if [ -r "$plist" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      if [ "$after" = 0 ]; then
        case "$line" in
          *'<string>--port</string>'*) after=1; line="${line#*<string>--port</string>}" ;;
          *) continue ;;
        esac
      fi
      case "$line" in *'<string>'*) port="${line#*<string>}"; port="${port%%<*}"; break ;; esac
    done < "$plist"
  fi
  is_port "$port" || { port=""; unread=1; }
fi
port="${port:-8090}"
is_port "$port" || { echo "OCR_PORT must be a port number from 1 to 65535, not: $port" >&2; exit 64; }
# said once, where the port is worked out for a script or for the owner, not at every turn of a wait
if [ -n "$unread" ] && { [ "$only_port" = 1 ] || [ $# -eq 0 ]; }; then
  echo "! get.ocr has a startup job ($plist), but no port could be read from it: asking $port." >&2
  echo "  If get.ocr runs on another port, put OCR_PORT=… in front." >&2
fi
if [ "$only_port" = 1 ]; then echo "$port"; exit 0; fi

at="${1:-$port}"
wait="${WHO_ANSWERS_TIMEOUT:-5}"
direct=""
case "$at" in  # (an address may come with /health on its end already, as check_public.sh prints it)
  http://*|https://*)  # (/health is cut off the end of a path only: a host that is itself named "health" keeps its name)
    at="${at%/}"; case "$at" in *://*/health) at="${at%/health}" ;; esac; url="$at/health" ;;
  *[!0-9]*) at="${at%/}"; url="https://${at%/health}/health" ;;  # a name, as check_public.sh takes one: its public address
  *)
    # A port of this Mac, at the address get.ocr listens on. Not "localhost": that name also means ::1, where
    # another program may listen on the same port number without being in get.ocr's way. Never through a proxy.
    is_port "$at" || { echo "A port is a number from 1 to 65535, not: $at" >&2; exit 64; }
    url="http://127.0.0.1:$at/health"; direct=1 ;;
esac
# What comes back is the answer and, on a last line of its own, its HTTP status (000 where there was none): an
# answer with nothing in it is still an answer. A port of this Mac is asked without the settings file some keep for
# curl in their home folder (-q, which has to stand first): a setting there can send every answer into a file, or
# follow a redirect to another service. An address is asked with that file, as the other requests of
# check_public.sh are (it may name the proxy that leads outside). Two settings in it are undone for an address:
# headers in front of the answer (--no-include), and every answer saved under the name its address ends in
# (remote-name-all: "-o -" sends this one to standard output all the same, and has to stand before the address).
# A file that sets output, remote-name or head still makes a healthy get.ocr at an address "another service":
# only -q leaves those out, and the proxy with them.
out="$(curl ${direct:+-q} -s --no-include -o - ${direct:+--noproxy 127.0.0.1} -m "$wait" -w '\n%{http_code}' "$url" 2>/dev/null || true)"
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
