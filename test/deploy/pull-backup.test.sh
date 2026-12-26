#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2329 # requests and stubs carry their own $; a function called through check()
# The off-server copy of the database: what deploy/backup-read.sh gives and refuses, and deploy/pull-backup.ps1 talking to
# it through a stub ssh — with the key tied to that script (the request comes as one string) and with an administrator's
# key (the command is run as it is). The PowerShell half needs powershell or pwsh; without one it is skipped and says so.
#   bash test/deploy/pull-backup.test.sh
set -uo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
passed=0 failed=0 out="" rc=0
check() {  # description condition...
  local what=$1; shift
  if "$@"; then passed=$((passed + 1)); else failed=$((failed + 1)); echo "FAIL $what (rc=$rc)"; echo "$out"; fi
}
export BACKUP_ROOT=$work/backups
daily=$BACKUP_ROOT/daily
read_backup() { out=$(bash "$repo/deploy/backup-read.sh" "$@" 2>&1); rc=$?; }

only_refusal() { case "$out" in *secret*) return 1 ;; backup-read:*) return 0 ;; *) return 1 ;; esac; }

# --- backup-read.sh --------------------------------------------------------------------------------------------------
mkdir -p "$daily" "$BACKUP_ROOT/manual"
read_backup newest
check "no dumps yet: an empty answer" [ "$rc" = 0 ]
check "no dumps yet: an empty answer (2)" [ -z "$out" ]
new=erp_2026-12-22_030000.dump old=erp_2026-12-21_030000.dump
head -c 70000 /dev/urandom > "$daily/$new"; printf '\r\n\032\377\376\000end' >> "$daily/$new"
echo old > "$daily/$old"; touch "$daily/$old"   # written later, named earlier
(cd "$daily" && sha256sum "$new" > "$new.sha256")
echo secret > "$BACKUP_ROOT/manual/erp_2026-12-23_120000.dump"; echo part > "$daily/.erp_2026-12-23_030000.dump.part"
read_backup newest
check "the newest by name" [ "$rc" = 0 ]
check "the newest by name (2)" [ "$out" = "$new" ]
read_backup "sudo -n bash /opt/erp/app/deploy/backup-read.sh newest"
check "the same from the whole command line" [ "$out" = "$new" ]
bash "$repo/deploy/backup-read.sh" "get $new" > "$work/got"
check "a dump byte for byte" cmp -s "$work/got" "$daily/$new"
read_backup sha256 "$new"
check "its .sha256" [ "$out" = "$(cat "$daily/$new.sha256")" ]
read_backup sha256 "$old"
check "a sum for a dump without one" [ "$out" = "$(cd "$daily" && sha256sum "$old" | sed 's/ \*/  /')" ]
for request in "" "bash" "get" "get ../manual/erp_2026-12-23_120000.dump" "get $new; id" "get /etc/passwd" \
  "get erp_nothing.dump" "sha256 .erp_2026-12-23_030000.dump.part" "newest now" "get $new $old" 'get $(id)' "rm $new"; do
  read_backup "$request"
  check "refused: «$request»" [ "$rc" = 2 ]
  check "with nothing of the files: «$request»" only_refusal
done
if ln -s "$BACKUP_ROOT/manual/erp_2026-12-23_120000.dump" "$daily/erp_link.dump" 2>/dev/null && [ -L "$daily/erp_link.dump" ]; then
  read_backup "get erp_link.dump"
  check "a link is not a dump" [ "$rc" = 2 ]
fi
rm -f "$daily/erp_link.dump"

# --- pull-backup.ps1 -------------------------------------------------------------------------------------------------
finish() { echo "pull-backup.test.sh: $passed passed, $failed failed$1"; [ "$failed" = 0 ]; exit; }
shell=$(command -v powershell.exe || command -v pwsh || true)
[ -n "$shell" ] || finish "; SKIPPED: pull-backup.ps1 — no PowerShell here"
native() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
mkdir -p "$work/bin" "$work/sudo"
printf '#!/usr/bin/env bash\n[ "$1" = -n ] && shift\nexec "$@"\n' > "$work/sudo/sudo"
# The stub server: everything after «user@host» is the command. SSH_KIND=limited — what the key is tied to in authorized_keys.
cat > "$work/bin/ssh" <<S
#!/usr/bin/env bash
echo "\$*" >> "$work/ssh.log"
while [ \$# -gt 0 ]; do case "\$1" in -i | -o) shift 2 ;; *) break ;; esac; done
[ "\$1" = keeper@backup.example.test ] || exit 255
shift
export BACKUP_ROOT="$BACKUP_ROOT"
if [ "\$SSH_KIND" = limited ]; then exec bash "$repo/deploy/backup-read.sh" "\$*"; fi
command="\$*"
PATH="$work/sudo:\$PATH" exec bash -c "\${command/\/opt\/erp\/app\/deploy\/backup-read.sh/\"$repo/deploy/backup-read.sh\"}"
S
chmod +x "$work/bin/ssh" "$work/sudo/sudo"
if command -v cygpath >/dev/null 2>&1; then
  printf '@"%s" "%s" %%*\r\n' "$(cygpath -w "$(command -v bash)")" "$(native "$work/bin/ssh")" > "$work/bin/ssh.cmd"
fi
pull() {  # dest args...
  local dest=$1; shift
  out=$(PATH="$work/bin:$PATH" "$shell" -NoProfile -NonInteractive -ExecutionPolicy Bypass \
    -File "$(native "$repo/deploy/pull-backup.ps1")" -Dest "$(native "$work")/$dest" -Key "$(native "$work")/no key" "$@" 2>&1); rc=$?
}
unset ERP_SERVER ERP_BACKUP_SERVER ERP_SERVER_USER
pull unset
check "no address: exit 1" [ "$rc" = 1 ]
check "nobody is called" [ ! -e "$work/ssh.log" ]
check "the log says what to set" grep -q ERP_SERVER_USER "$work/unset/pull-backup.log"

export ERP_BACKUP_SERVER=backup.example.test ERP_SERVER_USER=keeper
for SSH_KIND in limited admin; do
  export SSH_KIND
  pull "$SSH_KIND"
  check "$SSH_KIND key: exit 0" [ "$rc" = 0 ]
  check "$SSH_KIND key: the dump byte for byte" cmp -s "$work/$SSH_KIND/daily/$new" "$daily/$new"
  check "$SSH_KIND key: its sum beside it" cmp -s "$work/$SSH_KIND/daily/$new.sha256" "$daily/$new.sha256"
  check "$SSH_KIND key: nothing partial" [ -z "$(find "$work/$SSH_KIND" -name '*.part')" ]
done
: > "$work/ssh.log"
pull limited
check "the same dump is not taken twice" [ "$rc" = 0 ]
check "the same dump is not taken twice (2)" [ "$(wc -l < "$work/ssh.log")" -eq 1 ]
echo "0000000000000000000000000000000000000000000000000000000000000000  $new" > "$daily/$new.sha256"
pull broken
check "a wrong sum: exit 1" [ "$rc" = 1 ]
check "and no dump is kept" [ -z "$(find "$work/broken" -name 'erp_*')" ]
rm -f "$daily"/erp_*
pull empty
check "no dumps on the server: exit 1" [ "$rc" = 1 ]
check "and the log says so" grep -q 'СБОЙ.*на сервере нет ни одной копии' "$work/empty/pull-backup.log"
finish ""
