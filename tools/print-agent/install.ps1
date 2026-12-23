<#
 Установка агента Fraxis (сканер УПД и печать этикеток) на ЛЮБОЙ ПК с Windows - под тем пользователем, который работает за ПК.
 Права администратора Windows не нужны. Один раз, дальше агент стартует при входе в Windows, сам находит сканер и сам обновляется.
 Обычный путь - одна команда из ERP («Установить агент»). Она выпускается на один названный ПК, действует 15 минут и один раз;
 переустановку на ПК, который ERP уже знает, выпускает администратор ERP:
   powershell -NoProfile -ExecutionPolicy Bypass -Command "& ([scriptblock]::Create((irm '<сервер>/api/stock/scan/agent/install.ps1'))) -Server '<сервер>' -Pc '<имя ПК>' -InstallToken '<токен>'"
 Из папки с файлами (старый способ, токен API со scopes labels:print и scan:upload):
   .\install.ps1 [-Scanner <IP сканера>] [-Printer <очередь>]   - токен спросит сам, в команду его не пишут
 Принтер этикеток необязателен: без него (и если очереди с 'TSC' нет) ПК только сканирует.
 Удаление: .\install.ps1 -Uninstall   (или uninstall.ps1)
#>
# No positional binding: a stray word after the token (a pasted «14:20») is an error, not the server address.
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Server = 'https://erp-server.tail811f20.ts.net',
    [string]$Token,
    [string]$Pc,
    [string]$InstallToken,
    [string]$Printer,
    [string]$MarkingPrinter,
    [string]$Scanner,
    [switch]$NewMachineId,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$TaskName = 'Fraxis — печать этикеток'
$Dir = Join-Path $env:ProgramData 'FraxisPrintAgent'

function Resolve-AgentPrinters {
    param([string]$PrinterName, [string]$MarkingPrinterName)
    $names = @()
    try { $names = @(Get-Printer -ErrorAction Stop | Select-Object -ExpandProperty Name) } catch {}
    if (-not $PrinterName) { $PrinterName = [string]($names | Where-Object { $_ -like '*TSC*' } | Select-Object -First 1) }
    foreach ($name in @($PrinterName, $MarkingPrinterName)) {
        if ($name -and $names -cnotcontains $name) { throw ("Очереди '$name' нет. Установленные: " + ($names -join '; ')) }
    }
    if ($PrinterName -and $PrinterName -eq $MarkingPrinterName) { throw 'Очереди TSC и маркировки должны различаться' }
    return @{ printer = $PrinterName; markingPrinter = $MarkingPrinterName }
}

# Токен агента не ходит открытым текстом: только https, http - лишь на этом же ПК (проверочный стенд).
function Test-SafeServer {
    param([string]$Address)
    return $Address -match '^https://[^\s/]+' -or $Address -match '^http://(localhost|127\.\d+\.\d+\.\d+)(:\d+)?/?$'
}

# Команда выпущена на другой ПК - говорим об этом до обращения к серверу. Windows хранит первые 15 знаков имени.
function Assert-PcName {
    param([string]$Wanted, [string]$Actual)
    if ($Wanted -and $Wanted.Trim() -ne $Actual) {
        throw "Команда выпущена для ПК «$($Wanted.Trim())», а этот ПК - «$Actual». Выпустите команду на имя «$Actual»."
    }
}

# Почему сервер отказал - его словами; ответа нет - текст ошибки связи.
function Get-ServerRefusal {
    param($ErrorRecord)
    $body = [string]$ErrorRecord.ErrorDetails.Message
    if (-not $body -and $ErrorRecord.Exception.Response) {
        try {
            $stream = $ErrorRecord.Exception.Response.GetResponseStream()
            if ($stream.CanSeek) { $stream.Position = 0 }
            $body = (New-Object IO.StreamReader($stream, [Text.Encoding]::UTF8)).ReadToEnd()
        } catch {}
    }
    try { $detail = [string]($body | ConvertFrom-Json).detail } catch { $detail = '' }
    if ($detail) { return $detail }
    return [string]$ErrorRecord.Exception.Message
}

# Файл агента с сервера, сверенный с хэшем из манифеста (запуск из памяти - одной командой).
function Save-AgentFile {
    param([string]$Base, [string]$Path)
    $manifest = Invoke-RestMethod -Uri "$Base/api/stock/scan/agent/manifest" -TimeoutSec 30
    Invoke-WebRequest -Uri ($Base + [string]$manifest.path) -OutFile $Path -UseBasicParsing -TimeoutSec 60
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne [string]$manifest.sha256) {
        Remove-Item -LiteralPath $Path -Force
        throw 'файл скачался с ошибкой (хэш не совпал)'
    }
}

function Invoke-AgentEnroll {
    param([string]$Base, [string]$Secret, [string]$MachineId)
    $body = @{ install_token = $Secret.Trim(); machine_id = $MachineId; pc_name = [string]$env:COMPUTERNAME } | ConvertTo-Json -Compress
    try {
        $reply = Invoke-RestMethod -Method Post -Uri "$Base/api/stock/scan/agent/enroll" -ContentType 'application/json; charset=utf-8' `
            -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 30
    } catch {
        if ($_.Exception.Response) { throw "Сервер не принял команду установки: $(Get-ServerRefusal $_)" }
        # Ответа нет: сервер мог успеть заменить ключ - повторять эту команду бесполезно.
        throw "Сервер не ответил на обмен ключа ($($_.Exception.Message)). Если агент не выйдет на связь, выпустите в ERP новую команду."
    }
    if (-not $reply.token) { throw 'Сервер не прислал ключ агента. Выпустите в ERP новую команду.' }
    return [string]$reply.token
}

# Отпечаток команды: по нему повтор той же команды узнаёт уже полученный ключ. Сам токен установки не хранится.
function Get-CommandId {
    param([string]$Secret)
    $sha = [Security.Cryptography.SHA256]::Create()
    return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Secret.Trim()))).Replace('-', '').ToLower()
}

# Ключ, полученный этой же командой раньше; '' - его нет или его не прочесть этому пользователю Windows.
function Get-SavedKey {
    param($Old, [string]$CommandId)
    if (-not $Old -or -not $CommandId -or [string]$Old.installId -cne $CommandId -or -not $Old.tokenProtected) { return '' }
    try { [void](ConvertTo-SecureString -String ([string]$Old.tokenProtected) -ErrorAction Stop) } catch { return '' }
    return [string]$Old.tokenProtected
}

# Прежние настройки целиком (сканер по сети, МФУ, SumatraPDF, Arinst и всё, о чём установщик не знает) и поверх - свои.
# Старый открытый token не переносится: ключ хранится только защищённым.
function Merge-AgentConfig {
    param($Old, [Collections.IDictionary]$Own)
    $merged = [ordered]@{}
    if ($Old) { foreach ($entry in $Old.PSObject.Properties) { if ($entry.Name -ne 'token') { $merged[$entry.Name] = $entry.Value } } }
    foreach ($name in $Own.Keys) { $merged[$name] = $Own[$name] }
    return $merged
}

# Запись целиком или никак: обрыв посередине не оставит ПК без настроек.
function Save-AgentConfig {
    param([string]$Path, [Collections.IDictionary]$Config)
    $ready = $Path + '.new'
    [IO.File]::WriteAllText($ready, (ConvertTo-Json -InputObject $Config -Depth 20), (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $ready -Destination $Path -Force
}

# Установка не дошла до конца: прежний агент снова работает, а не ждёт сторожа.
function Resume-Agent {
    if (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) { return }
    try { Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop; Write-Host 'Прежний агент запущен снова' } catch {}
}

function Get-AgentProcess {
    @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.CommandLine -like '*FraxisPrintAgent*agent.ps1*' })
}

function Assert-AgentVnaIdle {
    Assert-AgentPrintIdle
    # Never erase the only original calibration backup or replace credentials under a live lease.
    foreach ($name in @('owner.json','quarantine.json')) {
        if (Test-Path -LiteralPath (Join-Path $Dir ('vna-control\' + $name))) {
            throw 'На ПК сохранена незавершённая сессия ВАЦ. Завершите или восстановите её в ERP перед переустановкой или удалением агента.'
        }
    }
    $pendingDir = Join-Path $Dir 'vna-control'
    if (Test-Path -LiteralPath $pendingDir) {
        foreach ($file in @(Get-ChildItem -LiteralPath $pendingDir -Filter '*.json')) {
            if ($file.BaseName -notmatch '^[a-f0-9-]{36}$') { continue }
            $journal = [IO.File]::ReadAllText($file.FullName,[Text.Encoding]::UTF8) | ConvertFrom-Json
            if (-not $journal.acknowledged) { throw 'На ПК есть команда ВАЦ без подтверждения ERP. Сначала восстановите сессию и дождитесь сверки журнала.' }
        }
        $requestFile = Join-Path $pendingDir 'worker-request.json'
        if (Test-Path -LiteralPath $requestFile) {
            $request = [IO.File]::ReadAllText($requestFile,[Text.Encoding]::UTF8) | ConvertFrom-Json
            if ($request.command) {
                $commandName = ([guid]::Parse($request.command.command_id)).ToString() + '.json'
                $receiptPath = Join-Path (Join-Path $pendingDir 'acknowledged') $commandName
                if (-not (Test-Path -LiteralPath $receiptPath)) { throw 'На ПК осталась команда исполнителя ВАЦ. Сначала восстановите сессию в ERP.' }
            }
        }
    }
}

function Assert-AgentPrintIdle {
    $root = Join-Path $Dir 'print-receipts'
    if (-not (Test-Path -LiteralPath $root)) { return }
    foreach ($file in @(Get-ChildItem -LiteralPath $root -Filter '*.json' -File)) {
        $receipt = [IO.File]::ReadAllText($file.FullName, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if (-not $receipt.acknowledged -or ($receipt.payload.outcome -eq 'unknown' -and -not $receipt.resolved)) {
            throw 'Есть неподтверждённая или неизвестная печать маркировки. Сначала сверьте квитанции с ERP; настройки и журнал сохранены.'
        }
    }
}

function Exit-AgentLifecycle {
    if ($script:InstallLifecycleMutex) {
        $script:InstallLifecycleMutex.ReleaseMutex()
        $script:InstallLifecycleMutex.Dispose()
        $script:InstallLifecycleMutex = $null
    }
}

function Confirm-AgentStopped {
    if (@(Get-AgentProcess).Count -gt 0) { throw 'Не удалось остановить агент и исполнителей ВАЦ. Файлы и настройки сохранены.' }
    # The same lifecycle mutex is taken by the agent before starting any worker.
    if (-not $script:InstallLifecycleMutex) {
        $script:InstallLifecycleMutex = New-Object Threading.Mutex($false, 'Global\FraxisVnaParent')
        $locked = $false
        try { $locked = $script:InstallLifecycleMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) {
            $script:InstallLifecycleMutex.Dispose(); $script:InstallLifecycleMutex = $null
            throw 'Агент снова запущен. Файлы и настройки сохранены; повторите установку после завершения сессии.'
        }
    }
    try { Assert-AgentVnaIdle } catch { Exit-AgentLifecycle; throw }
}

# Останавливает уже запущенный агент: задачу и сам процесс (Register-ScheduledTask -Force не трогает живой процесс,
# он остался бы со старым токеном). Ждёт, пока процессы выйдут, не дольше $WaitSeconds. Возвращает $true, если что-то остановили.
function Stop-Agent {
    param([int]$WaitSeconds = 10)
    $stopped = $false
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        if ($task.State -eq 'Running') { $stopped = $true }
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
    # на случай, если процесс агента ещё жив
    $alive = Get-AgentProcess
    foreach ($process in $alive) {
        $stopped = $true
        Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    }
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while (@(Get-AgentProcess).Count -gt 0 -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 250 }
    return $stopped
}

function Remove-Agent {
    Assert-AgentVnaIdle
    Stop-Agent | Out-Null
    Confirm-AgentStopped
    try {
        if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        }
        if (Test-Path -LiteralPath $Dir) {
            $target = [IO.Path]::GetFullPath($Dir)
            $expected = [IO.Path]::GetFullPath((Join-Path $env:ProgramData 'FraxisPrintAgent'))
            if (-not $target.Equals($expected,[StringComparison]::OrdinalIgnoreCase) -or
                ((Get-Item -LiteralPath $target).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Каталог агента перенаправлен или путь изменён; автоматическое удаление остановлено.'
            }
            Remove-Item -LiteralPath $target -Recurse -Force
        }
    } finally {
        Exit-AgentLifecycle
    }
    Write-Host 'Агент печати удалён: задача и папка убраны.'
}

if ($Uninstall) { Remove-Agent; return }
Assert-AgentVnaIdle

# Долгий токен не пишется в командной строке (она остаётся в истории PowerShell): без -InstallToken он спрашивается.
if (-not $Token -and -not $InstallToken) {
    $typed = Read-Host 'Токен ERP (scopes labels:print и scan:upload); обычный путь - команда «Установить агент» из ERP' -AsSecureString
    $Token = (New-Object Net.NetworkCredential('', $typed)).Password.Trim()
    if (-not $Token) { throw 'Токен не введён. Обычный путь - одноразовая команда «Установить агент» в ERP.' }
}
# A chat client turns a pasted link into «https://host (https://host/)»: keep the first word only.
$Server = ($Server.Trim() -split '\s+')[0]
if ($Server -notmatch '^https?://[^\s/]+') { throw "Адрес сервера должен начинаться с https:// — получено «$Server»." }
if (-not (Test-SafeServer $Server)) { throw "Агент ставится только по https - получено «$Server»." }
$Server = $Server.TrimEnd('/')
Assert-PcName $Pc ([string]$env:COMPUTERNAME)
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
$ProgressPreference = 'SilentlyContinue'

# Постоянный номер этого ПК: MachineGuid Windows (тот же, что у агента); machine-id.txt в папке агента важнее —
# его пишет -NewMachineId для ПК-клонов одного образа с одинаковым MachineGuid (ПК станков, 18.11.2026).
function Get-MachineId {
    try {
        $override = Join-Path $Dir 'machine-id.txt'
        if (Test-Path -LiteralPath $override) {
            $own = ([string](Get-Content -LiteralPath $override -Raw)).Trim().ToLower()
            if ($own -match '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') { return $own }
        }
    } catch {}
    try {
        $guid = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Cryptography' -Name MachineGuid).MachineGuid
        if ($guid) { return ([string]$guid).ToLower() }
    } catch {}
    return ([string]$env:COMPUTERNAME).ToLower()
}

# ПК-клон с чужим MachineGuid: свой постоянный номер выбирается один раз; пишется на диск только вместе с новым ключом.
$idPath = Join-Path $Dir 'machine-id.txt'
$ownId = if ($NewMachineId -and -not (Test-Path -LiteralPath $idPath)) { [guid]::NewGuid().ToString() } else { '' }
$machineId = if ($ownId) { $ownId } else { Get-MachineId }

# Preserve explicitly configured routes on reinstall, including UTF-8 queue names on zh-CN Windows.
$cfgPath = Join-Path $Dir 'config.json'
$oldConfig = $null
if (Test-Path -LiteralPath $cfgPath) {
    $oldConfig = [IO.File]::ReadAllText($cfgPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
    if (-not $PSBoundParameters.ContainsKey('Printer')) { $Printer = [string]$oldConfig.printer }
    if (-not $PSBoundParameters.ContainsKey('MarkingPrinter')) { $MarkingPrinter = [string]$oldConfig.markingPrinter }
}
$targets = Resolve-AgentPrinters -PrinterName $Printer -MarkingPrinterName $MarkingPrinter
$Printer = $targets.printer
$MarkingPrinter = $targets.markingPrinter

# Доступ к папке: только SYSTEM, администраторы и текущий пользователь - до того, как в ней появится ключ.
$me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
New-Item -ItemType Directory -Path $Dir -Force | Out-Null
& icacls.exe $Dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' "${me}:(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Не удалось ограничить доступ к настройкам агента' }

# Файл агента готовится рядом: обрыв связи здесь ничего не меняет - команда не потрачена, прежний агент работает.
$agentTarget = Join-Path $Dir 'agent.ps1'
$agentReady = Join-Path $Dir 'agent.ps1.new'
try {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'agent.ps1'))) {
        Copy-Item (Join-Path $PSScriptRoot 'agent.ps1') $agentReady -Force
    } else { Save-AgentFile $Server $agentReady }
} catch { throw "Файл агента не получен: $($_.Exception.Message). Команда не потрачена - повторите её." }

# Переустановка: прежний агент останавливается до замены ключа, иначе он продолжит работать со старым. Не вышло что-то
# дальше - он запускается снова (новый ключ, если уже получен, лежит в настройках).
$keyReceived = $false
$installed = $false
try {
    Assert-AgentVnaIdle
    if (Stop-Agent) { Write-Host 'Прежний агент остановлен' }
    Confirm-AgentStopped

    # Обмен - последним: сервер гасит команду и прежний ключ сразу. Новый ключ пишется первым делом после ответа. Та же
    # команда ещё раз (установка оборвалась после обмена) продолжает с сохранённым ключом.
    $commandId = if ($InstallToken) { Get-CommandId $InstallToken } else { '' }
    $protected = if ($commandId) { Get-SavedKey $oldConfig $commandId } else { '' }
    if (-not $protected) {
        if ($InstallToken) { $Token = Invoke-AgentEnroll $Server $InstallToken $machineId }
        # Токен защищён DPAPI: читается только этим пользователем Windows на этом ПК.
        $protected = ConvertFrom-SecureString (ConvertTo-SecureString -String $Token -AsPlainText -Force)
    }
    $own = [ordered]@{ server = $Server; printer = $Printer; markingPrinter = $MarkingPrinter; tokenProtected = $protected; installId = $commandId }
    if ($Scanner) { $own['scanner'] = $Scanner.Trim() }
    $cfg = Merge-AgentConfig $oldConfig $own
    Save-AgentConfig $cfgPath $cfg
    $keyReceived = $true
    if ($ownId) { [IO.File]::WriteAllText($idPath, $ownId, (New-Object Text.UTF8Encoding $false)) }
    if ($NewMachineId) { Write-Host "Номер ПК для ERP: $machineId" }
    Move-Item -LiteralPath $agentReady -Destination $agentTarget -Force

    $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $taskArgs = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $Dir 'agent.ps1') + '"'
    $action = New-ScheduledTaskAction -Execute $ps -Argument $taskArgs -WorkingDirectory $Dir
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $me
    # Сторож: раз в 5 минут задача запускается снова; агент уже работает — второй не стартует (MultipleInstances IgnoreNew),
    # упал — поднимается сам (перезапуск задачи «при сбое» не ловит убитый процесс, 23.10.2026).
    $watch = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($trigger, $watch) -Settings $settings -Principal $principal -Force | Out-Null
    $installed = $true
} catch {
    if ($keyReceived) { throw "Установка не закончена: $($_.Exception.Message). Новый ключ сохранён - выполните ту же команду ещё раз." }
    throw
} finally {
    Exit-AgentLifecycle
    if (-not $installed) { Resume-Agent }
}
Start-ScheduledTask -TaskName $TaskName

Write-Host ''
Write-Host 'Агент Fraxis (сканер УПД и печать этикеток) установлен.'
Write-Host "  Сервер:   $($cfg.server)"
Write-Host "  ПК:       $($env:COMPUTERNAME)"
Write-Host "  Принтер:  $(if ($Printer) { $Printer } else { 'нет (этот ПК только сканирует)' })"
Write-Host "  Маркировка: $(if ($MarkingPrinter) { $MarkingPrinter } else { 'не настроена' })"
Write-Host "  Сканер:   $(if ($cfg.scanner) { [string]$cfg.scanner + ' (eSCL)' } else { 'USB (WIA): ищется сам, подключённый позже подхватится' })"
Write-Host "  Задача:   $TaskName (запуск при входе в Windows, уже запущена)"
Write-Host "  Журнал:   $Dir\agent.log"
Write-Host 'Токен сохранён в зашифрованном виде и в журнал не пишется.'
