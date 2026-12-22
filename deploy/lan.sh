#!/usr/bin/env bash
# HTTPS on the server's LAN address, as root (README.md «HTTPS в сети цеха»): the shop's PCs reach the ERP under its
# usual ts.net name without leaving the building. Settings in $ERP_HOME/config/.env: ERP_LAN_BIND (the server's LAN
# IPv4), ERP_LAN_NAME (its full ts.net name), ERP_LAN_DNS (the router, once it serves the name).
#   lan.sh install  # certificate → container → timers (daily renewal, a check every minute); repeat to repair
#   lan.sh up       # validate the config, then start or recreate the container; update.sh calls it on every release
#   lan.sh cert     # renew the certificate when fewer than 21 days are left, reload Caddy (daily timer)
#   lan.sh watch    # probe, repair, write status/lan-status.json (every minute)
#   lan.sh status   # what is running
#   lan.sh down     # off: timers and container removed. FIRST delete the router's record, then this
# Installed = the systemd units exist. Not installed → `up` does nothing: no docker call, no file.
# status/lan-status.json is public (Caddy serves it): no address or host name in it.
set -euo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
unset COMPOSE_PROJECT_NAME COMPOSE_FILE
here=$(cd "$(dirname "$0")" && pwd)
unit_dir=${ERP_LAN_UNIT_DIR:-/etc/systemd/system}   # tests only
port=${ERP_LAN_TEST_PORT:-443}                      # tests only
tries=${ERP_LAN_TRIES:-10}
tls=$ERP_HOME/config/lan-tls
status_dir=$ERP_HOME/status
status_file=$status_dir/lan-status.json
fails_file=$status_dir/lan-watch.fails
service=caddy-lan
timers=(erp-lan-watch.timer erp-lan-cert.timer)
bind="" name="" dns="" problem=""
http=000 ms=null rc=0   # the last probe

say() { echo "LAN-вход: $*" >&2; }
die() { say "$*"; exit 1; }

env_value() {  # variable → its value in config/.env (last one wins, quotes and comments dropped)
  { grep "^$1=" "$ERP_HOME/config/.env" 2>/dev/null || true; } | tail -n 1 |
    sed -e 's/^[^=]*=//' -e 's/\r$//' -e 's/^#.*$//' -e 's/[[:space:]]#.*$//' -e 's/[[:space:]]*$//' \
      -e "s/^[\"']//" -e "s/[\"']\$//"
}
load_config() {  # → bind, name, dns; 1 and $problem when they cannot be used
  local octet='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
  local ipv4="^($octet\\.){3}$octet\$"
  bind=$(env_value ERP_LAN_BIND) name=$(env_value ERP_LAN_NAME) dns=$(env_value ERP_LAN_DNS)
  export ERP_LAN_BIND=$bind ERP_LAN_NAME=$name
  if [ -z "$bind" ] || [ -z "$name" ]; then problem="в config/.env не заданы ERP_LAN_BIND и ERP_LAN_NAME"; return 1; fi
  if ! [[ $bind =~ $ipv4 ]] || [ "$bind" = 0.0.0.0 ]; then problem="ERP_LAN_BIND — не IPv4-адрес сервера"; return 1; fi
  if ! [[ $name =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || [[ $name =~ $ipv4 ]]; then
    problem="ERP_LAN_NAME — не полное имя сервера (без https:// и пути)"; return 1
  fi
  if [ -n "$dns" ] && ! [[ $dns =~ $ipv4 ]]; then problem="ERP_LAN_DNS — не IPv4-адрес роутера"; return 1; fi
}
# Of this ERP_HOME: a test or a second copy on the same machine must not take the server's units for its own.
installed() { grep -qsxF "Environment=ERP_HOME=$ERP_HOME" "$unit_dir/erp-lan-watch.service"; }
lock() { mkdir -p "$status_dir"; exec 8>"$status_dir/lan.lock"; flock "$@" 8; }   # one lan.sh at a time
compose() { docker compose -f "$here/docker-compose.lan.yml" "$@" < /dev/null; }
running() { [ -n "$(compose ps --status running -q "$service" 2>/dev/null)" ]; }

# --- certificate -----------------------------------------------------------------------------------------------------
pair_ok() {  # crt key → they belong together and to $name
  local crt_key key_key
  crt_key=$(openssl x509 -in "$1" -noout -pubkey 2>/dev/null) || crt_key=""
  key_key=$(openssl pkey -in "$2" -pubout 2>/dev/null) || key_key=""
  if [ -z "$crt_key" ] || [ "$crt_key" != "$key_key" ]; then say "сертификат не читается или ключ не от него"; return 1; fi
  # The verdict is in the text: older OpenSSL exits 0 either way.
  case "$(openssl x509 -in "$1" -noout -checkhost "$name" 2>/dev/null || true)" in
    *"does match"*) ;;
    *) say "сертификат выдан не на ERP_LAN_NAME"; return 1 ;;
  esac
}
renew() {  # a fresh pair in lan.crt / lan.key, or 1 with the old pair untouched
  local next=$tls/next
  (umask 077; mkdir -p "$tls"); chmod 700 "$tls"
  rm -f "$next.crt" "$next.key"
  # Renews below 21 days (504h) left, otherwise returns the certificate the Funnel already uses.
  if ! (umask 077; timeout 300 tailscale cert --min-validity 504h --cert-file "$next.crt" --key-file "$next.key" "$name" >&2); then
    say "tailscale cert не выдал сертификат"
  elif ! pair_ok "$next.crt" "$next.key"; then :
  elif ! openssl x509 -in "$next.crt" -noout -checkend 0 >/dev/null; then say "выданный сертификат уже истёк"
  else
    chmod 600 "$next.crt" "$next.key"
    mv -f "$next.crt" "$tls/lan.crt" && mv -f "$next.key" "$tls/lan.key" && return 0
  fi
  rm -f "$next.crt" "$next.key"
  return 1
}
cert_days() {  # days left of the certificate Caddy serves (of its file when nothing answers), or null
  local pem="" end=""
  pem=$( (timeout 5 openssl s_client -connect "$bind:$port" -servername "$name" < /dev/null 2>/dev/null || true) |
    openssl x509 2>/dev/null) || pem=""
  [ -n "$pem" ] || pem=$(cat "$tls/lan.crt" 2>/dev/null) || pem=""
  end=$(printf '%s\n' "$pem" | openssl x509 -noout -enddate 2>/dev/null | sed 's/^notAfter=//') || end=""
  end=$([ -n "$end" ] && date -d "$end" +%s 2>/dev/null) || { echo null; return 0; }
  echo $(((end - $(date +%s)) / 86400))
}

# --- container -------------------------------------------------------------------------------------------------------
probe() {  # the shop's own path: name → LAN address, certificate checked against the system's CAs; 0 = the API says 200
  local out
  rc=0
  # curl's own error text names the host and address: dropped, reason() has the words.
  out=$(LC_ALL=C curl -sS --noproxy '*' --max-time 5 --resolve "$name:$port:$bind" -o /dev/null \
    -w '%{http_code} %{time_total}' "https://$name:$port/api/health" 2>/dev/null) || rc=$?
  http=${out%% *}
  ms=null
  [ "$rc" != 0 ] || ms=$(LC_ALL=C awk -v s="${out##* }" 'BEGIN { printf "%d", s * 1000 }')
  [ "$rc" = 0 ] && [ "$http" = 200 ]
}
wait_ok() {
  local _
  for _ in $(seq 1 "$tries"); do
    probe && return 0
    sleep 1
  done
  return 1
}
bad_cert() { [ "$rc" = 60 ] || [ "$rc" = 51 ]; }
reason() {
  case "$rc" in
    0) echo "ответ HTTP $http" ;;
    7) echo "порт 443 не отвечает" ;;
    28) echo "нет ответа за 5 секунд" ;;
    51 | 60) echo "сертификат не принят: истёк или выдан не на это имя" ;;
    *) echo "соединение не установлено (curl $rc)" ;;
  esac
}
start() {  # validated config → a running container that answers
  pair_ok "$tls/lan.crt" "$tls/lan.key" || return 1
  if ! compose run --rm --no-deps -T "$service" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >&2; then
    say "Caddyfile.lan не прошёл проверку — контейнер не тронут"; return 1
  fi
  # Caddyfile.lan is a single-file mount: after a code switch the container still reads the previous copy, and `up -d`
  # does not recreate it.
  if compose exec -T "$service" cat /etc/caddy/Caddyfile 2>/dev/null | cmp -s - "$here/Caddyfile.lan"; then
    compose up -d >&2 || { say "контейнер не запустился"; return 1; }
  else
    compose up -d --force-recreate >&2 || { say "контейнер не запустился"; return 1; }
  fi
  wait_ok || { say "контейнер запущен, но проверка не прошла: $(reason)"; return 1; }
}

# --- timers ----------------------------------------------------------------------------------------------------------
unit() {  # name; the text comes on stdin; $changed=1 when the file is new or different
  local text
  text=$(cat)
  if [ -f "$unit_dir/$1" ] && [ "$(cat "$unit_dir/$1")" = "$text" ]; then return 0; fi
  printf '%s\n' "$text" > "$unit_dir/$1" || die "не записан $1 (нужен root)"
  changed=1
}
write_units() {
  local changed=0
  unit erp-lan-cert.service <<UNIT
[Unit]
Description=ERP: certificate of the LAN HTTPS listener
After=network-online.target docker.service tailscaled.service
Wants=network-online.target
[Service]
Type=oneshot
Environment=ERP_HOME=$ERP_HOME
ExecStart=/bin/bash $ERP_HOME/app/deploy/lan.sh cert
TimeoutStartSec=10min
UNIT
  # Before the shift, clear of the updates and the nightly dump. Persistent: a missed run follows the next start.
  unit erp-lan-cert.timer <<UNIT
[Unit]
Description=ERP: daily certificate renewal for the LAN HTTPS listener
[Timer]
OnCalendar=*-*-* 05:20:00 Europe/Berlin
Persistent=true
[Install]
WantedBy=timers.target
UNIT
  unit erp-lan-watch.service <<UNIT
[Unit]
Description=ERP: check of the LAN HTTPS listener
After=docker.service
[Service]
Type=oneshot
Environment=ERP_HOME=$ERP_HOME
ExecStart=/bin/bash $ERP_HOME/app/deploy/lan.sh watch
TimeoutStartSec=5min
UNIT
  unit erp-lan-watch.timer <<UNIT
[Unit]
Description=ERP: check the LAN HTTPS listener every minute
[Timer]
OnCalendar=*-*-* *:*:20
AccuracySec=5s
[Install]
WantedBy=timers.target
UNIT
  [ "$changed" = 1 ] || return 0
  systemctl daemon-reload && systemctl enable --now "${timers[@]}" >&2
}

# --- status ----------------------------------------------------------------------------------------------------------
dns_state() {  # off: ERP_LAN_DNS is empty · lan: the router sends the name here · other: it does not · unknown: no answer
  local answer
  [ -n "$dns" ] || { echo off; return 0; }
  answer=$(timeout 5 dig +short +time=2 +tries=1 "@$dns" "$name" A 2>/dev/null) || { echo unknown; return 0; }
  if [ "$answer" = "$bind" ]; then echo lan; else echo other; fi
}
write_status() {  # ok(true|false) message — our own words only: no quotes, addresses or names
  local days=null state=off
  if [ -z "$problem" ]; then days=$(cert_days); state=$(dns_state); fi
  printf '{"ok": %s, "at": "%s", "ms": %s, "cert_days_left": %s, "dns": "%s", "message": "%s"}\n' \
    "$1" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$ms" "$days" "$state" "$2" > "$status_file.tmp"
  chmod 644 "$status_file.tmp"
  mv -f "$status_file.tmp" "$status_file"
  [ "$1" = true ] || say "$2"
}
# update.sh or auto-update.sh run by bash, however started (timer, erp-update now, push.ps1); not an editor or a pager.
update_running() { pgrep -f '(^|[/ ])bash ([^ ]*/)?(auto-)?update\.sh' >/dev/null 2>&1; }
main_site_ok() { curl -fsS --noproxy '*' --max-time 5 -o /dev/null http://127.0.0.1/api/health 2>/dev/null; }

# --- commands --------------------------------------------------------------------------------------------------------
cmd_install() {
  local tool fresh=1
  for tool in docker openssl curl tailscale flock systemctl timeout; do
    command -v "$tool" >/dev/null || die "нет команды $tool"
  done
  [ -w "$unit_dir" ] || die "нужен root"
  load_config || die "$problem"
  lock -w 120 || die "занято другим запуском lan.sh"
  if installed; then fresh=0; fi
  renew || die "установка остановлена: нет сертификата"
  if ! start; then
    # A first install leaves nothing half-done; a repeated one keeps its container and timers.
    [ "$fresh" = 0 ] || compose down >&2 || true
    die "установка остановлена"
  fi
  write_units || die "таймеры не включены"
  systemctl enable --now "${timers[@]}" >&2 || die "таймеры не включены"
  write_status true ""
  say "работает, ответ за $ms мс; таймеры включены"
}
cmd_up() {
  if ! installed; then
    if load_config; then say "переменные заданы, но вход не установлен (lan.sh install) — ничего не сделано"; fi
    return 0
  fi
  load_config || die "$problem"
  lock -w 120 || die "занято другим запуском lan.sh"
  # Again under the lock: a `down` we waited for has just switched it off. (The check above keeps an update of a server
  # without the listener from creating even the lock file.)
  installed || { say "только что выключен (lan.sh down) — ничего не сделано"; return 0; }
  write_units || say "таймеры не обновлены"
  start || die "не обновлён"
  say "работает, ответ за $ms мс"
}
cmd_cert() {
  installed || die "не установлен (lan.sh install)"
  load_config || die "$problem"
  lock -w 300 || die "занято другим запуском lan.sh"
  installed || { say "только что выключен (lan.sh down) — ничего не сделано"; return 0; }
  renew || die "сертификат не обновлён, работает прежний"
  # Caddy does not watch certificate files. Reload every day, also with the same pair: that repairs a reload that failed.
  if running; then
    compose exec -T "$service" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile --force >&2 ||
      die "сертификат записан, но Caddy его не перечитал"
  fi
  say "сертификат действует ещё дней: $(cert_days)"
}
cmd_watch() {
  local note="" fails=0
  lock -n || return 0
  installed || return 0
  load_config || { write_status false "$problem"; return 0; }
  if running; then
    probe || true
  else
    # Also while an update runs or the API is down: a start breaks nothing. After a power cut the LAN address may come
    # up later than Docker, and Docker does not retry such a start.
    note="контейнер был остановлен, запущен снова"
    if ! compose up -d >&2; then write_status false "контейнер остановлен и не запускается"; return 0; fi
    wait_ok || true
  fi
  if [ "$rc" = 0 ] && [ "$http" = 200 ]; then rm -f "$fails_file"; write_status true "$note"; return 0; fi
  # A new container would serve the same certificate.
  if bad_cert; then rm -f "$fails_file"; write_status false "$(reason)"; return 0; fi
  # A release restarts the API for a minute or two: neither repair nor report. If it hangs, the file goes stale.
  if update_running; then rm -f "$fails_file"; return 0; fi
  if ! main_site_ok; then
    rm -f "$fails_file"; write_status false "порт 80 тоже не отвечает: дело в API или сервере, не в LAN-входе"; return 0
  fi
  read -r fails 2>/dev/null < "$fails_file" || true
  [[ $fails =~ ^[0-9]+$ ]] || fails=0
  fails=$((fails + 1)); echo "$fails" > "$fails_file"
  # Recreate on the second failure in a row, then on every tenth after it.
  if [ $((fails % 10)) = 2 ]; then
    say "$(reason); сбоев подряд: $fails — пересоздаю контейнер"
    if compose up -d --force-recreate >&2 && wait_ok; then
      rm -f "$fails_file"; write_status true "контейнер пересоздан после сбоя"; return 0
    fi
  fi
  write_status false "$(reason); сбоев подряд: $fails"
}
cmd_status() {
  if installed; then echo "LAN-вход установлен"; else echo "LAN-вход не установлен"; fi
  load_config || { echo "$problem"; return 0; }
  compose ps -a || true
  if [ -f "$status_file" ]; then cat "$status_file"; fi
  openssl x509 -in "$tls/lan.crt" -noout -enddate 2>/dev/null || echo "сертификата нет"
  systemctl list-timers --no-pager "${timers[@]}" 2>/dev/null || true
}
cmd_down() {  # [--force]
  # With the router's record alive the shop would be left without the ERP: go on only when it is surely gone, or was
  # never there (ERP_LAN_DNS empty).
  local record=unknown
  if load_config || [ -z "$dns" ]; then record=$(dns_state); fi
  if [ "${1:-}" != --force ]; then
    case "$record" in
      lan) die "роутер ещё направляет имя сюда: сначала удалить запись на роутере (или lan.sh down --force)" ;;
      unknown) die "не удалось узнать у роутера (ERP_LAN_DNS), удалена ли запись: он не ответил, нет команды dig или" \
        "неверны переменные. Если запись жива, цех останется без ERP. Проверить на роутере, затем lan.sh down --force" ;;
    esac
  fi
  systemctl disable --now "${timers[@]}" >/dev/null 2>&1 || true
  lock -w 300 || die "занято другим запуском lan.sh"
  rm -f "${unit_dir:?}/erp-lan-watch.timer" "${unit_dir:?}/erp-lan-watch.service" \
    "${unit_dir:?}/erp-lan-cert.timer" "${unit_dir:?}/erp-lan-cert.service"
  systemctl daemon-reload || true
  # Compose refuses empty or malformed values, and removes by project name: fixed ones, so a typo in config/.env cannot
  # stop `down` halfway.
  ERP_LAN_BIND=127.0.0.1 ERP_LAN_NAME=off.invalid compose down >&2 || die "контейнер не удалён"
  rm -f "$status_file" "$fails_file"
  say "выключен"
}

case "${1:-}" in
  install) cmd_install ;;
  up) cmd_up ;;
  cert) cmd_cert ;;
  watch) cmd_watch ;;
  status) cmd_status ;;
  down) shift; cmd_down "$@" ;;
  *) echo "usage: lan.sh install|up|cert|watch|status|down [--force]" >&2; exit 2 ;;
esac
