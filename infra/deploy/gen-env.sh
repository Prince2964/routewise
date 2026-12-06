#!/bin/sh
# Fill in every empty secret in .env (#124): random hex from openssl, so it's safe in URLs.
# Creates .env from .env.example if there's none; never changes a value that is set; mode 600.
set -eu
cd "$(dirname "$0")"
[ -f .env ] || cp .env.example .env
chmod 600 .env

fill() { # name value: only if the line is "name=" (empty)
  if grep -q "^$1=\$" .env; then
    sed -i "s|^$1=\$|$1=$2|" .env
    echo "generated $1"
  fi
}
hex() { openssl rand -hex "$1"; }

fill POSTGRES_PASSWORD "$(hex 24)"
fill OWNER_DB_PASSWORD "$(hex 24)"
fill APP_DB_PASSWORD "$(hex 24)"
fill JWT_SECRET "$(hex 48)"
fill S3_ACCESS_KEY_ID "$(hex 10)"
fill S3_SECRET_ACCESS_KEY "$(hex 24)"
fill DEMO_ADMIN_PASSWORD "$(hex 16)"
fill DEMO_CONSOLE_PASSWORD "$(hex 24)"
if grep -q '^DEMO_LOGIN_PHONE=.' .env; then
  fill DEMO_LOGIN_CODE "$(od -An -N4 -tu4 /dev/urandom | awk '{ printf "%06d", $1 % 1000000 }')"
fi
grep -q '^DOMAIN=.' .env || echo "now set DOMAIN in .env"
