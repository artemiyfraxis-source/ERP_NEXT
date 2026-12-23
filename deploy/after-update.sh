#!/usr/bin/env bash
# The steps after a new version has answered (serverstate.py `_done`, called from the code that is in place now). Each may be
# repeated, none stops the update. What the result of the update should mention goes to stdout, everything else to stderr.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
here=$(cd "$(dirname "$0")" && pwd)
logins=$ERP_HOME/config/logins notes="" list_note=""
exec 3>&1 1>&2
stamp=$(date +%Y-%m-%d_%H%M%S)
# Caddy mounts the single file ./Caddyfile: after the code switch it still reads the previous copy, and `up -d` does
# not recreate it. A changed Caddyfile → recreate Caddy (a second or two without the site).
if ! "$here/erp.sh" exec -T caddy cat /etc/caddy/Caddyfile < /dev/null 2>/dev/null | cmp -s - "$here/Caddyfile"; then
  "$here/erp.sh" up -d --force-recreate --no-deps caddy < /dev/null || echo "Caddy не пересоздан: новый Caddyfile не подхвачен" >&2
fi

# HTTPS в сети цеха — отдельный контейнер (deploy/lan.sh); не установлен → ничего не делает. Его сбой — только пометка в
# итоге: сайт на порту 80 и снаружи работает. Итог публичный, поэтому без подробностей — они в журнале.
if ! timeout 400 bash "$here/lan.sh" up; then
  notes="; LAN-вход не обновлён, причина в журнале"
  echo "LAN-вход не обновлён" >&2
fi

# То, чего нет в SUPPLYMAP: шаблоны карт ERP и правки справочников (идемпотентно, ручные правки не трогает).
"$here/erp.sh" cli python -m app.modules.techcards.seed_library --erp-only < /dev/null || echo "Шаблоны карт ERP не записаны" >&2
"$here/erp.sh" cli python -m app.modules.references.erp_corrections < /dev/null || echo "Правки справочников не записаны" >&2
"$here/erp.sh" cli python -m app.modules.references.load_cables < /dev/null || echo "Структурная база кабелей не записана" >&2
# ЭТК после выкладки: правки справочников и правил сборки → новые ревизии карт. Пока ETK_AUTO_REVISION не 1 в
# config/.env — только пробный запуск (в журнале видно, что изменилось бы), ничего не выпускается.
if [ "${ETK_AUTO_REVISION:-}" = 1 ] || grep -qs '^ETK_AUTO_REVISION=1' "$ERP_HOME/config/.env"; then
  "$here/erp.sh" cli python -m app.workflows.etk_refresh --all < /dev/null || echo "Ревизии ЭТК не выпущены" >&2
else
  "$here/erp.sh" cli python -m app.workflows.etk_refresh --all --dry-run < /dev/null || echo "Пробный запуск ревизий ЭТК не прошёл" >&2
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
[ -z "$logins" ] || "$here/erp.sh" run --rm -v "$logins:/logins" api python -m app.modules.identity.issue_logins --out /logins/logins.csv < /dev/null ||
  echo "Логины не выданы" >&2
notes=$notes$list_note
# The auto-update timer and command come from this repo too: refresh them when they are installed.
if [ -f /etc/systemd/system/erp-auto-update.timer ]; then
  bash "$here/install-auto-update.sh" >/dev/null || echo "Таймер автообновления не обновлён" >&2
fi
printf '%s' "$notes" >&3
