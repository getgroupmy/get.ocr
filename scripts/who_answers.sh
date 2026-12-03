#!/bin/bash
# Which service answers on a port of this Mac, or at an address: get.ocr, another service, or nothing.
#
#   ./scripts/who_answers.sh                      port 8090 (or OCR_PORT)
#   ./scripts/who_answers.sh 8091
#   ./scripts/who_answers.sh https://ocr.example.com
#   ./scripts/who_answers.sh --word 8090          one word, for the other scripts: ours | other | none
#
# Several services run on the Mac mini, each on its own port. One that is set to another's port cannot
# start there, and a script that only waits for "an answer" on the port takes the other service's answer
# for its own and reports that all is well. get.ocr's /health begins with "service": "get.ocr"; the
# scripts here that wait for it (install_service.sh, update.sh, check_public.sh) ask this one, and take
# no other answer for it.
#
# Exit status without --word: 0 get.ocr answers, 1 another service does, 2 nothing does.
set -uo pipefail

word=0
if [ "${1:-}" = "--word" ]; then word=1; shift; fi
at="${1:-${OCR_PORT:-8090}}"
wait="${WHO_ANSWERS_TIMEOUT:-5}"
case "$at" in
  http://*|https://*)
    url="${at%/}/health"
    body="$(curl -s -m "$wait" "$url" 2>/dev/null || true)" ;;
  *)
    # A port of this Mac, at the address get.ocr listens on. Not "localhost": that name also means ::1, where
    # another program may listen on the same port number without being in get.ocr's way. Never through a proxy.
    url="http://127.0.0.1:$at/health"
    body="$(curl -s --noproxy 127.0.0.1 -m "$wait" "$url" 2>/dev/null || true)" ;;
esac

named='"service"[[:space:]]*:'
ours='"service"[[:space:]]*:[[:space:]]*"get\.ocr"'
before='"engine"[[:space:]]*:[[:space:]]*"pp-ocr"'  # get.ocr before it named itself: no "service" at all
if [ -z "$body" ]; then
  who=none
elif grep -Eq "$ours" <<<"$body"; then
  who=ours
elif ! grep -Eq "$named" <<<"$body" && grep -Eq "$before" <<<"$body"; then
  who=ours
else
  who=other
fi

if [ "$word" = 1 ]; then echo "$who"; exit 0; fi
case "$who" in
  ours) echo "✓ get.ocr answers at $url"; exit 0 ;;
  none) echo "• Nothing answers at $url"; exit 2 ;;
  *)
    echo "✗ Another service answers at $url, not get.ocr. It says:"
    echo "    $(tr '\n\r' '  ' <<<"${body:0:200}")"
    exit 1 ;;
esac
