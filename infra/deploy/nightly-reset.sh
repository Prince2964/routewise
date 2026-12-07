#!/bin/sh
# The public demo's nightly reset (#122, ADR 0004). Cron on the box, at 05:00 IST:
#   0 5 * * * /opt/routewise/infra/deploy/nightly-reset.sh >> "$HOME/routewise-reset.log" 2>&1
# (with the box's time zone set to Asia/Kolkata, or 30 23 * * * in UTC).
#
# 1. Stop the simulator, so no van writes into routes that are about to go.
# 2. seed-demo --reset --publish --around-the-clock: delete everything visitors did in the demo
#    org (its admin and Try the demo accounts stay, signed out), its photos and live positions,
#    put its settings back, then reseed and publish today's plan (staggered shifts 05:05-24:00)
#    and tomorrow's night plan (00:00-05:00), so vans are on the road at any hour (#20).
# 3. Delete expired rows of the shared geocode cache (the #11b note on #20).
# 4. Start the simulator again, even if a step failed: the map should keep moving.
set -u
cd "$(dirname "$0")" || exit 1
compose() { docker compose --env-file .env -f compose.yml "$@"; }

echo "$(date -Is) reset starts"
compose stop simulator
status=0
compose exec -T api python -m app.cli seed-demo --reset --publish --around-the-clock || status=$?
compose exec -T api python -m app.cli purge-geocode-cache || status=$?
compose start simulator || status=$?
echo "$(date -Is) reset done (status $status)"
exit "$status"
