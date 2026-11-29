#!/bin/sh
set -eu
cd "$(dirname "$0")"
python -u evolution.py --live &
evolution_pid=$!
python -u river.py --live &
river_pid=$!
trap 'kill "$evolution_pid" "$river_pid" 2>/dev/null || true' EXIT
trap 'exit 0' TERM INT
while kill -0 "$evolution_pid" 2>/dev/null && kill -0 "$river_pid" 2>/dev/null; do
  sleep 2 &
  wait $!
done
exit 1
