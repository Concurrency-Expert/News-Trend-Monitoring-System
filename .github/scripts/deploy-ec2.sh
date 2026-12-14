#!/usr/bin/env bash
set -euo pipefail

mode="${1:?Pass fallback or full as the deployment mode}"
export COMPOSE_PROJECT_NAME=news-trend

case "$mode" in
  fallback)
    docker compose --profile fallback config --quiet
    docker compose --profile fallback up -d --build --wait --wait-timeout 300 mongodb api dashboard scheduler
    ;;
  full)
    docker compose config --quiet
    docker compose up -d --build --wait --wait-timeout 600
    ;;
  *)
    echo 'Deployment mode must be fallback or full' >&2
    exit 1
    ;;
esac

docker compose exec -T api curl --fail --silent --show-error http://localhost:8000/health > /dev/null
docker compose ps
