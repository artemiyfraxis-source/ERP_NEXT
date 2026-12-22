#!/usr/bin/env bash
# deploy/lan.sh against stubbed docker, curl, tailscale, systemctl (real openssl): when it renews, repairs and reports.
# The real container is in caddy.test.sh.
#   bash test/deploy/lan.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
bin=$work/bin; mkdir -p "$bin"
real_openssl=$(command -v openssl); export real_openssl

stub() { { echo '#!/usr/bin/env bash'; cat; } > "$bin/$1"; chmod +x "$bin/$1"; }
# down_first: the lock was held by `lan.sh down`, which has just finished.
stub flock <<'S'
[ ! -e "$STUB_STATE/down_first" ] || rm -f "$ERP_LAN_UNIT_DIR"/erp-lan-*
[ ! -e "$STUB_STATE/lock_busy" ]
S
stub sleep <<'S'
exit 0
S
stub systemctl <<'S'
echo "systemctl $*" >> "$STUB_LOG"
S
# pgrep -f <pattern>: an extended regular expression over whole command lines ($STUB_STATE/processes, one per line).
stub pgrep <<'S'
[ "$1" = -f ] && [ $# = 2 ] && grep -q -E -e "$2" "$STUB_STATE/processes" 2>/dev/null
S
stub dig <<'S'
echo "dig $*" >> "$STUB_LOG"
[ ! -e "$STUB_STATE/dig_rc" ] || exit "$(cat "$STUB_STATE/dig_rc")"
cat "$STUB_STATE/dig" 2>/dev/null || true
S
# Port 80 answers unless port80_down; the LAN address answers when the container runs, or as lan_broken says («rc http s»).
stub curl <<'S'
case "$*" in
  *http://127.0.0.1/api/health*) [ ! -e "$STUB_STATE/port80_down" ] || exit 7; exit 0 ;;
esac
echo "curl $*" >> "$STUB_LOG"
rc=0 http=200 s=0.0123
if [ -e "$STUB_STATE/lan_broken" ]; then read -r rc http s < "$STUB_STATE/lan_broken"
elif [ ! -e "$STUB_STATE/lan_running" ]; then rc=7 http=000 s=0; fi
printf '%s %s' "$http" "$s"
exit "$rc"
S
# The certificate Caddy serves = $STUB_STATE/served.crt; everything else is the real openssl.
stub openssl <<'S'
case "$*" in
  s_client*) cat "$STUB_STATE/served.crt" 2>/dev/null; exit 0 ;;
  *-checkend*) [ ! -e "$STUB_STATE/expired" ]; exit $? ;;
esac
exec "$real_openssl" "$@"
S
stub tailscale <<'S'
echo "tailscale $*" >> "$STUB_LOG"
[ ! -e "$STUB_STATE/tailscale_rc" ] || exit "$(cat "$STUB_STATE/tailscale_rc")"
while [ $# -gt 0 ]; do
  case "$1" in
    --cert-file) cp "$STUB_STATE/issued.crt" "$2"; shift ;;
    --key-file) cp "$STUB_STATE/issued.key" "$2"; shift ;;
  esac
  shift
done
S

update_process="bash /opt/erp/app.new/deploy/update.sh"
name=erp.example.test bind=192.0.2.10 router=192.0.2.1
new_cert() {  # file name days
  MSYS2_ARG_CONV_EXCL='/CN=' "$real_openssl" req -x509 -newkey rsa:2048 -nodes -days "$3" -subj "/CN=$2" \
    -addext "subjectAltName=DNS:$2" -keyout "$work/$1.key" -out "$work/$1.crt" 2>/dev/null
}
new_cert old "$name" 10; new_cert new "$name" 80; new_cert alien other.example.test 80

setup() {  # name — variables set, nothing installed, tailscale issues «new»
  export ERP_HOME=$work/$1
  export STUB_STATE=$ERP_HOME/stub STUB_LOG=$ERP_HOME/calls.log ERP_LAN_UNIT_DIR=$ERP_HOME/units ERP_LAN_TRIES=2
  mkdir -p "$ERP_HOME/app" "$ERP_HOME/config" "$STUB_STATE" "$ERP_LAN_UNIT_DIR"
  cp -R "$repo/deploy" "$ERP_HOME/app/deploy"
  printf 'ERP_DOMAIN=:80\nERP_LAN_BIND=%s\nERP_LAN_NAME="%s"\nERP_LAN_DNS=   # later\n' "$bind" "$name" > "$ERP_HOME/config/.env"
  cp "$work/new.crt" "$STUB_STATE/issued.crt"; cp "$work/new.key" "$STUB_STATE/issued.key"
  : > "$STUB_LOG"
  unset STUB_LAN_VALIDATE_RC STUB_LAN_UP_RC STUB_LAN_RELOAD_RC
}
installed() {  # name — installed and running on the «old» certificate; the log starts empty
  setup "$1"
  cp "$work/old.crt" "$STUB_STATE/issued.crt"; cp "$work/old.key" "$STUB_STATE/issued.key"
  lan install
  cp "$work/new.crt" "$STUB_STATE/issued.crt"; cp "$work/new.key" "$STUB_STATE/issued.key"
  cp "$work/old.crt" "$STUB_STATE/served.crt"
  : > "$STUB_LOG"
}
lan() { PATH="$bin:$stubs:$PATH" bash "$ERP_HOME/app/deploy/lan.sh" "$@" > "$ERP_HOME/out.log" 2>&1; rc=$?; }
json() { cat "$ERP_HOME/status/lan-status.json" 2>/dev/null; }
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what"
    echo "--- out.log"; tail -15 "$ERP_HOME/out.log"; echo "--- calls.log"; tail -25 "$STUB_LOG"; echo "--- json: $(json)"
  fi
}
has() { grep -q -F -- "$1" "$STUB_LOG"; }
hasnt() { ! has "$1"; }
out_has() { grep -q -F -- "$1" "$ERP_HOME/out.log"; }
json_has() { json | grep -q -F -- "$1"; }
tls_is() { cmp -s "$ERP_HOME/config/lan-tls/lan.crt" "$work/$1.crt" && cmp -s "$ERP_HOME/config/lan-tls/lan.key" "$work/$1.key"; }
no_next() { [ -z "$(find "$ERP_HOME/config/lan-tls" -name 'next.*')" ]; }
fails() { cat "$ERP_HOME/status/lan-watch.fails" 2>/dev/null || echo 0; }
absent() { [ ! -e "$1" ]; }

case_name="up without variables"
setup bare; : > "$ERP_HOME/config/.env"
before=$(cd "$ERP_HOME" && find . | sort)
lan up
check "exit 0" [ "$rc" = 0 ]
check "no command called" [ ! -s "$STUB_LOG" ]
check "says nothing" [ ! -s "$ERP_HOME/out.log" ]
rm -f "$ERP_HOME/out.log"
check "no file created" [ "$(cd "$ERP_HOME" && find . | sort)" = "$before" ]

case_name="up of a server not installed yet"
setup notinstalled; lan up
check "exit 0" [ "$rc" = 0 ]
check "no command called" [ ! -s "$STUB_LOG" ]
lan cert; check "cert refuses" [ "$rc" = 1 ]
lan watch
check "watch does nothing" [ "$rc" = 0 ]
check "watch writes no status" absent "$ERP_HOME/status/lan-status.json"
# Units of another ERP_HOME (tests on the server itself) are not ours.
printf 'Environment=ERP_HOME=/opt/erp\n' > "$ERP_LAN_UNIT_DIR/erp-lan-watch.service"
lan up
check "units of another ERP_HOME are not ours" [ ! -s "$STUB_LOG" ]

case_name="install"
setup install; lan install
check "exit 0" [ "$rc" = 0 ]
check "certificate asked with the 21-day limit" has "tailscale cert --min-validity 504h"
check "certificate in place" tls_is new
check "no leftovers" no_next
check "container started" has "up -d"
check "probed by name on the LAN address" has "--resolve $name:443:$bind"
check "timers enabled" has "systemctl enable --now erp-lan-watch.timer erp-lan-cert.timer"
check "units run this lan.sh" grep -q -F "$ERP_HOME/app/deploy/lan.sh watch" "$ERP_LAN_UNIT_DIR/erp-lan-watch.service"
check "status ok" json_has '{"ok": true, "at": "'
check "dns off while ERP_LAN_DNS is empty" json_has '"dns": "off"'
check "valid JSON of the agreed fields" node -e '
  const s = JSON.parse(require("fs").readFileSync(0, "utf8"));
  if (Object.keys(s).join() !== "ok,at,ms,cert_days_left,dns,message" || s.ms !== 12 || s.cert_days_left < 78
    || Number.isNaN(Date.parse(s.at)) || !s.at.endsWith("Z")) process.exit(1);' <<< "$(json)"
check "no address or name in the public status" bash -c "! grep -q -e '$bind' -e '$name' '$ERP_HOME/status/lan-status.json'"
if [ "$(uname -s)" = Linux ]; then
  check "directory 700" [ "$(stat -c %a "$ERP_HOME/config/lan-tls")" = 700 ]
  check "key 600" [ "$(stat -c %a "$ERP_HOME/config/lan-tls/lan.key")" = 600 ]
  check "status readable by Caddy" [ "$(stat -c %a "$ERP_HOME/status/lan-status.json")" = 644 ]
fi
: > "$STUB_LOG"; lan up
check "up again: exit 0" [ "$rc" = 0 ]
check "up again: same config, container kept" hasnt "--force-recreate"
check "up again: units unchanged, systemd not called" hasnt "systemctl"

case_name="install: no certificate"
setup nocert; echo 1 > "$STUB_STATE/tailscale_rc"; lan install
check "exit 1" [ "$rc" = 1 ]
check "no container" hasnt "compose"
check "no units" absent "$ERP_LAN_UNIT_DIR/erp-lan-watch.service"

case_name="install: the container does not start"
setup nostart; export STUB_LAN_UP_RC=1; lan install; unset STUB_LAN_UP_RC
check "exit 1" [ "$rc" = 1 ]
check "removed again" has "docker-compose.lan.yml down"
check "no units" absent "$ERP_LAN_UNIT_DIR/erp-lan-watch.service"

case_name="install again"
installed again; lan install
check "exit 0" [ "$rc" = 0 ]
check "container kept" hasnt "--force-recreate"
export STUB_LAN_VALIDATE_RC=1; : > "$STUB_LOG"; lan install; unset STUB_LAN_VALIDATE_RC
check "failed: exit 1" [ "$rc" = 1 ]
check "failed: the container keeps running" [ -e "$STUB_STATE/lan_running" ]
check "failed: compose down not called" hasnt "docker-compose.lan.yml down"
check "failed: units kept" [ "$(find "$ERP_LAN_UNIT_DIR" -name 'erp-lan-*' | wc -l)" -eq 4 ]
check "failed: timers not switched off" hasnt "systemctl disable"

case_name="queued behind down"
for verb in up cert; do
  installed "behind-$verb"; : > "$STUB_STATE/down_first"; rm "$STUB_STATE/lan_running"; lan "$verb"
  check "$verb: exit 0" [ "$rc" = 0 ]
  check "$verb: nothing brought back" [ ! -s "$STUB_LOG" ]
  check "$verb: no units" [ -z "$(ls -A "$ERP_LAN_UNIT_DIR")" ]
done

case_name="bad variables"
for line in ERP_LAN_BIND=0.0.0.0 ERP_LAN_BIND=server ERP_LAN_BIND= ERP_LAN_NAME=https://erp.example.test ERP_LAN_NAME= \
  ERP_LAN_BIND=192.0.2.999 ERP_LAN_NAME=192.0.2.10 ERP_LAN_DNS=router; do
  setup badvars; echo "$line" >> "$ERP_HOME/config/.env"; lan install
  check "$line refused" [ "$rc" = 1 ]
  check "$line: nothing started" [ ! -s "$STUB_LOG" ]
done

case_name="up"
installed up; printf '# new\n' >> "$ERP_HOME/app/deploy/Caddyfile.lan"
export STUB_LAN_VALIDATE_RC=1; lan up; unset STUB_LAN_VALIDATE_RC
check "invalid config: exit 1" [ "$rc" = 1 ]
check "invalid config: the running container is not touched" hasnt "up -d"
: > "$STUB_LOG"; lan up
check "changed config: exit 0" [ "$rc" = 0 ]
check "changed config: container recreated" has "up -d --force-recreate"
sed -i 's/05:20/05:10/' "$ERP_LAN_UNIT_DIR/erp-lan-cert.timer"; : > "$STUB_LOG"; lan up
check "changed unit: written and reloaded" has "systemctl daemon-reload"
echo "ERP_LAN_BIND=" >> "$ERP_HOME/config/.env"; : > "$STUB_LOG"; lan up
check "installed but variables gone: exit 1" [ "$rc" = 1 ]
check "installed but variables gone: container kept" hasnt "compose"
lan watch
check "installed but variables gone: reported" json_has '"ok": false'

case_name="cert: renewed"
installed renew; lan cert
check "exit 0" [ "$rc" = 0 ]
check "new pair in place" tls_is new
check "Caddy reloaded by force" has "caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile --force"

case_name="cert: renewal failed"
installed renewfail; echo 1 > "$STUB_STATE/tailscale_rc"; lan cert
check "exit 1" [ "$rc" = 1 ]
check "old pair kept" tls_is old
check "no reload" hasnt "caddy reload"
check "no leftovers" no_next
lan watch
check "still serving" json_has '"ok": true'
check "days left are shown (alert below 14)" json_has '"cert_days_left": 9,'

case_name="cert: key of another certificate"
installed wrongkey; cp "$work/alien.key" "$STUB_STATE/issued.key"; lan cert
check "exit 1" [ "$rc" = 1 ]
check "old pair kept" tls_is old
check "no reload" hasnt "caddy reload"
check "no leftovers" no_next

case_name="cert: another name"
installed wrongname; cp "$work/alien.crt" "$STUB_STATE/issued.crt"; cp "$work/alien.key" "$STUB_STATE/issued.key"; lan cert
check "exit 1" [ "$rc" = 1 ]
check "old pair kept" tls_is old

case_name="cert: already expired"
installed expired; : > "$STUB_STATE/expired"; lan cert
check "exit 1" [ "$rc" = 1 ]
check "old pair kept" tls_is old

case_name="cert: reload failed"
installed reloadfail; export STUB_LAN_RELOAD_RC=1; lan cert; unset STUB_LAN_RELOAD_RC
check "exit 1" [ "$rc" = 1 ]
lan cert
check "the next run reloads the same pair" has "caddy reload"
check "the next run: exit 0" [ "$rc" = 0 ]

case_name="watch: healthy"
installed healthy; echo 1 > "$ERP_HOME/status/lan-watch.fails"; lan watch
check "ok" json_has '"ok": true'
check "failure count reset" [ "$(fails)" = 0 ]
check "container not touched" hasnt "up -d"

case_name="watch: stopped container"
installed stopped; rm "$STUB_STATE/lan_running"; lan watch
check "started at once" has "up -d"
check "not recreated" hasnt "--force-recreate"
check "ok" json_has '"ok": true'
rm "$STUB_STATE/lan_running"; : > "$STUB_STATE/port80_down"; echo "$update_process" > "$STUB_STATE/processes"; : > "$STUB_LOG"; lan watch
check "started also during an update with port 80 down" has "up -d"
rm "$STUB_STATE/lan_running"; export STUB_LAN_UP_RC=1; lan watch; unset STUB_LAN_UP_RC
check "cannot start: exit 0" [ "$rc" = 0 ]
check "cannot start: reported" json_has '"message": "контейнер остановлен и не запускается"'

case_name="watch: failing container"
installed failing; echo "28 000 0" > "$STUB_STATE/lan_broken"; lan watch
check "first failure: reported" json_has '"ok": false'
check "first failure: ms is null" json_has '"ms": null'
check "first failure: not recreated" hasnt "up -d"
lan watch
check "second failure: recreated" has "up -d --force-recreate"
check "second failure: ok after the repair" json_has '"ok": true'
check "failure count reset" [ "$(fails)" = 0 ]

case_name="watch: recreation does not help"
installed hopeless; echo 2 > "$ERP_HOME/status/lan-watch.fails"
for _ in 3 4 5 6 7 8 9 10 11; do echo "0 502 0.01" > "$STUB_STATE/lan_broken"; lan watch; done
check "failures 3–11: not recreated" hasnt "--force-recreate"
check "reason named" json_has '"message": "ответ HTTP 502; сбоев подряд: 11"'
lan watch
check "failure 12: recreated again" has "--force-recreate"

case_name="watch: port 80 fails too"
installed both; echo "0 502 0.01" > "$STUB_STATE/lan_broken"; : > "$STUB_STATE/port80_down"
echo 1 > "$ERP_HOME/status/lan-watch.fails"; lan watch; lan watch; lan watch
check "nothing restarted" hasnt "up -d"
check "not counted" [ "$(fails)" = 0 ]
check "reported" json_has "порт 80 тоже не отвечает"

case_name="watch: an update is running"
installed updating; lan watch; before=$(json); echo "0 502 0.01" > "$STUB_STATE/lan_broken"
# As auto-update.sh and push.ps1 start it, the timer's own process (it also rolls back), and by hand from deploy/.
for process in "$update_process" "/bin/bash /opt/erp/app/deploy/auto-update.sh" "bash ./update.sh" \
  "sh -c set -e; bash /opt/erp/app.new/deploy/update.sh"; do
  echo "$process" > "$STUB_STATE/processes"; : > "$STUB_LOG"; lan watch; lan watch; lan watch
  check "$process: nothing restarted" hasnt "up -d"
  check "$process: not counted" [ "$(fails)" = 0 ]
  check "$process: the last status stays" [ "$(json)" = "$before" ]
done
printf '%s\n' "/bin/bash /opt/erp/app/deploy/update-request.sh" "less /opt/erp/app/deploy/update.sh" \
  "tail -f /opt/erp/status/update-last.log" "/bin/bash /opt/erp/app/deploy/lan.sh watch" > "$STUB_STATE/processes"
lan watch; lan watch
check "unrelated processes: repaired" has "up -d --force-recreate"

case_name="watch: certificate not accepted"
installed badcert; echo "60 000 0" > "$STUB_STATE/lan_broken"; lan watch; lan watch; lan watch
check "nothing restarted" hasnt "up -d"
check "reported" json_has "сертификат не принят"

case_name="watch: another lan.sh is running"
installed busy; rm "$ERP_HOME/status/lan-status.json"; : > "$STUB_STATE/lock_busy"; lan watch
check "exit 0" [ "$rc" = 0 ]
check "nothing done" [ ! -s "$STUB_LOG" ]

case_name="watch: router record"
installed dns; echo "ERP_LAN_DNS=$router" >> "$ERP_HOME/config/.env"
echo "$bind" > "$STUB_STATE/dig"; lan watch
check "asks the router" has "@$router $name A"
check "lan" json_has '"dns": "lan"'
echo 198.51.100.7 > "$STUB_STATE/dig"; lan watch; check "other address: other" json_has '"dns": "other"'
printf '%s\n198.51.100.7\n' "$bind" > "$STUB_STATE/dig"; lan watch; check "two addresses: other" json_has '"dns": "other"'
: > "$STUB_STATE/dig"; lan watch; check "no record: other" json_has '"dns": "other"'
echo 9 > "$STUB_STATE/dig_rc"; lan watch
check "router silent: unknown" json_has '"dns": "unknown"'
check "the site is still ok" json_has '"ok": true'
check "no address or name in the public status" bash -c "! grep -q -e '$bind' -e '$name' -e '$router' '$ERP_HOME/status/lan-status.json'"

case_name="down"
rm "$STUB_STATE/dig_rc"; echo "$bind" > "$STUB_STATE/dig"; : > "$STUB_LOG"; lan down
check "refused while the router's record is alive" [ "$rc" = 1 ]
check "refused: container kept" hasnt "compose"
echo 9 > "$STUB_STATE/dig_rc"; lan down
check "refused while the router does not answer" [ "$rc" = 1 ]
check "refused: says why" out_has "не удалось узнать у роутера"
check "refused: timers and container kept" [ "$(grep -c -v '^dig ' "$STUB_LOG")" = 0 ]
rm "$STUB_STATE/dig_rc"
echo 198.51.100.7 > "$STUB_STATE/dig"; echo 1 > "$ERP_HOME/status/lan-watch.fails"; lan down
check "exit 0" [ "$rc" = 0 ]
check "timers off" has "systemctl disable --now erp-lan-watch.timer erp-lan-cert.timer"
check "container removed" has "docker-compose.lan.yml down"
check "units removed" [ -z "$(ls -A "$ERP_LAN_UNIT_DIR")" ]
check "status removed: /lan-status.json is 404" absent "$ERP_HOME/status/lan-status.json"
: > "$STUB_LOG"; lan up; lan watch
check "the next release does not bring it back" [ ! -s "$STUB_LOG" ]
installed forced; echo "ERP_LAN_DNS=$router" >> "$ERP_HOME/config/.env"; echo "$bind" > "$STUB_STATE/dig"; lan down --force
check "--force skips the router check" has "docker-compose.lan.yml down"
for line in ERP_LAN_BIND=server ERP_LAN_NAME=https://x; do
  installed badvalue; echo "$line" >> "$ERP_HOME/config/.env"; lan down
  check "$line: completes" [ "$rc" = 0 ]
  check "$line: compose gets values it accepts" has "lan values 127.0.0.1 off.invalid"
  check "$line: container removed" [ ! -e "$STUB_STATE/lan_running" ]
  installed badvalue-dns; printf '%s\n' "$line" "ERP_LAN_DNS=$router" >> "$ERP_HOME/config/.env"; lan down
  check "$line with a router set: refused before anything is switched off" [ ! -s "$STUB_LOG" ]
done
installed novars; : > "$ERP_HOME/config/.env"; lan down
check "works without the variables" [ "$rc" = 0 ]

echo "lan.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
