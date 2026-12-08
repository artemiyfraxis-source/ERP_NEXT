@echo off
rem Fraxis ERP: connects this Windows PC to the shop MFP Canon iR C3326 over the network (double-click, confirm admin rights).
set "MFP_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:MFP_SELF,[Text.Encoding]::UTF8); $i=$t.LastIndexOf('#'+'PS-START'); Invoke-Expression $t.Substring($i)"
exit /b
#PS-START
$ErrorActionPreference = 'Stop'
$Address = '192.168.1.75'
$Port = "IP_$Address"
$Name = 'МФУ Canon iR C3326'
$Drivers = @('Canon Generic Plus UFR II', 'Microsoft PCL6 Class Driver')
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  try { Start-Process -FilePath $env:MFP_SELF -Verb RunAs } catch { Write-Host 'Нужны права администратора — запустите файл ещё раз и нажмите «Да».' -ForegroundColor Red; Read-Host 'Enter — закрыть' | Out-Null }
  return
}
try {
  Write-Host "Подключаю $Name ($Address)…"
  $online = Test-Connection -ComputerName $Address -Count 2 -Quiet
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
    Write-Host "МФУ сейчас не отвечает по адресу $Address. Принтер добавлен — печать пойдёт, когда МФУ будет в сети (компьютер должен быть в Wi-Fi FRAXIS.PRODUCTION)." -ForegroundColor Yellow
  }
} catch {
  Write-Host ('Не получилось: ' + $_.Exception.Message) -ForegroundColor Red
}
Read-Host 'Enter — закрыть' | Out-Null
