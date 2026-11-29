#!/bin/sh
# Instala y arranca el buzón de RIVER en la Raspberry (paso 3).
set -eu
cd "$(dirname "$0")"
command -v docker >/dev/null || { echo "Falta Docker. Sigue docs/PASO1_raspberry.md"; exit 1; }
if [ ! -f .env ]; then
  umask 077
  printf 'RIVER_NATS_TOKEN=%s\n' "$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')" > .env
  echo "Creado .env con un token aleatorio (no lo compartas)."
fi
docker compose up -d buzon
echo "Buzón arrancado. Prueba de punta a punta: docker compose --profile demo up --build"
