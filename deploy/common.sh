# shellcheck shell=bash disable=SC2034 # the paths are read by the scripts that source this
# Sourced by update.sh, auto-update.sh, update-request.sh and recover.sh: the paths, the lock, the public files. Needs ERP_HOME.
status_dir=$ERP_HOME/status
prod=$ERP_HOME/app
marker=$status_dir/update-switch   # something unfinished (serverstate.py)
public_status=$status_dir/update-status.json
approved_file=$status_dir/migration-approved   # the DESTRUCTIVE revision the owner has allowed (take_approval)

# On disk before the next step, and never half-written: the shop does have power cuts.
save() {  # file text
  printf '%s\n' "$2" > "$1.tmp" || return 1
  sync "$1.tmp" 2>/dev/null || true
  mv "$1.tmp" "$1" || return 1
  sync "$(dirname "$1")" 2>/dev/null || true
}

# One change of the production at a time: update.sh, recover.sh and push.ps1 hold status/update.lock (fd 8).
take_update_lock() {  # seconds-to-wait who-I-am → 1 when it stays busy
  if command -v flock >/dev/null 2>&1; then
    exec 8>>"$status_dir/update.lock"
    if ! flock -n 8; then
      [ "$1" -gt 0 ] || return 1
      echo "сервер занят: $(cat "$status_dir/update.who" 2>/dev/null || echo "неизвестно чем") — жду до $(($1 / 60)) мин"
      flock -w "$1" 8 || return 1
    fi
  fi
  echo "$2, PID $$, с $(date '+%H:%M:%S')" > "$status_dir/update.who"
}

# The decisions about the running server are in serverstate.py. Asked for before anything is changed.
find_python() {  # → $python; 1 — there is none, with a word what to do
  python=$(command -v python3 || true)
  if [ -z "$python" ] || ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
    echo "нужен Python 3.12 или новее (python3): apt-get install -y python3 — ничего не изменено" >&2; return 1
  fi
}

json_str() {  # a JSON string literal of $1
  local s=$1
  s=${s//\\/\\\\}; s=${s//\"/\\\"}; s=${s//$'\n'/\\n}; s=${s//$'\r'/}; s=${s//$'\t'/ }
  printf '"%s"' "$s"
}

# Caddy gives this file to anyone: our own words only, never a line of the log. The banner shows it, and the button
# workflow (update-server.yml) fails on a finished_at newer than its request — so it is written only where a run ENDS.
write_status() {  # kind(update|start|fetch) reason what-next
  local reason next=null
  reason=$(tr -s ' \t\r\n' ' ' <<< "$2"); reason=${reason% }
  [ -z "${3:-}" ] || next=$(json_str "$3")
  printf '{"ok": false, "kind": "%s", "reason": %s, "retry": %s, "finished_at": "%s"}\n' "$1" \
    "$(json_str "${reason:0:600}")" "$next" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" > "$public_status.tmp"
  chmod 644 "$public_status.tmp"; mv "$public_status.tmp" "$public_status"
}
take_approval() {  # → the approved revision(s); the file is gone after it: an approval is for ONE run, green or red, within an hour
  local age
  [ -f "$approved_file" ] || return 0
  age=$(($(date +%s) - $(stat -c %Y "$approved_file")))
  [ "$age" -gt 3600 ] || cat "$approved_file"
  rm -f "$approved_file"
}
write_result() {  # ok(true|false) step message revision migration db-revision approve — how the last update ended
  {
    printf '{"ok": %s, "step": %s, "message": %s, "revision": %s' "$1" "$(json_str "$2")" "$(json_str "$3")" "$(json_str "$4")"
    printf ', "migration": %s, "db_revision": %s, "approve": %s' "$(json_str "$5")" "$(json_str "$6")" "$(json_str "$7")"
    # The button workflow (update-server.yml) waits for a finished_at later than its own start: UTC ISO 8601.
    printf ', "finished_at": %s}\n' "$(json_str "$(date -u '+%Y-%m-%dT%H:%M:%SZ')")"
  } > "$status_dir/update-result.json.tmp"
  chmod 644 "$status_dir/update-result.json.tmp"; mv "$status_dir/update-result.json.tmp" "$status_dir/update-result.json"
}
