# Pester (3.x/5.x): переустановка останавливает уже запущенный агент (задача и процесс), установка ничего не трогает в системе.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$installPath = Join-Path $here '..\install.ps1'

# install.ps1 выполняется целиком при запуске: берём из него только функции остановки агента.
$parseErrors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile((Resolve-Path $installPath).Path, [ref]$null, [ref]$parseErrors)
$TaskName = 'Fraxis — печать этикеток'
$functions = $ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -in 'Get-AgentProcess', 'Stop-Agent', 'Assert-AgentVnaIdle', 'Assert-AgentPrintIdle', 'Confirm-AgentStopped', 'Exit-AgentLifecycle', 'Resolve-AgentPrinters', 'Test-SafeServer', 'Assert-PcName', 'Get-ServerRefusal', 'Save-AgentFile', 'Invoke-AgentEnroll', 'Get-CommandId', 'Get-SavedKey', 'Merge-AgentConfig', 'Save-AgentConfig', 'Resume-Agent' }, $true)
foreach ($function in $functions) { . ([scriptblock]::Create($function.Extent.Text)) }

Describe 'install.ps1' {
    It 'разбирается без ошибок и содержит Stop-Agent' {
        @($parseErrors).Count | Should Be 0
        @($functions).Count | Should Be 17
    }
}

Describe 'Команда установки' {
    It 'токен идёт только по https; http - лишь на этом же ПК' {
        foreach ($address in 'https://erp.example', 'https://erp.example:8443', 'http://localhost:8274', 'http://127.0.0.1:8274/') { Test-SafeServer $address | Should Be $true }
        foreach ($address in 'http://erp.example', 'http://192.0.2.10:8080', 'http://localhost.example', 'http://127.0.0.1.example', 'ftp://x') { Test-SafeServer $address | Should Be $false }
    }
    It 'команда на другой ПК останавливается до обращения к серверу' {
        { Assert-PcName 'SKLAD-1' 'OFFICE-3' } | Should Throw 'OFFICE-3'
        Assert-PcName 'sklad-1' 'SKLAD-1'
        Assert-PcName '' 'SKLAD-1'
    }
    It 'отказ сервера показан его словами, без ответа - ошибка связи' {
        $refused = New-Object Management.Automation.ErrorRecord ((New-Object Exception '(403) Forbidden'), 'x', 'NotSpecified', $null)
        $refused.ErrorDetails = New-Object Management.Automation.ErrorDetails '{"detail":"переустановку выдаёт администратор"}'
        Get-ServerRefusal $refused | Should Be 'переустановку выдаёт администратор'
        $lost = New-Object Management.Automation.ErrorRecord ((New-Object Exception 'нет связи'), 'x', 'NotSpecified', $null)
        Get-ServerRefusal $lost | Should Be 'нет связи'
    }
    It 'порядок: проверки ПК, файл агента, остановка, обмен, сразу запись ключа, номер ПК, файл агента на место' {
        $text = $ast.Extent.Text
        $steps = 'Assert-PcName $Pc', '$targets = Resolve-AgentPrinters', 'icacls.exe $Dir', 'Save-AgentFile $Server $agentReady', 'if (Stop-Agent)',
            '$Token = Invoke-AgentEnroll', 'Save-AgentConfig $cfgPath $cfg', 'WriteAllText($idPath', 'Move-Item -LiteralPath $agentReady', 'Register-ScheduledTask -TaskName'
        $places = @($steps | ForEach-Object { $text.IndexOf($_) })
        @($places | Where-Object { $_ -lt 0 }).Count | Should Be 0
        ($places -join ',') | Should Be (($places | Sort-Object) -join ',')
    }
    It 'файл с чужим хэшем не остаётся на диске, до обмена дело не доходит' {
        $path = Join-Path $TestDrive 'agent.ps1.new'
        Mock Invoke-RestMethod { [pscustomobject]@{ path = '/files/agent.ps1'; sha256 = ('0' * 64) } }
        Mock Invoke-WebRequest { [IO.File]::WriteAllText($OutFile, 'обрывок') }
        { Save-AgentFile 'https://erp.example' $path } | Should Throw 'хэш'
        Test-Path -LiteralPath $path | Should Be $false
    }
    It 'обмен: ключ из ответа; без ответа - не советует повторять ту же команду' {
        Mock Invoke-RestMethod { [pscustomobject]@{ token = 'erp_new' } }
        Invoke-AgentEnroll 'https://erp.example' ' frxi_x ' 'pc-1' | Should Be 'erp_new'
        Mock Invoke-RestMethod { throw 'обрыв связи' }
        { Invoke-AgentEnroll 'https://erp.example' 'frxi_x' 'pc-1' } | Should Throw 'новую команду'
    }
    It 'сорвалось - прежний агент запускается снова, на новом ПК запускать нечего' {
        Mock Start-ScheduledTask {}
        Mock Get-ScheduledTask { [pscustomobject]@{ State = 'Ready' } }
        Resume-Agent
        Assert-MockCalled Start-ScheduledTask -Times 1 -Exactly -Scope It
        Mock Get-ScheduledTask {}
        Resume-Agent
        Assert-MockCalled Start-ScheduledTask -Times 1 -Exactly -Scope It
    }
}

Describe 'Настройки при переустановке' {
    $full = '{"server":"https://old.example","printer":"TSC","markingPrinter":"Godex 中文","tokenProtected":"old","token":"plain",' +
        '"scanner":"192.0.2.50","documentPrinter":"МФУ","sumatraPath":"C:\\Tools\\SumatraPDF.exe","arinstFolders":["D:\\Замеры"],' +
        '"arinstDevices":[{"serial":"arinst:1-2-3","usb_path":"USB\\X","profile":{"limits":{"min":1}}}],"будущее":{"a":[1,2]}}'
    It 'всё, чего установщик не задаёт сам, остаётся; ключ - новый, открытый токен не переносится' {
        $path = Join-Path $TestDrive 'config.json'
        $own = [ordered]@{ server = 'https://erp.example'; printer = 'TSC'; markingPrinter = 'Godex 中文'; tokenProtected = 'new'; installId = 'id' }
        Save-AgentConfig $path (Merge-AgentConfig ($full | ConvertFrom-Json) $own)
        $saved = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8) | ConvertFrom-Json
        $saved.server | Should Be 'https://erp.example'
        $saved.tokenProtected | Should Be 'new'
        $saved.token | Should Be $null
        $saved.scanner | Should Be '192.0.2.50'
        $saved.documentPrinter | Should Be 'МФУ'
        $saved.sumatraPath | Should Be 'C:\Tools\SumatraPDF.exe'
        @($saved.arinstFolders).Count | Should Be 1
        $saved.arinstFolders[0] | Should Be 'D:\Замеры'
        @($saved.arinstDevices).Count | Should Be 1
        $saved.arinstDevices[0].serial | Should Be 'arinst:1-2-3'
        $saved.arinstDevices[0].profile.limits.min | Should Be 1
        ($saved.'будущее'.a -join ',') | Should Be '1,2'
        Test-Path -LiteralPath ($path + '.new') | Should Be $false
    }
    It 'пустой список папок остаётся пустым списком, явный -Scanner заменяет прежний, новый ПК начинает с чистых' {
        $merged = Merge-AgentConfig ('{"scanner":"a","arinstFolders":[]}' | ConvertFrom-Json) @{ scanner = 'b' }
        $merged.scanner | Should Be 'b'
        (ConvertTo-Json -InputObject $merged -Depth 20 -Compress) | Should Match '"arinstFolders":\[\]'
        (Merge-AgentConfig $null @{ server = 's' }).Keys.Count | Should Be 1
    }
    It 'та же команда ещё раз продолжает с полученным ключом, другая - меняет ключ заново' {
        $id = Get-CommandId ' frxi_one '
        $id | Should Be (Get-CommandId 'frxi_one')
        $key = ConvertFrom-SecureString (ConvertTo-SecureString -String 'erp_x' -AsPlainText -Force)
        $old = [pscustomobject]@{ tokenProtected = $key; installId = $id }
        Get-SavedKey $old $id | Should Be $key
        Get-SavedKey $old (Get-CommandId 'frxi_two') | Should Be ''
        Get-SavedKey ([pscustomobject]@{ tokenProtected = 'чужой'; installId = $id }) $id | Should Be ''
        Get-SavedKey $null $id | Should Be ''
    }
}

# Установщик целиком, как его запускает команда из ERP: своя папка вместо ProgramData, сервер, задачи и процессы - заглушки.
Describe 'Установка целиком' {
    $code = $ast.Extent.Text.Replace('Global\FraxisVnaParent', 'Local\FraxisInstallTest' + [guid]::NewGuid().ToString('N'))
    $realProgramData = $env:ProgramData
    BeforeEach {
        $env:ProgramData = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        $script:box = Join-Path $env:ProgramData 'FraxisPrintAgent'
        [void][IO.Directory]::CreateDirectory($script:box)
        $script:key = ConvertFrom-SecureString (ConvertTo-SecureString -String 'erp_old' -AsPlainText -Force)
        [IO.File]::WriteAllText((Join-Path $script:box 'config.json'), (ConvertTo-Json @{ server = 'https://erp.example'; printer = 'TSC'
            markingPrinter = ''; tokenProtected = $script:key; scanner = '192.0.2.50'; documentPrinter = 'MFP' }))
        [IO.File]::WriteAllText((Join-Path $script:box 'agent.ps1'), 'old agent')
        $script:before = [IO.File]::ReadAllText((Join-Path $script:box 'config.json'))
        $script:enrolled = @(); $script:refuse = $false; $script:broken = $false
        $fresh = Join-Path $TestDrive 'fresh.ps1'
        [IO.File]::WriteAllText($fresh, 'new agent')
        $script:hash = (Get-FileHash $fresh -Algorithm SHA256).Hash
        Mock Write-Host {}
        Mock Get-Printer { [pscustomobject]@{ Name = 'TSC' } }
        Mock Get-CimInstance {}
        Mock Stop-Process {}
        Mock Get-ScheduledTask { [pscustomobject]@{ State = 'Running' } }
        Mock Stop-ScheduledTask {}
        Mock Start-ScheduledTask {}
        Mock Register-ScheduledTask {}
        Mock Invoke-WebRequest { if ($script:broken) { throw 'обрыв связи' }; [IO.File]::WriteAllText($OutFile, 'new agent') }
        Mock Invoke-RestMethod {
            if ("$Uri" -like '*/manifest') { return [pscustomobject]@{ path = '/files/agent.ps1'; sha256 = $script:hash } }
            if ("$Uri" -notlike '*/enroll') { throw "лишний запрос $Uri" }
            $script:enrolled += ([Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json)
            if ($script:refuse) { throw 'отказ' }
            return [pscustomobject]@{ token = 'erp_new' }
        }
    }
    AfterEach { $env:ProgramData = $realProgramData }
    function Install([hashtable]$More = @{}) {
        if ($env:ProgramData -eq $realProgramData) { throw "проверка не должна трогать этот ПК" }
        & ([scriptblock]::Create($code)) -Server 'https://erp.example' -Pc $env:COMPUTERNAME -InstallToken 'frxi_test' @More
    }
    function Read-Saved { return [IO.File]::ReadAllText((Join-Path $script:box 'config.json')) | ConvertFrom-Json }
    function Read-Key { return (New-Object Net.NetworkCredential('', (ConvertTo-SecureString (Read-Saved).tokenProtected))).Password }

    It 'переустановка: новый ключ и файл агента, прежние настройки на месте' {
        Install
        Read-Key | Should Be 'erp_new'
        (Read-Saved).scanner | Should Be '192.0.2.50'
        (Read-Saved).documentPrinter | Should Be 'MFP'
        [IO.File]::ReadAllText((Join-Path $script:box 'agent.ps1')) | Should Be 'new agent'
        Assert-MockCalled Start-ScheduledTask -Times 1 -Exactly -Scope It
    }
    It 'обрыв при скачивании: команда не потрачена, прежний агент не остановлен' {
        $script:broken = $true
        { Install } | Should Throw 'Команда не потрачена'
        $script:enrolled.Count | Should Be 0
        [IO.File]::ReadAllText((Join-Path $script:box 'config.json')) | Should Be $script:before
        Assert-MockCalled Stop-ScheduledTask -Times 0 -Exactly -Scope It
    }
    It 'отказ сервера: настройки прежние, прежний агент запущен снова, номер ПК не записан' {
        $script:refuse = $true
        { Install @{ NewMachineId = $true } } | Should Throw
        $script:enrolled.Count | Should Be 1
        [IO.File]::ReadAllText((Join-Path $script:box 'config.json')) | Should Be $script:before
        [IO.File]::ReadAllText((Join-Path $script:box 'agent.ps1')) | Should Be 'old agent'
        Test-Path (Join-Path $script:box 'machine-id.txt') | Should Be $false
        Assert-MockCalled Start-ScheduledTask -Times 1 -Exactly -Scope It
    }
    It 'сбой после обмена: ключ сохранён, та же команда доводит установку без второго обмена' {
        Mock Register-ScheduledTask { throw 'задача не создана' }
        { Install } | Should Throw 'Новый ключ сохранён'
        Read-Key | Should Be 'erp_new'
        Mock Register-ScheduledTask {}
        Install
        $script:enrolled.Count | Should Be 1
        Read-Key | Should Be 'erp_new'
        (Read-Saved).scanner | Should Be '192.0.2.50'
    }
    It 'свой номер ПК: на диске тот, с которым сделан обмен' {
        Install @{ NewMachineId = $true }
        [IO.File]::ReadAllText((Join-Path $script:box 'machine-id.txt')) | Should Be $script:enrolled[0].machine_id
    }
}

Describe 'Защита резервной копии ВАЦ при установке' {
    BeforeEach { $script:Dir = Join-Path $TestDrive ([guid]::NewGuid().ToString()); [void][IO.Directory]::CreateDirectory((Join-Path $script:Dir 'vna-control')) }
    It 'без сессии разрешает установку' { Assert-AgentVnaIdle }
    It 'владеющая прибором сессия запрещает переустановку' {
        [IO.File]::WriteAllText((Join-Path $script:Dir 'vna-control\owner.json'),'{}')
        { Assert-AgentVnaIdle } | Should Throw 'незавершённая сессия'
    }
    It 'неизвестная COM-операция запрещает удаление резервной копии' {
        [IO.File]::WriteAllText((Join-Path $script:Dir 'vna-control\quarantine.json'),'{}')
        { Assert-AgentVnaIdle } | Should Throw 'восстановите'
    }
    It 'journal executing до появления owner запрещает удаление' {
        $journalPath = Join-Path (Join-Path $script:Dir 'vna-control') ([guid]::NewGuid().ToString() + '.json')
        [IO.File]::WriteAllText($journalPath,'{"state":"executing","acknowledged":false}')
        { Assert-AgentVnaIdle } | Should Throw 'подтверждения ERP'
    }
    It 'готовая неподтверждённая квитанция сохраняется при переустановке' {
        $journalPath = Join-Path (Join-Path $script:Dir 'vna-control') ([guid]::NewGuid().ToString() + '.json')
        [IO.File]::WriteAllText($journalPath,'{"state":"completed","acknowledged":false}')
        { Assert-AgentVnaIdle } | Should Throw 'подтверждения ERP'
    }
    It 'команда ещё до журнала запрещает удаление' {
        $requestPath = Join-Path $script:Dir 'vna-control\worker-request.json'
        [IO.File]::WriteAllText($requestPath,'{"command":{"command_id":"11111111-1111-1111-1111-111111111111"}}')
        { Assert-AgentVnaIdle } | Should Throw 'команда исполнителя'
    }
    It 'таймаут остановки не разрешает изменение файлов' {
        Mock Get-AgentProcess { @([pscustomobject]@{ ProcessId = 123 }) }
        { Confirm-AgentStopped } | Should Throw 'Не удалось остановить'
    }
    It 'ошибка повторной проверки освобождает lifecycle mutex' {
        Mock Get-AgentProcess { @() }
        [IO.File]::WriteAllText((Join-Path $script:Dir 'vna-control\owner.json'),'{}')
        $mutex = [pscustomobject]@{ Released = $false; Disposed = $false }
        $mutex | Add-Member ScriptMethod ReleaseMutex { $this.Released = $true }
        $mutex | Add-Member ScriptMethod Dispose { $this.Disposed = $true }
        $script:InstallLifecycleMutex = $mutex
        { Confirm-AgentStopped } | Should Throw 'незавершённая сессия'
        $mutex.Released | Should Be $true
        $mutex.Disposed | Should Be $true
        $script:InstallLifecycleMutex | Should Be $null
    }
}

Describe 'Stop-Agent' {
    It 'нет ни задачи, ни процесса -> $false, ничего не останавливается' {
        Mock Get-ScheduledTask {}
        Mock Stop-ScheduledTask {}
        Mock Get-AgentProcess { @() }
        Mock Stop-Process {}
        Stop-Agent | Should Be $false
        Assert-MockCalled Stop-ScheduledTask -Times 0 -Exactly -Scope It
        Assert-MockCalled Stop-Process -Times 0 -Exactly -Scope It
    }
    It 'живой процесс -> задача остановлена, процесс убит, $true' {
        Mock Get-ScheduledTask { [pscustomobject]@{ State = 'Running' } }
        Mock Stop-ScheduledTask {}
        $script:alive = @([pscustomobject]@{ ProcessId = 4242 })
        Mock Get-AgentProcess { $script:alive }
        Mock Stop-Process { $script:alive = @() }
        Stop-Agent -WaitSeconds 2 | Should Be $true
        Assert-MockCalled Stop-ScheduledTask -Times 1 -Exactly -Scope It
        Assert-MockCalled Stop-Process -Times 1 -Exactly -Scope It -ParameterFilter { $Id -eq 4242 }
    }
    It 'процесс не уходит -> ждёт не дольше заданного и возвращает управление' {
        Mock Get-ScheduledTask {}
        Mock Get-AgentProcess { @([pscustomobject]@{ ProcessId = 7 }) }
        Mock Stop-Process {}
        $watch = [Diagnostics.Stopwatch]::StartNew()
        Stop-Agent -WaitSeconds 1 | Should Be $true
        $watch.Elapsed.TotalSeconds | Should BeLessThan 5
    }
}

Describe 'Marking installer routes and receipt protection' {
    BeforeEach {
        $script:Dir = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        Mock Get-Printer { @([pscustomobject]@{ Name = 'TSC warehouse' }, [pscustomobject]@{ Name = 'Godex 中文' }) }
    }
    It 'discovers TSC only and configures marking explicitly' {
        $targets = Resolve-AgentPrinters -MarkingPrinterName 'Godex 中文'
        $targets.printer | Should Be 'TSC warehouse'
        $targets.markingPrinter | Should Be 'Godex 中文'
    }
    It 'does not auto-select Godex as a TSPL target' {
        Mock Get-Printer { [pscustomobject]@{ Name = 'Godex 中文' } }
        $targets = Resolve-AgentPrinters -MarkingPrinterName 'Godex 中文'
        ([string]$targets.printer) | Should Be ''
        $targets.markingPrinter | Should Be 'Godex 中文'
    }
    It 'rejects an absent explicit marking queue' { { Resolve-AgentPrinters -MarkingPrinterName 'Godex renamed' } | Should Throw 'нет' }
    It 'rejects one queue for both formats' { { Resolve-AgentPrinters 'Godex 中文' 'Godex 中文' } | Should Throw 'различаться' }
    It 'blocks reinstall or uninstall with an unreported spool receipt' {
        $root = Join-Path $script:Dir 'print-receipts'; [void][IO.Directory]::CreateDirectory($root)
        [IO.File]::WriteAllText((Join-Path $root 'receipt.json'),'{"acknowledged":false,"payload":{"outcome":"spooled"}}')
        { Assert-AgentVnaIdle } | Should Throw 'квитанции'
    }
    It 'blocks uninstall until an acknowledged unknown is reconciled' {
        $root = Join-Path $script:Dir 'print-receipts'; [void][IO.Directory]::CreateDirectory($root)
        [IO.File]::WriteAllText((Join-Path $root 'receipt.json'),'{"acknowledged":true,"resolved":false,"payload":{"outcome":"unknown"}}')
        { Assert-AgentPrintIdle } | Should Throw 'квитанции'
    }
    It 'allows lifecycle changes after reconciliation' {
        $root = Join-Path $script:Dir 'print-receipts'; [void][IO.Directory]::CreateDirectory($root)
        [IO.File]::WriteAllText((Join-Path $root 'receipt.json'),'{"acknowledged":true,"resolved":true,"payload":{"outcome":"unknown"}}')
        Assert-AgentPrintIdle
    }
}
