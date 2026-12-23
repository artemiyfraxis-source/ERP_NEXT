#!/usr/bin/env bash
# deploy/update.sh against a stubbed docker (test/deploy/stubs): which production commands run in which case.
#   bash test/deploy/update.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
stubs=$(cd "$(dirname "$0")/stubs" && pwd)
work=$(mktemp -d)
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
unix=$work; work=$(native "$work")   # PATH needs the first form, everything the scripts compare the second
trap 'rm -rf "$work"' EXIT
passed=0 failed=0
# shellcheck source=test/deploy/python.sh
. "$repo/test/deploy/python.sh" || exit

# update.sh waits 15 s before it repeats a build or a fetch: a no-op `sleep` for the cases that fail there.
mkdir -p "$work/nosleep" && printf '#!/usr/bin/env bash\nexit 0\n' > "$work/nosleep/sleep" && chmod +x "$work/nosleep/sleep"

# A clock that jumps half an hour ahead once the rehearsal is torn down.
mkdir -p "$work/late"
cat > "$work/late/date" <<S
#!/usr/bin/env bash
if [ "\$*" = +%s ] && [ -e "\$STUB_STATE/late" ]; then echo \$((\$("$(command -v date)" +%s) + 1800)); else exec "$(command -v date)" "\$@"; fi
S
chmod +x "$work/late/date"

setup() {  # name db_rev plan — fresh ERP_HOME: app (running, old1234) + app.new (new5678)
  home=$work/$1
  mkdir -p "$home/app" "$home/app.new" "$home/status" "$home/backups" "$home/config" "$home/stub"
  cp -R "$repo/deploy" "$home/app/deploy"; echo old1234 > "$home/app/REVISION"
  cp -R "$repo/deploy" "$home/app.new/deploy"; echo new5678 > "$home/app.new/REVISION"
  : > "$home/config/.env"
  printf '%s\n' "$2" > "$home/stub/db_rev"; echo old > "$home/stub/image_latest"; echo old > "$home/stub/image_of_api"
  : > "$home/docker.log"
  unset STUB_REHEARSAL_MIGRATE_RC STUB_PROD_MIGRATE_RC STUB_PROD_MIGRATE_COMMITS STUB_HEALTH_RC STUB_BUILD_RC
  unset STUB_IMAGE_MISSING STUB_PULL_RC
  export ERP_HOME=$home STUB_STATE=$home/stub STUB_LOG=$home/docker.log STUB_PLAN=$3
  export STUB_HEAD
  STUB_HEAD=$(printf '%s\n' "$3" | awk '$1 == "head" { print $2 }')
  export ERP_MIN_FREE_PCT=0 ERP_HEALTH_SECONDS=0 ERP_DB_SECONDS=0
  # Never the units of the machine the tests run on: the own CI runners live on the server.
  mkdir -p "$home/units"; export ERP_LAN_UNIT_DIR=$home/units ERP_LAN_TRIES=1
}
run_update() {
  # The script text is passed with -c ($0 = its path, as when run from a file): Windows refuses to move app.new while
  # bash holds the file open; on the Linux server the plain `bash app.new/deploy/update.sh` behaves the same.
  local script=$ERP_HOME/app.new/deploy/update.sh
  PATH="$pybin:$stubs:$PATH" bash -c "$(cat "$script")" "$script" > "$ERP_HOME/out.log" 2>&1
  rc=$?
}
log() { cat "$ERP_HOME/docker.log"; }
prod_calls() { grep -v -- '-p erp-rehearsal' "$ERP_HOME/docker.log" | grep '^compose ' || true; }
line_of() { grep -n -F -- "$1" "$ERP_HOME/docker.log" | head -1 | cut -d: -f1; }
result() { cat "$ERP_HOME/status/update-result.json" 2>/dev/null; }

check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else
    failed=$((failed + 1)); echo "FAIL [$case_name] $what"
    echo "--- out.log"; tail -15 "$ERP_HOME/out.log"; echo "--- docker.log"; tail -25 "$ERP_HOME/docker.log"; echo "---"
  fi
}
has() { log | grep -q -F -- "$1"; }
hasnt() { ! has "$1"; }
prod_has() { prod_calls | grep -q -F -- "$1"; }
prod_hasnt() { ! prod_has "$1"; }
result_has() { result | grep -q -F -- "$1"; }
before() { local a b; a=$(line_of "$1"); b=$(line_of "$2"); [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }
dump_ok() { local d=$ERP_HOME/backups/pre-update n; n=$(find "$d" -name "erp_*$1.dump" | head -1)
  [ -n "$n" ] && [ -s "$n" ] && (cd "$d" && sha256sum -c --status "$(basename "$n").sha256"); }
no_dump() { [ -z "$(find "$ERP_HOME/backups/pre-update" -name "erp_*$1.dump" 2>/dev/null)" ]; }
rev_is() { [ "$(cat "$ERP_HOME/$1/REVISION")" = "$2" ]; }

case_name="no new revision"
setup norev 0088_x "head 0088_x"
run_update
check "exit 0" [ "$rc" = 0 ]
check "candidate image built" has "build -t erp-next:candidate"
check "the build gets the new commit for /version.json" has "build -t erp-next:candidate --build-arg APP_REVISION=new5678 -f"
check "pre-update backup taken with a valid sha256" dump_ok "[0-9]"
check "rehearsal skipped" hasnt "erp-rehearsal"
check "api and worker not stopped" prod_hasnt "stop api worker"
check "no migration run" prod_hasnt "api sh -s"
check "no final dump" no_dump "-final"
check "candidate promoted to latest" has "tag new erp-next:latest"
check "running image kept as previous" before "tag old erp-next:previous" "tag new erp-next:latest"
check "stack restarted" prod_has "up -d"
check "code switched" rev_is app new5678
check "previous code kept" rev_is app.prev old1234
check "result ok:true" result_has '"ok": true'
check "one time in the result: finished_at" bash -c "! grep -q '\"at\"' '$ERP_HOME/status/update-result.json'"
check "result has finished_at in UTC ISO" bash -c "grep -q -E '\"finished_at\": \"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z\"' '$ERP_HOME/status/update-result.json'"
check "same Caddyfile: Caddy not recreated" prod_hasnt "force-recreate --no-deps caddy"
check "no LAN variables: the LAN listener is not touched" hasnt "docker-compose.lan.yml"
check "no LAN variables: no LAN files" [ -z "$(find "$ERP_HOME/status" "$ERP_HOME/config" "$ERP_HOME/units" -name '*lan*')" ]
check "no LAN variables: the message is the same as before" result_has '"message": "установлена new5678; новых миграций нет", '

case_name="images named by digest"
setup images 0088_x "head 0088_x"
digests=$(sed -n 's/^ *image: *\([^ ]*@sha256:[0-9a-f]*\).*/\1/p' "$repo"/deploy/docker-compose*.yml | sort -u)
export STUB_IMAGE_MISSING=1
run_update
check "exit 0" [ "$rc" = 0 ]
for image in $digests; do
  check "${image%%@*} is fetched before anything of the production is touched" before "pull -q $image" "up -d db backup"
done
check "each once" [ "$(log | grep -c '^pull ')" = "$(printf '%s\n' "$digests" | wc -l)" ]
setup images-present 0088_x "head 0088_x"
run_update
check "an image already here is not asked for again" hasnt "pull"

case_name="an image cannot be fetched"
setup nopull 0088_x "head 0088_x"
export STUB_IMAGE_MISSING=1 STUB_PULL_RC=1
PATH="$unix/nosleep:$PATH" run_update
check "exit 1" [ "$rc" = 1 ]
check "result step images" result_has '"step": "images"'
check "nothing of the production touched" [ -z "$(prod_calls)" ]
check "code not switched" rev_is app old1234

case_name="the sort order of text"
setup collation 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_COLLATIONS=$'erp 2.41 2.41\npostgres 2.41 2.41\ntemplate1 2.41 2.41'
run_update
check "the same everywhere: exit 0" [ "$rc" = 0 ]
export STUB_COLLATIONS=$'erp 2.41 2.41\ntemplate0 - 2.41\ntemplate1 2.41 2.41'
setup collation-template0 0088_x "head 0088_x"
run_update
check "template0 without a recorded version is no mismatch" [ "$rc" = 0 ]
check "the new image is asked, by its digest" bash -c "grep -q -E 'run --rm --network none --entrypoint getconf postgres:16@sha256:[0-9a-f]{64} GNU_LIBC_VERSION' '$ERP_HOME/docker.log'"
unset STUB_COLLATIONS
for differs in "image:STUB_LIBC=2.43" "running:STUB_COLLATIONS=erp 2.36 2.41" "another-database:STUB_COLLATIONS=erp 2.41 2.41
template1 2.36 2.41" "unknown-image:STUB_LIBC="; do
  case_name="the sort order differs (${differs%%:*})"
  setup "collation-${differs%%:*}" 0088_x $'head 0089_y\npending 0089_y 0'
  export "${differs#*:}"
  run_update
  unset STUB_LIBC STUB_COLLATIONS
  check "exit 1" [ "$rc" = 1 ]
  check "result step collation" result_has '"step": "collation"'
  check "no rehearsal, no migration" hasnt "api sh -s"
  check "api and worker not stopped" prod_hasnt "stop api worker"
  check "no container recreated" bash -c "! grep -q -E '(^| )up -d$' '$ERP_HOME/docker.log'"
  check "the image not replaced" hasnt "tag new erp-next:latest"
  check "code not switched" rev_is app old1234
  check "a copy was taken" dump_ok "[0-9]"
done

case_name="config/logins cannot be a folder"
setup nologins 0088_x $'head 0089_y\npending 0089_y 0'
echo file > "$ERP_HOME/config/logins"; mkdir -p "$ERP_HOME/import"; echo keep > "$ERP_HOME/import/logins.csv"; echo db > "$ERP_HOME/import/real.db"
run_update
check "the update stays green: exit 0" [ "$rc" = 0 ]
check "it says so" grep -q 'Папка списков входов не создана' "$ERP_HOME/out.log"
check "the old list stays where it was" [ "$(cat "$ERP_HOME/import/logins.csv")" = keep ]
check "the database leaves import/ all the same" [ "$(cat "$ERP_HOME/config/real.db")" = db ]
check "the result says it too" result_has 'прошли репетицию и сверку; списки входов не перенесены и не выданы, причина в журнале"'
check "result ok:true" result_has '"ok": true, "step": "finished"'

case_name="late before the production is touched"
setup late 0088_x "head 0088_x"
ERP_RUN_STARTED=$(($(date +%s) - 31 * 60)); export ERP_RUN_STARTED
run_update
unset ERP_RUN_STARTED
check "exit 1" [ "$rc" = 1 ]
check "result step time" result_has '"step": "time"'
check "nothing of the production touched" [ -z "$(prod_calls)" ]
check "code not switched" rev_is app old1234

case_name="late after the rehearsal"
setup late-rehearsal 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_CLOCK_JUMP=1
PATH="$unix/late:$PATH" run_update
unset STUB_CLOCK_JUMP
check "exit 1" [ "$rc" = 1 ]
check "the rehearsal ran" has "-p erp-rehearsal"
check "result step time" result_has '"step": "time"'
check "api and worker not stopped" prod_hasnt "stop api worker"
check "code not switched" rev_is app old1234
check "no mark of a cut-off update" [ ! -e "$ERP_HOME/status/update-switch" ]

case_name="issued passwords and a transferred database leave import/"
setup private 0088_x "head 0088_x"
mkdir -p "$ERP_HOME/import/devices" "$ERP_HOME/config/logins"
echo outside > "$ERP_HOME/outside"; chmod 644 "$ERP_HOME/outside"; ln -s "$ERP_HOME/outside" "$ERP_HOME/import/logins-link.csv" 2>/dev/null
echo new > "$ERP_HOME/import/logins.csv"; echo old > "$ERP_HOME/import/logins-20261001-120000.csv"
echo kept > "$ERP_HOME/config/logins/logins.csv"; echo db > "$ERP_HOME/import/real.db"; echo stock > "$ERP_HOME/import/lots.csv"
run_update
check "exit 0" [ "$rc" = 0 ]
links="devices lots.csv"; [ ! -L "$ERP_HOME/import/logins-link.csv" ] || links="devices logins-link.csv lots.csv"
[ -L "$ERP_HOME/import/logins-link.csv" ] || rm -f "$ERP_HOME/import/logins-link.csv" "$ERP_HOME/config/logins/logins-link.csv"
check "import/ keeps only the rest" [ "$(cd "$ERP_HOME/import" && echo *)" = "$links" ]
check "a link is not followed" bash -c "[ \"\$(cat '$ERP_HOME/outside')\" = outside ] && [ ! -e '$ERP_HOME/config/logins/logins-link.csv' ]"
check "nor are the modes of its target changed" [ "$(stat -c %a "$ERP_HOME/outside")" = 644 ]
check "nothing left half-moved" [ -z "$(find "$ERP_HOME/config" -name '.moving-*')" ]
check "the lists are in config/logins, none replaced" bash -c "cd '$ERP_HOME/config/logins' && [ \"\$(cat logins.csv)\" = kept ] && [ \"\$(cat logins-20*-*-*_*.csv)\" = new ] && [ \"\$(cat logins-20261001-120000.csv)\" = old ]"
check "the database is in config/" [ "$(cat "$ERP_HOME/config/real.db")" = db ]
check "new lists are written to config/logins" prod_has "config/logins:/logins api python -m app.modules.identity.issue_logins --out /logins/logins.csv"

case_name="rehearsal red"
setup red 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_REHEARSAL_MIGRATE_RC=24
run_update
check "exit 1" [ "$rc" = 1 ]
check "pre-update backup taken" dump_ok "[0-9]"
check "rehearsal ran" has "-p erp-rehearsal"
check "rehearsal torn down" has "-p erp-rehearsal -f"
check "rehearsal project removed with volumes" bash -c "grep -F -- '-p erp-rehearsal' '$ERP_HOME/docker.log' | tail -1 | grep -q 'down -v'"
check "prod api/worker never stopped" prod_hasnt "stop api worker"
check "prod migration never run" prod_hasnt "api sh -s"
check "prod never restarted" bash -c "! grep -v -- '-p erp-rehearsal' '$ERP_HOME/docker.log' | grep -E '(^| )up -d$'"
check "candidate not promoted" hasnt "tag new erp-next:latest"
check "code not switched" rev_is app old1234
check "result ok:false, step rehearsal, names the failed step" \
  bash -c "grep -q '\"ok\": false' '$ERP_HOME/status/update-result.json' && grep -q '\"step\": \"rehearsal\"' '$ERP_HOME/status/update-result.json' && grep -q 'compare' '$ERP_HOME/status/update-result.json'"

case_name="integrity module missing in the new version"
setup nointegrity 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_REHEARSAL_MIGRATE_RC=20
run_update
check "exit 1" [ "$rc" = 1 ]
check "prod untouched" prod_hasnt "stop api worker"
check "result names integrity-missing" result_has "integrity-missing"

case_name="destructive without approval"
setup destr 0088_x $'head 0089_y\npending 0089_y 1'
run_update
check "exit 1" [ "$rc" = 1 ]
check "pre-update backup taken" dump_ok "[0-9]"
check "rehearsal not run" hasnt "erp-rehearsal"
check "prod untouched" prod_hasnt "stop api worker"
check "candidate not promoted" hasnt "tag new erp-next:latest"
check "code not switched" rev_is app old1234
check "result asks for the owner's approval" result_has "нужна отмашка владельца"
check "result names the revision to approve" result_has '"approve": "0089_y"'

case_name="destructive approved"
setup approved 0088_x $'head 0089_y\npending 0089_y 1'
printf 'other_rev\n0089_y\n' > "$ERP_HOME/status/migration-approved"
run_update
check "exit 0" [ "$rc" = 0 ]
check "rehearsal ran" has "-p erp-rehearsal"
check "the approval is spent" [ ! -e "$ERP_HOME/status/migration-approved" ]
check "rehearsal before stopping prod" before "-p erp-rehearsal" "stop api worker"
check "final dump while api is stopped" before "stop api worker" "-final"
check "final dump taken" dump_ok "-final"
check "migration after the final dump" before "-final" "INTEGRITY_DIR=/integrity api sh -s"
check "candidate promoted before the migration" before "tag new erp-next:latest" "INTEGRITY_DIR=/integrity api sh -s"
check "started after the migration" bash -c "grep -n -E '(^| )up -d$' '$ERP_HOME/docker.log' | tail -1 | cut -d: -f1 | { read -r up; [ \"\$up\" -gt $(line_of "INTEGRITY_DIR=/integrity api sh -s") ]; }"
check "result ok:true" result_has '"ok": true'

case_name="destructive approved, the rehearsal is red"
setup approvedred 0088_x $'head 0089_y\npending 0089_y 1'
echo 0089_y > "$ERP_HOME/status/migration-approved"; export STUB_REHEARSAL_MIGRATE_RC=24
run_update
check "exit 1" [ "$rc" = 1 ]
check "the approval does not wait for the night run" [ ! -e "$ERP_HOME/status/migration-approved" ]

case_name="destructive approved long ago"
setup approvedold 0088_x $'head 0089_y\npending 0089_y 1'
echo 0089_y > "$ERP_HOME/status/migration-approved"; touch -d '61 minutes ago' "$ERP_HOME/status/migration-approved"
run_update
check "exit 1" [ "$rc" = 1 ]
check "asks again" result_has "нужна отмашка владельца"
check "prod untouched" prod_hasnt "stop api worker"

case_name="prod migration failed, database unchanged"
setup migfail 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_PROD_MIGRATE_RC=22
run_update
check "exit 1" [ "$rc" = 1 ]
check "previous image back as latest" has "tag old erp-next:latest"
check "the previous version started again" bash -c "grep -q -E '(^| )up -d$' '$ERP_HOME/docker.log'"
check "its code is back" rev_is app old1234
check "no mark, but HOLD: nothing is installed by the timer" bash -c "[ ! -e '$ERP_HOME/status/update-switch' ] && [ -s '$ERP_HOME/status/update-hold' ]"
check "result step migrate" result_has '"step": "migrate"'

case_name="prod check failed after the migration committed"
setup migcommitted 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_PROD_MIGRATE_RC=24 STUB_PROD_MIGRATE_COMMITS=1
run_update
check "exit 1" [ "$rc" = 1 ]
check "api/worker stay stopped" prod_hasnt "start api worker"
check "previous image not restored over the migrated database" hasnt "tag old erp-next:latest"
check "result step compare, tells how to restore" bash -c "grep -q '\"step\": \"compare\"' '$ERP_HOME/status/update-result.json' && grep -q 'recover.sh --restore или recover.sh --accept' '$ERP_HOME/status/update-result.json'"
mark_is() { "$pybin/python3" -c 'import json, sys; m = json.load(open(sys.argv[1], encoding="utf-8")); sys.exit(not eval(sys.argv[2]))' "$(native "$ERP_HOME/status/update-switch")" "$1"; }
check "the wait for the owner is marked, with the way back" mark_is 'm["state"] == "red" and (m["rev"], m["head"], m["image"]) == ("new5678", "0089_y", "new") and (m["old"], m["was"], m["old_image"]) == ("old1234", "0088_x", "old") and m["dump"].endswith("-final.dump")'

case_name="prod check gave no answer after the migration committed"
setup noanswer 0088_x $'head 0089_y\npending 0089_y 0'
export STUB_PROD_MIGRATE_RC=23 STUB_PROD_MIGRATE_COMMITS=1
run_update
check "exit 1" [ "$rc" = 1 ]
check "api/worker stay stopped" bash -c "! grep -v -- '-p erp-rehearsal' '$ERP_HOME/docker.log' | grep -E '(^| )up -d$'"
check "without an answer it is red: the owner decides" mark_is 'm["state"] == "red"'

case_name="an earlier update is not in order"
for state in switching red restoring; do
  setup "unfinished-$state" 0088_x "head 0088_x"
  echo "{\"state\": \"$state\", \"rev\": \"old1234\", \"old\": \"older\", \"from\": \"older\"}" > "$ERP_HOME/status/update-switch"
  run_update
  check "$state: exit 1" [ "$rc" = 1 ]
  check "$state: nothing of the production touched" [ -z "$(prod_calls)" ]
  check "$state: its mark is not erased" mark_is "m['state'] == '$state'"
done
setup unfinished-other 0088_x "head 0088_x"
echo '{"state": "red", "rev": "other99", "old": "older"}' > "$ERP_HOME/status/update-switch"
run_update
check "a mark about code that is no longer here does not stop it" [ "$rc" = 0 ]
check "and is gone" [ ! -e "$ERP_HOME/status/update-switch" ]

case_name="health red without migrations"
setup healthred 0088_x "head 0088_x"
export STUB_HEALTH_RC=1
run_update
check "exit 1" [ "$rc" = 1 ]
check "previous image back as latest" has "tag old erp-next:latest"
check "result step start" result_has '"step": "start"'

case_name="database revision unknown to the new code"
setup unknown 0090_z $'head 0088_x\nunknown 0090_z'
run_update
check "exit 1" [ "$rc" = 1 ]
check "rehearsal not run" hasnt "erp-rehearsal"
check "candidate not promoted" hasnt "tag new erp-next:latest"
check "code not switched" rev_is app old1234

case_name="low disk"
setup disk 0088_x "head 0088_x"
export ERP_MIN_FREE_PCT=101
run_update
check "exit 1" [ "$rc" = 1 ]
check "nothing built" hasnt "build"
check "no backup" no_dump ""
check "result step disk" result_has '"step": "disk"'

case_name="pre-update backup rotation"
setup rotation 0088_x "head 0088_x"
mkdir -p "$ERP_HOME/backups/pre-update"
for i in 01 02 03 04 05 06 07 08 09 10 11; do
  f=$ERP_HOME/backups/pre-update/erp_2026-01-$i.dump
  echo old > "$f"; echo x > "$f.sha256"; touch -d "2026-01-$i" "$f"
done
run_update
check "exit 0" [ "$rc" = 0 ]
check "keeps 10 dumps" [ "$(find "$ERP_HOME/backups/pre-update" -name '*.dump' | wc -l)" -eq 10 ]
check "oldest dropped with its sha256" bash -c "[ ! -e '$ERP_HOME/backups/pre-update/erp_2026-01-01.dump' ] && [ ! -e '$ERP_HOME/backups/pre-update/erp_2026-01-01.dump.sha256' ]"
check "daily backups untouched" [ ! -d "$ERP_HOME/backups/daily" ]

case_name="no REVISION file"
setup norevfile 0088_x "head 0088_x"
rm "$ERP_HOME/app.new/REVISION"
run_update
check "exit 0" [ "$rc" = 0 ]
check "the build still runs, write-version.mjs replaces ? with the build time" \
  has "build -t erp-next:candidate --build-arg APP_REVISION=? -f"

case_name="image build fails twice"
setup buildfail 0088_x "head 0088_x"
export STUB_BUILD_RC=1
PATH="$unix/nosleep:$PATH" run_update
check "exit 1" [ "$rc" = 1 ]
check "retried once, both with the commit" [ "$(log | grep -c -F -- 'build -t erp-next:candidate --build-arg APP_REVISION=new5678 -f')" = 2 ]
check "result step build" result_has '"step": "build"'
check "no backup" no_dump ""
check "code not switched" rev_is app old1234
check "candidate not promoted" hasnt "tag new erp-next:latest"

case_name="Caddyfile changed"
setup caddy 0088_x "head 0088_x"
printf '# new route\n' >> "$ERP_HOME/app.new/deploy/Caddyfile"
run_update
check "exit 0" [ "$rc" = 0 ]
check "Caddy recreated after the code switch" prod_has "up -d --force-recreate --no-deps caddy"

# --- the LAN HTTPS listener (deploy/lan.sh; its own rules are in lan.test.sh) ---
mkdir -p "$work/lanbin"
printf '#!/usr/bin/env bash\nexit 0\n' > "$work/lanbin/flock"
printf '#!/usr/bin/env bash\nprintf "200 0.012"\n' > "$work/lanbin/curl"
printf '#!/usr/bin/env bash\nexit 0\n' > "$work/lanbin/systemctl"
chmod +x "$work/lanbin"/*
lan_vars() { printf 'ERP_LAN_BIND=192.0.2.10\nERP_LAN_NAME=erp.example.test\n' >> "$ERP_HOME/config/.env"; }
lan_installed() {  # units of this ERP_HOME, a certificate, a running container
  printf 'Environment=ERP_HOME=%s\n' "$ERP_HOME" > "$ERP_HOME/units/erp-lan-watch.service"
  mkdir -p "$ERP_HOME/config/lan-tls"
  MSYS2_ARG_CONV_EXCL='/CN=' openssl req -x509 -newkey rsa:2048 -nodes -days 60 -subj /CN=erp.example.test \
    -addext subjectAltName=DNS:erp.example.test -keyout "$ERP_HOME/config/lan-tls/lan.key" \
    -out "$ERP_HOME/config/lan-tls/lan.crt" 2>/dev/null
  cp "$repo/deploy/Caddyfile.lan" "$ERP_HOME/stub/lan_caddyfile"; : > "$ERP_HOME/stub/lan_running"
}

case_name="LAN variables set, listener not installed"
setup lanvars 0088_x "head 0088_x"
lan_vars
PATH="$unix/lanbin:$PATH" run_update
check "exit 0" [ "$rc" = 0 ]
check "nothing started" hasnt "docker-compose.lan.yml"
check "message without a note" result_has '"message": "установлена new5678; новых миграций нет", '

case_name="LAN listener installed"
setup lanok 0088_x "head 0088_x"
lan_vars; lan_installed
printf '# new route\n' >> "$ERP_HOME/app.new/deploy/Caddyfile"
printf '# new route\n' >> "$ERP_HOME/app.new/deploy/Caddyfile.lan"
PATH="$unix/lanbin:$PATH" run_update
check "exit 0" [ "$rc" = 0 ]
check "config validated after the main Caddy step" before "up -d --force-recreate --no-deps caddy" "caddy validate"
check "the changed Caddyfile.lan recreates the container" before "caddy validate" "docker-compose.lan.yml up -d --force-recreate"
check "message without a note" result_has '"message": "установлена new5678; новых миграций нет", '

for broken in STUB_LAN_VALIDATE_RC STUB_LAN_UP_RC; do
  case_name="LAN listener fails ($broken)"
  setup "lanfail-$broken" 0088_x $'head 0089_y\npending 0089_y 0'
  lan_vars; lan_installed
  export "$broken=1"
  PATH="$unix/lanbin:$PATH" run_update
  unset "$broken"
  check "the release does not fail" [ "$rc" = 0 ]
  check "not rolled back" bash -c "! grep -q -F 'tag old erp-next:latest' '$ERP_HOME/docker.log'"
  check "code switched" rev_is app new5678
  check "the later steps still run" has "app.modules.identity.issue_logins"
  check "result ok:true with a note" result_has 'прошли репетицию и сверку; LAN-вход не обновлён, причина в журнале"'
  check "result ok:true" result_has '"ok": true, "step": "finished"'
  check "no address or name in the public result" bash -c "! grep -q -e 192.0.2.10 -e erp.example.test '$ERP_HOME/status/update-result.json'"
done

echo "update.test.sh: $passed passed, $failed failed"
[ "$failed" = 0 ]
