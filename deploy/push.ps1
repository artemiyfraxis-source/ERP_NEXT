# Deploy from the owner's Windows PC: packs origin/main of ERP_NEXT (and SUPPLYMAP for the imports) with
# `git archive` — the working tree, branches and stash are not touched — copies it to the server and runs
# bootstrap.sh (first time) or update.sh (every next time, with a backup first).
#   .\deploy\push.ps1 -Server erp-server                 # ERP from origin/main (сервер в цеху; -User или ERP_SERVER_USER)
#   .\deploy\push.ps1 -Server 203.0.113.10 -Ref <sha>    # a specific commit (rollback)
#   .\deploy\push.ps1 -Server 203.0.113.10 -GoogleKey <ключ erp-reader>.json   # first time
#   .\deploy\push.ps1 -Server 203.0.113.10 -GoogleKey … -LoadBase   # + admin, staff, references; secrets come back to
#       $HOME\Documents\AI\Projects\erp-server-secrets (admin.txt, staff-pins.txt — not in git)
# The first install also runs prepare-host.sh (static IP, root LV, RAID for backups); -Prepare reruns it.
param(
  [Parameter(Mandatory = $true)][string]$Server,
  [string]$Ref = 'origin/main',
  [string]$Key = "$HOME\.ssh\erp_server",
  [string]$Domain = 'lan',
  [string]$User = $env:ERP_SERVER_USER,   # пользователь сервера, sudo без пароля (см. deploy/README.md)
  [string]$GoogleKey = '',   # JSON-ключ erp-reader: кладётся в /opt/erp/config/secrets до установки
  [switch]$Prepare,          # повторить prepare-host.sh (при первой установке идёт сам)
  [switch]$LoadBase,         # после выкладки: deploy/load-real-data.sh base и пароли на этот ПК

  [string]$ErpRepo = (Split-Path $PSScriptRoot -Parent),
  [string]$SupplymapRepo = (Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'SUPPLYMAP')
)
$ErrorActionPreference = 'Stop'
if (-not $User) { throw 'не задан пользователь сервера: -User <имя> или переменная ERP_SERVER_USER' }
$ssh = @('-i', $Key, '-o', 'StrictHostKeyChecking=accept-new')
$target = "$User@$Server"
$sudo = if ($User -eq 'root') { '' } else { 'sudo -n ' }
$tmp = Join-Path $env:TEMP "erp-push-$(Get-Date -Format yyyyMMddHHmmss)"
New-Item -ItemType Directory $tmp | Out-Null

git -C $ErpRepo fetch origin
$rev = (git -C $ErpRepo rev-parse --short $Ref).Trim()
$name = "$rev-$(Get-Date -Format yyyyMMddHHmmss)"   # of this push alone: it may wait for the lock while the next one is copied
git -C $ErpRepo archive --format=tar.gz -o "$tmp\erp-app-$name.tar.gz" $Ref
if (Test-Path $SupplymapRepo) {
  git -C $SupplymapRepo fetch origin
  git -C $SupplymapRepo archive --format=tar.gz -o "$tmp\erp-supplymap-$name.tar.gz" origin/main
}

& scp @ssh "$tmp\*.tar.gz" "${target}:/tmp/"
if ($LASTEXITCODE) { throw 'scp failed' }
if ($GoogleKey) {
  & scp @ssh $GoogleKey "${target}:/tmp/google-service-account.json"
  if ($LASTEXITCODE) { throw 'scp key failed' }
  & ssh @ssh $target "${sudo}sh -c 'mkdir -p /opt/erp/config/secrets && chmod 700 /opt/erp/config && chmod 755 /opt/erp/config/secrets && cp /tmp/google-service-account.json /opt/erp/config/secrets/ && chown 10001:10001 /opt/erp/config/secrets/google-service-account.json && chmod 600 /opt/erp/config/secrets/google-service-account.json && rm -f /tmp/google-service-account.json'"
  # install -o 10001 падает на Ubuntu 26.04 (uutils: «invalid user»), поэтому cp + chown по числовому uid
  if ($LASTEXITCODE) { throw 'install key failed' }
}
$prep = if ($Prepare) { 1 } else { 0 }
$remote = @"
set -e
# The lock of the server before anything is changed (deploy/lock.sh, which may not be there yet): fd 9 stays open for update.sh.
mkdir -p /opt/erp/status; exec 9>>/opt/erp/status/auto-update.lock
flock -w 60 9 || { echo 'идёт обновление или recover.sh — ничего не изменено, повторить позже' >&2; exit 1; }
mkdir -p /opt/erp/supplymap
if [ -f /tmp/erp-supplymap-$name.tar.gz ]; then rm -rf /opt/erp/supplymap/*; tar -xzf /tmp/erp-supplymap-$name.tar.gz -C /opt/erp/supplymap; fi
if [ -d /opt/erp/app ]; then
  # A folder of its own: app.new may hold the code that recover.sh needs.
  rm -rf /opt/erp/app.push; mkdir -p /opt/erp/app.push; tar -xzf /tmp/erp-app-$name.tar.gz -C /opt/erp/app.push
  echo $rev > /opt/erp/app.push/REVISION
  if [ "$prep" = 1 ]; then bash /opt/erp/app.push/deploy/prepare-host.sh; fi
  bash /opt/erp/app.push/deploy/update.sh
else
  mkdir -p /opt/erp/app; tar -xzf /tmp/erp-app-$name.tar.gz -C /opt/erp/app
  echo $rev > /opt/erp/app/REVISION
  bash /opt/erp/app/deploy/prepare-host.sh
  bash /opt/erp/app/deploy/bootstrap.sh $Domain
fi
rm -f /tmp/erp-app-$name.tar.gz /tmp/erp-supplymap-$name.tar.gz /tmp/erp-push-$name.sh
"@
$remote = $remote -replace "`r", ''
# The script goes as a BOM-less file, not through a pipe: Windows PowerShell prefixes piped stdin with a BOM and bash
# then reads «<BOM>set» on line 1 (08.12.2026: the push stopped after unpacking app.new).
$remoteFile = Join-Path $tmp 'remote.sh'
[IO.File]::WriteAllText($remoteFile, $remote, (New-Object System.Text.UTF8Encoding $false))
& scp @ssh $remoteFile "${target}:/tmp/erp-push-$name.sh"
if ($LASTEXITCODE) { throw 'scp script failed' }
& ssh @ssh $target "${sudo}bash /tmp/erp-push-$name.sh"
if ($LASTEXITCODE) { throw "deploy failed on $Server" }
Remove-Item -Recurse -Force $tmp
Write-Host "Выложено: $rev"
if ($LoadBase) {
  & ssh @ssh $target "${sudo}bash /opt/erp/app/deploy/load-real-data.sh base"
  if ($LASTEXITCODE) { throw "load-real-data base failed on $Server" }
  $secrets = Join-Path $HOME 'Documents\AI\Projects\erp-server-secrets'
  New-Item -ItemType Directory -Force $secrets | Out-Null
  foreach ($f in 'admin.txt', 'staff-pins.txt') {
    # Bytes via base64: a plain `ssh … cat | Set-Content` decodes the UTF-8 names as cp866 (01.10: mojibake).
    $b64 = (& ssh @ssh $target "${sudo}base64 -w0 /opt/erp/config/$f") -join ''
    [IO.File]::WriteAllBytes((Join-Path $secrets $f), [Convert]::FromBase64String($b64))
  }
  Write-Host "Пароль админа и PIN сотрудников: $secrets"
}
