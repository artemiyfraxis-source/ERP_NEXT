#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2317,SC2329 # node code in single quotes; functions called through check() and trap
# Both Caddyfiles and compose files with the real Docker, and deploy/lan.sh with a live container: a self-signed
# certificate, a stub `api`, only tailscale and systemctl are stubbed. Needs Docker: mandatory when CI=true, otherwise a
# visible skip. Nothing of the machine's own ERP is touched: own project, network, ports and ERP_HOME.
#   bash test/deploy/caddy.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
id=erp-lan-test-$$
cleanup() {
  if [ -n "${docker_ok:-}" ]; then
    docker ps -aq --filter "label=com.docker.compose.project=$id" | xargs -r docker rm -f >/dev/null 2>&1
    docker rm -f "$id-api" "$id-funnel" "$id-office" >/dev/null 2>&1
    docker network rm "$id" "$id-funnel" "$id-office" >/dev/null 2>&1
  fi
  rm -rf "$work"
}
trap cleanup EXIT
passed=0 failed=0
: > "$work/out.log"
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL $what"; echo "--- out.log"; tail -25 "$work/out.log"; echo "---"
  fi
}
finish() { echo "caddy.test.sh: $passed passed, $failed failed$1"; [ "$failed" = 0 ]; exit; }

# --- without Docker --------------------------------------------------------------------------------------------------
json_handles() { awk '/^\thandle \/[a-z-]+\.json \{/ { on = 1 } on { print } on && /^\t\}/ { on = 0 }' "$1"; }
json_handles "$repo/deploy/Caddyfile" > "$work/main.handles"
json_handles "$repo/deploy/Caddyfile.lan" > "$work/lan.handles"
check "three /*.json handles" [ "$(grep -c 'handle /' "$work/main.handles")" = 3 ]
check "the /*.json handles are the same in both Caddyfiles" cmp -s "$work/main.handles" "$work/lan.handles"
check "the main Caddyfile believes only the Docker gateway about the visitor" \
  [ "$(grep -E '^\s*trusted_proxies( |$)' "$repo/deploy/Caddyfile" | tr -s '\t ' ' ')" = " trusted_proxies static 172.16.0.0/12" ]
check "the LAN Caddyfile believes nobody" bash -c "! grep -q trusted_proxies '$repo/deploy/Caddyfile.lan'"
caddy=$(sed -n 's/^ *image: *\(caddy:[^ ]*\).*/\1/p' "$repo/deploy/docker-compose.yml")
check "both listeners run the same Caddy" grep -qF "image: $caddy" "$repo/deploy/docker-compose.lan.yml"
check ".env.example leaves the LAN listener off" [ "$(grep -c -E '^ERP_LAN_(BIND|NAME|DNS)=$' "$repo/deploy/.env.example")" = 3 ]

if docker info >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then docker_ok=1
elif [ "${CI:-}" = true ]; then check "Docker is mandatory in CI" false; finish ""
else finish "; SKIPPED: everything that needs Docker (no Docker here, CI has it)"; fi

# --- compose files ---------------------------------------------------------------------------------------------------
mkdir -p "$work/main/config"
cp "$repo/deploy/.env.example" "$work/main/config/.env"
ports() {  # compose config as JSON on stdin → service host:published:target, sorted
  node -e '
    const c = JSON.parse(require("fs").readFileSync(0, "utf8"));
    console.log(Object.entries(c.services).flatMap(([n, s]) => (s.ports || []).map(
      (p) => `${n} ${p.host_ip || "*"}:${p.published}:${p.target}`)).sort().join("\n"));'
}
main_ports=$(ERP_HOME=$work/main docker compose --env-file "$work/main/config/.env" -f "$repo/deploy/docker-compose.yml" \
  config --format json 2>> "$work/out.log" | ports)
check "the main stack publishes the same ports as before" [ "$main_ports" = "caddy *:80:80
caddy 127.0.0.1:8443:443" ]
lan_config() { env -u ERP_LAN_BIND -u ERP_LAN_NAME "$@" docker compose -f "$repo/deploy/docker-compose.lan.yml" config --format json 2>> "$work/out.log"; }
refused() { ! lan_config "$@" > /dev/null; }
check "LAN compose refuses without variables" refused
check "LAN compose refuses without ERP_LAN_NAME" refused ERP_LAN_BIND=192.0.2.10
check "LAN compose refuses without ERP_LAN_BIND" refused ERP_LAN_NAME=erp.example.test
check "LAN compose refuses an empty ERP_LAN_BIND" refused ERP_LAN_BIND= ERP_LAN_NAME=erp.example.test
check "LAN compose publishes only the LAN address" \
  [ "$(lan_config ERP_LAN_BIND=192.0.2.10 ERP_LAN_NAME=erp.example.test | ports)" = "caddy-lan 192.0.2.10:443:443" ]

# --- main Caddyfile --------------------------------------------------------------------------------------------------
for _ in 1 2 3; do docker pull -q "$caddy" >> "$work/out.log" 2>&1 && break; sleep 5; done
for domain in :80 erp.example.test; do
  check "deploy/Caddyfile is valid with ERP_DOMAIN=$domain" bash -c "docker run --rm --network none -e 'ERP_DOMAIN=$domain' \
    -v '$repo/deploy/Caddyfile:/etc/caddy/Caddyfile:ro' '$caddy' \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >> '$work/out.log' 2>&1"
done

# --- live LAN listener -----------------------------------------------------------------------------------------------
name=erp.example.test
free_port() {
  local p
  while :; do
    p=$((20000 + RANDOM % 10000))
    (exec 3<> "/dev/tcp/127.0.0.1/$p") 2>/dev/null || { echo "$p"; return; }
  done
}
# Below the system's ephemeral ports (32768+): a port Docker picks there may already belong to an outgoing connection.
port=$(free_port)
api_port=$port
while [ "$api_port" = "$port" ]; do api_port=$(free_port); done
export ERP_HOME=$work/lan ERP_LAN_UNIT_DIR=$work/units ERP_LAN_TEST_PORT=$port STUB_CERT=$work/first
mkdir -p "$ERP_HOME/app" "$ERP_HOME/config" "$ERP_HOME/status" "$work/units" "$work/bin"
cp -R "$repo/deploy" "$ERP_HOME/app/deploy"
printf 'ERP_LAN_BIND=127.0.0.1\nERP_LAN_NAME=%s\n' "$name" > "$ERP_HOME/config/.env"
# The same compose file with an own project, network and unprivileged port.
sed -i -e "s/^name: erp-lan$/name: $id/" -e "s/name: erp_default/name: $id/" -e "s/:443:443\"/:$port:443\"/" \
  "$ERP_HOME/app/deploy/docker-compose.lan.yml"
for c in first second; do
  openssl req -x509 -newkey rsa:2048 -nodes -days 60 -subj "/CN=$name" -addext "subjectAltName=DNS:$name" \
    -keyout "$work/$c.key" -out "$work/$c.crt" 2>/dev/null
done
cat "$work/first.crt" "$work/second.crt" > "$work/ca.crt"
export CURL_CA_BUNDLE=$work/ca.crt
printf '#!/usr/bin/env bash\nexit 0\n' > "$work/bin/systemctl"
cat > "$work/bin/tailscale" <<'S'
#!/usr/bin/env bash
while [ $# -gt 0 ]; do
  case "$1" in --cert-file) cp "$STUB_CERT.crt" "$2" ;; --key-file) cp "$STUB_CERT.key" "$2" ;; esac
  shift
done
S
chmod +x "$work/bin"/*
cat > "$work/api.Caddyfile" <<'S'
{
	admin off
	auto_https off
}
:8000 {
	header Strict-Transport-Security "max-age=31536000; includeSubDomains"
	respond "xff={header.X-Forwarded-For} proto={header.X-Forwarded-Proto} host={host}"
}
S
docker network create "$id" >> "$work/out.log" 2>&1
docker run -d --name "$id-api" --network "$id" --network-alias api -p "127.0.0.1:$api_port:8000" \
  -v "$work/api.Caddyfile:/etc/caddy/Caddyfile:ro" "$caddy" >> "$work/out.log" 2>&1

lan() { PATH="$work/bin:$PATH" bash "$ERP_HOME/app/deploy/lan.sh" "$@" >> "$work/out.log" 2>&1; }
get() { curl -sS --max-time 10 --noproxy '*' --resolve "$name:$port:127.0.0.1" "$@" 2>> "$work/out.log"; }
served() { openssl s_client -connect "127.0.0.1:$port" -servername "$name" < /dev/null 2>/dev/null | openssl x509 -noout -fingerprint; }
fingerprint() { openssl x509 -in "$work/$1.crt" -noout -fingerprint; }
container() { docker ps -q --no-trunc --filter "label=com.docker.compose.project=$id"; }

check "lan.sh install" lan install
get -D "$work/headers" -o "$work/body" -H 'X-Forwarded-For: 203.0.113.9' -H 'X-Forwarded-Proto: http' "https://$name:$port/api/health"
check "200 through the LAN listener" grep -q -E '^HTTP/[0-9.]+ 200' "$work/headers"
curl -sS --max-time 10 --noproxy '*' --retry 5 --retry-connrefused -D "$work/api.headers" -o /dev/null "http://127.0.0.1:$api_port/" 2>> "$work/out.log"
check "the stub api does send HSTS" grep -qi '^strict-transport-security' "$work/api.headers"
check "no HSTS on the LAN" bash -c "! grep -qi '^strict-transport-security' '$work/headers'"
check "no Alt-Svc on the LAN" bash -c "! grep -qi '^alt-svc' '$work/headers'"
check "a forged X-Forwarded-For is replaced with the client's address" \
  bash -c "grep -q -E '^xff=[0-9a-f.:]+ ' '$work/body' && ! grep -q 203.0.113.9 '$work/body'"
check "the api sees https and the usual name" grep -q "proto=https host=$name" "$work/body"
check "/lan-status.json is served" bash -c "printf '%s' '$(get "https://$name:$port/lan-status.json")' | grep -q '\"ok\": true'"
check "a missing /*.json is 404" [ "$(get -o /dev/null -w '%{http_code}' "https://$name:$port/update-status.json")" = 404 ]

check "the first certificate is served" [ "$(served)" = "$(fingerprint first)" ]
before=$(container)
STUB_CERT=$work/second
check "lan.sh cert" lan cert
check "the new certificate is served after the reload" [ "$(served)" = "$(fingerprint second)" ]
check "without a new container" [ "$(container)" = "$before" ]

check "lan.sh up, nothing changed" lan up
check "keeps the container" [ "$(container)" = "$before" ]
check "the container has its memory ceiling" [ "$(docker inspect "$(container)" --format '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}')" = "536870912 536870912" ]
cp "$ERP_HOME/app/deploy/Caddyfile.lan" "$work/good"
printf 'broken {\n' >> "$ERP_HOME/app/deploy/Caddyfile.lan"
check "lan.sh up refuses a broken config" bash -c "! PATH='$work/bin:$PATH' bash '$ERP_HOME/app/deploy/lan.sh' up >> '$work/out.log' 2>&1"
check "and keeps the running container" [ "$(container)" = "$before" ]
{ cat "$work/good"; echo '# changed'; } > "$work/changed"
mv "$work/changed" "$ERP_HOME/app/deploy/Caddyfile.lan"   # a new inode, as after a code switch
check "lan.sh up with a changed config" lan up
check "recreates the container" [ "$(container)" != "$before" ]

docker stop -t 1 "$(container)" >> "$work/out.log" 2>&1
check "stopped container" [ -z "$(container)" ]
check "lan.sh watch starts it again" lan watch
check "and it answers" [ "$(get -o /dev/null -w '%{http_code}' "https://$name:$port/api/health")" = 200 ]
check "lan.sh down" lan down
check "no container left" [ -z "$(docker ps -aq --filter "label=com.docker.compose.project=$id")" ]

# --- live main Caddyfile: who tells the visitor's address and scheme --------------------------------------------------
# A request from this machine enters a container from the gateway of its network: 172.16/12 is the way the Funnel comes,
# any other network stands for a PC with its own address.
main_caddy() {  # name network-prefix → sets $gateway, $http (its port)
  local octet
  gateway=""
  for _ in 1 2 3 4 5 6 7 8; do
    octet=$((RANDOM % 250 + 1))
    docker network create --subnet "$2.$octet.0/24" --gateway "$2.$octet.1" "$id-$1" >> "$work/out.log" 2>&1 && gateway=$2.$octet.1 && break
  done
  docker network connect --alias api "$id-$1" "$id-api" >> "$work/out.log" 2>&1
  http=$(free_port)
  docker run -d --name "$id-$1" --network "$id-$1" -p "127.0.0.1:$http:80" -e ERP_DOMAIN=:80 \
    -v "$repo/deploy/Caddyfile:/etc/caddy/Caddyfile:ro" -v "$ERP_HOME/status:/srv/status:ro" "$caddy" >> "$work/out.log" 2>&1
  curl -sS --max-time 10 --noproxy '*' --retry 10 --retry-all-errors --retry-delay 1 -D "$work/$1.headers" -o "$work/$1.body" \
    -H 'X-Forwarded-For: 198.51.100.4, 203.0.113.9' -H 'X-Forwarded-Proto: https' "http://127.0.0.1:$http/api/health" 2>> "$work/out.log"
}
main_caddy funnel 172.29
check "through the Funnel the api gets the visitor's own address, one, and https" grep -q '^xff=203\.0\.113\.9 proto=https ' "$work/funnel.body"
check "and the browser gets no HSTS" bash -c "grep -q '^HTTP/1.1 200' '$work/funnel.headers' && ! grep -qi '^strict-transport-security' '$work/funnel.headers'"
main_caddy office 10.213
check "a PC is known by its own address and scheme, whatever it writes" grep -qF "xff=$gateway proto=http " "$work/office.body"
check "and the api's headers pass as they are" grep -qi '^strict-transport-security' "$work/office.headers"
finish ""
