#!/usr/bin/env bash
# What the server's containers are made of and what they may use: every image is named by digest, the Python packages of the
# server image by hash and equal to backend/requirements.lock.txt, the code in it stays root's, and in the compose files
# the application is read-only and every container but the database has a memory ceiling.
#   bash test/deploy/images.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else failed=$((failed + 1)); echo "FAIL $what"; fi
}
in_file() { grep -q -F -- "$2" "$repo/$1"; }
service() {  # compose-file service → its lines
  awk -v name="  $2:" 'index($0, name) == 1 { on = 1; next } on && /^(  )?[a-z]/ { exit } on { print }' "$repo/deploy/$1"
}
has() { service "$1" "$2" | grep -F -- "$3" > /dev/null; }
hasnt() { ! has "$@"; }

# --- digests ---
for file in Dockerfile deploy/docker-compose.yml deploy/docker-compose.lan.yml deploy/docker-compose.rehearsal.yml; do
  sed -n -E 's/^( *image: *|FROM +)([^ ]+).*/\2/p' "$repo/$file" | grep -v -E '^(erp-next:|\$\{ERP_CANDIDATE_IMAGE:-erp-next:)' > "$work/images"
  check "$file names outside images" [ -s "$work/images" ]
  check "$file: each by digest" [ -z "$(grep -v -E '^[a-z]+:[0-9a-z.-]+@sha256:[0-9a-f]{64}$' "$work/images")" ]
done
one_postgres() { [ "$(cat "$repo"/deploy/docker-compose*.yml "$repo/.github/workflows/check.yml" | grep -oE 'postgres:[^ ]+' | sort -u | wc -l)" -eq 1 ]; }
check "production, copies, the rehearsal and CI run one and the same PostgreSQL" one_postgres

# --- Python packages ---
sed -n -E 's/^([A-Za-z0-9_.-]+==[^ ]+).*/\1/p' "$repo/deploy/requirements.hashed.txt" > "$work/hashed"
tr -d '\r' < "$repo/backend/requirements.lock.txt" | grep -v '^[[:space:]]*$' > "$work/lock"
check "deploy/requirements.hashed.txt is behind backend/requirements.lock.txt — run: python deploy/hash-requirements.py" \
  cmp -s "$work/hashed" "$work/lock"
all_hashed() { awk '/==/ { if (pin && !n) bad = 1; pin = 1; n = 0 } /--hash=sha256:[0-9a-f]+$/ || /--hash=sha256:[0-9a-f]+ / { n++ } END { exit bad || !n }' "$1"; }
check "every pin has a hash" all_hashed "$repo/deploy/requirements.hashed.txt"
check "the image installs from it and only with hashes" in_file Dockerfile 'pip install --require-hashes -r /tmp/requirements.hashed.txt'

# --- the image ---
check "the process owns only its data folder" [ "$(grep -o -E 'chown -R [^ ]+ [^ ]+' "$repo/Dockerfile")" = "chown -R erp /app/data" ]
check "the process is not root" grep -q '^USER erp$' "$repo/Dockerfile"

# --- ceilings ---
check "the database has no memory ceiling" hasnt docker-compose.yml db mem_limit
check "and goes last when the host runs out of memory" has docker-compose.yml db 'oom_score_adj: -500'
for name in api worker caddy backup; do
  check "$name has a memory ceiling" has docker-compose.yml "$name" mem_limit
  check "$name does not spill into swap" has docker-compose.yml "$name" memswap_limit
  check "$name does not outrank the database" hasnt docker-compose.yml "$name" 'oom_score_adj: -'
done
check "the LAN listener has a memory ceiling" has docker-compose.lan.yml caddy-lan mem_limit
for name in db api; do
  check "rehearsal $name has a memory ceiling" has docker-compose.rehearsal.yml "$name" mem_limit
  check "rehearsal $name gives way first" has docker-compose.rehearsal.yml "$name" 'oom_score_adj: 800'
done
# shellcheck disable=SC2016 # the text of erp.sh
check "a one-off command has a smaller ceiling of its own" in_file deploy/erp.sh 'cli) shift; export ERP_API_MEMORY=${ERP_CLI_MEMORY:-8g}; exec'
for at in "docker-compose.yml api" "docker-compose.yml worker" "docker-compose.rehearsal.yml api"; do
  # shellcheck disable=SC2086  # file and service
  { check "$at is read-only" has $at 'read_only: true'; check "$at has its own /tmp" has $at 'tmpfs: ["/tmp:'; }
done

echo "images.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
