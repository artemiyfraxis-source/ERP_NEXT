#!/usr/bin/env bash
# The steps after a new version has answered: update.sh, and recover.sh --accept. Each may be repeated, none stops the update.
# stdout — what the result of the update should mention; everything else goes to stderr.
set -uo pipefail
export ERP_HOME=${ERP_HOME:-/opt/erp}
# shellcheck source=deploy/lock.sh
. "$(dirname "$0")/lock.sh"
server_lock "${ERP_LOCK_WAIT:-60}" || { echo "идёт обновление — завершающие шаги не начаты" >&2; exit 1; }
prod=$ERP_HOME/app erp=$ERP_HOME/app/deploy/erp.sh stamp=$(date +%Y-%m-%d_%H%M%S) note=""
exec 3>&1 1>&2 < /dev/null
# Caddy mounts the single file ./Caddyfile: after the code switch it still reads the previous copy, and `up -d` does
# not recreate it. A changed Caddyfile → recreate Caddy (a second or two without the site).
if ! cmp -s "$prod/deploy/Caddyfile" "$ERP_HOME/app.prev/deploy/Caddyfile"; then
  "$erp" up -d --force-recreate --no-deps caddy || echo "Caddy не пересоздан: новый Caddyfile не подхвачен" >&2
fi

# HTTPS в сети цеха — отдельный контейнер (deploy/lan.sh); не установлен → ничего не делает. Его сбой — только пометка в
# итоге: сайт на порту 80 и снаружи работает. Итог публичный, поэтому без подробностей — они в журнале.
if ! timeout 400 bash "$prod/deploy/lan.sh" up; then
  note="; LAN-вход не обновлён, причина в журнале"
  echo "LAN-вход не обновлён" >&2
fi

# То, чего нет в SUPPLYMAP: шаблоны карт ERP и правки справочников (идемпотентно, ручные правки не трогает).
"$erp" cli python -m app.modules.techcards.seed_library --erp-only || echo "Шаблоны карт ERP не записаны" >&2
"$erp" cli python -m app.modules.references.erp_corrections || echo "Правки справочников не записаны" >&2
"$erp" cli python -m app.modules.references.load_cables || echo "Структурная база кабелей не записана" >&2
# ЭТК после выкладки: правки справочников и правил сборки → новые ревизии карт. Пока ETK_AUTO_REVISION не 1 в
# config/.env — только пробный запуск (в журнале видно, что изменилось бы), ничего не выпускается.
if [ "${ETK_AUTO_REVISION:-}" = 1 ] || grep -qs '^ETK_AUTO_REVISION=1' "$ERP_HOME/config/.env"; then
  "$erp" cli python -m app.workflows.etk_refresh --all || echo "Ревизии ЭТК не выпущены" >&2
else
  "$erp" cli python -m app.workflows.etk_refresh --all --dry-run || echo "Пробный запуск ревизий ЭТК не прошёл" >&2
fi
# Списки выданных паролей и перенесённая локальная база лежат в config/ (только root), а не в import/, которую читает API:
# папку списков видит лишь разовый контейнер, который их пишет (его пользователь — 10001).
logins=$ERP_HOME/config/logins
if ! { mkdir -p "$logins" && chmod 700 "$logins"; }; then
  echo "Папка списков входов не создана: $logins — старые списки не перенесены, логины не выданы" >&2; logins=""
fi
[ -z "$logins" ] || chown 10001 "$logins" 2>/dev/null || true
for file in "$ERP_HOME"/import/logins*.csv "$ERP_HOME"/import/real.db*; do
  # import/ belongs to the container's user: a link there is not followed, and modes change only in root's own folder.
  { [ -n "$logins" ] && [ -f "$file" ] && [ ! -L "$file" ]; } || continue
  name=$(basename "$file") own=$ERP_HOME/config/.moving-$stamp
  case "$name" in *.csv) to=$logins/$name ;; *) to=$ERP_HOME/config/$name ;; esac
  [ ! -e "$to" ] || to=${to%.*}-$stamp.${to##*.}
  if ! { mv -n -- "$file" "$own" && [ -f "$own" ] && [ ! -L "$own" ] && chmod 600 "$own" && mv -n -- "$own" "$to"; }; then
    echo "не перенесён из import/: $name" >&2
    [ ! -L "$own" ] || rm -f -- "$own"
  fi
done
[ -z "$logins" ] || "$erp" run --rm -v "$logins:/logins" api python -m app.modules.identity.issue_logins --out /logins/logins.csv || echo "Логины не выданы" >&2
# The auto-update timer and command come from this repo too: refresh them when they are installed.
if [ -f /etc/systemd/system/erp-auto-update.timer ]; then
  bash "$prod/deploy/install-auto-update.sh" >/dev/null || echo "Таймер автообновления не обновлён" >&2
fi
printf '%s' "$note" >&3
