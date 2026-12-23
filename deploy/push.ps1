# Deploy from the owner's Windows PC: packs origin/main of ERP_NEXT (and SUPPLYMAP for the imports) with
# `git archive` — the working tree, branches and stash are not touched — copies it to the server and runs
# bootstrap.sh (first time) or update.sh (every next time, with a backup first).
#   .\deploy\push.ps1 -Server erp-server                 # ERP from origin/main (сервер в цеху; -User или ERP_SERVER_USER)
#   .\deploy\push.ps1 -Server 203.0.113.10 -Ref <sha>    # a specific commit (rollback); the night run then installs nothing until the button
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
$ofMain = if ((git -C $ErpRepo rev-parse "$Ref^{commit}") -eq (git -C $ErpRepo rev-parse origin/main)) { 1 } else { 0 }
git -C $ErpRepo archive --format=tar.gz -o "$tmp\app.tar.gz" $Ref
if (Test-Path $SupplymapRepo) {
  git -C $SupplymapRepo fetch origin
  git -C $SupplymapRepo archive --format=tar.gz -o "$tmp\supplymap.tar.gz" origin/main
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
# The scripts that decide whether this version may be installed come from this PC, not from the version: an old one has none of them.
$tools = 'push-apply.sh', 'common.sh', 'serverstate.py' | ForEach-Object { Join-Path $PSScriptRoot $_ }
& ssh @ssh $target "rm -rf /tmp/erp-push && mkdir -m 700 /tmp/erp-push"
if ($LASTEXITCODE) { throw 'ssh failed' }
& scp @ssh @tools "${target}:/tmp/erp-push/"
if ($LASTEXITCODE) { throw 'scp script failed' }
& ssh @ssh $target "${sudo}bash /tmp/erp-push/push-apply.sh $rev $ofMain $prep $Domain"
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
