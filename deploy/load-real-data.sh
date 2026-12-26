#!/usr/bin/env bash
# Real data into the production database — the server twin of scripts/load-real-data.ps1. Google is only read.
#   deploy/load-real-data.sh base    # admin, staff (+PINs), references mirror, techcard library (no projects)
#   deploy/load-real-data.sh stock [--yes]  # ЦАР/ЖУК/СПИСАНИЕ → lots; without --yes downloads + report only, --yes writes
#       that same download (no re-download). Rerun = top-up:
#       new lots are created, lots ERP never moved follow Google («догрузка из Google»), moved lots are reported
#   deploy/load-real-data.sh kd        # КД проектов с Google Диска в базу (Диск только читается)
#   deploy/load-real-data.sh projects № [№ …]  # on request only: one project from Google with its ТК (owner 30.09.2026:
#       projects are created in ERP by the owner or one by one via chat; a project already in ERP is left alone)
# Secrets the owner reads afterwards: $ERP_HOME/config/admin.txt, $ERP_HOME/config/staff-pins.txt (chmod 600).
set -euo pipefail
umask 077   # admin.txt and staff-pins.txt
export ERP_HOME=${ERP_HOME:-/opt/erp}
cd "$(dirname "$0")"
key=/run/erp-secrets/google-service-account.json
[ -f "$ERP_HOME/config/secrets/google-service-account.json" ] || { echo "нет ключа Google в $ERP_HOME/config/secrets" >&2; exit 2; }
admin_file="$ERP_HOME/config/admin.txt"
if [ ! -f "$admin_file" ]; then
  printf 'login=admin\npassword=%s\n' "$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-16)" > "$admin_file"
  chmod 600 "$admin_file"
fi
login=$(sed -n 's/^login=//p' "$admin_file"); password=$(sed -n 's/^password=//p' "$admin_file")
cli() { ./erp.sh cli "$@"; }
ok_or_report() { local code=$?; [ $code -le 1 ] || exit $code; }   # exit 1 = «есть расхождения, см. отчёт»

# Right after bootstrap the api container may still be migrating the database: wait for it before writing.
for _ in $(seq 60); do
  ./erp.sh exec -T api python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" \
    2>/dev/null && break
  sleep 5
done

case "${1:-}" in
  base)
    if ! ./erp.sh run --rm -e ERP_NEW_USER_PASSWORD="$password" api python -m app.identity_admin create-user \
        --login "$login" --email "$login@erp.local" --name 'Администратор ERP' --department 'Руководящий состав' --role admin; then
      echo "(admin уже есть — пропускаю)"
    fi
    cli python -m app.modules.identity.import_staff --apply --source /opt/supplymap | tee "$ERP_HOME/config/staff-pins.txt"
    chmod 600 "$ERP_HOME/config/staff-pins.txt"
    cli python -m app.modules.references.load_mirror --source /opt/supplymap
    cli python -m app.modules.techcards.seed_library
    cli python -m app.modules.references.erp_corrections
    cli python -m app.modules.references.load_cables
    ;;
  projects)
    shift
    [ $# -gt 0 ] || { echo "usage: $0 projects № [№ …]" >&2; exit 2; }
    cli python ../scripts/projects_import.py load --key $key --source-zone Europe/Moscow "$@" || ok_or_report
    ;;
  kd)  # старые КД с Google Диска → в базу (Диск только читается); повтор докачивает недостающее
    cli python -m app.modules.techcards.import_kd_from_drive --apply || ok_or_report
    ;;
  stock)
    if [ "${2:-}" != "--yes" ]; then
      cli sh -c "python ../scripts/stock_export_google.py --key $key --out /app/data/import && \
                 python -m app.modules.warehouse.import_stock --dir /app/data/import --dry-run" || ok_or_report
      echo "Это была сверка без записи. Записать её же: $0 stock --yes"
    else
      # --yes writes the export the dry run just checked; a fresh download here could carry other numbers.
      [ -f "$ERP_HOME/import/ЦАР.csv" ] || { echo "нет выгрузки в $ERP_HOME/import — сначала $0 stock (сверка)" >&2; exit 2; }
      cli python -m app.modules.warehouse.import_stock --dir /app/data/import || ok_or_report
    fi
    ;;
  *) echo "usage: $0 base|projects № [№ …]|kd|stock [--yes]" >&2; exit 2 ;;
esac
