<#
Копия базы вне сервера (владелец, 10.10.2026): этот ПК по Tailscale забирает с сервера свежие копии базы.
Берёт самую новую копию из backups/daily: .dump + .sha256 -> <Dest>\daily\; хранит KeepDaily (7) самых новых — бэкап
недельной давности (владелец, 26.10.2026); недельных и месячных копий больше нет, папки weekly и monthly очищаются.
Файл сначала качается под именем .part, сверяется SHA-256 с .sha256 с сервера и только потом получает своё имя;
при расхождении .part удаляется, скрипт завершается с ненулевым кодом. Ключи, пароли и адрес в репозитории не
хранятся: адрес и пользователь сервера — параметрами или из окружения этого ПК (ERP_BACKUP_SERVER или ERP_SERVER,
ERP_SERVER_USER), ключ ssh — ~\.ssh\erp_backup (умеет только забирать копии), а пока его нет — ~\.ssh\erp_server.
С сервером говорит только через deploy/backup-read.sh: «какая копия новее», «её sha256», «сама копия».
Запуск: powershell -NoProfile -ExecutionPolicy Bypass -File deploy\pull-backup.ps1
Расписание: deploy\register-pull-backup.ps1. Журнал: <Dest>\pull-backup.log (одна строка за запуск).
Восстановление из такой копии: deploy/README.md, раздел «Копия вне сервера».
#>
param(
    [string]$Server = $(if ($env:ERP_BACKUP_SERVER) { $env:ERP_BACKUP_SERVER } else { $env:ERP_SERVER }),
    [string]$User = $env:ERP_SERVER_USER,
    [string]$Key = $(if (Test-Path (Join-Path $HOME '.ssh/erp_backup')) { Join-Path $HOME '.ssh/erp_backup' } else { Join-Path $HOME '.ssh/erp_server' }),
    [string]$Dest = (Join-Path $HOME 'Documents\ERP-backups'),
    [int]$KeepDaily = 7
)

$ErrorActionPreference = 'Stop'
# Ключ для копий сервер сам привязывает к этому скрипту; ключ администратора запускает его этой строкой.
$Reader = 'sudo -n bash /opt/erp/app/deploy/backup-read.sh'
$SshOpts = @('-i', $Key, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15')
$Target = "$User@$Server"
$Results = New-Object System.Collections.ArrayList
$Failed = $false

function Write-RunLog([string]$Text) {
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Text
    try {
        New-Item -ItemType Directory -Force -Path $Dest | Out-Null
        Add-Content -Path (Join-Path $Dest 'pull-backup.log') -Value $line -Encoding UTF8
    } catch { }
    Write-Host $line
}

function Get-NewestRemote {
    $out = & ssh @SshOpts $Target "$Reader newest"
    if ($LASTEXITCODE -ne 0) { throw "ssh newest -> код $LASTEXITCODE" }
    $name = ("$out").Trim()
    if (-not $name) { return $null }
    if ($name -notmatch '^erp_[0-9A-Za-z_.-]+\.dump$') { throw "неожиданное имя копии на сервере: $name" }
    return $name
}

function Save-Remote([string]$Request, [string]$File) {
    # Байты как есть: конвейер и `>` в PowerShell перекодировали бы копию.
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = (Get-Command ssh -CommandType Application | Select-Object -First 1).Source
    $info.Arguments = ((@($SshOpts) + $Target + "$Reader $Request") | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $out = [System.IO.File]::Create((Join-Path (Get-Location).Path $File))
    try {
        $process = [System.Diagnostics.Process]::Start($info)
        $process.StandardOutput.BaseStream.CopyTo($out)
        $process.WaitForExit()
    } finally { $out.Dispose() }
    if ($process.ExitCode -ne 0) { throw "ssh $Request -> код $($process.ExitCode)" }
}

function Get-Hash256([string]$ShaFile) {
    $text = (Get-Content -Raw -Path $ShaFile).Trim()
    $token = ($text -split '\s+')[0]
    if ($token -notmatch '^[0-9A-Fa-f]{64}$') { throw "файл $ShaFile не похож на sha256" }
    return $token.ToLower()
}

function Pull-One([string]$Kind) {
    $name = Get-NewestRemote
    if (-not $name) { throw 'на сервере нет ни одной копии (или сервер их не показал)' }
    $dir = Join-Path $Dest $Kind
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    if ((Test-Path (Join-Path $dir $name)) -and (Test-Path (Join-Path $dir ($name + '.sha256')))) {
        [void]$Results.Add("$Kind=уже есть $name"); return
    }
    Push-Location $dir
    try {
        $parts = @("$name.part", "$name.sha256.part")
        Remove-Item -Force -ErrorAction SilentlyContinue $parts
        Save-Remote "get $name" "$name.part"
        # Стандартный формат «сумма  имя»; у копии без .sha256 (до 10.10.2026) сумму считает сервер.
        Save-Remote "sha256 $name" "$name.sha256.part"
        $expected = Get-Hash256 "$name.sha256.part"
        $actual = (Get-FileHash -Algorithm SHA256 -Path "$name.part").Hash.ToLower()
        if ($actual -ne $expected) {
            throw "SHA-256 $name не совпал (сервер $expected, здесь $actual), файл удалён"
        }
        Move-Item -Force "$name.part" $name
        Move-Item -Force "$name.sha256.part" "$name.sha256"
        $mb = [math]::Round((Get-Item $name).Length / 1MB, 1)
        [void]$Results.Add("$Kind=скачано $name ($mb МБ, sha256 сошёлся)")
    } finally {
        # Остатки .part (сбой скачивания или несовпадение суммы) не оставляем.
        Remove-Item -Force -ErrorAction SilentlyContinue ("$name.part", "$name.sha256.part")
        Pop-Location
    }
}

try {
    if (-not $Server -or -not $User) { throw 'не задан сервер: переменные ERP_BACKUP_SERVER (или ERP_SERVER) и ERP_SERVER_USER' }
    Pull-One 'daily'
} catch { $Failed = $true; [void]$Results.Add("daily=ОШИБКА $($_.Exception.Message)") }

# Ротация: в daily остаются KeepDaily самых новых копий, weekly и monthly (прежние недельные/месячные) очищаются.
# Только после успешной загрузки.
if (-not $Failed -and $KeepDaily -gt 0) {
    try {
        $dumps = @(Get-ChildItem -Path (Join-Path $Dest 'daily') -Filter 'erp_*.dump' -File | Sort-Object Name -Descending)
        $old = @($dumps | Select-Object -Skip $KeepDaily)
        foreach ($f in $old) {
            Remove-Item -Force $f.FullName, ($f.FullName + '.sha256') -ErrorAction SilentlyContinue
        }
        if ($old.Count -gt 0) { [void]$Results.Add("ротация daily: удалено $($old.Count)") }
        foreach ($kind in @('weekly', 'monthly')) {
            $gone = @(Get-ChildItem -Path (Join-Path $Dest $kind) -Filter 'erp_*.dump*' -File -ErrorAction SilentlyContinue)
            foreach ($f in $gone) { Remove-Item -Force $f.FullName -ErrorAction SilentlyContinue }
            if ($gone.Count -gt 0) { [void]$Results.Add("${kind}: удалено $($gone.Count) файлов") }
        }
    } catch { $Failed = $true; [void]$Results.Add("ротация=ОШИБКА $($_.Exception.Message)") }
}

$status = if ($Failed) { 'СБОЙ' } else { 'ОК' }
Write-RunLog ("$status; " + ($Results -join '; '))
if ($Failed) { exit 1 }
exit 0
