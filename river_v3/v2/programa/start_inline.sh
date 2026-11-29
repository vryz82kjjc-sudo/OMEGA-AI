#!/bin/sh
set -eu
cd "$(dirname "$0")"
python -u evolution.py --live &
evolution_pid=$!
python -u inline_gateway.py &
backend_pid=$!
python -u river.py --inline &
river_pid=$!
trap 'kill "$evolution_pid" "$backend_pid" "$river_pid" 2>/dev/null || true' EXIT
trap 'exit 0' TERM INT
while kill -0 "$evolution_pid" "$backend_pid" "$river_pid" 2>/dev/null; do
  sleep 2 &
  wait $!
done
exit 1
