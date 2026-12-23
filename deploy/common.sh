# shellcheck shell=bash disable=SC2034,SC2154 # notes and the paths are read by the scripts that source this
# Sourced by update.sh, auto-update.sh, update-request.sh and recover.sh: the mark of an update in progress, the public
# status of a failed one, the swap of the code folders and the steps after a new version is up. Needs ERP_HOME.
status_dir=$ERP_HOME/status
prod=$ERP_HOME/app
marker=$status_dir/update-switch
public_status=$status_dir/update-status.json
banned_file=$status_dir/banned-revision       # the version the owner went back from (recover.sh --restore)
approved_file=$status_dir/migration-approved   # the DESTRUCTIVE revision the owner has allowed (take_approval)
attempts_file=$status_dir/auto-update.state   # «<commit> <attempts> <time>» of the version being tried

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

image_id() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null || echo -; }   # image → its id, «-» — there is none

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
is_banned() {  # full-commit → 0: the owner went back from it (recover.sh --restore)
  local banned
  [ -e "$banned_file" ] || return 1
  banned=$(tr -d '[:space:]' < "$banned_file" 2>/dev/null)
  # Unreadable (a power cut): which version it was is unknown, so none is installed until somebody has looked.
  [[ "$banned" =~ ^[0-9a-f]{7,40}$ ]] || return 0
  [ "${1#"$banned"}" != "$1" ]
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
back_hint="вернуть копию базы и прежнюю версию, на сервере: recover.sh --restore"
what_next() {  # after a failed or cut-off attempt
  local _ attempts=0
  [ ! -f "$attempts_file" ] || read -r _ attempts _ < "$attempts_file" || true
  if [ "${attempts:-0}" -lt 3 ]; then echo "повтор при следующем обновлении (${attempts:-0} из 3), сразу: erp-update now"
  else echo "три попытки не удались: сама больше не ставится, ждёт следующей версии, сразу: erp-update now"; fi
  if read_mark && [ "$m_state" = started ] && [ "$m_answered" = 0 ] && [ "$m_dump" != - ]; then echo "; $back_hint"; fi
}

# The mark of an update in progress (status/update-switch), one line; the states are explained in recover.sh:
#   state rev head       — switching | started | hold; the new version and the database head it brings;
#   from from_db from_image  — what ran right before THIS update: its code, the database then, its image;
#   old was dump old_image   — where `recover.sh --restore` leads: code, database revision, the dump right before the
#                              migration, image. Usually the same version as «from»; while a version that never answered is
#                              being fixed by further updates it stays the last one that worked;
#   answered             — 1: the new version has answered, people may have worked in it;
#   prior                — 1: «from» itself never answered: going back to it is not the end of the story.
# Images are named by id: tags move with every build, also with one that stops before the switch. keep-* tags only save them
# from a clean-up of unused images. «-» — none.
mark_fields="m_state m_rev m_head m_from m_from_db m_from_image m_old m_was m_dump m_old_image m_answered m_prior"
m_old_image=- m_from_image=-
read_mark() {  # → the variables above; 1 — there is no mark
  local field
  for field in $mark_fields; do printf -v "$field" '%s' -; done
  m_answered=0 m_prior=0
  [ -s "$marker" ] || return 1
  # shellcheck disable=SC2229,SC2086 # names of the variables
  read -r $mark_fields < "$marker"
}
write_mark() {  # state — with the other variables as they are
  local field line=""
  m_state=$1
  for field in $mark_fields; do line="$line${line:+ }${!field}"; done
  save "$marker" "$line"
  [ "$m_old_image" = - ] || docker tag "$m_old_image" erp-next:keep-old 2>/dev/null || true
  [ "$m_from_image" = - ] || docker tag "$m_from_image" erp-next:keep-from 2>/dev/null || true
}
clear_mark() {
  rm -f "$marker"; rm -rf "$ERP_HOME/app.kept"
  docker image rm erp-next:keep-old erp-next:keep-from erp-next:keep-new >/dev/null 2>&1 || true
}
use_image() { [ "$1" = - ] || docker tag "$1" erp-next:latest; }   # id

exchange() {  # two folders trade names in one step: there is always an app/ — the timers' own scripts live in it
  python3 - "$1" "$2" 2>/dev/null <<'PY' && return 0
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
AT_FDCWD, RENAME_EXCHANGE = -100, 2
sys.exit(1 if libc.renameat2(AT_FDCWD, os.fsencode(sys.argv[1]), AT_FDCWD, os.fsencode(sys.argv[2]), RENAME_EXCHANGE) else 0)
PY
  # No renameat2 here (a file system without it, a developer's PC): three renames, each undone when the next one fails.
  mv "$1" "$1.swap" || return 1
  mv "$2" "$1" || { mv "$1.swap" "$1"; return 1; }
  mv "$1.swap" "$2" || { mv "$1" "$2"; mv "$1.swap" "$1"; return 1; }
}

post_steps() {  # erp.sh — after the new version answered; every step may be repeated, none stops the update
  local erp=$1 stamp list_note="" file name own to logins=$ERP_HOME/config/logins
  stamp=$(date +%Y-%m-%d_%H%M%S)
  # Caddy mounts the single file ./Caddyfile: after the code switch it still reads the previous copy, and `up -d` does
  # not recreate it. A changed Caddyfile → recreate Caddy (a second or two without the site).
  if ! "$erp" exec -T caddy cat /etc/caddy/Caddyfile < /dev/null 2>/dev/null | cmp -s - "$prod/deploy/Caddyfile"; then
    "$erp" up -d --force-recreate --no-deps caddy < /dev/null || echo "Caddy не пересоздан: новый Caddyfile не подхвачен" >&2
  fi

  # HTTPS в сети цеха — отдельный контейнер (deploy/lan.sh); не установлен → ничего не делает. Его сбой — только пометка в
  # итоге: сайт на порту 80 и снаружи работает. Итог публичный, поэтому без подробностей — они в журнале.
  notes=""
  if ! timeout 400 bash "$prod/deploy/lan.sh" up; then
    notes="; LAN-вход не обновлён, причина в журнале"
    echo "LAN-вход не обновлён" >&2
  fi

  # То, чего нет в SUPPLYMAP: шаблоны карт ERP и правки справочников (идемпотентно, ручные правки не трогает).
  "$erp" cli python -m app.modules.techcards.seed_library --erp-only < /dev/null || echo "Шаблоны карт ERP не записаны" >&2
  "$erp" cli python -m app.modules.references.erp_corrections < /dev/null || echo "Правки справочников не записаны" >&2
  "$erp" cli python -m app.modules.references.load_cables < /dev/null || echo "Структурная база кабелей не записана" >&2
  # ЭТК после выкладки: правки справочников и правил сборки → новые ревизии карт. Пока ETK_AUTO_REVISION не 1 в
  # config/.env — только пробный запуск (в журнале видно, что изменилось бы), ничего не выпускается.
  if [ "${ETK_AUTO_REVISION:-}" = 1 ] || grep -qs '^ETK_AUTO_REVISION=1' "$ERP_HOME/config/.env"; then
    "$erp" cli python -m app.workflows.etk_refresh --all < /dev/null || echo "Ревизии ЭТК не выпущены" >&2
  else
    "$erp" cli python -m app.workflows.etk_refresh --all --dry-run < /dev/null || echo "Пробный запуск ревизий ЭТК не прошёл" >&2
  fi
  # Списки выданных паролей и перенесённая локальная база лежат в config/, а не в import/, которую читает API: папку
  # списков видит лишь разовый контейнер, который их пишет (его пользователь — 10001).
  if ! { mkdir -p "$logins" && chmod 700 "$logins"; }; then
    echo "Папка списков входов не создана: $logins — списки logins*.csv остались в import/, логины не выданы" >&2; logins=""
    notes="$notes; списки входов не перенесены и не выданы, причина в журнале"
  fi
  [ -z "$logins" ] || chown 10001 "$logins" 2>/dev/null || true
  for file in "$ERP_HOME"/import/logins*.csv "$ERP_HOME"/import/real.db*; do
    # import/ belongs to the container's user: a link there is not followed, and modes change only in root's own folder.
    { [ -f "$file" ] && [ ! -L "$file" ]; } || continue
    name=$(basename "$file") own=$ERP_HOME/config/.moving-$stamp
    case "$name" in *.csv) [ -n "$logins" ] || continue; to=$logins/$name ;; *) to=$ERP_HOME/config/$name ;; esac
    [ ! -e "$to" ] || to=${to%.*}-$stamp.${to##*.}
    if ! { mv -n -- "$file" "$own" && [ ! -L "$own" ] && chmod 600 "$own" && mv -n -- "$own" "$to"; }; then
      echo "не перенесён из import/: $name" >&2
      [ ! -L "$own" ] || rm -f -- "$own"
      [ -n "$list_note" ] || list_note="; не всё убрано из import/, причина в журнале"
    fi
  done
  [ -z "$logins" ] || "$erp" run --rm -v "$logins:/logins" api python -m app.modules.identity.issue_logins --out /logins/logins.csv < /dev/null ||
    echo "Логины не выданы" >&2
  notes=$notes$list_note
  # The auto-update timer and command come from this repo too: refresh them when they are installed.
  if [ -f /etc/systemd/system/erp-auto-update.timer ]; then
    bash "$prod/deploy/install-auto-update.sh" >/dev/null || echo "Таймер автообновления не обновлён" >&2
  fi
}
