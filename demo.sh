#!/usr/bin/env bash
# Walk through the whole thing: build, answer, serve, ask, refuse, break.
# Usage: ./demo.sh [data-folder]   (default: ./data)
set -euo pipefail
DATA="${1:-data}"
PORT="${PORT:-8000}"

echo "== 1. Build the store from $DATA"
python3 run.py --data "$DATA" --out out

echo
echo "== 2. Serve the API on http://127.0.0.1:$PORT"
python3 -m dumroo.api --db out/store.sqlite --port "$PORT" &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 2

echo
echo "== 3. The research question"
curl -s "http://127.0.0.1:$PORT/research/metformin-hba1c" | python3 -m json.tool | head -40

echo
echo "== 4. A count by diagnosis and drug"
curl -s -X POST "http://127.0.0.1:$PORT/cohort/count" \
  -H 'Content-Type: application/json' \
  -d '{"diagnosis":["44054006"],"drug":"metformin","age_min":18}' | python3 -m json.tool

echo
echo "== 5. A count that would single out one patient (must be refused)"
curl -s -o /tmp/refused.json -w "HTTP %{http_code}\n" -X POST "http://127.0.0.1:$PORT/cohort/count" \
  -H 'Content-Type: application/json' \
  -d '{"lab":{"code":"4548-4","op":">","value":9.5}}'
cat /tmp/refused.json

echo
echo "== 6. Break it on purpose"
python3 tests/run_bad_input_tests.py --data "$DATA"

echo
echo "== 7. Self-audit"
python3 run.py --data "$DATA" --out out --audit --quiet | tail -20
