# Pester (3.x/5.x): МФУ склада (2.12.0) — очередь документов рядом со сканером, печать PDF из ERP, настройки скана.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('pa-' + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
. (Join-Path $here '..\agent.ps1') -LogPath (Join-Path $tmp 'a.log') -ConfigPath (Join-Path $tmp 'none.json')

$script:PdfBytes = [Text.Encoding]::ASCII.GetBytes('%PDF-1.4 test')
$sha = [Security.Cryptography.SHA256]::Create()
$script:PdfSha = -join ($sha.ComputeHash($script:PdfBytes) | ForEach-Object { $_.ToString('x2') })
$sha.Dispose()

function New-DocJob {
    param([string]$Sha = $script:PdfSha, [string]$Printer = 'Pantum BM2300 Series')
    [pscustomobject]@{ id = 'd1'; attempt = 'a1'; printer = $Printer; title = 'Паспорт.pdf'; pages = 1; copies = 3
        sha256 = $Sha; pdf_b64 = [Convert]::ToBase64String($script:PdfBytes) }
}

Describe 'Get-ScannerModel' {
    It 'убирает служебные слова из имени сканера' {
        Get-ScannerModel 'Pantum BM2300 Series Scanner' | Should Be 'Pantum BM2300'
        Get-ScannerModel 'WIA-Сканер' | Should Be ''
    }
}

Describe 'Get-DocumentPrinters' {
    Mock Get-UsbPrintDeviceIds { ,[string[]]@() }; Mock Get-PrintJob { @() }
    $queues = @(
        [pscustomobject]@{ Name = 'Pantum BM2300 Series'; DriverName = 'Pantum BM2300 Series'; PortName = 'USB002' },
        [pscustomobject]@{ Name = 'TSC MB341'; DriverName = 'TSC MB341'; PortName = 'USB001' },
        [pscustomobject]@{ Name = 'Microsoft Print to PDF'; DriverName = 'Microsoft Print To PDF'; PortName = 'PORTPROMPT:' }
    )
    It 'очередь того же МФУ, что и сканер, — принтер документов' {
        Mock Get-Printer { $queues }
        $found = @(Get-DocumentPrinters @(@{ name = 'Pantum BM2300 Series Scanner' }) '' @('TSC MB341', ''))
        $found.Count | Should Be 1
        $found[0].name | Should Be 'Pantum BM2300 Series'
        $found[0].kind | Should Be 'document'
        $found[0].present | Should Be $true
    }
    It 'без сканера и без настройки: виртуальный принтер по умолчанию — не ищет' {
        Mock Get-DefaultPrinterName { 'Microsoft Print to PDF' }
        Mock Get-Printer { throw 'must not list printers' }
        @(Get-DocumentPrinters @() '' @()).Count | Should Be 0
        Assert-MockCalled Get-Printer -Times 0 -Exactly -Scope It
    }
    It 'без сканера и без настройки — принтер Windows по умолчанию (ПК ОТК, 2.13.7)' {
        Mock Get-DefaultPrinterName { 'Canon iR C3326' }
        Mock Get-Printer { @($queues + [pscustomobject]@{ Name = 'Canon iR C3326'; DriverName = 'Canon Generic Plus UFR II'; PortName = 'USB003' }) }
        $found = @(Get-DocumentPrinters @() '' @('TSC MB341', ''))
        $found.Count | Should Be 1
        $found[0].name | Should Be 'Canon iR C3326'
        $found[0].present | Should Be $true
    }
    It 'принтер по умолчанию — этикеточный: не документы' {
        Mock Get-DefaultPrinterName { 'TSC MB341' }
        Mock Get-Printer { throw 'must not list printers' }
        @(Get-DocumentPrinters @() '' @('TSC MB341', '')).Count | Should Be 0
    }
    It 'documentPrinter из настроек: нет такой очереди — сообщает её отсутствующей' {
        Mock Get-Printer { $queues }
        $found = @(Get-DocumentPrinters @() 'Canon iR' @())
        $found.Count | Should Be 1
        $found[0].present | Should Be $false
    }
    It 'очередь этикеток не становится принтером документов' {
        Mock Get-Printer { $queues }
        @(Get-DocumentPrinters @(@{ name = 'TSC MB341 Scanner' }) '' @('TSC MB341')).Count | Should Be 0
    }
}

# 2.15.1 (ПК ОТК, 04.12.2026): очередь Canon осталась в Windows, а МФУ хаб потерял — агент сообщает, есть ли сам аппарат.
Describe 'Get-UsbPrintDeviceIds: сбой и пустой ответ (2.15.1)' {
    $canon = [pscustomobject]@{ Name = 'Canon iR C3326 (UFR II)'; DriverName = 'Canon Generic Plus UFR II'; PortName = 'USB001' }
    It 'проверка USB не удалась — неизвестно ($null), отчёт идёт' {
        Mock Get-DefaultPrinterName { $canon.Name }; Mock Get-Printer { @($canon) }
        Mock Get-CimInstance { throw 'WMI не отвечает' }
        Mock Get-PrintJob { throw 'Спулер остановлен' }
        $found = @(Get-DocumentPrinters @() '' @())
        $found.Count | Should Be 1
        $found[0].present | Should Be $true
        $null -eq $found[0].connected | Should Be $true
        $found[0].queued.Count | Should Be 0
    }
    It 'Get-CimInstance без совпадений — пустой список, а не сбой: МФУ не подключено' {
        Mock Get-CimInstance { }
        $ids = Get-UsbPrintDeviceIds
        $null -eq $ids | Should Be $false
        $ids.Count | Should Be 0
        Test-UsbPrinterConnected 'USB001' $ids | Should Be $false
    }
}

Describe 'Принтер документов: МФУ на USB и задания в очереди Windows (2.15.1)' {
    $canon = [pscustomobject]@{ Name = 'Canon iR C3326 (UFR II)'; DriverName = 'Canon Generic Plus UFR II'; PortName = 'USB001' }
    $job = '0f4bd68e-1c2d-4e5f-8a9b-0123456789ab'
    It 'аппарат USBPRINT на порту очереди — подключено; заданий ERP в очереди нет' {
        Mock Get-DefaultPrinterName { $canon.Name }; Mock Get-Printer { @($canon) }
        Mock Get-UsbPrintDeviceIds { ,[string[]]@('USBPRINT\CANONIR_C3326_UFR_II\C&4FBD68E&0&USB001') }
        Mock Get-PrintJob { @() }
        $found = @(Get-DocumentPrinters @() '' @())
        $found[0].connected | Should Be $true
        $found[0].queued.Count | Should Be 0
        Assert-MockCalled Get-UsbPrintDeviceIds -Times 1 -Exactly -Scope It
    }
    It 'нет устройства на порту очереди (очередь Windows осталась) — не подключено, задание ERP ждёт в очереди' {
        Mock Get-DefaultPrinterName { $canon.Name }; Mock Get-Printer { @($canon) }
        Mock Get-UsbPrintDeviceIds { ,[string[]]@('usbprint\canonir_c3326_ufr_ii\c&4fbd68e&0&usb0011', 'USB\VID_04A9&PID_27FE\USB001') }
        Mock Get-PrintJob { @([pscustomobject]@{ ID = 7; DocumentName = 'C:\Users\otk\AppData\Local\Temp\erp-print-0f4bd68e1c2d4e5f8a9b0123456789ab.pdf' }) }
        $found = @(Get-DocumentPrinters @() '' @())
        $found[0].connected | Should Be $false
        @($found[0].queued) | Should Be @($job)
    }
    It 'сетевой или другой порт — неизвестно, USB не проверяется' {
        Mock Get-DefaultPrinterName { 'Canon LAN' }
        Mock Get-Printer { @([pscustomobject]@{ Name = 'Canon LAN'; DriverName = 'Canon Generic Plus UFR II'; PortName = '192.168.1.50' }) }
        Mock Get-UsbPrintDeviceIds { throw 'must not probe' }
        Mock Get-PrintJob { @() }
        $found = @(Get-DocumentPrinters @() '' @())
        $null -eq $found[0].connected | Should Be $true
        Assert-MockCalled Get-UsbPrintDeviceIds -Times 0 -Exactly -Scope It
        $null -eq (Test-UsbPrinterConnected 'PORTPROMPT:' @()) | Should Be $true
    }
    It 'в очереди: только задания ERP, каждое один раз, не больше 50' {
        $rows = @([pscustomobject]@{ DocumentName = 'Microsoft Word - отчёт.docx' },
            [pscustomobject]@{ DocumentName = 'ERP: erp-print-0F4BD68E1C2D4E5F8A9B0123456789AB · Паспорт.pdf' },
            [pscustomobject]@{ DocumentName = 'C:\Temp\erp-print-0f4bd68e1c2d4e5f8a9b0123456789ab.pdf' },
            [pscustomobject]@{ DocumentName = 'erp-print-0f4bd68e1c2d4e5f8a9b0123456789ab0.pdf' })
        $rows += @(1..60 | ForEach-Object { [pscustomobject]@{ DocumentName = 'erp-print-' + [guid]::NewGuid().ToString('N') + '.pdf' } })
        Mock Get-PrintJob { $rows }
        $ids = Get-QueuedErpJobIds 'Canon'
        $ids.Count | Should Be 50
        $ids[0] | Should Be $job
        @($ids | Where-Object { $_ -eq $job }).Count | Should Be 1
    }
    It 'знак задания: id ERP без дефисов; не GUID — случайный' {
        Get-ErpPrintMark $job | Should Be 'erp-print-0f4bd68e1c2d4e5f8a9b0123456789ab'
        Get-ErpPrintMark 'd1' | Should Match '^erp-print-[0-9a-f]{32}$'
    }
    It 'SumatraPDF печатает файл erp-print-<id задания>.pdf' {
        $script:SumatraArgs = $null
        Mock Start-SumatraProcess {
            $script:SumatraArgs = $Arguments
            $process = [pscustomobject]@{ ExitCode = 0 }
            $process | Add-Member ScriptMethod WaitForExit { param($ms) return $true }
            $process
        }
        Invoke-SumatraPrint -Exe 'C:\s.exe' -PrinterName 'Canon' -Bytes $script:PdfBytes -Copies 1 -Title 't' -JobId $job
        $script:SumatraArgs[-1] | Should Match 'erp-print-0f4bd68e1c2d4e5f8a9b0123456789ab-[0-9a-f]{6}\.pdf"$'
    }
    It 'отчёт серверу несёт connected и queued очереди документов' {
        $script:VnaControlInitialized = $false; $script:HeartbeatDevices = $null; $script:DocumentPrinterName = ''
        Mock Get-MachineId { 'pc-1' }; Mock Get-LanIp { '' }; Mock Test-ArinstPresent { $false }; Mock Get-VnaCapability { $null }
        Mock Invoke-AgentUpdate {}; Mock Get-ArinstUsbCandidates { @() }
        Mock Get-AgentScanners { @() }
        Mock Get-DefaultPrinterName { $canon.Name }; Mock Get-Printer { @($canon) }
        Mock Get-UsbPrintDeviceIds { ,[string[]]@() }
        Mock Get-PrintJob { @([pscustomobject]@{ DocumentName = 'erp-print-0f4bd68e1c2d4e5f8a9b0123456789ab.pdf' }) }
        $script:SentJson = ''
        Mock Invoke-ErpApi { $script:SentJson = $Body | ConvertTo-Json -Compress -Depth 5; @{} }
        Send-Heartbeat 'http://test' 'token'
        $script:SentJson | Should Match ([regex]::Escape('"connected":false'))
        $script:SentJson | Should Match ([regex]::Escape('"queued":["' + $job + '"]'))
    }
}

Describe 'Send-Heartbeat: принтер документов' {
    Mock Get-UsbPrintDeviceIds { ,[string[]]@() }; Mock Get-PrintJob { @() }
    It 'сообщает очередь МФУ вместе с TSC' {
        $script:VnaControlInitialized = $false; $script:HeartbeatDevices = $null
        Mock Get-MachineId { 'pc-1' }; Mock Get-LanIp { '' }; Mock Test-ArinstPresent { $false }; Mock Get-VnaCapability { $null }
        Mock Invoke-AgentUpdate {}
        Mock Get-AgentScanners { @(@{ id = 'wia-1'; name = 'Pantum BM2300 Series Scanner' }) }
        Mock Get-Printer { @(
            [pscustomobject]@{ Name = 'TSC MB341'; DriverName = 'TSC'; PortName = 'USB001' },
            [pscustomobject]@{ Name = 'Pantum BM2300 Series'; DriverName = 'Pantum'; PortName = 'USB002' }) }
        Mock Invoke-ErpApi { @{} }
        Send-Heartbeat 'http://test' 'token' -PrinterName 'TSC MB341'
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter {
            $Body.printers.Count -eq 2 -and $Body.printers[0].kind -eq 'tspl' -and $Body.printers[0].present -and
            $Body.printers[1].kind -eq 'document' -and $Body.printers[1].name -eq 'Pantum BM2300 Series'
        }
    }
}

Describe 'Invoke-DocumentPollOnce' {
    BeforeEach {
        $script:HeartbeatDevices = @{ printers = @(@{ name = 'Pantum BM2300 Series'; kind = 'document'; present = $true }) }
        Mock Get-MachineId { 'pc-1' }; Mock Find-SumatraPdf { '' }
    }
    It 'без очереди документов сервер не спрашивает' {
        $script:HeartbeatDevices = @{ printers = @(@{ name = 'TSC'; kind = 'tspl'; present = $true }) }
        Mock Invoke-ErpApi { throw 'must not claim' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'idle'
        Assert-MockCalled Invoke-ErpApi -Times 0 -Exactly -Scope It
    }
    It 'печатает PDF с копиями и сообщает spooled' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/documents/agent/claim' } { [pscustomobject]@{ job = (New-DocJob) } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Invoke-DocumentPrint { 3 }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Invoke-DocumentPrint -Times 1 -Exactly -Scope It -ParameterFilter {
            $PrinterName -eq 'Pantum BM2300 Series' -and $Copies -eq 3 -and $Bytes.Length -eq $script:PdfBytes.Length }
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter {
            $Url -like '*/documents/agent/jobs/d1/result' -and $Body.outcome -eq 'spooled' -and $Body.attempt -eq 'a1' -and $Body.machine_id -eq 'pc-1' }
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter {
            $Url -like '*/claim' -and $Body.printers -contains 'Pantum BM2300 Series' -and $TimeoutSec -ge 60 }
    }
}

# Отдельные Describe: в Pester 3 мок с ParameterFilter из предыдущего It перекрывает мок без фильтра.
Describe 'Invoke-DocumentPollOnce: отказы' {
    BeforeEach {
        $script:HeartbeatDevices = @{ printers = @(@{ name = 'Pantum BM2300 Series'; kind = 'document'; present = $true }) }
        Mock Get-MachineId { 'pc-1' }; Mock Find-SumatraPdf { '' }
    }
    It 'повреждённый PDF не печатается, ERP узнаёт причину' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob -Sha ('0' * 64)) } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Invoke-DocumentPrint { throw 'must not print' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'error'
        Assert-MockCalled Invoke-DocumentPrint -Times 0 -Exactly -Scope It
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter {
            $Url -like '*/result' -and $Body.outcome -eq 'failed' -and $Body.message -like '*SHA-256*' }
    }
    It 'ошибка Windows при печати -> failed с текстом' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob) } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Invoke-DocumentPrint { throw 'Нет бумаги' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'error'
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter {
            $Url -like '*/result' -and $Body.outcome -eq 'failed' -and $Body.message -eq 'Нет бумаги' }
    }
    It 'чужая очередь не печатается' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob -Printer 'Canon') } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Invoke-DocumentPrint { throw 'must not print' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'error'
        Assert-MockCalled Invoke-DocumentPrint -Times 0 -Exactly -Scope It
    }
    It 'DryRun не печатает' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob) } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Invoke-DocumentPrint { throw 'must not print' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' -DryRun | Should Be 'error'
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter { $Body.message -eq 'dry run' }
    }
}

Describe 'Invoke-DocumentPollOnce: долгая печать' {
    BeforeEach {
        $script:HeartbeatDevices = @{ printers = @(@{ name = 'Pantum BM2300 Series'; kind = 'document'; present = $true }) }
        Mock Get-MachineId { 'pc-1' }; Mock Find-SumatraPdf { '' }
    }
    It 'во время печати продлевает задание и шлёт отчёт серверу без поиска устройств и без обновления' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob) } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/lease' } {}
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Send-Heartbeat {}
        Mock Invoke-DocumentPrint { & $OnProgress; & $OnProgress; 3 }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Invoke-DocumentPrint -Times 1 -Exactly -Scope It -ParameterFilter { $ExpectedPages -eq 1 -and $OnProgress }
        Assert-MockCalled Invoke-ErpApi -Times 2 -Exactly -Scope It -ParameterFilter {
            $Url -eq 'http://x/api/stock/documents/agent/jobs/d1/lease' -and $Body.attempt -eq 'a1' -and $Body.machine_id -eq 'pc-1' }
        Assert-MockCalled Send-Heartbeat -Times 2 -Exactly -Scope It -ParameterFilter { $Cached -and $Base -eq 'http://x' }
    }
    It 'отказ продления печать не прерывает' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob) } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/lease' } { throw '409 Задание уже не ждёт печати' }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Send-Heartbeat { throw 'сеть' }
        Mock Invoke-DocumentPrint { Invoke-DocumentProgress @{ nextProgress = [DateTime]::MinValue } $OnProgress; 3 }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter { $Url -like '*/result' -and $Body.outcome -eq 'spooled' }
    }
}

Describe 'Invoke-DocumentProgress' {
    It 'не чаще раза в 30 с' {
        $script:ticks = 0
        $state = @{ nextProgress = [DateTime]::UtcNow.AddSeconds(-1) }
        Invoke-DocumentProgress $state { $script:ticks++ }
        Invoke-DocumentProgress $state { $script:ticks++ }
        $script:ticks | Should Be 1
        ($state.nextProgress - [DateTime]::UtcNow).TotalSeconds | Should BeGreaterThan 25
        $state.nextProgress = [DateTime]::UtcNow.AddSeconds(-1)
        Invoke-DocumentProgress $state { $script:ticks++ }
        $script:ticks | Should Be 2
        Invoke-DocumentProgress @{ nextProgress = [DateTime]::MinValue } $null
    }
}

Describe 'Invoke-DocumentPrint: страницы' {
    It 'Windows видит другое число страниц — не печатает ничего' {
        Mock Open-PdfDocument { @{ Document = [pscustomobject]@{ PageCount = 2 }; Stream = (New-Object IO.MemoryStream); Writer = (New-Object IO.MemoryStream) } }
        $failed = $null
        try { Invoke-DocumentPrint -PrinterName 'Нет такой очереди' -Bytes $script:PdfBytes -Copies 1 -Title 't' -ExpectedPages 1 }
        catch { $failed = $_.Exception.Message }
        $failed | Should Match 'Windows видит в PDF 2 стр\., а ERP — 1'
    }
    It 'то же число страниц проходит к проверке очереди' {
        Mock Open-PdfDocument { @{ Document = [pscustomobject]@{ PageCount = 1 }; Stream = (New-Object IO.MemoryStream); Writer = (New-Object IO.MemoryStream) } }
        $failed = $null
        try { Invoke-DocumentPrint -PrinterName 'Нет такой очереди ERP' -Bytes $script:PdfBytes -Copies 1 -Title 't' -ExpectedPages 1 }
        catch { $failed = $_.Exception.Message }
        $failed | Should Match 'не найдена'
    }
}

Describe 'Send-Heartbeat -Cached' {
    It 'устройства из прошлого отчёта, без поиска и без обновления агента' {
        $script:VnaControlInitialized = $false
        $script:HeartbeatDevices = @{ scanners = @(); printer = 'TSC'; lan_ip = ''; arinst = $false
            printers = @(@{ name = 'Pantum BM2300 Series'; kind = 'document'; present = $true }) }
        Mock Get-MachineId { 'pc-1' }; Mock Get-VnaCapability { $null }
        Mock Get-AgentScanners { throw 'must not discover' }
        Mock Get-Printer { throw 'must not list printers' }
        Mock Invoke-AgentUpdate { throw 'must not update while printing' }
        Mock Invoke-ErpApi { [pscustomobject]@{ ok = $true; update = @{ version = '9.9.9' } } }
        Send-Heartbeat 'http://test' 'token' -Cached
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter { $Body.printers[0].name -eq 'Pantum BM2300 Series' }
        Assert-MockCalled Invoke-AgentUpdate -Times 0 -Exactly -Scope It
    }
}

Describe 'Get-PrintRectangle' {
    It 'A4 на A4 — в натуральную величину от угла листа' {
        $rect = Get-PrintRectangle 8.27 11.69 827 1169 16 17
        [Math]::Round($rect.X) | Should Be -16
        [Math]::Round($rect.Y) | Should Be -17
        [Math]::Round($rect.Width) | Should Be 827
    }
    It 'A3 на A4 — уменьшается целиком' {
        $rect = Get-PrintRectangle 11.69 16.54 827 1169 0 0
        [Math]::Round($rect.Width) | Should Be 826
        [Math]::Round($rect.Height) | Should Be 1169
    }
}

Describe 'Настройки скана из ERP' {
    It 'eSCL: цвет и разрешение задания' {
        $xml = Get-EsclScanXml -Mime 'application/pdf' -Settings ([pscustomobject]@{ color = 'color'; dpi = 600 })
        $xml | Should Match '<scan:ColorMode>RGB24</scan:ColorMode>'
        $xml | Should Match '<scan:XResolution>600</scan:XResolution>'
    }
    It 'eSCL: без настроек и с чужим разрешением — ч/б 300, как для УПД' {
        $xml = Get-EsclScanXml -Mime 'image/jpeg' -Settings ([pscustomobject]@{ dpi = 1200 })
        $xml | Should Match 'Grayscale8'
        $xml | Should Match '<scan:YResolution>300</scan:YResolution>'
        Get-EsclScanXml -Mime 'image/jpeg' | Should Match 'Grayscale8'
    }
    It 'задание с настройками передаёт их сканеру' {
        Mock Get-MachineId { 'pc-1' }
        Mock Invoke-ErpApi { [pscustomobject]@{ job = [pscustomobject]@{ id = 'p1'; target_scanner = 'wia-1'; settings = [pscustomobject]@{ color = 'color'; dpi = 150 } } } }
        Mock Invoke-ScannerScan { @{ Bytes = [byte[]](1); Ext = 'pdf'; Mime = 'application/pdf' } }
        Mock Send-ScanFile {}
        Invoke-ScanPollOnce -Base 'http://x' -AuthToken 't' -ScannerAddress '' | Should Be 'done'
        Assert-MockCalled Invoke-ScannerScan -Times 1 -Exactly -Scope It -ParameterFilter { $Settings.dpi -eq 150 -and $Settings.color -eq 'color' }
    }
    It 'WIA: цвет — тип изображения 1, разрешение 600' {
        $props = @{ '3087' = @{ Value = 0 }; '3088' = @{ Value = 0 } }
        $props | Add-Member ScriptMethod Item { param($key) $this[$key] } -Force
        $itemProps = @{ '6146' = @{ Value = 2 }; '6147' = @{ Value = 300 }; '6148' = @{ Value = 300 } }
        $itemProps | Add-Member ScriptMethod Item { param($key) $this[$key] } -Force
        $item = [pscustomobject]@{ Properties = $itemProps }
        $item | Add-Member ScriptMethod Transfer { param($format) [pscustomobject]@{ FileData = @{ BinaryData = [byte[]]@(1) } } }
        $items = [pscustomobject]@{ ScanItem = $item }
        $items | Add-Member ScriptMethod Item { param($index) $this.ScanItem }
        $script:fakeInfo = [pscustomobject]@{ Scanner = [pscustomobject]@{ Properties = $props; Items = $items } }
        $script:fakeInfo | Add-Member ScriptMethod Connect { $this.Scanner }
        Mock New-Object -ParameterFilter { $ComObject -eq 'WIA.DeviceManager' } { @{ DeviceInfos = @() } }
        Mock Select-WiaDevice { $script:fakeInfo }
        Mock ConvertTo-ScanPage { @{ Bytes = $Bytes; Width = 600; Height = 900 } }
        $result = Invoke-WiaScan -Settings ([pscustomobject]@{ color = 'color'; dpi = 600 })
        $itemProps['6146'].Value | Should Be 1
        $itemProps['6147'].Value | Should Be 600
        $result.Mime | Should Be 'application/pdf'
        [Text.Encoding]::ASCII.GetString($result.Bytes) | Should Match '/MediaBox \[0 0 72 108\]'
    }
}

Describe 'Паспорт ОТК: двусторонний цветной лист (2.13.7)' {
    BeforeEach {
        $script:HeartbeatDevices = @{ printers = @(@{ name = 'Canon iR C3326'; kind = 'document'; present = $true }) }
        Mock Get-MachineId { 'pc-1' }
    }
    It 'настройки SumatraPDF: двусторонняя, цвет, копии' {
        Get-SumatraSettings -Copies 1 -Duplex -Color | Should Be 'duplexlong,color'
        Get-SumatraSettings -Copies 3 -Color | Should Be 'color,3x'
        Get-SumatraSettings -Copies 2 | Should Be 'monochrome,2x'
        # 0267: двусторонние копии — «Nx» идёт после duplexlong, ту же строку получают и обычные документы, не только паспорта.
        Get-SumatraSettings -Copies 2 -Duplex -Color | Should Be 'duplexlong,color,2x'
        Get-SumatraSettings -Copies 3 -Duplex | Should Be 'duplexlong,monochrome,3x'
    }
    It 'SumatraPDF есть — печатает им с duplexlong,color, движок Windows не нужен' {
        $script:PassportJob = New-DocJob -Printer 'Canon iR C3326'
        $script:PassportJob | Add-Member duplex $true; $script:PassportJob | Add-Member color $true; $script:PassportJob.copies = 1
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = $script:PassportJob } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Find-SumatraPdf { 'C:\Sumatra\SumatraPDF.exe' }
        Mock Start-SumatraProcess {
            $process = [pscustomobject]@{ ExitCode = 0 }
            $process | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($ms) $true }
            $process
        }
        Mock Invoke-DocumentPrint { throw 'must not render' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Start-SumatraProcess -Times 1 -Exactly -Scope It -ParameterFilter {
            $Exe -eq 'C:\Sumatra\SumatraPDF.exe' -and ($Arguments -join ' ').StartsWith('-print-to "Canon iR C3326" -print-settings "duplexlong,color" -silent -exit-when-done "') }
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter { $Url -like '*/result' -and $Body.outcome -eq 'spooled' }
    }
    It 'SumatraPDF вернул ошибку — failed с кодом' {
        $script:PassportJob = New-DocJob -Printer 'Canon iR C3326'
        $script:PassportJob | Add-Member duplex $true; $script:PassportJob | Add-Member color $true
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = $script:PassportJob } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Find-SumatraPdf { 'C:\Sumatra\SumatraPDF.exe' }
        Mock Start-SumatraProcess {
            $process = [pscustomobject]@{ ExitCode = 1 }
            $process | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($ms) $true }
            $process
        }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'error'
        Assert-MockCalled Invoke-ErpApi -Times 1 -Exactly -Scope It -ParameterFilter {
            $Url -like '*/result' -and $Body.outcome -eq 'failed' -and $Body.message -match 'код 1' }
    }
    It 'без SumatraPDF — движок Windows с двусторонней печатью драйвера' {
        $script:PassportJob = New-DocJob -Printer 'Canon iR C3326'
        $script:PassportJob | Add-Member duplex $true; $script:PassportJob | Add-Member color $true
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = $script:PassportJob } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Find-SumatraPdf { '' }
        Mock Start-SumatraProcess { throw 'must not run' }
        Mock Invoke-DocumentPrint { 2 }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Invoke-DocumentPrint -Times 1 -Exactly -Scope It -ParameterFilter { $Duplex -and $Color }
    }
    It 'документ ч/б (2.13.8) — SumatraPDF с monochrome, копии, без двусторонней' {
        $script:PassportJob = New-DocJob -Printer 'Canon iR C3326'
        $script:PassportJob | Add-Member duplex $false; $script:PassportJob | Add-Member color $false
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = $script:PassportJob } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Find-SumatraPdf { 'C:\Sumatra\SumatraPDF.exe' }
        Mock Start-SumatraProcess {
            $process = [pscustomobject]@{ ExitCode = 0 }
            $process | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($ms) $true }
            $process
        }
        Mock Invoke-DocumentPrint { throw 'must not render' }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Start-SumatraProcess -Times 1 -Exactly -Scope It -ParameterFilter {
            ($Arguments -join ' ').StartsWith('-print-to "Canon iR C3326" -print-settings "monochrome,3x" -silent') }
    }
    It 'прежний сервер без color — цветная; без SumatraPDF — движок Windows в цвете' {
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = (New-DocJob -Printer 'Canon iR C3326') } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Find-SumatraPdf { '' }
        Mock Invoke-DocumentPrint { 3 }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Invoke-DocumentPrint -Times 1 -Exactly -Scope It -ParameterFilter { -not $Duplex -and $Color }
    }
    It 'ч/б без SumatraPDF — движок Windows без цвета' {
        $script:PassportJob = New-DocJob -Printer 'Canon iR C3326'
        $script:PassportJob | Add-Member duplex $false; $script:PassportJob | Add-Member color $false
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/claim' } { [pscustomobject]@{ job = $script:PassportJob } }
        Mock Invoke-ErpApi -ParameterFilter { $Url -like '*/result' } {}
        Mock Find-SumatraPdf { '' }
        Mock Invoke-DocumentPrint { 3 }
        Invoke-DocumentPollOnce -Base 'http://x' -AuthToken 't' | Should Be 'done'
        Assert-MockCalled Invoke-DocumentPrint -Times 1 -Exactly -Scope It -ParameterFilter { -not $Color }
    }
}

Describe 'SumatraPDF: своя папка, закреплённый SHA-256, скачивание (2.13.7)' {
    BeforeEach {
        $script:SumatraPath = ''
        $script:SumatraRetryAfter = [DateTime]::MinValue
        $script:SumatraHome = Join-Path $tmp ('sumatra-' + [guid]::NewGuid().ToString('N'))
        Mock Get-SumatraRoot { $script:SumatraHome }
        # Настоящий маленький архив вместо 8 МБ с сайта: внутри — «программа» SumatraPDF-3.5.2-64.exe.
        $source = Join-Path $tmp ('zip-src-' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory $source | Out-Null
        $script:FakeExeSource = Join-Path $source 'SumatraPDF-3.5.2-64.exe'
        [IO.File]::WriteAllText($script:FakeExeSource, 'MZ fake')
        $script:FakeZip = Join-Path $tmp ('fake-' + [guid]::NewGuid().ToString('N') + '.zip')
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory($source, $script:FakeZip)
        $script:PinnedZip = $script:SumatraZipSha256; $script:PinnedExe = $script:SumatraExeSha256
        $script:SumatraZipSha256 = (Get-FileHash -LiteralPath $script:FakeZip -Algorithm SHA256).Hash.ToLowerInvariant()
        $script:SumatraExeSha256 = (Get-FileHash -LiteralPath $script:FakeExeSource -Algorithm SHA256).Hash.ToLowerInvariant()
        Mock Save-SumatraZip { Copy-Item -LiteralPath $script:FakeZip -Destination $OutFile }
    }
    AfterEach { $script:SumatraZipSha256 = $script:PinnedZip; $script:SumatraExeSha256 = $script:PinnedExe; $script:SumatraPath = '' }
    It 'закреплены официальный адрес 3.5.2, SHA-256 архива и программы' {
        $script:SumatraZipUrl | Should Be 'https://www.sumatrapdfreader.org/dl/rel/3.5.2/SumatraPDF-3.5.2-64.zip'
        $script:PinnedZip | Should Be '66ccb395c9184dce6822dfbb9970c877383b3ead6d9417b5106a844aac512989'
        $script:PinnedExe | Should Be '290e4aa7ed64c728138711c011e89aab7aa48dbc1ae430371dc2be4100b92bf0'
    }
    It 'нет в своей папке — скачивает, сверяет архив и программу, кладёт SumatraPDF.exe к себе; второй раз не качает' {
        $exe = Find-SumatraPdf
        $exe | Should Be (Join-Path $script:SumatraHome 'SumatraPDF.exe')
        [IO.File]::ReadAllText($exe) | Should Be 'MZ fake'
        Find-SumatraPdf | Should Be $exe
        Assert-MockCalled Save-SumatraZip -Times 1 -Exactly -Scope It -ParameterFilter { $Url -eq $script:SumatraZipUrl }
        @(Get-ChildItem -LiteralPath $script:SumatraHome).Name | Should Be 'SumatraPDF.exe'
    }
    It 'SHA-256 архива не совпал — отказ: программы нет, печать движком Windows, повтор не раньше чем через час' {
        $script:SumatraZipSha256 = '0' * 64
        Find-SumatraPdf | Should Be ''
        Test-Path -LiteralPath (Join-Path $script:SumatraHome 'SumatraPDF.exe') | Should Be $false
        Find-SumatraPdf | Should Be ''
        Assert-MockCalled Save-SumatraZip -Times 1 -Exactly -Scope It
    }
    It 'SHA-256 программы в архиве не совпал — отказ, программа не кладётся' {
        $script:SumatraExeSha256 = '1' * 64
        Find-SumatraPdf | Should Be ''
        Test-Path -LiteralPath (Join-Path $script:SumatraHome 'SumatraPDF.exe') | Should Be $false
    }
    It 'программа в своей папке подменена — не запускается, удаляется и скачивается заново' {
        New-Item -ItemType Directory $script:SumatraHome -Force | Out-Null
        [IO.File]::WriteAllText((Join-Path $script:SumatraHome 'SumatraPDF.exe'), 'MZ tampered')
        $exe = Find-SumatraPdf
        [IO.File]::ReadAllText($exe) | Should Be 'MZ fake'
        Assert-MockCalled Save-SumatraZip -Times 1 -Exactly -Scope It
    }
    It 'sumatraPath с другим SHA-256 — отказ, ничего не качает; с закреплённым — берётся он' {
        New-Item -ItemType Directory $script:SumatraHome -Force | Out-Null
        $other = Join-Path $script:SumatraHome 'other.exe'
        [IO.File]::WriteAllText($other, 'MZ other')
        $script:SumatraPath = $other
        Find-SumatraPdf | Should Be ''
        $script:SumatraPath = $script:FakeExeSource
        Find-SumatraPdf | Should Be $script:FakeExeSource
        Assert-MockCalled Save-SumatraZip -Times 0 -Exactly -Scope It
    }
    It 'имя принтера с кавычкой — SumatraPDF не запускается, печать отклонена' {
        Mock Start-SumatraProcess { throw 'must not run' }
        { Invoke-SumatraPrint -Exe 'C:\s.exe' -PrinterName 'Canon "x' -Bytes $script:PdfBytes -Copies 1 -Title 't' -Duplex } | Should Throw 'кавычку'
        Assert-MockCalled Start-SumatraProcess -Times 0 -Exactly -Scope It
    }
}

Describe 'МФУ одной кнопкой: разрешение и размер (2.13.8)' {
    It 'наибольшее разрешение принтера: Custom с наибольшим X, рисовать 300…600 dpi; только High — 600' {
        $list = @([pscustomobject]@{ Kind = 'Custom'; X = 300 }, [pscustomobject]@{ Kind = 'Custom'; X = 1200 }, [pscustomobject]@{ Kind = 'High'; X = -4 })
        $chosen = Select-PrintResolution $list
        $chosen.Resolution.X | Should Be 1200
        $chosen.Dpi | Should Be 600
        (Select-PrintResolution @([pscustomobject]@{ Kind = 'Custom'; X = 300 })).Dpi | Should Be 300
        $high = Select-PrintResolution @([pscustomobject]@{ Kind = 'Draft'; X = -1 }, [pscustomobject]@{ Kind = 'High'; X = -4 })
        $high.Resolution.Kind | Should Be 'High'
        $high.Dpi | Should Be 600
        (Select-PrintResolution @()).Dpi | Should Be 300
    }
    It 'WIA: наибольшее разрешение сканера не выше 600 — из списка и из диапазона' {
        Select-WiaDpi ([pscustomobject]@{ SubType = 2; SubTypeValues = @(75, 150, 300, 600, 1200) }) 600 | Should Be 600
        Select-WiaDpi ([pscustomobject]@{ SubType = 2; SubTypeValues = @(100, 200, 400) }) 600 | Should Be 400
        Select-WiaDpi ([pscustomobject]@{ SubType = 1; SubTypeMin = 75; SubTypeMax = 1200; SubTypeStep = 25 }) 600 | Should Be 600
        Select-WiaDpi ([pscustomobject]@{ SubType = 1; SubTypeMin = 100; SubTypeMax = 300; SubTypeStep = 100 }) 600 | Should Be 300
        Select-WiaDpi ([pscustomobject]@{ SubType = 0 }) 600 | Should Be 600
    }
    It 'скан больше лимита при 600 dpi ужимается до 300 dpi; меньше лимита — как есть' {
        $limit = $script:ScanBytesLimit
        try {
            $script:ScanBytesLimit = 10
            Mock Resize-ScanPage { @{ Bytes = [byte[]](1); Width = 1; Height = 1; Scale = $Scale } }
            $fitted = Limit-ScanPages -Pages @(@{ Bytes = [byte[]](1..20) }) -DpiX 600 -DpiY 600
            ($fitted.DpiX, $fitted.DpiY) | Should Be @(300, 300)
            $fitted.Pages[0].Scale | Should Be 0.5
            $script:ScanBytesLimit = 1000
            $same = Limit-ScanPages -Pages @(@{ Bytes = [byte[]](1..20) }) -DpiX 600 -DpiY 600
            $same.DpiX | Should Be 600
            Assert-MockCalled Resize-ScanPage -Times 1 -Exactly -Scope It
        } finally { $script:ScanBytesLimit = $limit }
    }
}

Describe 'Resize-ScanPage (2.13.8)' {
    It 'настоящая страница уменьшается вдвое' {
        Add-Type -AssemblyName System.Drawing
        $bitmap = New-Object Drawing.Bitmap 40, 60
        $ms = New-Object IO.MemoryStream
        $bitmap.Save($ms, [Drawing.Imaging.ImageFormat]::Jpeg); $bitmap.Dispose()
        $small = Resize-ScanPage @{ Bytes = $ms.ToArray() } 0.5
        ($small.Width, $small.Height) | Should Be @(20, 30)
    }
}
