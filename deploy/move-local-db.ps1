# Move the owner's local ERP (ERP_NEXT-demo, backend\real.db) to the shop-floor server. Owner 01.10.2026: «давай всё
# что сейчас наработано и в гит и на серв, чтобы могли работать» — the local base holds what Google does not
# (project 719К.2 with its ТК, hand-fixed lots, requests), so the server continues from it.
#   .\deploy\move-local-db.ps1 -SourceZone Europe/Berlin   # stops the local ERP for good, copies real.db, replaces the server data
# 1. auto-update off and the local ERP stopped (backend\erp.stop), so nothing is typed in after the snapshot;
# 2. consistent SQLite snapshot, kept on the PC as backend\real.db.moved-<time>;
# 3. server: backup first, api/worker stopped, the copy upgraded to the server's schema,
#    scripts/sqlite_to_postgres.py --yes (one transaction, row counts compared before COMMIT), api/worker started.
# A failure before the replacement leaves the server data as it was. Once it has started, or when the connection drops, the
# script says the result is unknown. Logins afterwards are the local ones (same accounts and PINs).
# Before step 1 the server is asked whether its data may be replaced: with issued ЭТК or ТД on it (kept five years) nothing
# is stopped anywhere.
param(
  # Адрес сервера и его пользователь — параметром или из окружения этого ПК, в репозитории их нет.
  [string]$Server = $env:ERP_SERVER,
  [string]$Key = "$HOME\.ssh\erp_server",
  [string]$User = $env:ERP_SERVER_USER,
  [string]$Demo = "$HOME\Documents\AI\Projects\ERP_NEXT-demo",
  [string]$DbFile = 'real.db',
  [int]$Port = 8022,
  # Пояс, по часам которого писала локальная ERP (в SQLite пояса нет): до 22.12.2026 — Europe/Moscow, позже — Europe/Berlin.
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z_]+(/[A-Za-z_+-]+)*$')][string]$SourceZone
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
if (-not $Server -or -not $User) { throw 'не задан сервер: -Server <адрес> -User <пользователь> или переменные ERP_SERVER и ERP_SERVER_USER' }
$ssh = @('-i', $Key, '-o', 'StrictHostKeyChecking=accept-new')
$target = "$User@$Server"
$sudo = if ($User -eq 'root') { '' } else { 'sudo -n ' }
$backend = Join-Path $Demo 'backend'
$db = Join-Path $backend $DbFile
$py = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path $db)) { throw "нет локальной базы $db" }

Write-Host '== Спрашиваю сервер, можно ли заменить его данные (пока ничего не остановлено)'
& ssh @ssh $target "${sudo}/opt/erp/app/deploy/erp.sh run --rm --no-deps api python ../scripts/sqlite_to_postgres.py --check"
if ($LASTEXITCODE) { throw 'Перенос не начат: причина строкой выше. Ничего не остановлено и не записано, локальная ERP работает дальше.' }

Write-Host '== Выключаю автообновление и локальную ERP'
& powershell -ExecutionPolicy Bypass -File (Join-Path $Demo 'scripts\auto-update-local.ps1') -Uninstall
Set-Content (Join-Path $backend 'erp.stop') (Get-Date -Format 'dd.MM.yyyy HH:mm:ss')
for ($i = 0; $i -lt 45 -and (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue); $i++) {
  Start-Sleep 2
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
  Write-Warning "Порт $Port ещё занят: локальная ERP не остановилась. Снимок согласованный, но правки после него не перенесутся."
}

$snap = Join-Path $backend "$DbFile.moved-$(Get-Date -Format yyyyMMdd-HHmm)"
& $py -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $db $snap
if ($LASTEXITCODE) { throw 'снимок базы не получился' }
Write-Host "Снимок: $snap ($([math]::Round((Get-Item $snap).Length / 1MB, 1)) МБ)"

& scp @ssh $snap "${target}:/tmp/real.db"
if ($LASTEXITCODE) { throw 'scp failed' }
$remote = @'
set -e
# How this ends: 10 - nothing was replaced, the server runs as before; 0 - replaced and started; any other code - unknown.
# The copy goes with the end of the script, whatever the end: the API reads import/, and the source stays on the PC.
trap 'rm -f /opt/erp/import/real.db /tmp/real.db; exit 10' EXIT
cp /tmp/real.db /opt/erp/import/real.db
chown 10001:10001 /opt/erp/import/real.db
chmod 600 /opt/erp/import/real.db
rm -f /tmp/real.db
cd /opt/erp/app/deploy
trap 'rm -f ../../import/real.db; exit 10' EXIT
# compose reads stdin, and stdin here is this script: without </dev/null the first call swallows the lines below it
./erp.sh backup-now </dev/null
trap 'rm -f ../../import/real.db; ./erp.sh up -d api worker >/dev/null && exit 10; exit 1' EXIT
./erp.sh stop api worker </dev/null
./erp.sh run --rm -e ERP_DATABASE_URL=sqlite+pysqlite:////app/data/import/real.db api alembic upgrade head </dev/null
trap 'rm -f ../../import/real.db; ./erp.sh up -d api worker >/dev/null || true; exit 1' EXIT
./erp.sh run --rm api python ../scripts/sqlite_to_postgres.py --sqlite /app/data/import/real.db --source-zone "$zone" --yes </dev/null
trap - EXIT
rm -f ../../import/real.db
./erp.sh up -d api worker >/dev/null || exit 1
# PowerShell ends what it pipes with CRLF: this line takes the CR, else it would stick to the command above
'@ -replace "`r", ''
"zone='$SourceZone'`n$remote" | & ssh @ssh $target "${sudo}bash -s"
if ($LASTEXITCODE -eq 10) { throw "перенос не прошёл: данные сервера не тронуты, локальная база цела ($db)" }
if ($LASTEXITCODE) {
  throw "результат неизвестен — проверьте сервер (http://$Server): данные на нём могут быть и прежние, и новые, а ERP может быть " +
    "не запущена. Если данные заменены, прежние есть в копии, снятой перед заменой. Локальная база цела ($db)"
}
Write-Host "Готово: ERP на http://$Server с данными локальной базы. Локальная ERP выключена, автообновление снято."
Write-Host 'Вход как на локальной: те же логины и PIN.'
