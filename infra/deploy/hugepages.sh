#!/bin/sh
# Back Postgres's shared buffers with huge pages (#20). Once on a box, after the first deploy,
# and again if shared_buffers changes. The image sizes shared_buffers to a quarter of the box's
# memory, but the demo's database is small, so most of it was never touched: with huge pages
# the whole of it is reserved up front (and faster to address). On Oracle's Always Free A1 this
# also keeps memory use above the 20% under which an instance counts as idle (README.md).
# Postgres already has huge_pages=try: it uses them when the host has enough, else falls back.
set -eu
cd "$(dirname "$0")"
psql() { docker compose exec -T postgres psql -U routewise -d routewise -Atc "$1"; }
meminfo() { awk -v k="$1:" '$1 == k { print $2 }' /proc/meminfo; }

pages=$(psql "SHOW shared_memory_size_in_huge_pages")
case "$pages" in "" | *[!0-9]*) echo "couldn't read shared_memory_size_in_huge_pages: $pages"; exit 1 ;; esac
echo "> $pages huge pages ($(psql "SHOW shared_memory_size") of shared memory)"
echo "vm.nr_hugepages = $pages" | sudo tee /etc/sysctl.d/60-routewise-hugepages.conf >/dev/null
sudo sysctl -q -p /etc/sysctl.d/60-routewise-hugepages.conf
total=$(meminfo HugePages_Total)
if [ "$total" -lt "$pages" ]; then
  echo "the kernel found only $total of $pages huge pages (memory too fragmented): reboot, run again"
  exit 1
fi

echo "> restarting Postgres, then what connects to it"
docker compose restart postgres
for _ in $(seq 1 60); do
  psql "SELECT 1" >/dev/null 2>&1 && break
  sleep 2
done
docker compose restart api worker simulator

# Postgres maps its shared memory at start: reserved (Rsvd) until touched, then in use.
in_use=$(($(meminfo HugePages_Total) - $(meminfo HugePages_Free) + $(meminfo HugePages_Rsvd)))
if [ "$in_use" -lt "$pages" ]; then
  echo "Postgres isn't using the huge pages ($in_use of $pages): docker compose logs postgres"
  exit 1
fi
echo "done: Postgres's shared buffers are on $in_use huge pages"
