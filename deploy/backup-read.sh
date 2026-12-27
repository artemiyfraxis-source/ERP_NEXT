#!/usr/bin/env bash
# What the off-server copy of the database (deploy/pull-backup.ps1) may ask the server for, and nothing else:
#   newest          → the name of the newest dump in backups/daily (empty line — there is none);
#   sha256 <name>   → «<sum>  <name>» of that dump (its .sha256 file; an old dump without one is summed here);
#   get <name>      → the dump itself on stdout.
# Dumps are readable by root only (backup-loop.sh), so it runs through sudo. The key of the PC that pulls the copies is
# tied to this script in authorized_keys (README.md «Копия вне сервера»); the request then arrives as one string,
# SSH_ORIGINAL_COMMAND. An administrator's key runs the same line by itself — both forms are read alike.
set -euo pipefail
dir=${BACKUP_ROOT:-${ERP_HOME:-/opt/erp}/backups}/daily
request=$*
request=${request##*backup-read.sh }
read -r verb name rest <<< "$request" || true
refuse() { echo "backup-read: $1" >&2; exit 2; }
[ -z "${rest:-}" ] || refuse "лишние слова в запросе"

case "${verb:-}" in
  newest)
    [ -z "${name:-}" ] || refuse "newest — без имени"
    newest=""
    # Names are erp_<date_time>.dump: the last one in the C order is the newest.
    LC_ALL=C
    for file in "$dir"/erp_*.dump; do
      if [ -f "$file" ] && [ ! -L "$file" ]; then newest=${file##*/}; fi
    done
    printf '%s\n' "$newest"
    exit 0 ;;
  sha256 | get) ;;
  *) refuse "можно: newest, sha256 <имя>, get <имя>" ;;
esac
[[ "${name:-}" =~ ^erp_[0-9A-Za-z_.-]+\.dump$ ]] || refuse "имя копии — erp_<дата_время>.dump"
file=$dir/$name
if [ ! -f "$file" ] || [ -L "$file" ]; then refuse "нет такой копии"; fi
if [ "$verb" = get ]; then exec cat -- "$file"; fi
if [ -f "$file.sha256" ] && [ ! -L "$file.sha256" ]; then exec cat -- "$file.sha256"; fi
sum=$(sha256sum < "$file")
printf '%s  %s\n' "${sum%% *}" "$name"
