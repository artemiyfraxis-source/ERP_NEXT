#!/usr/bin/env bash
# deploy/serverstate.py against a server in memory: every sequence of events, each cut off at every step (serverstate_test.py).
#   bash test/deploy/serverstate.test.sh      all of it, about 2 minutes on 12 cores; ERP_WALK_LIMIT=3 — the nearest states only
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
"$pybin/python3" "$repo/test/deploy/serverstate_test.py"
