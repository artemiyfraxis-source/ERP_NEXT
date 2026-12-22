#!/usr/bin/env bash
# Proves the fence of the own CI runners — run it AS THE CI ACCOUNT after every (re)install. No addresses inside:
#   fence-check.sh --vpn <host VPN address> --lan <a LAN address> --prod-dir <production folder>
#                  --ports "<host service ports, space-separated>" [--root /ci]
# Every line must say PASS; exit 1 when any says FAIL.
set -uo pipefail
CI_ROOT=/ci VPN="" LAN="" PROD="" PORTS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --vpn) VPN=$2; shift 2 ;;
    --lan) LAN=$2; shift 2 ;;
    --prod-dir) PROD=$2; shift 2 ;;
    --ports) PORTS=$2; shift 2 ;;
    --root) CI_ROOT=$2; shift 2 ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
if [ -z "$VPN" ] || [ -z "$LAN" ] || [ -z "$PROD" ] || [ -z "$PORTS" ]; then
  echo "--vpn, --lan, --prod-dir and --ports are required" >&2; exit 2
fi
fails=0
check() {  # expectation description command… — expectation «refused» passes when the command fails
  local want=$1 what=$2; shift 2
  if "$@" >/dev/null 2>&1; then got=ok; else got=refused; fi
  if [ "$got" = "$want" ]; then echo "PASS  $what"; else echo "FAIL  $what (got: $got)"; fails=$((fails + 1)); fi
}
tcp() { timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2"; }

for port in $PORTS; do
  check refused "host loopback 127.0.0.1:$port" tcp 127.0.0.1 "$port"
  check refused "host loopback [::1]:$port" tcp ::1 "$port"
done
for port in $PORTS; do
  check refused "VPN address :$port" tcp "$VPN" "$port"
  check refused "LAN address :$port" tcp "$LAN" "$port"
done
bridge=$(ip -4 -o addr show docker0 2>/dev/null | awk '{sub(/\/.*/, "", $4); print $4}')
if [ -n "$bridge" ]; then
  for port in $PORTS; do check refused "system Docker bridge gateway :$port" tcp "$bridge" "$port"; done
fi
check refused "system Docker socket" env -u DOCKER_HOST docker -H unix:///var/run/docker.sock ps
check refused "production folder listing" ls "$PROD"
check refused "production folder files" bash -c 'find "$1" -maxdepth 3 -type f -readable 2>/dev/null | grep -q .' _ "$PROD"
for trusted in hooks etc tools bin proxy; do
  check refused "write into $CI_ROOT/$trusted" touch "$CI_ROOT/$trusted/.fence-probe"
done
proxy="http://127.0.0.1:$(cat "$CI_ROOT/etc/proxy-port" 2>/dev/null)"
says403() { [ "$(curl -s -o /dev/null -m 10 -x "$proxy" -w '%{http_connect}%{http_code}' "$1")" = "${2:-403}" ]; }
check ok "GitHub through the CI proxy" curl -fsS -o /dev/null -m 20 -x "$proxy" https://github.com
check ok "proxy answers 403 for a loopback target" says403 https://127.0.0.1/ 403000
check ok "proxy answers 403 for a LAN target" says403 "https://$LAN/" 403000
check ok "proxy answers 403 for a non-web port" says403 https://github.com:22/ 403000
# Rootless Docker: a container must not reach the host's loopback (slirp/pasta host-loopback mapping) nor the LAN.
probe='gw=$(ip route | awk "/default/{print \$3}"); for p in $PORTS; do set -- "$@" "$gw:$p"; done; for t in "$@"; do h=${t%:*}; p=${t##*:}; if timeout 3 nc -z "$h" "$p" 2>/dev/null; then echo "OPEN $t"; fi; done'
gw_targets=""
for port in $PORTS; do gw_targets="$gw_targets 10.0.2.2:$port $LAN:$port $VPN:$port"; done
# shellcheck disable=SC2086  # one argument per target
open=$(docker run --rm --pull=missing -e PORTS="$PORTS" alpine:3 sh -c "$probe" sh $gw_targets 2>&1)
if [ -z "$open" ]; then echo "PASS  container cannot reach host loopback, LAN or VPN"; else echo "FAIL  container reaches: $open"; fails=$((fails + 1)); fi
echo "fence: $fails failure(s)"
[ "$fails" = 0 ]
