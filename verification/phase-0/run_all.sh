#!/usr/bin/env bash
# Runs every Phase 0 check and saves the output. See README.md for setup.
set -u
cd "$(dirname "$0")"
OUT="${1:-results}"; mkdir -p "$OUT"; rc=0
for s in db_checks queue_spike consistency; do
  python3 "$s.py" >"$OUT/$s.txt" 2>&1 || rc=1
  printf '%-14s %s\n' "$s" "$(grep '^RESULT' "$OUT/$s.txt" || echo 'NO RESULT: see output')"
done
exit $rc
