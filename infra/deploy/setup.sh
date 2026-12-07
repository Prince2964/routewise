#!/bin/sh
# Once on a new box (#124), after the first deploy (README.md): wait for the API, then create
# the demo org (its admin and the Try the demo dispatcher, passwords from .env) and publish
# today's plan. Safe to run again: seed-demo refreshes the org.
set -eu
cd "$(dirname "$0")"
val() { sed -n "s/^$1=//p" .env | tail -n 1; }
[ -n "$(val DOMAIN)" ] || { echo "set DOMAIN in .env first"; exit 1; }

docker compose up -d --no-build
echo "> waiting for the API"
ready=""
for _ in $(seq 1 90); do
  if docker compose exec -T api python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/ready', timeout=2)" 2>/dev/null; then
    ready=1
    break
  fi
  sleep 2
done
[ -n "$ready" ] || { echo "the API isn't ready"; docker compose logs --tail 50 migrate api; exit 1; }
echo "> the demo org and today's plan"
val DEMO_ADMIN_PASSWORD | docker compose exec -T api python -m app.cli seed-demo --password-stdin --publish --around-the-clock
echo "done: https://$(val DOMAIN) (Try the demo). Next: the nightly reset (README.md)."
