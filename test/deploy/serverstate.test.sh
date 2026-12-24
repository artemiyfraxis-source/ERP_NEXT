#!/usr/bin/env bash
# deploy/serverstate.py against a server in memory whose operations fail (serverstate_test.py).
#   bash test/deploy/serverstate.test.sh [events in a row]     4 — a minute, for `check`; image.yml asks for 5
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit
"$pybin/python3" "$repo/test/deploy/serverstate_test.py" "${1:-4}"
