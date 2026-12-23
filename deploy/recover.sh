#!/usr/bin/env bash
# Is the site up, and is anything left of an update that was cut off or did not answer? The states and what is done in each —
# serverstate.py and README.md «Состояния обновления». Without a command: brings the site up or finishes what can be
# finished by itself; update-request.sh runs it every 2 minutes while there is something unfinished.
#   recover.sh --accept    «проверил — поднять новую»: the owner has looked at a data check that is red after a migration;
#   recover.sh --restore   «вернуть копию»: the last version that worked — code, image, and the database from the dump taken
#                          right before the migration. When people may have worked since that dump it refuses, says how long ago
#                          it was taken, and goes on only with --lose-data-since-dump. Automatic updates stay stopped after it.
# Both wait for whoever is busy with the server, say who that is, and go on to the end when the terminal is gone.
# Exit: 0 — the site is up; 1 — it is not, or nothing was done (the last line says why); 2 — it waits for the owner.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=deploy/common.sh
. "$here/common.sh"
[ -f "$prod/deploy/erp.sh" ] || exit 0   # nothing installed yet
case "${1:-} ${2:-}" in
  ' ') command=recover ;;
  '--accept ') command=accept ;;
  '--restore ' | '--restore --lose-data-since-dump') command=restore ;;
  *) echo "usage: recover.sh [--accept | --restore [--lose-data-since-dump]]" >&2; exit 64 ;;
esac
find_python || exit 1
mkdir -p "$status_dir"

# The owner's command lives on without its terminal: a lost ssh in the middle would leave the database and the code apart.
# A log for every run: a second one started by mistake must not wipe out what the first one says.
if [ "$command" != recover ] && [ -z "${ERP_RECOVER_DETACHED:-}" ] && command -v setsid >/dev/null 2>&1; then
  out=$status_dir/owner-$(date +%Y%m%d-%H%M%S)-$$.log
  # shellcheck disable=SC2012 # our own names
  ls -1t "$status_dir"/owner-*.log 2>/dev/null | tail -n +10 | while IFS= read -r old; do rm -f -- "$old"; done
  : > "$out"
  ERP_RECOVER_DETACHED=1 setsid bash "$0" "$@" >> "$out" 2>&1 < /dev/null & child=$!
  tail -n +1 -f --pid="$child" "$out" & wait "$child"; code=$?
  wait
  exit "$code"
fi

patience=0; [ "$command" = recover ] || patience=900
waited=$SECONDS
if ! take_update_lock "$patience" "recover.sh${1:+ $1}"; then
  [ "$patience" -gt 0 ] || { echo "сервер занят — сайт не трогаю"; exit 0; }
  echo "сервер занят дольше $((patience / 60)) мин — ничего не сделано, повторить позже" >&2; exit 1
fi
if [ "$command" != recover ] && [ $((SECONDS - waited)) -gt 0 ] && [ -f "$status_dir/owner-last" ]; then
  echo "пока ждали, закончилась команда: $(cat "$status_dir/owner-last")"
fi
code=0; words=$("$python" "$here/serverstate.py" "$command" ${2:+"$2"} | tee -a /dev/stderr) || code=$?
[ "$command" = recover ] || save "$status_dir/owner-last" "$1 в $(date '+%H:%M') — $(tail -1 <<< "$words")"
exit "$code"
