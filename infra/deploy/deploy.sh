#!/bin/sh
# Deploy a commit on the box (#124): ./deploy.sh <7-character commit>. The deploy workflow
# runs it over SSH after pushing that commit's images (and logging the box in to GHCR).
# Checks out the commit (the compose file and scripts), pulls its images, recreates what
# changed (`migrate` runs first) and waits until the API reports the commit.
# Everything is in main(), so sh has read the whole script before the checkout replaces it.
set -eu

main() {
  cd "$(dirname "$0")"
  commit=${1:-}
  case "$commit" in *[!0-9a-f]* | "") echo "usage: $0 <7-character commit>"; exit 1 ;; esac

  git -C ../.. fetch --quiet origin
  git -C ../.. checkout --quiet --detach "$commit"
  sed -i "s|^IMAGE_TAG=.*|IMAGE_TAG=$commit|" .env
  docker compose pull --quiet
  docker compose up -d --no-build --remove-orphans
  health=""
  for _ in $(seq 1 90); do
    health=$(docker compose exec -T api python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/health', timeout=2).read().decode())" 2>/dev/null || true)
    case "$health" in
      *"\"commit\":\"$commit\""*)
        echo "deployed $commit"
        docker image prune -f >/dev/null
        exit 0
        ;;
    esac
    sleep 2
  done
  echo "the API doesn't report $commit: $health"
  docker compose logs --tail 50 migrate api
  exit 1
}

main "$@"
