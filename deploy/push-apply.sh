#!/usr/bin/env bash
# The server's half of push.ps1, which copies it with common.sh and serverstate.py from the owner's PC: the version being installed may
# be too old to have them.
#   push-apply.sh <revision> <1 — it is main's | 0> <1 — prepare-host.sh again | 0> <domain>      /tmp/app.tar.gz [/tmp/supplymap.tar.gz]
# A version that is not main's is chosen by a person: HOLD stays after it, and the night run does not put main over it. One that does
# not know HOLD yet gets its timer switched off instead — after its own last step, which switches the timer on.
set -euo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
rev=$1 of_main=$2 prepare=$3 domain=$4
from=${ERP_PUSH_FROM:-/tmp}
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=deploy/common.sh
. "$here/common.sh"
mkdir -p "$ERP_HOME/supplymap"
if [ -f "$from/supplymap.tar.gz" ]; then
  rm -rf "${ERP_HOME:?}"/supplymap/*; tar -xz -C "$ERP_HOME/supplymap" < "$from/supplymap.tar.gz"
fi
if [ -d "$prod" ]; then
  mkdir -p "$status_dir"
  find_python || exit 1
  take_update_lock 60 "push.ps1 $rev" || { echo "сервер занят: $(cat "$status_dir/update.who" 2>/dev/null) — повторите позже" >&2; exit 1; }
  # Beside app.new: after a cut that one may be the only copy of the previous code.
  pushed=$ERP_HOME/app.push
  rm -rf "$pushed"; mkdir -p "$pushed"; tar -xz -C "$pushed" < "$from/app.tar.gz"
  echo "$rev" > "$pushed/REVISION"
  how=$("$python" "$here/serverstate.py" place app.push) || { echo "$how" >&2; rm -rf "$pushed"; exit 1; }
  timer_off() { [ "$how" != place-timer-off ] || systemctl disable --now erp-auto-update.timer; }
  if [ "$prepare" = 1 ]; then bash "$ERP_HOME/app.new/deploy/prepare-host.sh"; fi
  timer_off
  ERP_UPDATE_LOCK_HELD=1 ERP_PINNED=$((1 - of_main)) bash "$ERP_HOME/app.new/deploy/update.sh"
  timer_off
  if [ "$how" = place-timer-off ]; then
    echo "Обновления по расписанию выключены: версия $rev о HOLD не знает. Включит их следующее обновление кнопкой."
  elif [ "$of_main" != 1 ]; then
    echo "По расписанию ничего не ставится, пока не нажата кнопка «Обновить сервер»."
  fi
else
  mkdir -p "$prod"; tar -xz -C "$prod" < "$from/app.tar.gz"
  echo "$rev" > "$prod/REVISION"
  bash "$prod/deploy/prepare-host.sh"
  bash "$prod/deploy/bootstrap.sh" "$domain"
fi
rm -f "$from/app.tar.gz" "$from/supplymap.tar.gz"
