@echo off
rem Fraxis ERP: connects this Windows PC to the shop MFP Canon iR C3326 over the network (double-click, confirm admin rights).
set "MFP_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:MFP_SELF,[Text.Encoding]::UTF8); $i=$t.LastIndexOf('#'+'PS-START'); Invoke-Expression $t.Substring($i)"
exit /b
#PS-START
$ErrorActionPreference = 'Stop'
# Main path: the OTK PC forwards port 9100 to the MFP over its cable (task «Fraxis МФУ мост»), because the MFP's
# own Wi-Fi drops after ~20 minutes. The MFP's Wi-Fi address is the fallback when the OTK PC is off.
$Bridge = '192.168.1.121'
$Direct = '192.168.1.75'
$Name = 'МФУ Canon iR C3326'
$Drivers = @('Canon Generic Plus UFR II', 'Microsoft PCL6 Class Driver')
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  try { Start-Process -FilePath $env:MFP_SELF -Verb RunAs } catch { Write-Host 'Нужны права администратора — запустите файл ещё раз и нажмите «Да».' -ForegroundColor Red; Read-Host 'Enter — закрыть' | Out-Null }
  return
}
try {
  function Test-Print([string]$a) {
    $c = New-Object Net.Sockets.TcpClient
    try { $c.ConnectAsync($a, 9100).Wait(3000) -and $c.Connected } catch { $false } finally { $c.Close() }
  }
  $Address = $Bridge
  $online = Test-Print $Bridge
  if (-not $online -and (Test-Print $Direct)) { $Address = $Direct; $online = $true }
  $Port = "IP_$Address"
  Write-Host "Подключаю $Name ($Address)…"
  if (-not (Get-PrinterPort -Name $Port -ErrorAction SilentlyContinue)) { Add-PrinterPort -Name $Port -PrinterHostAddress $Address -PortNumber 9100 }
  $driver = $Drivers | Where-Object { Get-PrinterDriver -Name $_ -ErrorAction SilentlyContinue } | Select-Object -First 1
  if (-not $driver) { $driver = 'Microsoft PCL6 Class Driver'; Add-PrinterDriver -Name $driver }
  # Already connected (any queue of this MFP that is not on USB): point it at the right address instead of adding a duplicate.
  $queues = @(Get-Printer | Where-Object { $_.Name -match 'C3326' -and $_.PortName -notlike 'USB*' })
  foreach ($q in $queues) { if ($q.PortName -ne $Port) { Set-Printer -Name $q.Name -PortName $Port } }
  $done = 'добавлен'
  if ($queues.Count -gt 0) { $Name = $queues[0].Name; $driver = $queues[0].DriverName; $done = 'уже был — адрес проверен' } else { Add-Printer -Name $Name -DriverName $driver -PortName $Port }
  Set-PrintConfiguration -PrinterName $Name -PaperSize A4 -ErrorAction SilentlyContinue
  Write-Host "Готово: принтер «$Name» $done (драйвер: $driver)." -ForegroundColor Green
  if ($online) {
    Get-CimInstance Win32_Printer -Filter ("Name='" + $Name.Replace("'", "''") + "'") | Invoke-CimMethod -MethodName PrintTestPage | Out-Null
    Write-Host 'Пробная страница отправлена на МФУ.' -ForegroundColor Green
  } else {
    Write-Host "МФУ сейчас не отвечает ни через ПК ОТК ($Bridge), ни напрямую ($Direct). Принтер добавлен через ПК ОТК — печать пойдёт, когда ПК ОТК включён (этот компьютер должен быть в Wi-Fi FRAXIS.PRODUCTION)." -ForegroundColor Yellow
  }
} catch {
  Write-Host ('Не получилось: ' + $_.Exception.Message) -ForegroundColor Red
}
Read-Host 'Enter — закрыть' | Out-Null
