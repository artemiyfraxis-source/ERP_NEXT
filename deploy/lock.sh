# shellcheck shell=bash
# The one lock of the server: whoever changes anything on it — code, images, containers, the database, the marks in status/ — holds it
# first. Sourced by update.sh, auto-update.sh, recover.sh, restore.sh and after-update.sh; push.ps1 has the same lines of its own, before
# there is any code to source. It is fd 9 and stays open for everything that is started: a child goes on under it when its parent dies.
server_lock() {  # seconds to wait → 1: somebody else has it, nothing may be changed
  local lock=$ERP_HOME/status/auto-update.lock
  mkdir -p "$ERP_HOME/status"
  command -v flock >/dev/null 2>&1 || { echo "нет flock (util-linux): без блокировки ничего не меняю" >&2; return 1; }
  # Handed over by the parent: the same open file, and taking it again is nothing new.
  [ "/proc/$$/fd/9" -ef "$lock" ] || exec 9>>"$lock"
  flock -w "$1" 9
}
