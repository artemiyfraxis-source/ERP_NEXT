<#
 Агент печати этикеток Fraxis ERP (TSC по USB, RAW TSPL через очередь Windows).
 Каждые 3 с забирает задание у сервера, отправляет байты в очередь, сообщает результат.
 Параметры: -DryRun (не печатать, результат ok=false "dry run"), -Once (один опрос и выход).
 Сканер УПД: -Scanner <адрес> (eSCL; без адреса - WIA), -TestScan (один скан в файл, без ERP).
 Сканер с любого ПК (28.10.2026): агент называет себя серверу (MachineGuid + имя ПК), раз в ~2 мин сообщает версию, найденные
 WIA-сканеры (подключили позже - подхватится сам) и адрес в сети; принтер не обязателен.
 Свой сканер (28.10.2026): задание приходит с выбранным человеком сканером (WIA DeviceID или имя) - сканирует он;
 его нет на этом ПК - ошибка без подмены; без выбора WIA допускает только единственное устройство.
 Новая версия агента лежит на сервере: агент скачивает её, сверяет SHA-256, подменяет себя и перезапускает задачу.
 Управление Godex из ERP (2.11.0, 19.11.2026): режим отделителя (peel-off) по профилю станка — агент держит его в DevMode
 своей учётной записи и .DEFAULT и перед каждой этикеткой проверяет вывод драйвера на ^O1; этикетки маркировки уходят в
 очередь Windows по одной; команда «Очистить принтер» из ERP убирает задания ERP из очереди и очищает буфер Godex.
 ВАЦ, чтение описаний мер набора (2.11.1, 19.11.2026): операция read_kit находит набор S2VNA по метке (6650F27),
 читает меры OPEN/SHORT/LOAD/THRU с коэффициентами и возвращает прежний выбранный набор; ничего не записывает.
 МФУ склада (2.12.0, 20.11.2026): очередь Windows того же МФУ, что и найденный сканер (или documentPrinter в config.json),
 сообщается серверу как принтер документов; агент забирает PDF из ERP, рисует страницы движком Windows (Windows.Data.Pdf)
 и печатает их в эту очередь нужное число копий. Скан с карточки МФУ приходит с цветом и разрешением — агент их ставит.
 Паспорта ОТК (2.13.7, 02.12.2026): задание с duplex/color (паспорт изделия из ERP) печатается двусторонним цветным листом —
 SumatraPDF (sumatraPath в config.json или своя папка агента — скачивается сам; SHA-256 сверяется перед каждой печатью) с -print-settings
 "duplexlong,color"; без SumatraPDF — движком Windows с двусторонней печатью драйвера. Без сканера и без documentPrinter
 принтером документов считается принтер Windows по умолчанию (не этикеточный и не виртуальный) — Canon у ПК ОТК.
 МФУ одной кнопкой (2.13.8, 02.12.2026): скан с карточки — цветной в наибольшем разрешении сканера до 600 dpi (WIA: наибольшее
 из разрешений, что принимает сканер; PDF больше 18 МБ — страницы ужимаются до 300 dpi); печать любого документа — SumatraPDF
 с color / monochrome из ERP, без него — движок Windows в цвете или ч/б с наибольшим разрешением принтера (до 600 dpi).
 ВАЦ, поправка на переходы стенда в S2VNA (2.14.0, 02.12.2026): экран изделия из ERP приходит с файлами .s2p переходов по портам
 (агент скачивает их из ERP по SHA-256 в свою папку fixtures) — агент включает в S2VNA симулятор оснастки (De-Embedding порта 1/2),
 и живой экран ВАЦ показывает изделие без переходов. Развёртка снимается дважды подряд в «Удержании»: без поправки (по ней судит
 ERP) и с поправкой S2VNA (для сверки); после изделия, перед калибровкой и при завершении — симулятор как был до ERP.
 ВАЦ (2.14.1, 03.12.2026): сессия на сервере завершена, а owner.json завис — агент сам отпускает прибор и снимает файл; открытая сессия
 не глушит полный отчёт дольше FullBeatEverySec (300 с) между командами. owner.json и прочие файлы vna-control читаются с общим доступом и повтором, пишутся через
 временный файл с повтором замены — «файл используется другим процессом» между потоками агента больше не роняет связь.
 ВАЦ, «Закрыть без ВАЦ» (2.15.0, 04.12.2026): администратор закрыл в ERP остановленный сеанс, пока ВАЦ был отключён — агент не снимает
 owner.json, а ждёт прибор; когда ВАЦ с тем же серийным номером снова на связи, агент под замком прибора сверяет SHA-256 резервной копии
 (.sta/.ckit), возвращает настройки оператора теми же шагами, что и restore, сообщает серверу и снимает owner.json. Сбой — карантин, как
 после прерванной операции; owner.json и копия остаются. Блокировку без копии снимает в ERP администратор.
 Честное состояние МФУ (2.15.1, 04.12.2026): Windows держит очередь МФУ и без аппарата на USB — у очереди документов на USB-порту
 агент сообщает connected (есть ли устройство USBPRINT\…&<порт>), а в queued — id заданий ERP, ещё ждущих в очереди Windows
 (файл для печати и имя документа несут erp-print-<id задания>). ERP показывает «МФУ не подключено к ПК» и «Ждёт в очереди ПК».
 ВАЦ после отключения (2.15.2, 08.12.2026): сеанс закрыли при выключенном Planar — «releasing» ждал выходные, а включённый ВАЦ агент
 не брал до перезапуска: отказ опроса (409) удваивал паузу до 30 с, а опрос брал наблюдение прибора не старше 10 с — проверка,
 запущенная перед опросом, не успевала, серийный номер не уходил, снова 409. Теперь, пока сеанс держит ПК, опрос берёт наблюдение
 не старше 120 с (как отчёт серверу), отказ сервера не растягивает паузу (растягивает только сбой сети), а первое наблюдение
 включённого ВАЦ после перерыва сразу уходит отчётом серверу.
 ВАЦ, команда не зависит от нового соединения (2.16.0, 22.12.2026): пять команд СИ.002 подряд ответили «The operation has timed out.» —
 до прибора они не дошли: процесс каждой команды открывал своё соединение с ERP, чтобы проверить сеанс, и ждал его 10 с с одной
 попытки. Теперь сеанс проверяет сам агент по уже открытому соединению и передаёт проверку процессу; своё соединение процесс
 открывает, только если проверки нет, и пробует до 27 с (и пока ERP перезапускается). Ответ серверу говорит по-русски, что команда
 на прибор не отправлялась, — ERP отдаст её снова.
 S2VNA, занятая своим окном, спрашивается ещё дважды (экран, чтение прибора, профиль, подготовка, возврат настроек). Квитанция
 остановки сообщает, осталась ли калибровка на приборе, — раньше всегда «стёрта».
 ВАЦ, калибровка не теряется вместе с сеансом (2.17.0, 22.12.2026): S2VNA держит калибровку АКМ только в своей памяти — возврат
 настроек оператора, перезапуск S2VNA или другая калибровка стирали её насовсем (СИ.002: ей было 46 минут из 4 часов). По просьбе ERP
 агент сохраняет её файлом состояния S2VNA (одна на прибор и профиль, по истечении срока удаляется) и возвращает вместе с профилем:
 файлы, прибор, сетка и описание АКМ те же, «Кор» на всех трассах, каждый коэффициент прочитан с прибора и равен сохранённому.
 Не сошлось — коррекция выключается, профиль ставится обычным порядком, причина уходит в ERP. Без просьбы ERP всё как в 2.16.0.
#>
[CmdletBinding()]
param(
    [string]$ConfigPath = (Join-Path $env:ProgramData 'FraxisPrintAgent\config.json'),
    [string]$LogPath = (Join-Path $env:ProgramData 'FraxisPrintAgent\agent.log'),
    [string]$Server,
    [string]$Token,
    [string]$Printer,
    [string]$MarkingPrinter,
    [string]$Scanner,
    [switch]$DryRun,
    [switch]$Once,
    [switch]$TestScan,
    [string]$VnaWorkerRequest,
    [string]$ArinstIdentifySerial,
    [switch]$ArinstIdentifyWorker
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

$script:LogMaxBytes = 1MB
# Версия агента: сервер читает эту строку из файла и сравнивает с тем, что агент сообщил (поднять число при каждом изменении).
$script:AgentVersion = '2.17.0'
$script:VnaIdnNextProbe = [datetime]::MinValue
$script:TaskName = 'Fraxis — печать этикеток'
$script:HeartbeatEverySec = 120
$script:FullBeatEverySec = 300   # 2.14.1: полный отчёт (принтеры, сканеры) не реже, даже пока открыта сессия ВАЦ
$script:VnaOwnerStatusNext = [DateTime]::MinValue
$script:HeartbeatDevices = $null
$script:VnaControlInitialized = $false
$script:VnaWorker = $null
$script:DocumentPrinterName = ''
$script:SumatraPath = ''

function Write-Log {
    param([string]$Message)
    try {
        $dir = Split-Path -Parent $LogPath
        if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        if ((Test-Path $LogPath) -and ((Get-Item $LogPath).Length -gt $script:LogMaxBytes)) {
            $old = $LogPath + '.1'
            if (Test-Path $old) { Remove-Item $old -Force }
            Move-Item $LogPath $old -Force
        }
        $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
        [IO.File]::AppendAllText($LogPath, $line + [Environment]::NewLine, (New-Object Text.UTF8Encoding($true)))
    } catch {}
}

function Read-AgentConfig {
    param([string]$Path)
    $cfg = @{ server = ''; token = ''; printer = ''; markingPrinter = ''; scanner = ''; arinstFolders = $null; arinstDevices = @(); documentPrinter = ''; sumatraPath = '' }
    if ($Path -and (Test-Path $Path)) {
        $raw = Get-Content -Raw -Encoding UTF8 $Path | ConvertFrom-Json
        if ($raw.server) { $cfg.server = [string]$raw.server }
        if ($raw.printer) { $cfg.printer = [string]$raw.printer }
        if ($raw.markingPrinter) { $cfg.markingPrinter = [string]$raw.markingPrinter }
        if ($raw.scanner) { $cfg.scanner = [string]$raw.scanner }
        if ($raw.documentPrinter) { $cfg.documentPrinter = [string]$raw.documentPrinter }
        if ($raw.sumatraPath) { $cfg.sumatraPath = [string]$raw.sumatraPath }
        if ($null -ne $raw.arinstFolders) { $cfg.arinstFolders = @($raw.arinstFolders) }
        if ($null -ne $raw.arinstDevices) { $cfg.arinstDevices = @($raw.arinstDevices) }
        if ($raw.tokenProtected) {
            # DPAPI: расшифровывается только тем пользователем Windows, который ставил агент
            $sec = ConvertTo-SecureString -String $raw.tokenProtected
            $cfg.token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
        } elseif ($raw.token) { $cfg.token = [string]$raw.token }
    }
    return $cfg
}

function Initialize-RawPrinter {
    if ('ErpRawPrinter' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;

public static class ErpRawPrinter {
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
  public class DOCINFO {
    [MarshalAs(UnmanagedType.LPWStr)] public string pDocName;
    [MarshalAs(UnmanagedType.LPWStr)] public string pOutputFile;
    [MarshalAs(UnmanagedType.LPWStr)] public string pDataType;
  }

  [DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
  public static extern bool OpenPrinter(string src, out IntPtr hPrinter, IntPtr pd);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool ClosePrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
  public static extern bool StartDocPrinter(IntPtr hPrinter, int level, [In, MarshalAs(UnmanagedType.LPStruct)] DOCINFO di);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool EndDocPrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool StartPagePrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool EndPagePrinter(IntPtr hPrinter);
  [DllImport("winspool.drv", SetLastError = true)]
  public static extern bool WritePrinter(IntPtr hPrinter, IntPtr pBytes, int dwCount, out int dwWritten);

  static string Err() {
    int code = Marshal.GetLastWin32Error();
    return code + " (" + new System.ComponentModel.Win32Exception(code).Message + ")";
  }

  public static void Send(string printer, byte[] bytes) { Send(printer, bytes, "ERP label"); }

  public static void Send(string printer, byte[] bytes, string document) {
    IntPtr handle;
    if (!OpenPrinter(printer, out handle, IntPtr.Zero))
      throw new Exception("Принтер не открывается: " + Err());
    try {
      DOCINFO info = new DOCINFO();
      info.pDocName = document;
      info.pDataType = "RAW";
      if (!StartDocPrinter(handle, 1, info))
        throw new Exception("Очередь не приняла задание: " + Err());
      try {
        if (!StartPagePrinter(handle))
          throw new Exception("Страница не началась: " + Err());
        IntPtr buffer = Marshal.AllocCoTaskMem(bytes.Length);
        try {
          Marshal.Copy(bytes, 0, buffer, bytes.Length);
          int written;
          if (!WritePrinter(handle, buffer, bytes.Length, out written))
            throw new Exception("Байты не записались: " + Err());
          if (written != bytes.Length)
            throw new Exception("Записано " + written + " из " + bytes.Length + " байт");
        } finally { Marshal.FreeCoTaskMem(buffer); }
        EndPagePrinter(handle);
      } finally { EndDocPrinter(handle); }
    } finally { ClosePrinter(handle); }
  }
}
'@
}

# Отправка байтов в очередь. Вынесено в функцию, чтобы тесты подменяли её.
function Send-RawToPrinter {
    param([string]$PrinterName, [byte[]]$Bytes, [string]$DocumentName = 'ERP label')
    Initialize-RawPrinter
    [ErpRawPrinter]::Send($PrinterName, $Bytes, $DocumentName)
}

# Exact custom media must never round-trip through PaperSize (hundredths of an inch).
# The controller retains the complete driver DEVMODE and uses its validated native DC.
function Initialize-GdiPrinter {
    if ('ErpGdiPrinter' -as [type]) { return }
    Add-Type -AssemblyName System.Drawing
    Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Printing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Runtime.InteropServices;

public static class ErpGdiPrinter {
  const int Fields = 72, Orientation = 76, Paper = 78, Length = 80, Width = 82;
  const int Scale = 84, Copies = 86, Quality = 90, Color = 92, Duplex = 94, YResolution = 96, Collate = 100;
  const int DmPaperUser = 256;
  // Label drivers (Godex EZ2350i, Seagull) drop flags they do not support. Only media, orientation and
  // resolution are required; the effective DC is verified with GetDeviceCaps before StartDoc.
  const int DmScale = 16, DmCopies = 256, DmYResolution = 8192;
  const int Required = 1 | 2 | 4 | 8 | 1024;            // orientation, paper size/length/width, print quality
  const int Optional = DmScale | DmCopies | 2048 | 4096 | DmYResolution | 32768; // requested only if the driver offers them
  [DllImport("winspool.drv", EntryPoint="OpenPrinterW", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern bool OpenPrinter(string name, out IntPtr handle, IntPtr defaults);
  [DllImport("winspool.drv")] static extern bool ClosePrinter(IntPtr handle);
  [DllImport("winspool.drv", EntryPoint="DocumentPropertiesW", CharSet=CharSet.Unicode)]
  static extern int DocumentProperties(IntPtr window, IntPtr printer, string name, IntPtr output, IntPtr input, int flags);
  [DllImport("gdi32.dll", EntryPoint="CreateDCW", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern IntPtr CreateDC(string driver, string device, string output, IntPtr mode);
  [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr dc);
  [DllImport("gdi32.dll")] static extern int GetDeviceCaps(IntPtr dc, int index);
  [DllImport("winspool.drv", EntryPoint="GetPrinterW", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern bool GetPrinter(IntPtr printer, int level, IntPtr buffer, int size, out int needed);
  [DllImport("winspool.drv", EntryPoint="SetPrinterW", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern bool SetPrinter(IntPtr printer, int level, IntPtr buffer, int command);
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  class DocInfo {
    public int size = Marshal.SizeOf(typeof(DocInfo));
    [MarshalAs(UnmanagedType.LPWStr)] public string name = "ERP marking";
    // lpszOutput: a file instead of the printer port (DOCINFO, StartDoc) - the driver's own output, never printed.
    [MarshalAs(UnmanagedType.LPWStr)] public string output = null;
    public IntPtr type = IntPtr.Zero;
    public int flags = 0;
  }
  [DllImport("gdi32.dll", EntryPoint="StartDocW", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern int StartDoc(IntPtr dc, DocInfo info);
  [DllImport("gdi32.dll")] static extern int StartPage(IntPtr dc);
  [DllImport("gdi32.dll")] static extern int EndPage(IntPtr dc);
  [DllImport("gdi32.dll")] static extern int EndDoc(IntPtr dc);
  [DllImport("gdi32.dll")] static extern int AbortDoc(IntPtr dc);
  static short Read(byte[] b, int offset) { return BitConverter.ToInt16(b, offset); }
  static void Write(byte[] b, int offset, int value) { Buffer.BlockCopy(BitConverter.GetBytes((short)value), 0, b, offset, 2); }
  static void CheckBuffer(byte[] b) {
    if (b == null || b.Length < 220 || (ushort)Read(b,68) < 220 ||
        (uint)(ushort)Read(b,68) + (ushort)Read(b,70) > b.Length)
      throw new InvalidOperationException("Invalid complete DEVMODEW");
  }
  public static int Tenths(double mm) {
    if (Double.IsNaN(mm) || Double.IsInfinity(mm) || mm <= 0 || mm > 500 || Math.Abs(mm*10-Math.Round(mm*10)) > 0.000001)
      throw new InvalidOperationException("Media must use exact 0.1 mm units (0 < mm <= 500)");
    return checked((int)Math.Round(mm*10));
  }
  public static byte[] RequestMode(byte[] original, double width, double height) {
    CheckBuffer(original);
    byte[] b = (byte[])original.Clone();
    int offered = BitConverter.ToInt32(b,Fields);
    int fields = (offered & ~65536 & ~Optional) | Required | (offered & Optional); // Clear DM_FORMNAME.
    Buffer.BlockCopy(BitConverter.GetBytes(fields),0,b,Fields,4);
    // The server already turned the raster so that its Y axis is the feed (marking_render feed_direction):
    // width runs across the head, height along the feed. That is portrait stock 1:1. A GDI landscape page
    // would swap the stock and rotate once more; the Godex/Seagull driver also clamps a 20 mm width to 25.4 mm.
    Write(b,Orientation,1); Write(b,Paper,DmPaperUser);
    Write(b,Width,Tenths(width)); Write(b,Length,Tenths(height));
    Write(b,Scale,100); Write(b,Copies,1); Write(b,Quality,300); Write(b,YResolution,300);
    Write(b,Color,1); Write(b,Duplex,1); Write(b,Collate,0);
    Array.Clear(b,102,64);
    return b;
  }
  public static void ValidateMode(byte[] expected, byte[] actual) {
    CheckBuffer(expected); CheckBuffer(actual);
    int kept = BitConverter.ToInt32(actual,Fields);
    if ((kept & Required) != Required)
      throw new InvalidOperationException("Driver removed required DEVMODE fields");
    // dmPaperSize is only the driver's name for the media: Seagull drivers answer their own custom index for a
    // user size. The exact length/width in 0.1 mm and the DC's physical size (ValidateGeometry) are what bind.
    foreach (int offset in new int[] { Orientation, Length, Width, Quality })
      if (Read(expected,offset) != Read(actual,offset))
        throw new InvalidOperationException("Driver substituted DEVMODE field at " + offset);
    // Fields a driver keeps must still mean one unscaled 300 dpi copy; colour, duplex and collation are irrelevant.
    if ((kept & DmScale) != 0 && Read(actual,Scale) != 100) throw new InvalidOperationException("Driver substituted DEVMODE field at " + Scale);
    if ((kept & DmCopies) != 0 && Read(actual,Copies) != 1) throw new InvalidOperationException("Driver substituted DEVMODE field at " + Copies);
    if ((kept & DmYResolution) != 0 && Read(actual,YResolution) != 300) throw new InvalidOperationException("Driver substituted DEVMODE field at " + YResolution);
  }
  public static byte[] ValidateWithDriver(string name, double width, double height) {
    IntPtr printer, input = IntPtr.Zero, output = IntPtr.Zero;
    if (!OpenPrinter(name,out printer,IntPtr.Zero)) throw new InvalidOperationException("Printer unavailable: " + name);
    try {
      int count = DocumentProperties(IntPtr.Zero,printer,name,IntPtr.Zero,IntPtr.Zero,0);
      if (count < 220 || count > 1048576) throw new InvalidOperationException("Invalid driver DEVMODE size");
      input = Marshal.AllocHGlobal(count); output = Marshal.AllocHGlobal(count);
      if (DocumentProperties(IntPtr.Zero,printer,name,input,IntPtr.Zero,2) != 1)
        throw new InvalidOperationException("Cannot read DEVMODE");
      byte[] original = new byte[count]; Marshal.Copy(input,original,0,count);
      byte[] requested = RequestMode(original,width,height); Marshal.Copy(requested,0,input,count);
      if (DocumentProperties(IntPtr.Zero,printer,name,output,input,10) != 1)
        throw new InvalidOperationException("Driver rejected DEVMODE");
      byte[] actual = new byte[count]; Marshal.Copy(output,actual,0,count);
      ValidateMode(requested,actual); return actual;
    } finally {
      if (input != IntPtr.Zero) Marshal.FreeHGlobal(input);
      if (output != IntPtr.Zero) Marshal.FreeHGlobal(output);
      ClosePrinter(printer);
    }
  }
  static IntPtr OpenNamed(string name) {
    IntPtr printer;
    if (!OpenPrinter(name,out printer,IntPtr.Zero)) throw new InvalidOperationException("Printer unavailable: " + name);
    return printer;
  }
  static byte[] CopyMode(IntPtr mode) {
    if (mode == IntPtr.Zero) return null;
    int size = (ushort)Marshal.ReadInt16(mode,68) + (ushort)Marshal.ReadInt16(mode,70);
    byte[] b = new byte[size]; Marshal.Copy(mode,b,0,size); CheckBuffer(b); return b;
  }
  // PRINTER_INFO_8 (global defaults: the printer's «Default DevMode») or PRINTER_INFO_9 (this account's DevModePerUser).
  static byte[] LevelMode(string name, int level) {
    IntPtr printer = OpenNamed(name);
    try {
      int needed; GetPrinter(printer,level,IntPtr.Zero,0,out needed);
      if (needed <= 0) return null;
      IntPtr buffer = Marshal.AllocHGlobal(needed);
      try {
        if (!GetPrinter(printer,level,buffer,needed,out needed)) throw new InvalidOperationException("GetPrinter level " + level + " failed: " + Marshal.GetLastWin32Error());
        return CopyMode(Marshal.ReadIntPtr(buffer));
      } finally { Marshal.FreeHGlobal(buffer); }
    } finally { ClosePrinter(printer); }
  }
  public static byte[] GlobalMode(string name) {
    byte[] mode = LevelMode(name,8);
    if (mode == null) throw new InvalidOperationException("Printer has no default DEVMODE");
    return mode;
  }
  public static byte[] UserMode(string name) { return LevelMode(name,9); }
  public static void SetUserMode(string name, byte[] mode) {
    CheckBuffer(mode);
    IntPtr printer = OpenNamed(name), dm = Marshal.AllocHGlobal(mode.Length), info = Marshal.AllocHGlobal(IntPtr.Size);
    try {
      Marshal.Copy(mode,0,dm,mode.Length); Marshal.WriteIntPtr(info,dm);
      if (!SetPrinter(printer,9,info,0)) throw new InvalidOperationException("SetPrinter level 9 failed: " + Marshal.GetLastWin32Error());
    } finally { Marshal.FreeHGlobal(info); Marshal.FreeHGlobal(dm); ClosePrinter(printer); }
  }
  // What a job of this account gets without any request: DevModePerUser merged over the printer defaults.
  public static byte[] CurrentMode(string name) {
    IntPtr printer = OpenNamed(name), output = IntPtr.Zero;
    try {
      int count = DocumentProperties(IntPtr.Zero,printer,name,IntPtr.Zero,IntPtr.Zero,0);
      if (count < 220 || count > 1048576) throw new InvalidOperationException("Invalid driver DEVMODE size");
      output = Marshal.AllocHGlobal(count);
      if (DocumentProperties(IntPtr.Zero,printer,name,output,IntPtr.Zero,2) != 1) throw new InvalidOperationException("Cannot read DEVMODE");
      byte[] mode = new byte[count]; Marshal.Copy(output,mode,0,count); CheckBuffer(mode); return mode;
    } finally { if (output != IntPtr.Zero) Marshal.FreeHGlobal(output); ClosePrinter(printer); }
  }
  // One blank page through the driver with this DEVMODE into a file: the spooler despools the driver's printer
  // language (EZPL header with ^O) to `path` instead of the port. Returns the Windows job id.
  public static int Capture(string name, byte[] mode, string path, string document) {
    CheckBuffer(mode);
    IntPtr buffer = Marshal.AllocHGlobal(mode.Length), dc;
    try { Marshal.Copy(mode,0,buffer,mode.Length); dc = CreateDC("WINSPOOL",name,null,buffer); }
    finally { Marshal.FreeHGlobal(buffer); }
    if (dc == IntPtr.Zero) throw new InvalidOperationException("Cannot create printer DC");
    try {
      DocInfo info = new DocInfo(); info.name = document; info.output = path;
      int job = StartDoc(dc,info);
      if (job <= 0) throw new InvalidOperationException("StartDoc (capture) failed");
      bool ok = false;
      try {
        if (StartPage(dc) <= 0 || EndPage(dc) <= 0 || EndDoc(dc) <= 0) throw new InvalidOperationException("Capture page failed");
        ok = true;
      } finally { if (!ok) AbortDoc(dc); }
      return job;
    } finally { DeleteDC(dc); }
  }
  public static void ValidateGeometry(double width, double height, int pixelsW, int pixelsH,
      int dpiX, int dpiY, int physicalW, int physicalH, int offsetX, int offsetY, int printableW, int printableH) {
    if (dpiX != 300 || dpiY != 300 || Math.Abs(width*300/25.4-pixelsW) > 0.500001 ||
        Math.Abs(height*300/25.4-pixelsH) > 0.500001)
      throw new InvalidOperationException("Raster or device resolution mismatch");
    if (Math.Abs(physicalW-width*300/25.4) > 1.01 || Math.Abs(physicalH-height*300/25.4) > 1.01 ||
        offsetX < 0 || offsetY < 0 || printableW <= 0 || printableH <= 0 ||
        offsetX+printableW > physicalW+1 || offsetY+printableH > physicalH+1)
      throw new InvalidOperationException("Driver substituted physical media or printable bounds");
  }
  // Margin compensation (ported from PR #933, agent 2.9.3 there): 'shift' - the raster is moved left by the driver's
  // PHYSICALOFFSETX so that it lands at its true physical position (TSC and others); 'none' - the driver (Godex/Seagull)
  // already compensates its hard margin, a second shift would double it (measured on ОБ.101: text ~5 mm too far left).
  // With 'none' the raster origin is the printable origin and the ink must fit the printable width [0, printableW).
  public static int EffectiveOffsetX(int offsetX, string compensation) {
    if (compensation == "none") return 0;
    if (compensation == "shift") return offsetX;
    throw new InvalidOperationException("Unknown margin compensation: " + compensation);
  }
  static string Mm(int dots) { return (dots*25.4/300).ToString("0.00", System.Globalization.CultureInfo.GetCultureInfo("ru-RU")); }
  // Never silently clip or shift ink: the driver's hard margins (Godex/Seagull: 36 dots left, 15 right) are
  // physical. White outside the printable rect is safe. The refusal names both rectangles in mm from the label's
  // top-left corner so the profile's text zones can be moved inside.
  public static void CheckInk(Bitmap bitmap, int ox, int oy, int pw, int ph) {
    int minX=int.MaxValue, minY=int.MaxValue, maxX=-1, maxY=-1; bool outside=false;
    for (int y=0;y<bitmap.Height;y++) for (int x=0;x<bitmap.Width;x++) {
      if (bitmap.GetPixel(x,y).R == 255) continue;
      if (x<minX) minX=x; if (x>maxX) maxX=x; if (y<minY) minY=y; if (y>maxY) maxY=y;
      if (x<ox || y<oy || x>=ox+pw || y>=oy+ph) outside=true;
    }
    if (outside)
      throw new InvalidOperationException("Raster ink outside printable bounds: драйвер печатает по ширине " +
        Mm(ox) + "–" + Mm(ox+pw) + " мм, по подаче " + Mm(oy) + "–" + Mm(oy+ph) + " мм; краска по ширине " +
        Mm(minX) + "–" + Mm(maxX+1) + " мм, по подаче " + Mm(minY) + "–" + Mm(maxY+1) +
        " мм. Сдвиньте текстовые зоны профиля внутрь печатаемой области");
  }
  // Drive the no-dialog controller's single-page lifecycle explicitly below. Calling the
  // managed PrintDocument.Print loop would rebuild DEVMODE from rounded PaperSize.
  public sealed class Controller : StandardPrintController {
    readonly string printer, compensation; readonly byte[] mode; readonly Bitmap bitmap; readonly double width, height;
    IntPtr dc; Graphics graphics; bool completed;
    public bool SubmissionStarted; public int JobId; public string DocName = "ERP marking";
    public Controller(string name, byte[] validatedMode, Bitmap image, double w, double h, string marginCompensation) {
      compensation=marginCompensation; EffectiveOffsetX(0,compensation); printer=name; mode=validatedMode; bitmap=image; width=w; height=h;
    }
    public override void OnStartPrint(PrintDocument document, PrintEventArgs e) {
      try {
        IntPtr buffer=Marshal.AllocHGlobal(mode.Length);
        try { Marshal.Copy(mode,0,buffer,mode.Length); dc=CreateDC("WINSPOOL",printer,null,buffer); }
        finally { Marshal.FreeHGlobal(buffer); }
        if (dc == IntPtr.Zero) throw new InvalidOperationException("Cannot create printer DC");
        int ox=GetDeviceCaps(dc,112), oy=GetDeviceCaps(dc,113), pw=GetDeviceCaps(dc,8), ph=GetDeviceCaps(dc,10);
        ValidateGeometry(width,height,bitmap.Width,bitmap.Height,GetDeviceCaps(dc,88),GetDeviceCaps(dc,90),
          GetDeviceCaps(dc,110),GetDeviceCaps(dc,111),ox,oy,pw,ph);
        CheckInk(bitmap,EffectiveOffsetX(ox,compensation),oy,pw,ph);
        SubmissionStarted=true;
        DocInfo info=new DocInfo(); info.name=DocName;
        JobId=StartDoc(dc,info);
        if (JobId<=0) throw new InvalidOperationException("StartDoc failed; delivery unknown");
      } catch { Cleanup(); throw; }
    }
    public override Graphics OnStartPage(PrintDocument document, PrintPageEventArgs e) {
      if (StartPage(dc)<=0) throw new InvalidOperationException("StartPage failed");
      graphics=Graphics.FromHdc(dc);
      graphics.PageUnit=GraphicsUnit.Pixel; graphics.PageScale=1;
      graphics.TranslateTransform(-EffectiveOffsetX(GetDeviceCaps(dc,112),compensation),-GetDeviceCaps(dc,113));
      graphics.InterpolationMode=InterpolationMode.NearestNeighbor;
      graphics.PixelOffsetMode=PixelOffsetMode.Half;
      return graphics;
    }
    public override void OnEndPage(PrintDocument document, PrintPageEventArgs e) {
      if (graphics!=null) { graphics.Dispose(); graphics=null; }
      if (EndPage(dc)<=0) throw new InvalidOperationException("EndPage failed");
    }
    public override void OnEndPrint(PrintDocument document, PrintEventArgs e) {
      try {
        if (e.Cancel) throw new InvalidOperationException("Print cancelled; delivery unknown");
        if (EndDoc(dc)<=0) throw new InvalidOperationException("EndDoc failed; delivery unknown");
        completed=true;
      } finally { Cleanup(); }
    }
    public void Cleanup() {
      if (graphics!=null) { graphics.Dispose(); graphics=null; }
      if (dc!=IntPtr.Zero) { if (JobId>0 && !completed) AbortDoc(dc); DeleteDC(dc); dc=IntPtr.Zero; }
    }
  }
  public static void Print(string printer, Bitmap image, double width, double height, Controller controller) {
    using (PrintDocument document=new PrintDocument()) {
      document.PrinterSettings.PrinterName=printer;
      document.PrinterSettings.Copies=1;
      document.DefaultPageSettings.Margins=new Margins(0,0,0,0);
      document.OriginAtMargins=false;
      document.PrintController=controller;
      PrintEventArgs printEvent = new PrintEventArgs();
      try {
        controller.OnStartPrint(document,printEvent);
        // Native geometry was verified before submission; no managed media conversion is used.
        PrintPageEventArgs page = new PrintPageEventArgs(null,Rectangle.Empty,Rectangle.Empty,document.DefaultPageSettings);
        Graphics graphics = controller.OnStartPage(document,page);
        // 1:1 in device pixels: the raster is already the label at 300 dpi (ValidateGeometry checked it against the
        // millimetres). Scaling to width*300/25.4 (e.g. 1092.52 for 1093 dots) would drop a column.
        graphics.DrawImage(image,new Rectangle(0,0,image.Width,image.Height),0,0,image.Width,image.Height,GraphicsUnit.Pixel);
        controller.OnEndPage(document,page);
        controller.OnEndPrint(document,printEvent);
      } finally { controller.Cleanup(); }
    }
  }
}
'@
}

function Get-AgentPrinters {
    param([string]$PrinterName, [string]$MarkingPrinterName)
    if ($PrinterName -and $PrinterName -eq $MarkingPrinterName) { throw 'Очереди TSC и маркировки должны различаться' }
    $installed = @()
    if ($PrinterName -or $MarkingPrinterName) {
        try { $installed = @(Get-Printer -ErrorAction Stop) }
        catch { Write-Log "Не удалось проверить очереди принтеров: $($_.Exception.Message)" }
    }
    foreach ($target in @(@{ name = $PrinterName; kind = 'tspl' }, @{ name = $MarkingPrinterName; kind = 'gdi_png' })) {
        if (-not $target.name) { continue }
        $queue = $installed | Where-Object { $_.Name -eq $target.name } | Select-Object -First 1
        $item = @{ name = $target.name; driver = [string]$queue.DriverName; port = [string]$queue.PortName; kind = $target.kind; present = [bool]$queue }
        if ($target.kind -eq 'gdi_png') {
            # ERP keeps 500 characters of it; a longer Windows error text must not cost the heartbeat.
            $hold = [string]$script:MarkingHoldReason
            $item.hold = if ($hold.Length -gt 500) { $hold.Substring(0, 500) } else { $hold }
        }
        $item
    }
}

# Принтер документов (2.12.0): очередь Windows того же МФУ, что и сканер этого ПК, — её имя или драйвер содержит модель
# сканера («Pantum BM2300 Series Scanner» → «Pantum BM2300»); documentPrinter в config.json задаёт очередь явно.
# 2.13.7: ни сканера, ни настройки — принтер Windows по умолчанию (ПК ОТК: Canon iR C3326 по USB).
# Очереди этикеток (TSC, Godex) и виртуальные принтеры документами не считаются.
function Get-ScannerModel {
    param([string]$Name)
    $model = (($Name -replace '(?i)\b(scanner|series|wia|twain|сканер)\b', ' ') -replace '\s+', ' ').Trim(' -·,')
    if ($model.Length -lt 4) { return '' }
    return $model
}

function Get-DefaultPrinterName {
    $found = Get-CimInstance -ClassName Win32_Printer -Filter 'Default=TRUE' -ErrorAction Stop | Select-Object -First 1
    return [string]$found.Name
}

function Get-DocumentPrinters {
    param($Scanners, [string]$Configured, [string[]]$Exclude)
    $models = @($Scanners | ForEach-Object { Get-ScannerModel ([string]$_.name) } | Where-Object { $_ } | Sort-Object -Unique)
    $virtual = '(?i)(Microsoft Print to PDF|XPS|OneNote|Fax|Факс)'
    $fallback = ''
    if (-not $models.Count -and -not $Configured) {
        try { $fallback = Get-DefaultPrinterName } catch { Write-Log "Не удалось узнать принтер по умолчанию: $($_.Exception.Message)" }
        if (-not $fallback -or $fallback -match $virtual -or $Exclude -contains $fallback) { return }
    }
    $installed = @()
    try { $installed = @(Get-Printer -ErrorAction Stop) }
    catch { Write-Log "Не удалось проверить очереди принтеров документов: $($_.Exception.Message)"; return }
    if ($fallback) {
        $chosen = @($installed | Where-Object { $_.Name -eq $fallback } | Select-Object -First 1)
    } elseif ($Configured) {
        $chosen = @($installed | Where-Object { $_.Name -eq $Configured } | Select-Object -First 1)
        if (-not $chosen.Count) { return @{ name = $Configured; driver = ''; port = ''; kind = 'document'; present = $false; connected = $null; queued = [string[]]@() } }
    } else {
        $chosen = @($installed | Where-Object {
            $queue = $_
            $Exclude -notcontains $queue.Name -and $queue.Name -notmatch $virtual -and
                @($models | Where-Object { ([string]$queue.Name).IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
                    ([string]$queue.DriverName).IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0 }).Count -gt 0
        })
    }
    # 2.15.1: одна проверка USB на отчёт и только при очереди на USB-порту.
    $usb = $null
    if (@($chosen | Where-Object { [string]$_.PortName -match '^USB\d+$' }).Count) { $usb = Get-UsbPrintDeviceIds }
    foreach ($queue in $chosen) {
        @{ name = [string]$queue.Name; driver = [string]$queue.DriverName; port = [string]$queue.PortName; kind = 'document'; present = $true
            connected = (Test-UsbPrinterConnected ([string]$queue.PortName) $usb); queued = (Get-QueuedErpJobIds ([string]$queue.Name)) }
    }
}

# 2.15.1 (ПК ОТК, 04.12.2026): Windows держит очередь «Canon iR C3326 (UFR II)» на USB001 и без МФУ — хаб потерял аппарат
# на дни, а очередь оставалась «Normal», задания копились в ней. Сам аппарат — присутствующее устройство
# USBPRINT\<модель>\…&<порт очереди>. connected: $true/$false для очереди на USB-порту; другой порт или сбой проверки — $null.
# Get-PnpDevice без совпадений бросает «не найдено», поэтому запрос CIM: пустой ответ — пустой список, не ошибка.
function Get-UsbPrintDeviceIds {
    try {
        return ,[string[]]@(Get-CimInstance -ClassName Win32_PnPEntity -Filter "Present = TRUE AND PNPDeviceID LIKE 'USBPRINT%'" `
            -OperationTimeoutSec 5 -ErrorAction Stop | ForEach-Object { [string]$_.PNPDeviceID })
    } catch {
        Write-Log "Не удалось проверить USB-принтеры: $($_.Exception.Message)"
        return $null
    }
}

function Test-UsbPrinterConnected {
    param([string]$Port, $DeviceIds)
    if ($Port -notmatch '^USB\d+$' -or $null -eq $DeviceIds) { return $null }
    $suffix = '&' + $Port
    return [bool]@($DeviceIds | Where-Object { ([string]$_).StartsWith('USBPRINT\', [StringComparison]::OrdinalIgnoreCase) -and
        ([string]$_).EndsWith($suffix, [StringComparison]::OrdinalIgnoreCase) }).Count
}

# Задания ERP, ещё лежащие в очереди Windows: файл для SumatraPDF называется erp-print-<id задания без дефисов>-<хвост>.pdf,
# движок Windows ставит тот же знак в имя документа. Не больше 50; очередь не прочитана — пустой список.
function Get-QueuedErpJobIds {
    param([string]$PrinterName)
    try { $jobs = @(Get-PrintJob -PrinterName $PrinterName -ErrorAction Stop) }
    catch { return ,[string[]]@() }
    $found = New-Object 'System.Collections.Generic.List[string]'
    foreach ($job in $jobs) {
        $match = [regex]::Match([string]$job.DocumentName, '(?i)erp-print-([0-9a-f]{32})(?![0-9a-f])')
        if (-not $match.Success) { continue }
        $id = [guid]::ParseExact($match.Groups[1].Value, 'N').ToString()
        if (-not $found.Contains($id)) { $found.Add($id) }
        if ($found.Count -ge 50) { break }
    }
    return ,[string[]]$found.ToArray()
}

# Знак задания ERP для очереди Windows: erp-print-<id без дефисов>; id не GUID (проверки) — случайный.
function Get-ErpPrintMark {
    param([string]$JobId)
    $parsed = [guid]::Empty
    $id = if ([guid]::TryParse($JobId, [ref]$parsed)) { $parsed } else { [guid]::NewGuid() }
    return 'erp-print-' + $id.ToString('N')
}

function Get-PrintReceiptRoot { return Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'print-receipts' }

function Get-PrintReceiptPath {
    param([string]$JobId, [string]$Attempt)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $key = ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($JobId + ':' + $Attempt)))).Replace('-', '').ToLowerInvariant() }
    finally { $hash.Dispose() }
    $root = Get-PrintReceiptRoot
    $archive = Join-Path (Join-Path $root 'acknowledged') ($key + '.json')
    if (Test-Path -LiteralPath $archive) { return $archive }
    return Join-Path $root ($key + '.json')
}

function Move-AcknowledgedPrintReceipt {
    param([string]$Path)
    $archive = Join-Path (Get-PrintReceiptRoot) 'acknowledged'
    [void][IO.Directory]::CreateDirectory($archive)
    [IO.File]::Move($Path, (Join-Path $archive ([IO.Path]::GetFileName($Path))))
}

function Save-PrintReceipt {
    param([string]$Path, $Receipt)
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $Path))
    $temporary = $Path + '.tmp'
    [IO.File]::WriteAllText($temporary, ($Receipt | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
    # Force the write before any spool call. File.Replace is atomic on local NTFS.
    $stream = [IO.File]::Open($temporary, [IO.FileMode]::Open, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try { $stream.Flush($true) } finally { $stream.Dispose() }
    if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
    else { [IO.File]::Move($temporary, $Path) }
}

# HTTP status of a failed Invoke-RestMethod (PS 5.1 WebException and PS 7 HttpResponseException); 0 - no answer.
function Get-ErpErrorStatus {
    param($ErrorRecord)
    try { if ($ErrorRecord.Exception.Response) { return [int]$ErrorRecord.Exception.Response.StatusCode } } catch {}
    return 0
}

# Sends pending receipts. An `unknown` receipt stays pending after the server acknowledged it: re-sending the same
# receipt is idempotent and answers the job's status, so the agent sees when the operator resolved the job in ERP
# («Проверка» → spooled/failed) and only then marks it resolved. Returns $true while an unresolved unknown remains
# (the marking lane stays paused; TSPL keeps printing). 404/409/403 are terminal: the server will never take this
# receipt (the job is gone, already has another result, or belongs to another token) and holds the job itself.
function Sync-PrintReceipts {
    param([string]$Base, [string]$AuthToken)
    $root = Get-PrintReceiptRoot
    $blocked = $false
    if (-not (Test-Path -LiteralPath $root)) { return $false }
    foreach ($file in @(Get-ChildItem -LiteralPath $root -Filter '*.json' -File)) {
        $receipt = [IO.File]::ReadAllText($file.FullName, [Text.Encoding]::UTF8) | ConvertFrom-Json
        $pending = $receipt.payload.outcome -eq 'unknown' -and -not $receipt.resolved
        if ($receipt.acknowledged -and -not $pending) { Move-AcknowledgedPrintReceipt $file.FullName; continue }
        if ($receipt.base -ne $Base -or $receipt.machine_id -ne (Get-MachineId)) {
            if ($receipt.acknowledged) { $blocked = $true; continue }
            throw 'Квитанция печати принадлежит другому серверу или ПК'
        }
        $body = @{ attempt = $receipt.payload.attempt; outcome = $receipt.payload.outcome; message = $receipt.payload.message }
        if ($receipt.payload.spool_job_id) { $body.spool_job_id = $receipt.payload.spool_job_id }
        if ($receipt.payload.tracked) { $body.tracked = $true }
        if ($receipt.payload.halt) { $body.halt = $true }
        $status = ''
        try {
            $reply = Invoke-ErpApi -Url "$Base/api/stock/labels/jobs/$($receipt.job_id)/result" -Body $body -AuthToken $AuthToken -MachineId $receipt.machine_id
            if ($reply -and $reply.status) { $status = [string]$reply.status }
        } catch {
            $code = Get-ErpErrorStatus $_
            if ($code -notin @(403, 404, 409)) { throw }
            Write-Log "Квитанция задания $($receipt.job_id) закрыта сервером (HTTP $code): $($_.Exception.Message)"
            $status = 'closed'
        }
        $changed = -not $receipt.acknowledged
        if ($pending -and $status -and $status -ne 'unknown') {
            $receipt | Add-Member -NotePropertyName resolved -NotePropertyValue $true -Force
            Write-Log "Неизвестный результат задания $($receipt.job_id) сверен в ERP: $status"
            $pending = $false; $changed = $true
        }
        if ($changed) {
            $receipt.acknowledged = $true
            Save-PrintReceipt $file.FullName $receipt
        }
        if ($pending) { $blocked = $true } else { Move-AcknowledgedPrintReceipt $file.FullName }
    }
    return $blocked
}

function ConvertFrom-MarkingJob {
    param($Job, [string]$MarkingPrinterName)
    if (-not $Job.id -or -not $Job.attempt -or $Job.format -ne 'gdi_png' -or
        -not $MarkingPrinterName -or $Job.printer -cne $MarkingPrinterName) { throw 'Неверный формат, попытка или очередь задания маркировки' }
    if ($Job.copies -ne 1 -or $Job.dpi -ne 300 -or $Job.orientation -cnotin @('portrait', 'landscape')) { throw 'Неверные копии, DPI или ориентация' }
    Initialize-GdiPrinter
    [void][ErpGdiPrinter]::Tenths([double]$Job.width_mm)
    [void][ErpGdiPrinter]::Tenths([double]$Job.height_mm)
    if ([string]$Job.sha256 -notmatch '^[a-fA-F0-9]{64}$' -or ([string]$Job.png_b64).Length -gt 16MB) { throw 'Неверный SHA-256 или слишком большой PNG' }
    [byte[]]$bytes = [Convert]::FromBase64String([string]$Job.png_b64)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $actual = ([BitConverter]::ToString($hash.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $hash.Dispose() }
    if ($actual -ne $Job.sha256) { throw 'SHA-256 PNG не совпадает' }
    # Check PNG IHDR before decoding, including dimensions and monochrome encoding, to bound allocation.
    if ($bytes.Length -lt 33 -or ([BitConverter]::ToString($bytes[0..7])) -ne '89-50-4E-47-0D-0A-1A-0A' -or
        ([Text.Encoding]::ASCII.GetString($bytes,12,4)) -ne 'IHDR' -or $bytes[24] -ne 1 -or $bytes[25] -ne 0) { throw 'Требуется однобитный PNG' }
    $w = [double]$Job.width_mm * 300 / 25.4; $h = [double]$Job.height_mm * 300 / 25.4
    [byte[]]$wb = $bytes[16..19]; [array]::Reverse($wb)
    [byte[]]$hb = $bytes[20..23]; [array]::Reverse($hb)
    if ([Math]::Abs([BitConverter]::ToUInt32($wb,0) - $w) -gt 0.500001 -or
        [Math]::Abs([BitConverter]::ToUInt32($hb,0) - $h) -gt 0.500001 -or $w*$h -gt 16000000) { throw 'Размер растра не соответствует миллиметрам и 300 DPI' }
    return ,$bytes
}

# 'shift' (default: TSC and others) or 'none' (Godex/Seagull driver compensates its own margin). The job's
# margin_compensation field wins; otherwise the queue's driver name decides (PR #933).
function Resolve-MarginCompensation {
    param($Job, [string]$DriverName)
    $explicit = [string]$Job.margin_compensation
    if ($explicit) {
        if ($explicit -cnotin @('shift', 'none')) { throw "Неверная компенсация полей: $explicit" }
        return $explicit
    }
    if ($DriverName -match '(?i)godex|seagull') { return 'none' }
    return 'shift'
}

function Send-PngToPrinter {
    param($Job, [byte[]]$Bytes)
    $stream = New-Object IO.MemoryStream(,$Bytes)
    $bitmap = $controller = $null
    $peelCheck = $false
    try {
        $bitmap = New-Object Drawing.Bitmap($stream)
        $driver = ''
        try { $driver = [string](Get-Printer -Name $Job.printer -ErrorAction Stop).DriverName } catch {}
        $compensation = Resolve-MarginCompensation $Job $driver
        $mode = Get-JobDriverMode $Job
        # The job's own flag (batch snapshot) or the queue's profile now (claim reply marking_printers): an older batch
        # or one queued before «отделитель» was ticked carries no flag.
        if ($Job.peel -or $script:PeelRequired[[string]$Job.printer]) {
            $peelCheck = $true
            $mode = Confirm-JobPeelMode $Job $mode
            $peelCheck = $false
        }
        $controller = New-Object ErpGdiPrinter+Controller($Job.printer, $mode, $bitmap, [double]$Job.width_mm, [double]$Job.height_mm, $compensation)
        $controller.DocName = Get-MarkingDocName ([string]$Job.id)
        [ErpGdiPrinter]::Print($Job.printer, $bitmap, [double]$Job.width_mm, [double]$Job.height_mm, $controller)
        return @{ outcome = 'spooled'; message = 'Передано принтеру'; spool_job_id = $controller.JobId }
    } catch {
        $result = @{ outcome = $(if ($controller -and $controller.SubmissionStarted) { 'unknown' } else { 'failed' }); message = $_.Exception.Message }
        # Nothing printed: ERP stops the rest of the batch until the operator reprints this label or continues without it.
        if ($peelCheck) { $result.halt = $true }
        return $result
    } finally {
        if ($controller) { $controller.Cleanup() }
        if ($bitmap) { $bitmap.Dispose() }
        $stream.Dispose()
    }
}

# --- Honest print status -----------------------------------------------------------------------------------------
# «Передано принтеру» only means Windows accepted the job. The printer (Godex in peel-off mode takes one label per
# take) may still hold it, so the agent keeps watching each spooled job in the Windows queue until it leaves it:
# printed / cancelled are final, an error (offline, paper out, paused...) is reported and watched until it clears.
# The state goes to ERP at /labels/jobs/<id>/print-state; ERP shows «напечатано N из M · в очереди K».
function Get-PrintWatchRoot { return Join-Path (Get-PrintReceiptRoot) 'watch' }

function Get-PrintWatchPath {
    param([string]$JobId, [string]$Attempt)
    return Join-Path (Get-PrintWatchRoot) ([IO.Path]::GetFileName((Get-PrintReceiptPath $JobId $Attempt)))
}

# One Windows spool job (Get-PrintJob row, or $null once it left the queue) -> the job's print state for ERP.
# printed: Printed/Complete flag, or gone from the queue without being deleted; cancelled: gone after a Deleting
# flag; error: a blocking flag; queued: still spooling/printing (the printer may be holding it).
function Resolve-SpoolJobState {
    param($Job, [bool]$WasDeleting = $false)
    if (-not $Job) {
        if ($WasDeleting) { return @{ state = 'cancelled'; message = 'Задание удалено из очереди печати'; final = $true; deleting = $true } }
        return @{ state = 'printed'; message = ''; final = $true; deleting = $false }
    }
    $status = [string]$Job.JobStatus
    if ($status -match 'Printed|Complete') { return @{ state = 'printed'; message = ''; final = $true; deleting = $false } }
    if ($status -match 'Deleting|Deleted') { return @{ state = 'queued'; message = ''; final = $false; deleting = $true } }
    $reasons = @()
    if ($status -match 'Offline') { $reasons += 'принтер не в сети' }
    if ($status -match 'PaperOut') { $reasons += 'нет бумаги или этикеток' }
    if ($status -match 'Paused') { $reasons += 'очередь приостановлена' }
    if ($status -match 'UserIntervention') { $reasons += 'нужно вмешательство оператора' }
    if ($status -match 'Blocked') { $reasons += 'очередь устройства заблокирована' }
    if ($status -match 'Error' -and -not $reasons.Count) { $reasons += 'ошибка печати' }
    if ($reasons.Count) { return @{ state = 'error'; message = 'Ошибка: ' + ($reasons -join ', '); final = $false; deleting = $false } }
    return @{ state = 'queued'; message = ''; final = $false; deleting = $false }
}

function Save-PrintWatch {
    param([string]$JobId, [string]$Attempt, [string]$Base, [string]$MachineId, [string]$Printer, $SpoolJobId)
    $watch = @{ base = $Base; machine_id = $MachineId; job_id = $JobId; attempt = $Attempt; printer = $Printer
        spool_job_id = [int]$SpoolJobId; doc_name = (Get-MarkingDocName $JobId); deleting = $false; last_state = ''; last_message = ''
        started_at = (Get-Date).ToUniversalTime().ToString('o') }
    Save-PrintReceipt (Get-PrintWatchPath $JobId $Attempt) $watch
}

# Walks every watched job once: reads the Windows queue per printer, reports a changed state to ERP. Network errors
# keep the watch for the next pass; 403/404/409 mean ERP will never take it, so the watch ends.
function Update-PrintWatches {
    param([string]$Base, [string]$AuthToken)
    $root = Get-PrintWatchRoot
    if (-not (Test-Path -LiteralPath $root)) { return }
    $queues = @{}
    foreach ($file in @(Get-ChildItem -LiteralPath $root -Filter '*.json' -File)) {
        $watch = [IO.File]::ReadAllText($file.FullName, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ($watch.base -ne $Base -or $watch.machine_id -ne (Get-MachineId)) { continue }
        $printer = [string]$watch.printer
        if (-not $queues.ContainsKey($printer)) {
            try { $queues[$printer] = @(Get-PrintJob -PrinterName $printer -ErrorAction Stop) }
            catch { Write-Log "Очередь '$printer' не прочитана: $($_.Exception.Message)"; $queues[$printer] = $null }
        }
        if ($null -eq $queues[$printer]) { continue }
        $job = $queues[$printer] | Where-Object { [int]$_.ID -eq [int]$watch.spool_job_id -and
            (-not $watch.doc_name -or -not [string]$_.DocumentName -or [string]$_.DocumentName -eq [string]$watch.doc_name) } | Select-Object -First 1
        $result = Resolve-SpoolJobState $job ([bool]$watch.deleting)
        $changed = $false
        if ([bool]$watch.deleting -ne [bool]$result.deleting) { $watch.deleting = [bool]$result.deleting; $changed = $true }
        $report = $result.state -ne 'queued' -and ($result.state -ne $watch.last_state -or $result.message -ne $watch.last_message)
        if ($report) {
            $body = @{ attempt = $watch.attempt; state = $result.state; message = $result.message }
            try { Invoke-ErpApi -Url "$Base/api/stock/labels/jobs/$($watch.job_id)/print-state" -Body $body -AuthToken $AuthToken -MachineId $watch.machine_id | Out-Null }
            catch {
                $code = Get-ErpErrorStatus $_
                if ($code -in @(403, 404, 409)) { Write-Log "Итог печати задания $($watch.job_id) не принят (HTTP $code)"; [IO.File]::Delete($file.FullName); continue }
                Write-Log "Итог печати не ушёл в ERP: $($_.Exception.Message)"; continue
            }
            Write-Log "Задание $($watch.job_id): $($result.state) $($result.message)"
            $watch.last_state = $result.state; $watch.last_message = $result.message; $changed = $true
        }
        if ($result.final) { [IO.File]::Delete($file.FullName) }
        elseif ($changed) { Save-PrintReceipt $file.FullName $watch }
    }
}

function Invoke-MarkingPollOnce {
    param([string]$Base, [string]$AuthToken, [string]$PrinterName, [string]$MarkingPrinterName, [switch]$DryRun)
    # An unresolved unknown pauses only the marking lane; warehouse TSPL labels keep printing.
    $paused = Sync-PrintReceipts $Base $AuthToken
    # Never let the status watcher stop the print lane.
    try { Update-PrintWatches $Base $AuthToken } catch { Write-Log "Слежение за очередью печати: $($_.Exception.Message)" }
    $printers = @(Get-AgentPrinters $PrinterName $MarkingPrinterName)
    $markingPresent = [bool]($printers | Where-Object { $_.present -and $_.kind -eq 'gdi_png' })
    # One marking label at a time (2.11.0): the next is claimed only after the previous one left the Windows queue,
    # so a reboot mid-spool can never reorder a long queue; a failed peel-off check holds the lane too.
    $hold = if ($markingPresent -and -not $paused) { Get-MarkingHold $Base $MarkingPrinterName } else { '' }
    if ($hold -and $hold -ne $script:LastMarkingHold) { Write-Log "Маркировка ждёт: $hold" }
    $script:LastMarkingHold = $hold
    $capabilities = @($printers | Where-Object { $_.present -and -not (($paused -or $hold) -and $_.kind -eq 'gdi_png') } | ForEach-Object { $_.kind })
    # A present marking queue keeps polling (empty capabilities): «Очистить принтер» must reach a held or paused lane.
    if (-not $capabilities.Count -and -not $markingPresent) { if ($paused) { return 'blocked' }; return 'idle' }
    $machine = Get-MachineId
    # The server routes TSPL by the exact queue name (and records the host), so both are always sent.
    $claimBody = @{ machine_id = $machine; capabilities = $capabilities; printer = [string]$PrinterName; host = [string]$env:COMPUTERNAME }
    $claim = Invoke-ErpApi -Url "$Base/api/stock/labels/jobs/claim" -Body $claimBody -AuthToken $AuthToken -MachineId $machine
    if ($null -ne $claim.marking_printers) { Update-MarkingPrinterSettings @($claim.marking_printers) $MarkingPrinterName }
    if ($claim.command) {
        Invoke-PrinterCommand $Base $AuthToken $claim.command $MarkingPrinterName -DryRun:$DryRun
        return 'done'
    }
    $job = $claim.job
    if (-not $job) {
        if ($markingPresent -and -not $paused) { Invoke-PeelMaintenance $Base $MarkingPrinterName -DryRun:$DryRun }
        if ($paused -or $hold) { return 'blocked' }; return 'idle'
    }
    # TSPL keeps its established receipt and payload shapes, even on a capable agent.
    if ($job.format -eq 'tspl' -or (-not $job.format -and $job.tspl_b64)) {
        Invoke-TsplJob $Base $AuthToken $PrinterName $job -DryRun:$DryRun
        return 'done'
    }
    if (-not $job.id -or -not $job.attempt) { throw 'Сервер вернул задание без id/attempt' }
    $path = Get-PrintReceiptPath ([string]$job.id) ([string]$job.attempt)
    if (Test-Path -LiteralPath $path) { return 'blocked' } # A repeated claim never prints twice.
    $receipt = @{ base = $Base; machine_id = $machine; job_id = [string]$job.id; printer = [string]$job.printer; acknowledged = $false; resolved = $false
        payload = @{ attempt = $job.attempt; outcome = 'failed'; message = '' } }
    try {
        # Never print marking that was not asked for (lane paused or queue missing): it becomes a failed receipt.
        if ($capabilities -notcontains 'gdi_png') { throw 'Маркировка на этом ПК на паузе или очередь Godex не найдена' }
        $bytes = ConvertFrom-MarkingJob $job $MarkingPrinterName
    }
    catch { $receipt.payload.message = $_.Exception.Message; Save-PrintReceipt $path $receipt; [void](Sync-PrintReceipts $Base $AuthToken); return 'done' }
    if ($DryRun) { $receipt.payload.message = 'dry run'; Save-PrintReceipt $path $receipt }
    else {
        $receipt.payload.outcome = 'unknown'; $receipt.payload.message = 'Результат неизвестен: агент прерван при передаче в очередь'
        Save-PrintReceipt $path $receipt
        $receipt.payload = Send-PngToPrinter $job $bytes
        $receipt.payload.attempt = $job.attempt
        $spoolId = 0
        if ($receipt.payload.outcome -eq 'spooled' -and [int]::TryParse([string]$receipt.payload.spool_job_id, [ref]$spoolId) -and $spoolId -gt 0) {
            # Watch before the receipt: after a crash the agent still reports how the job ended.
            Save-PrintWatch ([string]$job.id) ([string]$job.attempt) $Base $machine ([string]$job.printer) $spoolId
            $receipt.payload.tracked = $true
        }
        Save-PrintReceipt $path $receipt
    }
    [void](Sync-PrintReceipts $Base $AuthToken)
    return 'done'
}

# --- Godex control from ERP (2.11.0, owner 19.11.2026) -----------------------------------------------------------
# Peel-off: the ОБ.101 profile says the flags are handed out one by one through the dispenser. EZPL `^On`
# (GoDEX EZPL User Manual, «^On — label dispenser (peel) / applicator»: 0 off, 1 dispenser, 2 applicator) comes from
# the driver's DevMode. Jobs use the DevModePerUser of the account the agent runs as (install.ps1 registers the task
# for the installing user, Interactive/Limited; only a SYSTEM install uses HKU\S-1-5-18, alias HKU\.DEFAULT). On
# 19.11 that per-user DevMode had peel off while the printer default had it on: every job carried ^O0 and flags
# crumpled. So the driver output itself is checked: a blank page is rendered through the driver into a file
# (DOCINFO.lpszOutput) and its EZPL header must carry ^O1. The check never runs in front of warehouse TSPL labels:
# before a marking job, or when the shared claim found nothing to print.
$script:PeelDocName = 'ERP peel check'
$script:CommandDocName = 'ERP printer command'
$script:PeelCaptureTimeoutSec = 20
$script:CommandSendTimeoutSec = 20
$script:PeelRetrySec = 60
$script:PeelRequired = @{}
$script:PeelInitialized = @{}
$script:PeelBlocked = @{}
# Why marking is held (peel-off check failed), sent to ERP in the heartbeat (printers[].hold) and shown there.
$script:MarkingHoldReason = ''
$script:HeartbeatSoon = $false
$script:LastMarkingHold = ''

function Get-MarkingDocName { param([string]$JobId) return "ERP marking $JobId" }
function Remove-SpoolJob { param($Job) Remove-PrintJob -InputObject $Job -ErrorAction Stop }

# The first EZPL `^O<n>` at a line start of the driver output; $null when the driver sent none.
function Get-DispenserMode {
    param([byte[]]$Bytes)
    if (-not $Bytes) { return $null }
    $text = [Text.Encoding]::GetEncoding(28591).GetString($Bytes)
    $match = [regex]::Match($text, '(?:^|[\r\n])\^O(\d)')
    if ($match.Success) { return [int]$match.Groups[1].Value }
    return $null
}

function Format-PeelError {
    param($Found, [string]$Where = '')
    $seen = if ($null -eq $Found) { 'нет команды ^O' } else { "^O$Found" }
    return "Godex: отделитель (peel-off) выключен$Where — драйвер выдаёт $seen вместо ^O1. Этикетка не напечатана, " +
        'маркировка на этом принтере на паузе. Включите «Отделитель» в настройках печати Godex по умолчанию ' +
        '(Принтеры → Godex → Настройки печати), агент повторит проверку через минуту'
}

# Driver output of one blank page with this DEVMODE, never sent to the printer.
function Invoke-DriverCapture {
    param([string]$PrinterName, [byte[]]$Mode)
    Initialize-GdiPrinter
    $dir = Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'peel-check'
    [void][IO.Directory]::CreateDirectory($dir)
    $file = Join-Path $dir ([guid]::NewGuid().ToString('N') + '.prn')
    try {
        $id = Invoke-GdiCapture $PrinterName $Mode $file
        $deadline = (Get-Date).AddSeconds($script:PeelCaptureTimeoutSec)
        while ($true) {
            $left = @(Get-PrintJob -PrinterName $PrinterName -ErrorAction Stop | Where-Object {
                [int]$_.ID -eq $id -and [string]$_.DocumentName -eq $script:PeelDocName -and [string]$_.JobStatus -notmatch 'Printed|Complete' })
            if (-not $left.Count -and (Test-Path -LiteralPath $file)) { break }
            if ((Get-Date) -gt $deadline) {
                foreach ($job in $left) { try { Remove-SpoolJob $job } catch {} }
                throw "Проверка режима отделителя не завершилась за $($script:PeelCaptureTimeoutSec) с: очередь «$PrinterName» занята или приостановлена"
            }
            Start-Sleep -Milliseconds 200
        }
        $bytes = [IO.File]::ReadAllBytes($file)
        # «Сохранять напечатанные документы» (KeepPrintedJobs) keeps the finished check in the queue: remove our own.
        foreach ($done in @(Get-PrintJob -PrinterName $PrinterName -ErrorAction SilentlyContinue | Where-Object {
                [int]$_.ID -eq $id -and [string]$_.DocumentName -eq $script:PeelDocName })) {
            try { Remove-SpoolJob $done } catch { Write-Log "Godex '$PrinterName': задание проверки отделителя не удалено: $($_.Exception.Message)" }
        }
        return ,$bytes
    } finally { if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue } }
}

# Device boundaries, one function each so the tests replace them.
function Invoke-GdiCapture { param([string]$PrinterName, [byte[]]$Mode, [string]$File) return [ErpGdiPrinter]::Capture($PrinterName, $Mode, $File, $script:PeelDocName) }
function Get-PeelCurrentMode { param([string]$PrinterName) Initialize-GdiPrinter; return ,([ErpGdiPrinter]::CurrentMode($PrinterName)) }
function Get-PeelDefaultMode { param([string]$PrinterName) Initialize-GdiPrinter; return ,([ErpGdiPrinter]::GlobalMode($PrinterName)) }
function Set-PeelUserMode { param([string]$PrinterName, [byte[]]$Mode) Initialize-GdiPrinter; [ErpGdiPrinter]::SetUserMode($PrinterName, $Mode) }
function Get-JobDriverMode { param($Job) Initialize-GdiPrinter; return ,([ErpGdiPrinter]::ValidateWithDriver($Job.printer, [double]$Job.width_mm, [double]$Job.height_mm)) }
function Get-AgentAccountSid { return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
# The per-user DevMode hives the agent's jobs read: its own account; HKU\.DEFAULT only when it runs as SYSTEM.
function Get-PeelHives {
    param([string]$PrinterName)
    $sid = Get-AgentAccountSid
    if ($sid -eq 'S-1-5-18') { return @($sid, '.DEFAULT') }
    Write-Log "Godex '$PrinterName': агент работает от $sid, не от SYSTEM — HKU\.DEFAULT не трогаю"
    return @($sid)
}
function Get-PerUserDevMode {
    param([string]$Hive, [string]$PrinterName)
    $key = "Registry::HKEY_USERS\$Hive\Printers\DevModePerUser"
    if (-not (Test-Path -LiteralPath $key)) { return $null }
    $item = Get-ItemProperty -LiteralPath $key -Name $PrinterName -ErrorAction SilentlyContinue
    if ($item) { return ,([byte[]]$item.$PrinterName) }
    return $null
}
function Set-PerUserDevMode {
    param([string]$Hive, [string]$PrinterName, [byte[]]$Mode)
    $key = "Registry::HKEY_USERS\$Hive\Printers\DevModePerUser"
    if (-not (Test-Path -LiteralPath $key)) { New-Item -Path $key -Force | Out-Null }
    New-ItemProperty -LiteralPath $key -Name $PrinterName -Value $Mode -PropertyType Binary -Force | Out-Null
}

# Before any DevMode write: the per-user DevMode of this queue in the hives about to be written, as it was.
function Save-DevModeBackup {
    param([string]$PrinterName, [string[]]$Hives)
    $root = Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'devmode-backup'
    $entries = @()
    foreach ($hive in $Hives) {
        $value = Get-PerUserDevMode $hive $PrinterName
        $entries += @{ hive = $hive; devmode_b64 = $(if ($value) { [Convert]::ToBase64String($value) } else { $null }) }
    }
    $path = Join-Path $root ((Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.json')
    Save-PrintReceipt $path @{ printer = $PrinterName; saved_at = (Get-Date).ToUniversalTime().ToString('o'); per_user = $entries }
    return $path
}

# The queue's current DevMode must make the driver emit ^O1. If not, and the printer's default DevMode does, the
# default becomes the per-user DevMode of the agent's account (and .DEFAULT for SYSTEM), backup first. Throws a Russian reason.
function Initialize-PeelMode {
    param([string]$PrinterName)
    $found = Get-DispenserMode (Invoke-DriverCapture $PrinterName (Get-PeelCurrentMode $PrinterName))
    if ($found -eq 1) { return 'ok' }
    $default = Get-PeelDefaultMode $PrinterName
    $defaultFound = Get-DispenserMode (Invoke-DriverCapture $PrinterName $default)
    if ($defaultFound -ne 1) { throw (Format-PeelError $defaultFound ' и в настройках агента, и в настройках принтера по умолчанию') }
    # The backup only right before a write: a failing check every minute must not pile up copies.
    $hives = @(Get-PeelHives $PrinterName)
    $backup = Save-DevModeBackup $PrinterName $hives
    foreach ($hive in $hives) { Set-PerUserDevMode $hive $PrinterName $default }
    try { Set-PeelUserMode $PrinterName $default } catch { Write-Log "Godex '$PrinterName': SetPrinter(9) не принят: $($_.Exception.Message)" }
    $after = Get-DispenserMode (Invoke-DriverCapture $PrinterName (Get-PeelCurrentMode $PrinterName))
    if ($after -ne 1) { throw (Format-PeelError $after ' после восстановления из настроек по умолчанию') }
    $was = if ($null -eq $found) { 'без ^O' } else { "^O$found" }
    Write-Log "Godex '$PrinterName': отделитель в DevMode учётной записи агента был выключен ($was) — восстановлен из настроек принтера по умолчанию; копия прежних настроек: $backup"
    return 'repaired'
}

function Set-PeelBlocked {
    param([string]$PrinterName, [string]$Message)
    $script:PeelBlocked[$PrinterName] = @{ message = $Message; retry = (Get-Date).AddSeconds($script:PeelRetrySec) }
    if ($script:MarkingHoldReason -ne $Message) { $script:MarkingHoldReason = $Message; $script:HeartbeatSoon = $true }
}

function Clear-PeelBlocked {
    param([string]$PrinterName)
    $script:PeelBlocked.Remove($PrinterName)
    if ($script:MarkingHoldReason) { $script:MarkingHoldReason = ''; $script:HeartbeatSoon = $true }
}

# Before each peel-off job: the very DEVMODE of the job must produce ^O1; one repair attempt, else the job fails
# (nothing is spooled) and the marking lane holds until a later check passes.
function Confirm-JobPeelMode {
    param($Job, [byte[]]$Mode)
    $printer = [string]$Job.printer
    try {
        $found = Get-DispenserMode (Invoke-DriverCapture $printer $Mode)
        if ($found -eq 1) { return ,$Mode }
        Write-Log "Godex '$printer': вывод драйвера для задания $($Job.id) без ^O1 — восстанавливаю режим отделителя"
        [void](Initialize-PeelMode $printer)
        $fresh = Get-JobDriverMode $Job
        $found = Get-DispenserMode (Invoke-DriverCapture $printer $fresh)
        if ($found -ne 1) { throw (Format-PeelError $found) }
        return ,$fresh
    } catch {
        Set-PeelBlocked $printer $_.Exception.Message
        throw
    }
}

# The claim reply says which marking queues run peel-off. Only remembered here: the check itself runs later, never in
# front of a warehouse label (Invoke-PeelMaintenance, Confirm-JobPeelMode).
function Update-MarkingPrinterSettings {
    param($Settings, [string]$MarkingPrinterName)
    if (-not $MarkingPrinterName) { return }
    $mine = @($Settings | Where-Object { [string]$_.name -ceq $MarkingPrinterName }) | Select-Object -First 1
    $peel = [bool]($mine -and $mine.peel)
    $script:PeelRequired[$MarkingPrinterName] = $peel
    if (-not $peel) { Clear-PeelBlocked $MarkingPrinterName }
}

# When the shared claim found nothing to print: the first check after the agent starts (repairing the DevMode if
# needed), or the retry of a failed one once its minute is up. Not while a marking label is still in the queue.
function Invoke-PeelMaintenance {
    param([string]$Base, [string]$PrinterName, [switch]$DryRun)
    if (-not $PrinterName -or -not $script:PeelRequired[$PrinterName] -or $DryRun) { return }
    $block = $script:PeelBlocked[$PrinterName]
    if ($block -and (Get-Date) -lt $block.retry) { return }
    if (-not $block -and $script:PeelInitialized[$PrinterName]) { return }
    if (Test-MarkingQueueBusy $Base $PrinterName) { return }
    $script:PeelInitialized[$PrinterName] = $true
    try {
        Write-Log "Godex '$PrinterName': режим отделителя — $(Initialize-PeelMode $PrinterName)"
        Clear-PeelBlocked $PrinterName
    } catch { Set-PeelBlocked $PrinterName $_.Exception.Message; Write-Log "Godex '$PrinterName': $($_.Exception.Message)" }
}

# '' when the marking lane may take the next label, else why it waits.
function Test-MarkingQueueBusy {
    param([string]$Base, [string]$PrinterName)
    $root = Get-PrintWatchRoot
    if (Test-Path -LiteralPath $root) {
        foreach ($file in @(Get-ChildItem -LiteralPath $root -Filter '*.json' -File)) {
            $watch = [IO.File]::ReadAllText($file.FullName, [Text.Encoding]::UTF8) | ConvertFrom-Json
            if ($watch.base -eq $Base -and $watch.machine_id -eq (Get-MachineId) -and [string]$watch.printer -ceq $PrinterName) {
                return "предыдущая этикетка (задание $($watch.job_id)) ещё в очереди Windows"
            }
        }
    }
    try { $jobs = @(Get-PrintJob -PrinterName $PrinterName -ErrorAction Stop) }
    catch { return "очередь «$PrinterName» не прочитана: $($_.Exception.Message)" }
    # A finished job kept in the queue («Сохранять напечатанные документы») has left the printer: it does not hold the lane.
    $ours = @($jobs | Where-Object { [string]$_.DocumentName -like 'ERP marking*' -and [string]$_.JobStatus -notmatch 'Printed|Complete' })
    if ($ours.Count) { return "в очереди Windows задание маркировки ($($ours[0].DocumentName))" }
    return ''
}

# Why the marking lane may not take a label now ('' — it may). No driver check here: this runs in the shared poll.
function Get-MarkingHold {
    param([string]$Base, [string]$PrinterName)
    $block = $script:PeelBlocked[$PrinterName]
    if ($block) { return $block.message }
    return (Test-MarkingQueueBusy $Base $PrinterName)
}

# Removed jobs must end as «Отменено», never as «Напечатано», in the spool watch.
function Set-PrintWatchesDeleting {
    param([string]$PrinterName, [int[]]$SpoolIds)
    $root = Get-PrintWatchRoot
    if (-not (Test-Path -LiteralPath $root)) { return }
    foreach ($file in @(Get-ChildItem -LiteralPath $root -Filter '*.json' -File)) {
        $watch = [IO.File]::ReadAllText($file.FullName, [Text.Encoding]::UTF8) | ConvertFrom-Json
        if ([string]$watch.printer -ceq $PrinterName -and $SpoolIds -contains [int]$watch.spool_job_id) {
            $watch.deleting = $true
            Save-PrintReceipt $file.FullName $watch
        }
    }
}

function Remove-ErpMarkingJobs {
    param([string]$PrinterName)
    $jobs = @(Get-PrintJob -PrinterName $PrinterName -ErrorAction Stop | Where-Object {
        $name = [string]$_.DocumentName; $name -like 'ERP marking*' -or $name -eq $script:PeelDocName -or $name -eq $script:CommandDocName })
    if (-not $jobs.Count) { return 0 }
    Set-PrintWatchesDeleting $PrinterName @($jobs | ForEach-Object { [int]$_.ID })
    foreach ($job in $jobs) { Remove-SpoolJob $job }
    return $jobs.Count
}

function Wait-PrinterCommandSent {
    param([string]$PrinterName)
    $deadline = (Get-Date).AddSeconds($script:CommandSendTimeoutSec)
    while ($true) {
        $left = @(Get-PrintJob -PrinterName $PrinterName -ErrorAction Stop | Where-Object {
            [string]$_.DocumentName -eq $script:CommandDocName -and [string]$_.JobStatus -notmatch 'Printed|Complete' })
        if (-not $left.Count) { return }
        if ((Get-Date) -gt $deadline) {
            foreach ($job in $left) { try { Remove-SpoolJob $job } catch {} }
            throw "Godex не принял команду очистки за $($script:CommandSendTimeoutSec) с: проверьте, что принтер включён и на связи"
        }
        Start-Sleep -Milliseconds 250
    }
}

# «Очистить принтер» from ERP: remove this queue's ERP jobs from Windows, then empty the Godex's own buffer.
function Invoke-PrinterCommand {
    param([string]$Base, [string]$AuthToken, $Command, [string]$MarkingPrinterName, [switch]$DryRun)
    $machine = Get-MachineId
    $body = @{ machine_id = $machine; attempt = [string]$Command.attempt; outcome = 'failed'; message = ''; removed_jobs = 0; buffer_cleared = $false }
    try {
        if ([string]$Command.kind -cne 'clear') { throw "Неизвестная команда принтера: $($Command.kind)" }
        if (-not $MarkingPrinterName -or [string]$Command.printer -cne $MarkingPrinterName) {
            throw "Очередь «$($Command.printer)» не настроена для маркировки на этом ПК"
        }
        # A dry run never touches the real Windows queue or the printer.
        if ($DryRun) { throw 'DRY RUN: задания Windows не удалялись, буфер Godex не очищался' }
        $body.removed_jobs = Remove-ErpMarkingJobs $MarkingPrinterName
        # GoDEX EZPL User Manual, «~S,n — analogue press control keys» (p. 34): n = BUFCLR — the printer stops printing
        # immediately, empties its buffer (serial and variable data too) and stays in standby. ~S,CANCEL is only the
        # Cancel key that clears an error state. https://www.manualsdir.com/manuals/736893/godex-ezpl.html?page=34
        Send-RawToPrinter -PrinterName $MarkingPrinterName -Bytes ([Text.Encoding]::ASCII.GetBytes("~S,BUFCLR`r`n")) -DocumentName $script:CommandDocName
        Wait-PrinterCommandSent $MarkingPrinterName
        $body.buffer_cleared = $true; $body.outcome = 'done'
        $body.message = "Удалено заданий ERP из очереди Windows: $($body.removed_jobs); буфер Godex очищен (~S,BUFCLR)"
    } catch { $body.message = $_.Exception.Message }
    Write-Log "Команда принтера $($Command.id) ($($Command.kind)): $($body.outcome) — $($body.message)"
    Invoke-ErpApi -Url "$Base/api/stock/labels/printer-commands/$($Command.id)/result" -Body $body -AuthToken $AuthToken -MachineId $machine | Out-Null
}

function Invoke-ErpApi {
    param([string]$Url, [hashtable]$Body, [string]$AuthToken, [string]$MachineId, [int]$TimeoutSec = 20)
    $json = $Body | ConvertTo-Json -Compress -Depth 5
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    $headers = @{ Authorization = "Bearer $AuthToken" }
    if ($MachineId) { $headers['X-Agent-Machine-Id'] = $MachineId }
    Invoke-RestMethod -Method Post -Uri $Url -Body $bytes `
        -ContentType 'application/json; charset=utf-8' `
        -Headers $headers -TimeoutSec $TimeoutSec
}

# 2.15.2: the HTTP status of a failed ERP call (0 — no answer: network, timeout, or not an HTTP error).
function Get-ErpStatusCode {
    param($Exception)
    try { if ($Exception -and $Exception.Response) { return [int]$Exception.Response.StatusCode } } catch {}
    return 0
}

function Send-JobResult {
    param([string]$Base, [string]$AuthToken, [string]$JobId, [bool]$Ok, [string]$ErrorText)
    $body = @{ ok = $Ok; error = $ErrorText }
    Invoke-ErpApi -Url "$Base/api/stock/labels/agent/jobs/$JobId/result" -Body $body -AuthToken $AuthToken | Out-Null
}

# Один опрос. Возвращает 'idle' (заданий нет) или 'done' (задание обработано).
# Сетевые ошибки claim/result пробрасываются наверх — их обрабатывает цикл.
function Invoke-PollOnce {
    param([string]$Base, [string]$AuthToken, [string]$PrinterName, [switch]$DryRun)
    $claim = Invoke-ErpApi -Url "$Base/api/stock/labels/agent/claim" `
        -Body @{ printer = $PrinterName; host = $env:COMPUTERNAME } -AuthToken $AuthToken
    $job = $claim.job
    if (-not $job) { return 'idle' }
    Invoke-TsplJob $Base $AuthToken $PrinterName $job -DryRun:$DryRun
    return 'done'
}

function Invoke-TsplJob {
    param([string]$Base, [string]$AuthToken, [string]$PrinterName, $Job, [switch]$DryRun)
    $id = [string]$job.id
    $ok = $false; $err = ''
    try {
        if (-not $PrinterName -or ($job.printer -and $job.printer -cne $PrinterName) -or ($job.format -and $job.format -ne 'tspl')) {
            throw 'Неверная очередь или формат TSPL'
        }
        $bytes = [Convert]::FromBase64String([string]$job.tspl_b64)
        if ($DryRun) {
            Write-Log "DRY RUN: задание $id, копий $($job.copies), $($bytes.Length) байт, принтер '$PrinterName' - печать пропущена"
            $err = 'dry run'
        } else {
            Send-RawToPrinter -PrinterName $PrinterName -Bytes $bytes
            $ok = $true
            Write-Log "Напечатано: задание $id, копий $($job.copies), $($bytes.Length) байт"
        }
    } catch {
        $err = $_.Exception.Message
        Write-Log "Ошибка печати задания ${id}: $err"
    }
    Send-JobResult -Base $Base -AuthToken $AuthToken -JobId $id -Ok $ok -ErrorText $err
}

# ---------------------------------------------------------------- Реестр агентов (сканер с любого ПК)

# Постоянный номер ПК: MachineGuid Windows (не меняется при смене сети, имени, пользователя).
# ПК-клоны одного образа (два SK-20250818JOKI у станков, 18.11.2026) имеют одинаковый MachineGuid — для них установщик
# с -NewMachineId кладёт свой GUID в machine-id.txt рядом с config.json, и он важнее MachineGuid.
function Get-MachineId {
    try {
        $override = Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'machine-id.txt'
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

# Виртуальные адаптеры (Hyper-V/WSL/Docker, VPN-туннели вроде happ-xray с «шлюзом» 0.0.0.0) не дают адрес ПК в сети цеха.
$script:VirtualAdapter = 'Hyper-V|vEthernet|WSL|Docker|VirtualBox|VMware|TAP-|Wintun|WireGuard|OpenVPN|xray|Happ|Loopback'

# Лучший адрес из кандидатов @{ Ip; Gateway; Virtual }: адаптер с настоящим шлюзом 192.168.x → 10.x → 172.16–31.x → иной;
# затем Tailscale 100.64/10; затем адаптер без шлюза. Виртуальные, 127.x, 169.254.x отбрасываются. Нет кандидатов — ''.
function Select-LanIp {
    param($Candidates)
    $best = ''; $bestRank = [int]::MaxValue
    foreach ($item in @($Candidates)) {
        $text = [string]$item.Ip; $ip = $null
        if (-not [Net.IPAddress]::TryParse($text, [ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork') { continue }
        $b = $ip.GetAddressBytes()
        if ($b[0] -eq 127 -or $b[0] -eq 0 -or ($b[0] -eq 169 -and $b[1] -eq 254)) { continue }
        if ($b[0] -eq 100 -and $b[1] -ge 64 -and $b[1] -le 127) { $rank = 5 }
        elseif ($item.Virtual) { continue }
        else {
            $rank = if ($b[0] -eq 192 -and $b[1] -eq 168) { 0 } elseif ($b[0] -eq 10) { 1 }
                elseif ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) { 2 } else { 3 }
            if (-not $item.Gateway) { $rank += 10 }
        }
        if ($rank -lt $bestRank) { $best = $text; $bestRank = $rank }
    }
    return $best
}

# Адрес ПК в локальной сети (Select-LanIp); запасной путь - DNS-имя ПК.
function Get-LanIp {
    try {
        $found = @(Get-NetIPConfiguration -ErrorAction Stop | Where-Object { $_.NetAdapter.Status -eq 'Up' } | ForEach-Object {
            $config = $_
            $gateway = @($config.IPv4DefaultGateway | Where-Object { $_.NextHop -and [string]$_.NextHop -ne '0.0.0.0' }).Count -gt 0
            $virtual = "$($config.InterfaceAlias) $($config.InterfaceDescription)" -match $script:VirtualAdapter
            foreach ($address in @($config.IPv4Address)) {
                if ($address) { @{ Ip = [string]$address.IPAddress; Gateway = $gateway; Virtual = $virtual } }
            }
        })
        $pick = Select-LanIp $found
        if ($pick) { return $pick }
    } catch {}
    try {
        $names = @([Net.Dns]::GetHostAddresses($env:COMPUTERNAME) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } |
            ForEach-Object { @{ Ip = $_.IPAddressToString; Gateway = $true; Virtual = $false } })
        $pick = Select-LanIp $names
        if ($pick) { return $pick }
    } catch {}
    return ''
}

# WIA-сканеры, которые Windows видит сейчас (тип 1). Нет сканеров - пустой список. Вынесено в функцию для тестов.
function Get-WiaScanners {
    $found = @()
    try {
        $dm = New-Object -ComObject WIA.DeviceManager
        foreach ($di in $dm.DeviceInfos) {
            if ($di.Type -ne 1) { continue }
            $name = ''
            try { $name = [string]$di.Properties.Item('Name').Value } catch {}
            if (-not $name) { $name = 'Сканер' }
            $found += @{ id = [string]$di.DeviceID; name = $name }
        }
    } catch {}
    return $found
}

# Сканеры агента: все WIA-устройства и настроенный адрес eSCL. Выбор в задании задаёт способ сканирования.
function Get-AgentScanners {
    param([string]$ScannerAddress)
    Get-WiaScanners
    if ($ScannerAddress) { @{ id = $ScannerAddress; name = "Сканер по сети $ScannerAddress (eSCL)" } }
}

# ProgID lookup never activates S2VNA. These boundaries are mocked in the tests.
function Test-VnaRegistered { return $null -ne [Type]::GetTypeFromProgID('S2VNA.Application') }
function Get-VnaApplication {
    param([switch]$RunningOnly)
    # S2VNA does not publish itself in ROT. Its COM class attaches to the existing application.
    # Check here as well as in the capability probe: heartbeat must not activate a stopped program.
    if ($RunningOnly -and -not (Get-Process -Name S2VNA -ErrorAction SilentlyContinue)) {
        throw 'S2VNA не запущена'
    }
    return New-Object -ComObject 'S2VNA.Application'
}
function Release-VnaApplication {
    param($Application)
    if ($null -ne $Application -and [Runtime.InteropServices.Marshal]::IsComObject($Application)) {
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($Application)
    }
}
function Get-CachedVnaName {
    $path = Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'vna-idn.txt'
    try {
        if (Test-Path -LiteralPath $path) {
            $name = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8).Trim()
            if ($name -and $name.Length -le 500 -and $name -notmatch '[\r\n]') { return $name }
        }
    } catch {
        Write-Log "ВАЦ: не удалось прочитать сохранённое имя прибора: $($_.Exception.Message)"
    }
    return 'S2VNA'
}
function Save-VnaName {
    param([string]$Name)
    try {
        $dir = Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))
        [void][IO.Directory]::CreateDirectory($dir)
        [IO.File]::WriteAllText((Join-Path $dir 'vna-idn.txt'), $Name, [Text.Encoding]::UTF8)
    } catch {
        # A local state error must not discard a valid captured trace.
        Write-Log "ВАЦ: не удалось сохранить имя прибора: $($_.Exception.Message)"
    }
}
function Get-VnaCapability {
    if (-not (Test-VnaRegistered)) { return $null }
    $name = Get-CachedVnaName
    # Heartbeat attaches only while S2VNA is running; it never intentionally starts the application.
    if (-not (Get-Process -Name S2VNA -ErrorAction SilentlyContinue)) {
        return @{ name = $name; ready = $false; reason = 's2vna_not_running' }
    }
    try {
        $devices = @(Get-PnpDevice -PresentOnly -ErrorAction Stop | Where-Object {
            $_.InstanceId -match '^USB\\VID_2226&' -and $_.Status -eq 'OK'
        })
    } catch {
        Write-Log "ВАЦ: не удалось проверить подключение USB: $($_.Exception.Message)"
        return @{ name = $name; ready = $false; reason = 'probe_failed' }
    }
    if (-not $devices.Count) { return @{ name = $name; ready = $false; reason = 'device_not_connected' } }
    $now = Get-Date
    if ($now -ge $script:VnaIdnNextProbe) {
        # Throttle failed attaches too; COM must not be probed every 2 minutes.
        $script:VnaIdnNextProbe = $now.AddMinutes(10)
        $application = $null
        try {
            $application = Get-VnaApplication -RunningOnly
            $idn = ([string]$application.Name).Trim()
            if ($idn.Length -le 500 -and $idn -notmatch '[\r\n]' -and $idn -match '^[^,]+,[^,]+,\s*[^,\s][^,]*,[^,]+$') {
                Save-VnaName -Name $idn
                $name = $idn
            }
        } catch {
            Write-Log "ВАЦ: имя работающего прибора пока не прочитано, используется сохранённое: $($_.Exception.Message)"
        } finally { Release-VnaApplication $application }
    }
    return @{ name = $name; ready = $true; reason = '' }
}

function Test-ArinstInstalled {
    if (-not $env:APPDATA) { return $false }
    return @(Get-ChildItem -Path (Join-Path $env:APPDATA 'ArinstVL*\ArinstVL.exe') -File -ErrorAction SilentlyContinue).Count -gt 0
}

function Get-ArinstFolders {
    $cfg = Read-AgentConfig -Path $ConfigPath
    if ($null -ne $cfg.arinstFolders) { return $cfg.arinstFolders }
    $profilePath = [Environment]::GetFolderPath('UserProfile')
    if (-not $profilePath) { $profilePath = $env:USERPROFILE }
    if (-not $profilePath) { throw 'Не удалось определить папки пользователя — задайте arinstFolders в настройках агента' }
    $documents = [Environment]::GetFolderPath('MyDocuments')
    $desktop = [Environment]::GetFolderPath('Desktop')
    if (-not $documents) { $documents = Join-Path $profilePath 'Documents' }
    if (-not $desktop) { $desktop = Join-Path $profilePath 'Desktop' }
    return @($documents, $desktop, (Join-Path $profilePath 'Downloads'))
}

# Touchstone-файлы Arinst, сохранённые за последние 15 минут (папки arinstFolders и один уровень вложенности).
function Find-ArinstTraces {
    $now = [DateTime]::UtcNow
    return @(foreach ($folder in (Get-ArinstFolders)) {
        if (-not $folder -or -not (Test-Path -LiteralPath $folder -PathType Container)) { continue }
        # One child level only. Do not follow junctions into unrelated trees.
        $dirs = @($folder) + @(Get-ChildItem -LiteralPath $folder -Directory -ErrorAction Stop |
            Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } |
            ForEach-Object { $_.FullName })
        foreach ($dir in $dirs) {
            Get-ChildItem -LiteralPath $dir -File -ErrorAction Stop | Where-Object {
                $_.Extension -in @('.s1p', '.s2p') -and
                -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
                $_.LastWriteTimeUtc -ge $now.AddMinutes(-15) -and $_.LastWriteTimeUtc -le $now
            }
        }
    })
}

# Arinst на этом ПК есть на деле, а не только установлен: Arinst Virtual Lab запущена (без прибора она не меряет) или
# за 15 минут сохранена трасса, которую можно снять. Одна установленная программа прибор не означает (владелец 18.11:
# ПК владельца с Arinst VL без прибора показывался в «Станках» вторым Arinst).
function Test-ArinstPresent {
    if (-not (Test-ArinstInstalled)) { return $false }
    if (Get-Process -Name 'ArinstVL' -ErrorAction SilentlyContinue) { return $true }
    try { return @(Find-ArinstTraces).Count -gt 0 } catch { return $false }
}

# ArinstVL native binary protocol 3. Kept in the one-script release package; no external module is loaded.
function Get-ArinstUsbCandidates {
    return @(Get-CimInstance -ClassName Win32_PnPEntity -Filter "PNPClass = 'Ports'" -OperationTimeoutSec 5 |
        Where-Object { $_.PNPDeviceID -match '^USB\\VID_0483&PID_5740(?:[&\\]|$)' -and
            $_.Name -match '\(COM[1-9][0-9]{0,4}\)' -and $_.ConfigManagerErrorCode -eq 0 } |
        ForEach-Object { @{ usb_path = [string]$_.PNPDeviceID; port = [regex]::Match($_.Name, '\((COM[1-9][0-9]{0,4})\)').Groups[1].Value } })
}
function Assert-ArinstSerial {
    param([string]$Serial)
    if ($Serial -cnotmatch '^arinst:((?:0|[1-9][0-9]{0,9})-(?:0|[1-9][0-9]{0,9})-(?:0|[1-9][0-9]{0,9}))$') {
        throw 'Arinst: нужен подтверждённый аппаратный UID прибора'
    }
    foreach ($word in $Matches[1].Split('-')) {
        if ([decimal]$word -gt [uint32]::MaxValue) { throw 'Arinst: аппаратный UID вне допустимых границ' }
    }
}
function Get-ArinstObservationPath {
    param([string]$Serial)
    Assert-ArinstSerial $Serial
    return Join-Path (Get-VnaControlRoot) ('arinst-' + $Serial.Substring(7) + '.json')
}
function Get-VnaQuarantinePath {
    param($Command)
    if ($Command.source -ceq 'arinst') {
        Assert-ArinstSerial $Command.instrument_serial
        return Join-Path (Get-VnaControlRoot) ('arinst-quarantine-' + $Command.instrument_serial.Substring(7) + '.json')
    }
    return Join-Path (Get-VnaControlRoot) 'quarantine.json'
}
function Get-ArinstDeviceConfig {
    param([string]$Serial)
    Assert-ArinstSerial $Serial
    $entries = @((Read-AgentConfig $ConfigPath).arinstDevices | Where-Object { $_.serial -ceq $Serial })
    if ($entries.Count -ne 1 -or $entries[0].usb_path -notmatch '^USB\\VID_0483&PID_5740(?:[&\\]|$)') {
        throw 'Arinst: подтвердите аппаратный UID и USB-путь прибора в настройках агента'
    }
    return $entries[0]
}
function New-ArinstSerialPort {
    param([string]$Port)
    $serial = New-Object IO.Ports.SerialPort($Port, 115200, [IO.Ports.Parity]::None, 8, [IO.Ports.StopBits]::One)
    $serial.Handshake = [IO.Ports.Handshake]::None
    $serial.DtrEnable = $false; $serial.RtsEnable = $false
    $serial.ReadTimeout = 50; $serial.WriteTimeout = 1000
    return $serial
}
function Wait-ArinstSilence {
    param($Port, [int]$SilenceMs = 300, [int]$DeadlineMs = 3000)
    # ArinstVL can leave a binary sweep streaming after it exits. Drain bytes, never decode them as IDN.
    $timer = [Diagnostics.Stopwatch]::StartNew(); $quiet = [Diagnostics.Stopwatch]::StartNew()
    $discarded = New-Object 'System.Collections.Generic.List[byte]'
    while ($timer.ElapsedMilliseconds -lt $DeadlineMs) {
        if ($Port.BytesToRead -gt 0) {
            $buffer = New-Object byte[] ([Math]::Min(4096, $Port.BytesToRead))
            $count = $Port.Read($buffer, 0, $buffer.Length)
            if ($count -le 0) { throw 'Arinst: поток COM закрыт при очистке входных данных' }
            for ($i = 0; $i -lt $count; $i++) { $discarded.Add($buffer[$i]) }
            if ($discarded.Count -gt 1MB) { throw 'Arinst: непрерывный поток данных; подключение остановлено' }
            $quiet.Restart()
        } elseif ($quiet.ElapsedMilliseconds -ge $SilenceMs) {
            return @{ discarded_bytes = $discarded.Count; discarded_base64 = [Convert]::ToBase64String($discarded.ToArray()) }
        } else { Start-Sleep -Milliseconds 10 }
    }
    throw 'Arinst: прибор продолжает передавать данные; дождитесь завершения обмена'
}
function Write-ArinstCheckpoint {
    param($Connection)
    if (-not $Connection.evidence_path) { return }
    $evidence = @{ serial = $Connection.expected_serial; parser_status = 'incomplete'
        drain = $Connection.drain; wire = @($Connection.wire.ToArray()) }
    Write-VnaJson $Connection.evidence_path @{ evidence = $evidence; sha256 = (Get-VnaDigest (ConvertTo-VnaCanonical $evidence)) }
}
function Add-ArinstCheckpointReference {
    param($Entry, $Command)
    if ($Command.source -cne 'arinst') { return }
    $path = Join-Path (Get-VnaControlRoot) ('arinst-wire-' + ([guid]::Parse($Command.command_id)).ToString() + '.json')
    $checkpoint = Read-VnaJson $path
    if ($checkpoint) {
        $Entry | Add-Member -NotePropertyName evidence_checkpoint -NotePropertyValue @{
            file = [IO.Path]::GetFileName($path); sha256 = $checkpoint.sha256; parser_status = 'incomplete' } -Force
    }
}
function Get-ArinstHeaderChecksum {
    param([int]$Command, [int]$Sequence, [int]$Device, [int]$Argument, [int]$Length)
    [long]$sum = [long]$Command + $Sequence + $Device + $Argument + $Length
    return [uint16](65535 - ((($sum -shr 16) + ($sum -band 65535)) -band 65535))
}
function Get-ArinstCrc32 {
    param([byte[]]$Bytes, [int]$Offset = 0, [int]$Count = -1)
    if ($Count -lt 0) { $Count = $Bytes.Length - $Offset }
    if (-not $script:ArinstCrcTable) {
        $script:ArinstCrcTable = New-Object 'uint32[]' 256
        for ($i = 0; $i -lt 256; $i++) {
            [long]$word = $i
            for ($bit = 0; $bit -lt 8; $bit++) {
                if ($word -band 1) { $word = ($word -shr 1) -bxor 3988292384 } else { $word = $word -shr 1 }
            }
            $script:ArinstCrcTable[$i] = [uint32]$word
        }
    }
    [long]$crc = 4294967295
    for ($i = $Offset; $i -lt $Offset + $Count; $i++) {
        $crc = ($crc -shr 8) -bxor [long]$script:ArinstCrcTable[($crc -bxor $Bytes[$i]) -band 255]
    }
    return [uint32]($crc -bxor 4294967295)
}
function New-ArinstFrame {
    param([int]$Command, [byte[]]$Payload = @(), [int]$Sequence = 0, [int]$Device = 0, [int]$Argument = 0)
    # The only transmit builder has no bypass for flash, bootloader or debug commands.
    if ($Command -notin @(0xD008,0xD001,0xD002,0xD003,0xDA00,0xFCA0,0xFCA1)) {
        throw 'Arinst: команда отсутствует в разрешённом протоколе'
    }
    foreach ($word in @($Sequence,$Device,$Argument)) {
        if ($word -lt 0 -or $word -gt 65535) { throw 'Arinst: поле заголовка вне допустимых границ' }
    }
    if ($Payload.Length -gt 65535) { throw 'Arinst: пакет превышает допустимый размер' }
    $frame = New-Object byte[] (17 + $Payload.Length); $frame[0] = 170
    $words = @($Command,$Sequence,$Device,$Argument,$Payload.Length,
        (Get-ArinstHeaderChecksum $Command $Sequence $Device $Argument $Payload.Length))
    for ($i = 0; $i -lt 6; $i++) { [BitConverter]::GetBytes([uint16]$words[$i]).CopyTo($frame, 1 + 2 * $i) }
    $Payload.CopyTo($frame, 13)
    [BitConverter]::GetBytes((Get-ArinstCrc32 $frame 1 (12 + $Payload.Length))).CopyTo($frame, 13 + $Payload.Length)
    return ,$frame
}
function ConvertFrom-ArinstFrames {
    param([byte[]]$Buffer)
    $frames = New-Object 'System.Collections.Generic.List[object]'
    $offset = 0; $badHeader = 0; $badCrc = 0
    while ($offset -lt $Buffer.Length) {
        if ($Buffer[$offset] -ne 170) { $offset++; continue }
        if ($Buffer.Length - $offset -lt 13) { break }
        $words = @(for ($i = 0; $i -lt 6; $i++) { [int][BitConverter]::ToUInt16($Buffer, $offset + 1 + 2 * $i) })
        [long]$sum = 0; foreach ($word in $words) { $sum += $word }
        if (((($sum -shr 16) + ($sum -band 65535)) -band 65535) -ne 65535) {
            $badHeader++; $offset++; continue
        }
        $length = $words[4]; $end = $offset + 17 + $length
        if ($end -gt $Buffer.Length) { break }
        if ([BitConverter]::ToUInt32($Buffer, $offset + 13 + $length) -ne (Get-ArinstCrc32 $Buffer ($offset + 1) (12 + $length))) {
            $badCrc++; $offset++; continue
        }
        $payload = New-Object byte[] $length
        if ($length) { [Array]::Copy($Buffer, $offset + 13, $payload, 0, $length) }
        $frames.Add(@{ command = $words[0]; sequence = $words[1]; device = $words[2]; argument = $words[3]; payload = $payload })
        $offset = $end
    }
    $rest = New-Object byte[] ($Buffer.Length - $offset)
    if ($rest.Length) { [Array]::Copy($Buffer, $offset, $rest, 0, $rest.Length) }
    return @{ frames = @($frames.ToArray()); rest = $rest; rejected_headers = $badHeader; rejected_crc = $badCrc }
}
function Invoke-ArinstWire {
    param($Connection, [int]$Command, [byte[]]$Payload = @(), [int]$Argument = 0, [int]$TimeoutMs = 15000)
    if ($Connection.failed -or $Connection.timer.ElapsedMilliseconds -gt 90000) { throw 'Arinst: обмен прерван; повтор команды запрещён' }
    $port = $Connection.port
    if ($port.BytesToRead -gt 0) { $Connection.failed = $true; throw 'Arinst: неожиданные байты перед командой; обмен остановлен' }
    $sequence = [int]$Connection.sequence
    $tx = New-ArinstFrame $Command $Payload $sequence $Connection.device $Argument
    $Connection.sequence = ($sequence + 2) -band 65535
    $record = @{ tx_base64 = [Convert]::ToBase64String($tx); rx_base64 = ''; complete = $false }
    $Connection.wire.Add($record)
    $bytes = New-Object 'System.Collections.Generic.List[byte]'; [byte[]]$pending = @()
    try {
        # Flush the attempted frame before entering native write. Unknown outcomes are never replayed.
        Write-ArinstCheckpoint $Connection
        if ($Command -eq 0xDA00) { $Connection.scan_attempted = $true }
        $port.Write($tx, 0, $tx.Length)
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while ($timer.ElapsedMilliseconds -lt $TimeoutMs -and $Connection.timer.ElapsedMilliseconds -lt 90000) {
            $buffer = New-Object byte[] ([Math]::Max(1, [Math]::Min(4096, $port.BytesToRead)))
            try { $count = $port.Read($buffer, 0, $buffer.Length) } catch {
                $cause = $_.Exception
                while ($cause.InnerException) { $cause = $cause.InnerException }
                if ($cause -is [TimeoutException]) { continue }
                throw
            }
            if ($count -le 0) { throw 'Arinst: поток COM закрыт' }
            for ($i = 0; $i -lt $count; $i++) { $bytes.Add($buffer[$i]) }
            $record.rx_base64 = [Convert]::ToBase64String($bytes.ToArray())
            Write-ArinstCheckpoint $Connection
            if ($bytes.Count -gt 1MB) { throw 'Arinst: ответ превышает допустимый размер' }
            $pending = [byte[]]($pending + $buffer[0..($count - 1)])
            $parsed = ConvertFrom-ArinstFrames $pending; $pending = $parsed.rest
            if ($parsed.frames.Count) {
                if ($parsed.frames.Count -ne 1 -or $pending.Length) { throw 'Arinst: лишние данные после ответа' }
                $reply = $parsed.frames[0]
                if ($reply.command -ne $Command -or $reply.sequence -ne (($sequence + 1) -band 65535)) {
                    throw 'Arinst: команда или номер ответа не совпали с запросом'
                }
                if ($reply.device -ne 0x17) { throw 'Arinst: ответ не от VNA-DL в рабочем режиме' }
                $record.complete = $true
                return $reply
            }
        }
        throw 'Arinst: время ожидания ответа истекло; результат операции неизвестен'
    } catch { $Connection.failed = $true; throw }
    finally {
        $record.rx_base64 = [Convert]::ToBase64String($bytes.ToArray())
        Write-ArinstCheckpoint $Connection
    }
}
function ConvertFrom-ArinstIdentityWords {
    param([byte[]]$Payload, [string]$Separator = '-')
    if ($Payload.Length -ne 12) { throw 'Arinst: неверная длина ответа идентификации' }
    return ((0,4,8 | ForEach-Object { [BitConverter]::ToUInt32($Payload, $_).ToString([Globalization.CultureInfo]::InvariantCulture) }) -join $Separator)
}
function ConvertFrom-ArinstOptions {
    param([byte[]]$Payload)
    if (-not $Payload.Length -or @($Payload | Where-Object { $_ -lt 32 -or $_ -gt 126 }).Count) { throw 'Arinst: неверный ответ о возможностях прибора' }
    $text = [Text.Encoding]::ASCII.GetString($Payload); $fields = @{}
    foreach ($part in $text.Split(';')) {
        $pair = $part.Split('=')
        if ($pair.Count -ne 2 -or -not $pair[0] -or $fields.ContainsKey($pair[0])) { throw 'Arinst: неверный список возможностей прибора' }
        $fields[$pair[0]] = $pair[1]
    }
    if (-not $fields.ContainsKey('SR') -or -not $fields.ContainsKey('BW')) { throw 'Arinst: прибор не сообщил диапазон или полосу ПЧ' }
    $range = @($fields.SR.Split(',') | ForEach-Object {
        if ($_ -cnotmatch '^[0-9]+$') { throw 'Arinst: неверный диапазон прибора' }
        [long]::Parse($_, [Globalization.CultureInfo]::InvariantCulture)
    })
    if ($range.Count -ne 2 -or $range[0] -lt 1 -or $range[1] -le $range[0]) { throw 'Arinst: неверный диапазон прибора' }
    $bandwidths = @($fields.BW.Split(',') | ForEach-Object {
        if ($_ -cnotmatch '^[0-9]+(?:\.[0-9]+)?$') { throw 'Arinst: неверная полоса ПЧ прибора' }
        $hz = [decimal]::Parse($_, [Globalization.CultureInfo]::InvariantCulture) * 1000
        if ($hz -lt 1 -or $hz -gt [int]::MaxValue -or $hz -ne [decimal]::Floor($hz)) { throw 'Arinst: неверная полоса ПЧ прибора' }
        [int]$hz
    })
    if ($bandwidths.Count -gt 256 -or @($bandwidths | Select-Object -Unique).Count -ne $bandwidths.Count) { throw 'Arinst: неверный список полос ПЧ' }
    $slice = 255
    if ($fields.ContainsKey('MAX_SLICE_POINTS')) {
        if ($fields.MAX_SLICE_POINTS -cnotmatch '^[0-9]+$' -or [decimal]$fields.MAX_SLICE_POINTS -lt 1) { throw 'Arinst: неверный размер пакета точек' }
        $slice = [int][Math]::Min([decimal]255, [decimal]$fields.MAX_SLICE_POINTS)
    }
    return @{ raw = $text; scan_range_hz = $range; bandwidths_hz = $bandwidths; max_slice_points = $slice }
}
function Open-ArinstConnection {
    param([string]$Serial, [string]$EvidencePath)
    $config = Get-ArinstDeviceConfig $Serial
    $oldPath = Get-ArinstObservationPath $Serial
    if ([IO.File]::Exists($oldPath)) { Remove-Item -LiteralPath $oldPath -Force }
    if (@(Get-Process | Where-Object { $_.ProcessName -match '(?i)arinst' }).Count) {
        throw "Закройте ArinstVL на $env:COMPUTERNAME, затем нажмите «Подключить через ERP»"
    }
    $candidates = @(Get-ArinstUsbCandidates | Where-Object { $_.usb_path -ieq $config.usb_path })
    if ($candidates.Count -ne 1) { throw 'Arinst: подтверждённый USB-прибор не найден; проверьте подключение' }
    $port = New-ArinstSerialPort $candidates[0].port
    if (-not $EvidencePath) { $EvidencePath = Join-Path (Get-VnaControlRoot) ('arinst-identify-' + $Serial.Substring(7) + '.json') }
    $connection = @{ port = $port; timer = [Diagnostics.Stopwatch]::StartNew(); failed = $false; scan_attempted = $false
        sequence = 0; device = 0; wire = (New-Object 'System.Collections.Generic.List[object]'); drain = $null
        usb_path = $config.usb_path; expected_serial = $Serial; evidence_path = $EvidencePath }
    try {
        Write-ArinstCheckpoint $connection
        try { $port.Open() } catch { throw 'Порт занят другим приложением или недоступен — проверьте подключение и права пользователя' }
        $connection.drain = Wait-ArinstSilence $port
        Write-ArinstCheckpoint $connection
        $id = Invoke-ArinstWire $connection 0xD008
        $uid = ConvertFrom-ArinstIdentityWords $id.payload
        if (('arinst:' + $uid) -cne $Serial) { throw 'Arinst: аппаратный UID не совпадает с выбранным СИ; обмен остановлен' }
        $type = Invoke-ArinstWire $connection 0xD001
        $connection.device = $type.device
        $version = Invoke-ArinstWire $connection 0xD002
        $firmware = ConvertFrom-ArinstIdentityWords $version.payload '.'
        $options = Invoke-ArinstWire $connection 0xD003
        $connection.options = ConvertFrom-ArinstOptions $options.payload
        $connection.identity = @{ serial = $Serial; hardware_uid = $uid; firmware = $firmware; model = 'VNA-DL' }
        $connection.license = @{ license_state = 'not_required'; message = 'Связь: протокол ArinstVL' }
        $connection.observed_at = [DateTime]::UtcNow.ToString('o')
        Save-ArinstObservation $connection
        return $connection
    } catch { $port.Dispose(); throw }
}
function Save-ArinstObservation {
    param($Connection)
    $identity = $Connection.identity
    Write-VnaJson (Get-ArinstObservationPath $identity.serial) @{
        source = 'arinst'; serial = $identity.serial; hardware_uid = $identity.hardware_uid; firmware = $identity.firmware
        model = $identity.model; observed_at = $Connection.observed_at; usb_path = $Connection.usb_path
        license_state = 'not_required'; options = $Connection.options
    }
}
function Get-ArinstControlInventory {
    param($Candidates)
    $result = @()
    foreach ($config in @((Read-AgentConfig $ConfigPath).arinstDevices)) {
        try {
            $observation = Read-VnaJson (Get-ArinstObservationPath $config.serial)
            if (-not $observation -or $observation.usb_path -ine $config.usb_path -or
                $observation.license_state -cne 'not_required' -or
                @($Candidates | Where-Object { $_.usb_path -ieq $config.usb_path }).Count -ne 1) { continue }
            $age = ([DateTime]::UtcNow - [DateTime]::Parse($observation.observed_at).ToUniversalTime()).TotalSeconds
            if ($age -lt -5 -or $age -gt 180) { continue }
            $busy = @(Get-Process -Name ArinstVL -ErrorAction SilentlyContinue).Count -gt 0
            $result += @{ source = 'arinst'; serial = $observation.serial; version = 3; methods = @()
                ops = @('connect','read_profile','apply_profile','measure_standard','capture','close')
                model = 'VNA-DL'; firmware = $observation.firmware; hardware_uid = $observation.hardware_uid
                identity_verified = $true; license_state = 'not_required'
                control_ready = (-not $busy); reason = $(if ($busy) { 'Закройте ArinstVL, затем подключите прибор через ERP' } else { '' })
                observed_at = $observation.observed_at }
        } catch { Write-Log ('Arinst: ошибка сохранённой идентификации: ' + $_.Exception.Message) }
    }
    return $result
}
function Assert-ArinstProfile {
    param($Profile, $Options = $null)
    if ($null -eq $Profile) { throw 'Arinst: профиль не задан' }
    $names = if ($Profile -is [Collections.IDictionary]) { @($Profile.Keys) } else { @($Profile.PSObject.Properties.Name) }
    if ($names.Count -ne 4 -or @($names | Where-Object { $_ -cnotin @('start_hz','stop_hz','points','if_bandwidth_hz') }).Count) {
        throw 'Arinst: профиль содержит неподдерживаемые настройки'
    }
    foreach ($field in @('start_hz','stop_hz')) {
        $value = $Profile.$field
        if ($null -eq $value -or $value -is [bool] -or $value -isnot [ValueType] -or
            [double]::IsNaN([double]$value) -or [double]::IsInfinity([double]$value) -or
            [double]$value -lt 1000000 -or [double]$value -gt 9000000000 -or [double]$value -ne [Math]::Floor([double]$value)) {
            throw 'Arinst: частота должна быть целым числом в диапазоне 1–9000 МГц'
        }
    }
    $points = ConvertTo-VnaInteger $Profile.points 2 1000 'точки Arinst'
    [void](ConvertTo-VnaInteger $Profile.if_bandwidth_hz 1 ([int]::MaxValue) 'полоса ПЧ Arinst')
    if ($Profile.stop_hz - $Profile.start_hz -lt $points - 1) { throw 'Arinst: диапазон слишком узок для возрастающей сетки' }
    if ($Options -and ($Profile.start_hz -lt $Options.scan_range_hz[0] -or $Profile.stop_hz -gt $Options.scan_range_hz[1] -or
        $Profile.if_bandwidth_hz -notin $Options.bandwidths_hz)) { throw 'Arinst: профиль не соответствует возможностям прибора' }
}
function Get-ArinstProfilePath {
    param($Command)
    return Join-Path (Get-VnaControlRoot) ('arinst-profile-' + ([guid]::Parse($Command.session_id)).ToString() + '.json')
}
function Read-ArinstProfile {
    param($Command, $Options)
    $saved = Read-VnaJson (Get-ArinstProfilePath $Command)
    if (-not $saved) { return $null }
    if ($saved.serial -cne $Command.instrument_serial -or $saved.session_id -cne $Command.session_id) { throw 'Arinst: профиль принадлежит другой сессии или прибору' }
    Assert-ArinstProfile $saved.profile $Options
    return $saved.profile
}
function Get-ArinstFrequencyGrid {
    param($Profile)
    Assert-ArinstProfile $Profile
    # Decimal arithmetic preserves integer floor for non-divisible spans and both endpoints.
    $grid = New-Object 'long[]' ([int]$Profile.points)
    for ($i = 0; $i -lt $grid.Length; $i++) {
        $grid[$i] = [long]$Profile.start_hz + [long][decimal]::Floor(([decimal]$i * ([decimal]$Profile.stop_hz - [decimal]$Profile.start_hz)) / ($grid.Length - 1))
    }
    return ,$grid
}
function New-ArinstScanPayload {
    param([long[]]$Frequencies, [int]$BandwidthIndex)
    if ($Frequencies.Count -lt 1 -or $Frequencies.Count -gt 255 -or $BandwidthIndex -lt 0 -or $BandwidthIndex -gt 255) { throw 'Arinst: неверный пакет точек' }
    $payload = New-Object byte[] (2 + 8 * $Frequencies.Count)
    $payload[0] = [byte]$BandwidthIndex; $payload[1] = [byte]$Frequencies.Count
    for ($i = 0; $i -lt $Frequencies.Count; $i++) {
        if ($Frequencies[$i] -lt 1) { throw 'Arinst: частота должна быть положительной' }
        [BitConverter]::GetBytes([uint64]$Frequencies[$i]).CopyTo($payload, 2 + 8 * $i)
    }
    return ,$payload
}
function ConvertFrom-ArinstScan {
    param([byte[]]$Payload, [int]$Points, [int]$Channel = 0)
    if ($Points -lt 1 -or $Points -gt 255 -or $Channel -notin @(0,1,2) -or $Payload.Length -lt 8) { throw 'Arinst: неверный ответ измерения' }
    $n = [BitConverter]::ToSingle($Payload, 0); $aux = [BitConverter]::ToSingle($Payload, 4)
    $stride = if ($Channel -eq 0) { 16 } else { 8 }; $expected = 8 + $Points * $stride
    # Both real ch0 captures contain a final undocumented pair. Preserve it, never count it as a measured point.
    $allowedLengths = @($expected)
    if ($Channel -eq 0) { $allowedLengths += $expected + 8 }
    if ($n -ne $Points -or $Payload.Length -notin $allowedLengths) { throw 'Arinst: число комплексных значений не совпадает с запросом' }
    $channels = @(if ($Channel -eq 0) { 'S11'; 'S21' } elseif ($Channel -eq 1) { 'S11' } else { 'S21' })
    $data = @{}; foreach ($name in $channels) { $data[$name] = New-Object 'System.Collections.Generic.List[object]' }
    for ($i = 0; $i -lt $Points; $i++) {
        for ($c = 0; $c -lt $channels.Count; $c++) {
            $re = [double][BitConverter]::ToSingle($Payload, 8 + $stride * $i + $c * 8)
            $im = [double][BitConverter]::ToSingle($Payload, 12 + $stride * $i + $c * 8)
            if ([double]::IsNaN($re) -or [double]::IsInfinity($re) -or [double]::IsNaN($im) -or [double]::IsInfinity($im)) { throw 'Arinst: ответ содержит недопустимое число' }
            $data[$channels[$c]].Add(@($re,$im))
        }
    }
    if ([single]::IsNaN($aux) -or [single]::IsInfinity($aux)) { throw 'Arinst: ответ содержит недопустимое вспомогательное число' }
    foreach ($name in $channels) { $data[$name] = @($data[$name].ToArray()) }
    $trailer = if ($Payload.Length -gt $expected) { [Convert]::ToBase64String($Payload, $expected, 8) } else { '' }
    return @{ data = $data; auxiliary = [double]$aux; trailer_base64 = $trailer }
}
function Invoke-ArinstScan {
    param($Connection, $Profile)
    Assert-ArinstProfile $Profile $Connection.options
    $grid = Get-ArinstFrequencyGrid $Profile
    $index = -1
    for ($i = 0; $i -lt $Connection.options.bandwidths_hz.Count; $i++) {
        if ($Connection.options.bandwidths_hz[$i] -eq $Profile.if_bandwidth_hz) { $index = $i; break }
    }
    $s11 = New-Object 'System.Collections.Generic.List[object]'; $s21 = New-Object 'System.Collections.Generic.List[object]'
    $sliceSize = [int]$Connection.options.max_slice_points
    for ($start = 0; $start -lt $grid.Length; $start += $sliceSize) {
        $last = [Math]::Min($grid.Length - 1, $start + $sliceSize - 1)
        [long[]]$slice = $grid[$start..$last]
        $reply = Invoke-ArinstWire $Connection 0xDA00 (New-ArinstScanPayload $slice $index) 0
        if ($reply.argument -ne 0) { throw 'Arinst: канал ответа не совпал с запросом' }
        $scan = ConvertFrom-ArinstScan $reply.payload $slice.Length 0
        foreach ($pair in $scan.data.S11) { $s11.Add($pair) }; foreach ($pair in $scan.data.S21) { $s21.Add($pair) }
        # Auxiliary float and undocumented trailing bytes remain in the full raw RX transcript.
    }
    return @{ frequencies_hz = $grid; data = @{ S11 = @($s11.ToArray()); S21 = @($s21.ToArray()) } }
}
function Invoke-ArinstCommand {
    param($Command, $Status)
    if ($Command.protocol_version -ne 3 -or $Command.source -cne 'arinst' -or
        $Command.op -cnotin @('connect','read_profile','apply_profile','measure_standard','capture','close')) {
        throw 'Arinst: неподдерживаемый конверт команды'
    }
    Assert-ArinstSerial $Command.instrument_serial
    Assert-VnaLease $Command $Status
    $argsValue = $Command.args
    $argNames = if ($argsValue -is [Collections.IDictionary]) { @($argsValue.Keys) } else { @($argsValue.PSObject.Properties.Name) }
    $allowed = switch ($Command.op) {
        'apply_profile' { @('profile') }
        'capture' { @('profile','orientation') }
        'measure_standard' { @('profile','orientation','standard') }
        default { @() }
    }
    if (@($argNames | Where-Object { $_ -cnotin $allowed }).Count) { throw 'Arinst: неизвестные аргументы операции' }
    if ($Command.op -cin @('apply_profile','capture','measure_standard')) { Assert-ArinstProfile $argsValue.profile }
    if ($Command.op -cin @('capture','measure_standard') -and $argsValue.orientation -cnotin @('forward','reverse')) { throw 'Arinst: подтвердите направление подключения кабеля' }
    if ($Command.op -ceq 'measure_standard' -and $argsValue.standard -cnotin @('OPEN','SHORT','LOAD','THRU')) { throw 'Arinst: неподдерживаемая калибровочная мера' }
    if ($Command.op -cin @('apply_profile','capture','measure_standard') -and (Test-Path -LiteralPath (Get-VnaQuarantinePath $Command))) {
        throw 'Arinst: исход прошлого измерения неизвестен — прервите сеанс в ERP и откройте новый: при подключении агент заново проверит прибор и снимет блокировку, калибровку нужно будет повторить'
    }
    $started = [DateTime]::UtcNow.ToString('o'); $connection = $null
    try {
        $evidencePath = Join-Path (Get-VnaControlRoot) ('arinst-wire-' + ([guid]::Parse($Command.command_id)).ToString() + '.json')
        $connection = Open-ArinstConnection $Command.instrument_serial -EvidencePath $evidencePath
        $result = @{ source = 'arinst'; serial = $connection.identity.serial; hardware_uid = $connection.identity.hardware_uid
            model = $connection.identity.model; firmware = $connection.identity.firmware; options = $connection.options
            license = $connection.license; op = $Command.op; started_at = $started; parser_status = 'complete'; correction_origin = 'raw' }
        if ($Command.op -ceq 'apply_profile') {
            Assert-ArinstProfile $argsValue.profile $connection.options
            Write-VnaJson (Get-ArinstProfilePath $Command) @{ serial = $Command.instrument_serial; session_id = $Command.session_id; profile = $argsValue.profile }
            $result.profile = Read-ArinstProfile $Command $connection.options
        } elseif ($Command.op -ceq 'read_profile') { $result.profile = Read-ArinstProfile $Command $connection.options }
        elseif ($Command.op -ceq 'connect') {
            # A fresh, drained and re-identified connection is the device check; the server drops calibration on connect.
            $quarantinePath = Get-VnaQuarantinePath $Command
            if ([IO.File]::Exists($quarantinePath)) { Remove-Item -LiteralPath $quarantinePath -Force; Write-Log ('Arinst: блокировка после неизвестного исхода снята подключением ' + $Command.instrument_serial) }
        }
        elseif ($Command.op -cin @('capture','measure_standard')) {
            $profile = Read-ArinstProfile $Command $connection.options
            if (-not $profile) { throw 'Arinst: сначала примените профиль сессии' }
            foreach ($field in @('start_hz','stop_hz','points','if_bandwidth_hz')) { Assert-VnaEqual $profile.$field $argsValue.profile.$field $field }
            $scan = Invoke-ArinstScan $connection $profile
            $connection.observed_at = [DateTime]::UtcNow.ToString('o'); Save-ArinstObservation $connection
            $result.profile = $profile
            $result.acquisition = @{ schema = 'arinst.partial.v1'; measured_channels = @('S11','S21'); data = $scan.data
                orientation = $argsValue.orientation; grid_confirmed = $true; frequencies_hz = [long[]]$scan.frequencies_hz
                correction_origin = 'raw'; points = [int]$profile.points }
            if ($Command.op -ceq 'measure_standard') { $result.standard = $argsValue.standard }
        } elseif ($Command.op -ceq 'close') {
            $result.closed = $true; $result.rf_stopped = $null
            $profilePath = Get-ArinstProfilePath $Command
            if ([IO.File]::Exists($profilePath)) { Remove-Item -LiteralPath $profilePath -Force }
        }
        $result.finished_at = [DateTime]::UtcNow.ToString('o'); $result.duration_ms = $connection.timer.ElapsedMilliseconds
        $result.raw_evidence = @{ drain = $connection.drain; wire = @($connection.wire.ToArray()) }
        $result.raw_sha256 = Get-VnaDigest (ConvertTo-VnaCanonical $result.raw_evidence)
        return $result
    } catch {
        if ($connection) {
            if ($connection.scan_attempted) {
                Write-VnaJson (Get-VnaQuarantinePath $Command) @{ session_id = $Command.session_id
                    serial = $Command.instrument_serial; command_id = $Command.command_id; created_at = [DateTime]::UtcNow.ToString('o') }
            }
            $evidence = @{ drain = $connection.drain; wire = @($connection.wire.ToArray()); outcome = 'unknown'
                command_id = $Command.command_id; session_id = $Command.session_id; serial = $Command.instrument_serial }
            $path = Join-Path (Get-VnaControlRoot) ('arinst-failure-' + ([guid]::Parse($Command.command_id)).ToString() + '.json')
            Write-VnaJson $path @{ evidence = $evidence; sha256 = (Get-VnaDigest (ConvertTo-VnaCanonical $evidence)) }
        }
        throw
    } finally { if ($connection) { $connection.port.Dispose() } }
}
function Invoke-ArinstIdentification {
    param([string]$Serial, [switch]$Worker)
    Assert-ArinstSerial $Serial
    if ($Worker) {
        $connection = Open-ArinstConnection $Serial
        try { Write-Output ($connection.identity.serial + ': ' + $connection.license.message) }
        finally { $connection.port.Dispose() }
        return
    }
    # Separate process bounds native Open/Dispose; termination only releases the host handle.
    $literal = $PSCommandPath.Replace("'", "''"); $config = ([IO.Path]::GetFullPath($ConfigPath)).Replace("'", "''")
    $code = "& '$literal' -ConfigPath '$config' -ArinstIdentifySerial '$Serial' -ArinstIdentifyWorker"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($code))
    $process = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand',$encoded) -WindowStyle Hidden -PassThru
    try {
        if (-not $process.WaitForExit(30000)) {
            $process.Kill(); [void]$process.WaitForExit(2000)
            throw 'Arinst: время подключения истекло; результат неизвестен'
        }
        if ($process.ExitCode -ne 0) { throw 'Arinst: идентификация не выполнена; проверьте подключение и закройте ArinstVL' }
        $observed = Read-VnaJson (Get-ArinstObservationPath $Serial)
        Write-Output ($observed | ConvertTo-Json -Compress)
    } finally { $process.Dispose() }
}

function Invoke-ArinstCapture {
    try {
        $files = Find-ArinstTraces
    } catch {
        Write-Log "Arinst: ошибка поиска сохранённой трассы: $($_.Exception.Message)"
        throw 'Не удалось найти файл Arinst — проверьте arinstFolders и доступ к папкам в настройках агента'
    }
    $file = $files | Sort-Object -Property @{ Expression = 'LastWriteTimeUtc'; Descending = $true }, FullName | Select-Object -First 1
    if (-not $file) { throw 'Сохраните трассу в Arinst Virtual Lab (.s1p) и повторите — свежих файлов за 15 минут нет' }
    # Bound the read even if the file grows after enumeration; deny writes while taking this snapshot.
    $stream = $null
    try {
        $stream = [IO.File]::Open($file.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
        if ($stream.Length -gt 2MB) { throw 'Файл ВАЦ больше 2 МиБ' }
        [byte[]]$bytes = New-Object byte[] ([int]$stream.Length)
        $offset = 0
        while ($offset -lt $bytes.Length) {
            $read = $stream.Read($bytes, $offset, $bytes.Length - $offset)
            if ($read -eq 0) { throw 'Не удалось прочитать файл ВАЦ — сохраните трассу повторно' }
            $offset += $read
        }
        return @{ Bytes = $bytes; FileName = $file.Name; Ext = $file.Extension.TrimStart('.'); Mime = 'application/octet-stream'; Name = 'Arinst VNA-DL' }
    } catch {
        if ($_.Exception.Message -match '^(Файл ВАЦ|Не удалось прочитать)') { throw }
        throw 'Не удалось прочитать файл ВАЦ — проверьте доступ к сохранённой трассе Arinst'
    } finally { if ($stream) { $stream.Dispose() } }
}

function Get-VnaSettings {
    param($Scpi, $Calculation)
    # S2VNA manual part 2: COM getters, pp. 1123-1125, 1420-1424,
    # 1696, 1700, 1703, 1970, 2015, 2017, 2079. Never write these properties.
    $readers = [ordered]@{
        points = { $Scpi.SENSe(1).SWEep.POINts }
        start_hz = { $Scpi.SENSe(1).FREQuency.STARt }
        stop_hz = { $Scpi.SENSe(1).FREQuency.STOP }
        if_bandwidth_hz = { $Scpi.SENSe(1).BANDwidth.RESolution }
        averaging_enabled = { $Scpi.SENSe(1).AVERage.STATe }
        averaging_factor = { $Scpi.SENSe(1).AVERage.COUNt }
        smoothing_enabled = { $Calculation.SELected.SMOothing.STATe }
        smoothing_aperture_percent = { $Calculation.SELected.SMOothing.APERture }
        correction_enabled = { $Scpi.SENSe(1).CORRection.STATe }
        correction_status = { $Calculation.SELected.CORRection.STATus }
    }
    $settings = [ordered]@{}
    $unavailable = @()
    foreach ($key in $readers.Keys) {
        try {
            $value = & $readers[$key]
            if ($null -eq $value) { throw 'Property unavailable' }
            if ($key -like '*_enabled') {
                if ($value -isnot [bool] -and [string]$value -notin @('0', '1')) { throw 'Invalid Boolean' }
                $value = [bool][int]$value
            } elseif ($key -eq 'correction_status') {
                $value = ([string]$value).Trim().ToUpperInvariant()
                if ($value -notin @('NONE', 'COR', 'C?', 'C!', 'RC', 'RC?', 'RC!')) { throw 'Unknown correction status' }
            } else {
                $value = [double]$value
                if ([double]::IsNaN($value) -or [double]::IsInfinity($value) -or $value -lt 0) { throw 'Invalid setting' }
                if ($key -in @('points', 'averaging_factor')) {
                    if ($value -lt 1 -or $value -ne [Math]::Truncate($value)) { throw 'Invalid count' }
                    $value = [int]$value
                }
            }
            $settings[$key] = $value
        } catch {
            # Optional metadata must never discard a captured trace or turn an unknown state into OFF.
            $unavailable += $key
        }
    }
    if ($unavailable.Count) { $settings['unavailable'] = @($unavailable) }
    return $settings
}

function Get-VnaSnapshot {
    param($Application)
    $scpi = $Application.SCPI
    # Channel 1, selected trace. SERVICE is read-only; PARameter(1) is not necessarily the selected trace.
    $trace = [int]$scpi.SERVice.CHANnel(1).TRACe(1).ACTive
    if ($trace -lt 1) { throw 'ВАЦ: активная трасса не определена' }
    $calc = $scpi.CALCulate(1)
    $parameter = ([string]$calc.PARameter($trace).DEFine).Trim().ToUpperInvariant()
    if ($parameter -notin @('S11', 'S22')) { throw "Активная трасса — ${parameter}: выберите S11 или S22 в S2VNA" }
    $settings = Get-VnaSettings -Scpi $scpi -Calculation $calc
    $frequencies = @($scpi.SENSe(1).FREQuency.DATA)
    $data = @($calc.SELected.DATA.SDATa)
    $after = @($scpi.SENSe(1).FREQuency.DATA)
    $settingsAfter = Get-VnaSettings -Scpi $scpi -Calculation $calc
    if ([int]$scpi.SERVice.CHANnel(1).TRACe(1).ACTive -ne $trace -or
        ([string]$calc.PARameter($trace).DEFine).Trim().ToUpperInvariant() -ne $parameter -or
        ($frequencies -join '|') -ne ($after -join '|') -or
        (ConvertTo-Json -InputObject $settings -Compress) -ne (ConvertTo-Json -InputObject $settingsAfter -Compress)) {
        throw 'ВАЦ: настройки изменились во время чтения — повторите снятие трассы'
    }
    $settings['s_parameter'] = $parameter
    return @{ Name = [string]$Application.Name; Parameter = $parameter; Frequencies = $frequencies; Data = $data; Settings = $settings }
}

function Invoke-VnaCapture {
    $app = $null
    try {
        try { $app = Get-VnaApplication } catch { throw 'ВАЦ: не удалось подключиться к S2VNA — проверьте установку программы' }
        if (-not $app.Ready) { throw 'ВАЦ не готов — подключите прибор и дождитесь готовности S2VNA' }
        try { $trace = Get-VnaSnapshot -Application $app }
        catch {
            if ($_.Exception.Message -match '^(ВАЦ|Активная трасса)') { throw }
            throw 'ВАЦ: не удалось прочитать трассу S2VNA — проверьте канал 1 и повторите'
        }
        $frequencies = @($trace.Frequencies); $data = @($trace.Data)
        if ($frequencies.Count -lt 2 -or $data.Count -ne 2 * $frequencies.Count) { throw 'ВАЦ: число частот и точек трассы не совпадает' }
        if ($frequencies.Count -gt 100000) { throw 'Файл ВАЦ больше 2 МиБ — уменьшите число точек в S2VNA' }
        $culture = [Globalization.CultureInfo]::InvariantCulture
        $text = New-Object Text.StringBuilder
        $name = ([string]$trace.Name -replace '[\r\n]', ' ').Trim()
        if (-not $name -or $name.Length -gt 500) { throw 'ВАЦ: не удалось прочитать имя прибора S2VNA' }
        [void]$text.AppendLine("! S2VNA $name $([DateTime]::UtcNow.ToString('o', $culture)) $($trace.Parameter)")
        [void]$text.AppendLine('# Hz S RI R 50')
        $maxStep = 0.0
        for ($i = 0; $i -lt $frequencies.Count; $i++) {
            $values = @([double]$frequencies[$i], [double]$data[2 * $i], [double]$data[2 * $i + 1])
            foreach ($value in $values) {
                if ([double]::IsNaN($value) -or [double]::IsInfinity($value)) { throw 'ВАЦ: трасса содержит недопустимые числа' }
            }
            if ($values[0] -le 0) { throw 'ВАЦ: частота должна быть больше нуля' }
            if ($i -gt 0) { $maxStep = [Math]::Max($maxStep, [Math]::Abs($values[0] - [double]$frequencies[$i - 1])) }
            [void]$text.AppendLine(($values | ForEach-Object { $_.ToString('G17', $culture) }) -join ' ')
            if ($text.Length -gt 2 * 1024 * 1024) { throw 'Файл ВАЦ больше 2 МиБ — уменьшите число точек в S2VNA' }
        }
        [byte[]]$bytes = [Text.Encoding]::UTF8.GetBytes($text.ToString())
        if ($bytes.Length -gt 2 * 1024 * 1024) { throw 'Файл ВАЦ больше 2 МиБ' }
        Save-VnaName -Name $name
        $trace.Settings['frequency_step_hz'] = $maxStep
        return @{ Bytes = $bytes; Ext = 's1p'; Mime = 'application/octet-stream'; Name = $name; CaptureSettings = $trace.Settings }
    } finally { Release-VnaApplication $app }
}

# Скачать новую версию, сверить SHA-256 и текст, подменить себя и перезапустить задачу. $NoRestart - для тестов.
# Возвращает $true, если файл заменён. Ошибки не бросает: агент продолжает работать на старой версии.
function Invoke-AgentUpdate {
    param([string]$Base, $Update, [string]$AgentPath = $PSCommandPath, [switch]$NoRestart)
    if (-not $Update -or -not $Update.version -or -not $Update.sha256 -or -not $AgentPath) { return $false }
    if (($script:VnaWorker -and $script:VnaWorker.command) -or (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'owner.json'))) {
        Write-Log 'Обновление отложено: сессия ВАЦ ещё владеет прибором'
        return $false
    }
    if ($script:VnaWorker) { Stop-VnaWorker $script:VnaWorker 'ВАЦ: проверка остановлена для обновления' }
    $tmp = $AgentPath + '.new'
    try {
        Write-Log "Обновление: на сервере версия $($Update.version), у агента $($script:AgentVersion)"
        Invoke-WebRequest -Uri ($Base + [string]$Update.path) -OutFile $tmp -UseBasicParsing -TimeoutSec 60
        $actual = (Get-FileHash -Path $tmp -Algorithm SHA256).Hash.ToLower()
        if ($actual -ne ([string]$Update.sha256).ToLower()) { throw "хэш скачанного файла не совпал ($actual)" }
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($tmp, [ref]$null, [ref]$errors)
        if ($errors -and $errors.Count -gt 0) { throw "скачанный файл не разбирается: $($errors[0].Message)" }
        Copy-Item -Path $AgentPath -Destination ($AgentPath + '.bak') -Force
        Move-Item -Path $tmp -Destination $AgentPath -Force
    } catch {
        Write-Log "Обновление не удалось: $($_.Exception.Message). Работаю на версии $($script:AgentVersion)"
        Remove-Item -Path $tmp -Force -ErrorAction SilentlyContinue
        return $false
    }
    Write-Log "Обновление: файл заменён на версию $($Update.version), перезапуск задачи"
    if ($NoRestart) { return $true }
    # Задача сейчас запущена (это мы): после выхода помощник запускает её заново уже с новым файлом.
    $helper = "Start-Sleep -Seconds 4; Start-ScheduledTask -TaskName '$($script:TaskName)'"
    Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') `
        -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-Command', $helper) -WindowStyle Hidden
    exit 0
}

# Отчёт серверу: кто я (номер, имя ПК), версия, сканеры, адрес в сети. Ответ может содержать update - новую версию.
# -Cached (2.12.0, печать документа): устройства из прошлого отчёта, без поиска и без обновления агента посреди печати.
# 2.14.1: a bench session is open (a command runs, or owner.json still waits for restore/release).
function Test-VnaControlActive {
    if ($script:VnaWorker -and $script:VnaWorker.command) { return $true }
    $root = Get-VnaControlRoot
    if (-not $root) { return $false }
    $owner = Read-VnaJson (Join-Path $root 'owner.json')
    return [bool]($owner -and -not $owner.restored -and -not $owner.released)
}
function Send-Heartbeat {
    param([string]$Base, [string]$AuthToken, [string]$PrinterName, [string]$ScannerAddress, [switch]$Lightweight, [string]$MarkingPrinterName, [switch]$Cached)
    $devices = $script:HeartbeatDevices
    $sessionOpen = $Lightweight -or (Test-VnaControlActive)
    if (-not $Lightweight -and -not $Cached) {
        $scannersFound = @(Get-AgentScanners -ScannerAddress $ScannerAddress)
        $arinstCandidates = @()
        try { $arinstCandidates = @(Get-ArinstUsbCandidates) } catch { Write-Log ('Arinst: поиск USB не выполнен: ' + $_.Exception.Message) }
        $devices = @{
            scanners = $scannersFound; printer = [string]$PrinterName
            lan_ip = (Get-LanIp); arinst = (Test-ArinstPresent)
            arinst_candidates = $arinstCandidates
            printers = @(@(Get-AgentPrinters $PrinterName $MarkingPrinterName) +
                @(Get-DocumentPrinters $scannersFound $script:DocumentPrinterName @($PrinterName, $MarkingPrinterName)))
        }
        $script:HeartbeatDevices = $devices
    }
    # A restarted parent may already own a session before its first full discovery.
    if (-not $devices) { $devices = @{ scanners = @(); printer = [string]$PrinterName; printers = @(); lan_ip = ''; arinst = $false } }
    $scanners = $devices.scanners
    $body = @{
        machine_id = (Get-MachineId); pc_name = [string]$env:COMPUTERNAME; version = $script:AgentVersion
        lan_ip = $devices.lan_ip; printer = $devices.printer; scanners = $scanners
        printers = @($devices.printers | Where-Object { $null -ne $_ })
    }
    $vna = if ($script:VnaControlInitialized -or $Lightweight) {
        # 2.13.5 (СИ.002, 01.12): an unfinished session sends only lightweight beats; with the 10 s freshness limit a
        # slower S2VNA probe left them without the instrument, the server had no control route and never handed out
        # the pending abort — a deadlock (and no update, which comes with full beats only). The server still ages the
        # report by its own LIVE_FOR.
        # 2.14.1: a full beat inside an open session (after a long command the observation is older than 10 s) keeps the same
        # 120 s window — else it went out without the S2VNA entry and the server dropped the control route (review #1118).
        $observed = Get-VnaObservation -MaxAgeSec $(if ($sessionOpen) { 120 } else { 10 })
        if ($observed) { @{ name = $observed.name; ready = [bool]$observed.ready } }
    } else { Get-VnaCapability }
    if ($vna) { $body.vna = $vna }
    if (($script:VnaControlInitialized -or $Lightweight) -and $observed) {
        $control = Get-VnaControlCapability $observed
        if ($control) { $body.vna_control = $control }
    }
    # Recovery still needs a live protocol report when the instrument observation is unavailable.
    # Empty methods allow no new calibration; readiness and serial are never inferred.
    if ($sessionOpen -and -not $body.vna_control) { $body.vna_control = New-VnaControlAdvert @() }
    $body.vna_sources = @()
    if ($vna) { $body.vna_sources += 's2vna' }
    if ($devices.arinst) { $body.vna_sources += 'arinst' }
    $body.arinst_candidates = @($devices.arinst_candidates | Where-Object { $null -ne $_ })
    $controls = @(Get-ArinstControlInventory $body.arinst_candidates)
    if ($body.vna_control -and $vna -and $vna.ready) {
        $idn = ([string]$vna.name).Split(',')
        if ($idn.Count -eq 4 -and $idn[2].Trim() -and -not $idn[2].Trim().StartsWith('arinst:', [StringComparison]::OrdinalIgnoreCase)) {
            $controls += @{ source = 's2vna'; name = [string]$vna.name; serial = $idn[2].Trim(); version = $body.vna_control.version
                methods = @($body.vna_control.methods); ops = @($body.vna_control.ops)
                model = $idn[1].Trim(); firmware = $idn[3].Trim(); identity_verified = $true; control_ready = $true
                observed_at = $(if ($observed.observed_at) { $observed.observed_at } else { [DateTime]::UtcNow.ToString('o') }) }
        }
    }
    # Retain singleton recovery behavior for Planar if no exact identity was observed.
    if ($controls.Count -or -not $sessionOpen) { $body.vna_controls = @{ version = 1; devices = $controls } }
    $reply = Invoke-ErpApi -Url "$Base/api/stock/scan/agent/heartbeat" -Body $body -AuthToken $AuthToken
    $names = ($scanners | ForEach-Object { $_.name }) -join '; '
    $line = "Отчёт серверу: сканеры: $(if ($names) { $names } else { 'не найдены' })"
    if ($line -ne $script:LastHeartbeatLine) { Write-Log $line; $script:LastHeartbeatLine = $line }
    if (-not $Lightweight -and -not $Cached -and $reply -and $reply.update) { [void](Invoke-AgentUpdate -Base $Base -Update $reply.update) }
}

function Start-AgentLoop {
    param([string]$Base, [string]$AuthToken, [string]$PrinterName, [switch]$DryRun, [switch]$Once, [string]$ScannerAddress, [string]$MarkingPrinterName)
    if ($PrinterName -and $PrinterName -eq $MarkingPrinterName) { throw 'Очереди TSC и маркировки должны различаться' }
    $delay = 3
    $nextBeat = Get-Date
    $lastBeat = $nextBeat
    $lastBeatWasLightweight = $false
    $lastFullBeat = $nextBeat
    Initialize-VnaControl
    $controlDelay = 0
    Write-Log "Агент $($script:AgentVersion) запущен: сервер $Base, принтер '$PrinterName'$(if ($DryRun) { ', DRY RUN' }), сканер: $(if ($ScannerAddress) { $ScannerAddress } else { 'USB (WIA), автопоиск' })"
    while ($true) {
        $controlError = $false
        try { Update-VnaWorker $Base $AuthToken }
        catch { Write-Log "ВАЦ: связь/исполнитель: $($_.Exception.Message)"; $controlError = $true }
        $freshObservation = Get-VnaObservation
        if ($freshObservation -and $freshObservation.ready -and -not $script:VnaFirstObservationReported) {
            $nextBeat = Get-Date; $script:VnaFirstObservationReported = $true
        } elseif ($freshObservation -and -not $freshObservation.ready) {
            # 2.15.2: the VNA is gone — its next ready observation goes out at once (the server routes commands by it).
            $script:VnaFirstObservationReported = $false
        }
        # Winspool and scanner discovery can block without a timeout. Keep them out of
        # the control path, including gaps between commands while the session still needs restoration.
        $owner = Read-VnaJson (Join-Path (Get-VnaControlRoot) 'owner.json')
        $controlActive = ($script:VnaWorker -and $script:VnaWorker.command) -or ($owner -and -not $owner.restored -and -not $owner.released)
        $beatEvery = if ($controlActive) { [Math]::Min(60, $script:HeartbeatEverySec) } else { $script:HeartbeatEverySec }
        if ($controlActive -and $nextBeat -gt $lastBeat.AddSeconds($beatEvery)) { $nextBeat = $lastBeat.AddSeconds($beatEvery) }
        if ($script:HeartbeatSoon -and -not $controlActive) { $script:HeartbeatSoon = $false; $nextBeat = Get-Date }
        # 2.14.1: an open session must not silence discovery for good (03.12.2026, ОТК-ПК: a stale owner.json kept the agent
        # on Lightweight beats for 12 h — no printers, no МФУ in ERP). Between commands a full beat goes out at least
        # every FullBeatEverySec; while a command runs, the control path stays free of winspool/WIA calls.
        $commandRunning = [bool]($script:VnaWorker -and $script:VnaWorker.command)
        $fullDue = $controlActive -and -not $commandRunning -and (Get-Date) -ge $lastFullBeat.AddSeconds($script:FullBeatEverySec)
        $lightweight = [bool]$controlActive -and -not $fullDue
        if ((Get-Date) -ge $nextBeat -or $fullDue -or ($lastBeatWasLightweight -and -not $controlActive)) {
            try { Send-Heartbeat -Base $Base -AuthToken $AuthToken -PrinterName $PrinterName -ScannerAddress $ScannerAddress -Lightweight:$lightweight -MarkingPrinterName $MarkingPrinterName }
            catch { Write-Log "Отчёт серверу не ушёл: $($_.Exception.Message)" }
            try { Remove-VnaExpiredCalibrations } catch { Write-Log "ВАЦ: сохранённые калибровки не проверены: $($_.Exception.Message)" }
            $lastBeat = Get-Date; $lastBeatWasLightweight = $lightweight
            if (-not $lightweight) { $lastFullBeat = $lastBeat }
            $nextBeat = $lastBeat.AddSeconds($beatEvery)
        }
        $state = 'error'
        try {
            # Без принтера (ПК только со сканером) этикетки не опрашиваем.
            $state = if ($MarkingPrinterName -and -not $controlActive) {
                Invoke-MarkingPollOnce -Base $Base -AuthToken $AuthToken -PrinterName $PrinterName -MarkingPrinterName $MarkingPrinterName -DryRun:$DryRun
            } elseif ($PrinterName -and -not $controlActive) {
                Invoke-PollOnce -Base $Base -AuthToken $AuthToken -PrinterName $PrinterName -DryRun:$DryRun
            } else { 'idle' }
            $delay = 3
        } catch {
            Write-Log "Сеть/сервер: $($_.Exception.Message). Повтор через $delay с"
            if ($Once) { throw }
            Start-Sleep -Seconds $delay
            $delay = [Math]::Min($delay * 2, 30)
            continue
        }
        # Скан УПД: свои ошибки ловит сама функция, цикл они не роняют
        $scanState = 'idle'
        try { $scanState = Invoke-ScanPollOnce -Base $Base -AuthToken $AuthToken -ScannerAddress $ScannerAddress } catch { Write-Log "Скан: ошибка $($_.Exception.Message)" }
        # Печать документов на МФУ (2.12.0): только когда этот ПК сообщил свою очередь документов и ВАЦ не занят.
        if (-not $controlActive) {
            try { [void](Invoke-DocumentPollOnce -Base $Base -AuthToken $AuthToken -DryRun:$DryRun) } catch { Write-Log "Печать документов: ошибка $($_.Exception.Message)" }
        }
        # 2.14.1 (owner 03.12.2026): passports print right after the measurement while the bench session is still open. Between
        # commands (never while one runs, and after the control claim above, so a restore is not held up) the label and
        # document queues are polled; a hung print can then delay the next control claim by one print, not forever.
        if ($controlActive -and -not ($script:VnaWorker -and $script:VnaWorker.command)) {
            try {
                if ($MarkingPrinterName) { [void](Invoke-MarkingPollOnce -Base $Base -AuthToken $AuthToken -PrinterName $PrinterName -MarkingPrinterName $MarkingPrinterName -DryRun:$DryRun) }
                elseif ($PrinterName) { [void](Invoke-PollOnce -Base $Base -AuthToken $AuthToken -PrinterName $PrinterName -DryRun:$DryRun) }
            } catch { Write-Log "Печать между командами ВАЦ: $($_.Exception.Message)" }
            try { [void](Invoke-DocumentPollOnce -Base $Base -AuthToken $AuthToken -DryRun:$DryRun) } catch { Write-Log "Печать документов: ошибка $($_.Exception.Message)" }
        }
        if ($Once) { return }
        if ($scanState -eq 'error' -or $controlError) { $controlDelay = [Math]::Min(30, [Math]::Max(3, $controlDelay * 2)) } else { $controlDelay = 0 }
        $pause = if ($controlDelay) { 1000 * $controlDelay } elseif ($script:VnaWorker -and $script:VnaWorker.command) { 500 } elseif ($script:VnaPollAfterMs -eq 500) { 500 } else { 3000 }
        # While a control command runs or the session needs restoration, only bounded network calls precede this wait.
        # Even under backoff, service the worker watchdog every 500 ms.
        for ($elapsed = 0; $elapsed -lt $pause; $elapsed += 500) {
            Start-Sleep -Milliseconds 500
            if ($script:VnaWorker -and ([DateTime]::UtcNow - $script:VnaWorker.started).TotalSeconds -gt (Get-VnaWorkerDeadlineSec $script:VnaWorker)) {
                Stop-VnaWorker $script:VnaWorker (Get-VnaWorkerTimeoutReason $script:VnaWorker)
            }
        }
    }
}

# ---------------------------------------------------------------- Сканер УПД
# eSCL (AirScan, Mopria) по адресу сканера из настроек; без адреса - WIA (USB).

$script:EsclTemplate = @'
<?xml version="1.0" encoding="UTF-8"?>
<scan:ScanSettings xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm" xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03">
<pwg:Version>2.63</pwg:Version>
<pwg:ScanRegions><pwg:ScanRegion>
<pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>
<pwg:XOffset>0</pwg:XOffset><pwg:YOffset>0</pwg:YOffset><pwg:Width>2480</pwg:Width><pwg:Height>3508</pwg:Height>
</pwg:ScanRegion></pwg:ScanRegions>
<pwg:InputSource>Platen</pwg:InputSource>
<scan:ColorMode>{COLOR}</scan:ColorMode>
<scan:XResolution>{DPI}</scan:XResolution>
<scan:YResolution>{DPI}</scan:YResolution>
<pwg:DocumentFormat>{MIME}</pwg:DocumentFormat>
<scan:DocumentFormatExt>{MIME}</scan:DocumentFormatExt>
</scan:ScanSettings>
'@

# Проверка сертификата отключается только на время обращения к сканеру (у него самоподписанный).
function Initialize-TlsSkip {
    if ('ErpTlsSkip' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
public static class ErpTlsSkip {
  public static void On() { ServicePointManager.ServerCertificateValidationCallback = delegate (object s, X509Certificate c, X509Chain ch, SslPolicyErrors e) { return true; }; }
  public static void Off() { ServicePointManager.ServerCertificateValidationCallback = null; }
}
'@
}

# Один HTTP-запрос к сканеру. Status 0 = нет соединения. Исключений не бросает.
function Invoke-EsclRequest {
    param([string]$Method, [string]$Url, [string]$Body, [string]$ContentType, [int]$TimeoutSec = 30)
    $result = @{ Status = 0; Location = ''; Bytes = [byte[]]@(); Error = '' }
    try {
        $req = [Net.WebRequest]::Create($Url)
        $req.Method = $Method
        $req.Timeout = $TimeoutSec * 1000
        $req.ReadWriteTimeout = $TimeoutSec * 1000
        if ($Body) {
            $data = [Text.Encoding]::UTF8.GetBytes($Body)
            $req.ContentType = $ContentType
            $req.ContentLength = $data.Length
            $out = $req.GetRequestStream()
            try { $out.Write($data, 0, $data.Length) } finally { $out.Close() }
        }
        try { $resp = $req.GetResponse() } catch [Net.WebException] {
            if (-not $_.Exception.Response) { throw }
            $resp = $_.Exception.Response
        }
        try {
            $result.Status = [int]$resp.StatusCode
            $result.Location = [string]$resp.Headers['Location']
            $ms = New-Object IO.MemoryStream
            $stream = $resp.GetResponseStream()
            try { $stream.CopyTo($ms) } finally { $stream.Close() }
            $result.Bytes = $ms.ToArray()
        } finally { $resp.Close() }
    } catch {
        $result.Error = $_.Exception.Message
    }
    return $result
}

function Get-EsclBases {
    param([string]$Address)
    if ($Address -match '^https?://') { return @(($Address.TrimEnd('/') -replace '/eSCL.*$', '')) }
    $addr = $Address.TrimEnd('/')
    return @("http://$addr", "https://$addr")
}

# Возможности сканера (GET /eSCL/ScannerCapabilities) одной строкой для журнала; $null - не отвечает.
function Get-EsclCapabilities {
    param([string]$Address)
    Initialize-TlsSkip
    [ErpTlsSkip]::On()
    try {
        foreach ($base in (Get-EsclBases $Address)) {
            $r = Invoke-EsclRequest -Method GET -Url "$base/eSCL/ScannerCapabilities" -TimeoutSec 10
            if ($r.Status -eq 200) {
                $text = [Text.Encoding]::UTF8.GetString($r.Bytes)
                $model = [regex]::Match($text, '<[^>]*MakeAndModel>([^<]*)<').Groups[1].Value
                $formats = ([regex]::Matches($text, '<[^>]*DocumentFormat(?:Ext)?>([^<]*)<') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique) -join ', '
                $platen = if ($text -match 'Platen') { 'да' } else { 'нет' }
                return "$base : модель '$model', форматы: $formats, стекло (Platen): $platen"
            }
        }
    } finally { [ErpTlsSkip]::Off() }
    return $null
}

# Настройки скана из ERP (2.12.0): цвет 'color' / 'gray' и разрешение 150 / 300 / 600; без них — как для УПД (ч/б, 300).
function Get-ScanOptions {
    param($Settings)
    $color = if ($Settings -and [string]$Settings.color -eq 'color') { 'color' } else { 'gray' }
    $dpi = 300
    if ($Settings -and $Settings.dpi) { $asked = [int]$Settings.dpi; if (@(150, 300, 600) -contains $asked) { $dpi = $asked } }
    return @{ Color = $color; Dpi = $dpi }
}

function Get-EsclScanXml {
    param([string]$Mime, $Settings)
    $options = Get-ScanOptions $Settings
    $mode = if ($options.Color -eq 'color') { 'RGB24' } else { 'Grayscale8' }
    return $script:EsclTemplate.Replace('{MIME}', $Mime).Replace('{COLOR}', $mode).Replace('{DPI}', [string]$options.Dpi)
}

# Скан одним форматом. Connect=$false - нет связи по этой схеме; Retry=$true - формат не принят.
function Invoke-EsclScanBase {
    param([string]$Base, [string]$Mime, $Settings)
    $xml = Get-EsclScanXml -Mime $Mime -Settings $Settings
    $r = $null
    for ($i = 0; $i -lt 5; $i++) {
        $r = Invoke-EsclRequest -Method POST -Url "$Base/eSCL/ScanJobs" -Body $xml -ContentType 'text/xml' -TimeoutSec 30
        if ($r.Status -ne 503) { break }
        Start-Sleep -Seconds 2
    }
    if ($r.Status -eq 0) { return @{ Connect = $false; Error = $r.Error } }
    if ($r.Status -eq 400 -or $r.Status -eq 409) { return @{ Connect = $true; Retry = $true; Error = "сканер отклонил формат $Mime (код $($r.Status))" } }
    if ($r.Status -ne 201 -or -not $r.Location) { return @{ Connect = $true; Error = "сканер не принял задание (код $($r.Status))" } }
    $loc = $r.Location
    if ($loc -notmatch '^https?://') { $loc = $Base + '/' + $loc.TrimStart('/') }
    $loc = $loc.TrimEnd('/')
    try {
        $deadline = (Get-Date).AddSeconds(30)
        while ($true) {
            $d = Invoke-EsclRequest -Method GET -Url "$loc/NextDocument" -TimeoutSec 90
            if ($d.Status -eq 503 -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 1; continue }
            break
        }
        if ($d.Status -eq 200 -and $d.Bytes.Length -gt 0) {
            $ext = if ($Mime -eq 'application/pdf') { 'pdf' } else { 'jpg' }
            return @{ Connect = $true; Bytes = $d.Bytes; Ext = $ext; Mime = $Mime }
        }
        if ($d.Status -eq 0) { return @{ Connect = $true; Error = "сканер не отдал страницу: $($d.Error)" } }
        return @{ Connect = $true; Error = "сканер не отдал страницу (код $($d.Status))" }
    } finally {
        Invoke-EsclRequest -Method DELETE -Url $loc -TimeoutSec 5 | Out-Null
    }
}

function Invoke-EsclScan {
    param([string]$Address, $Settings)
    Initialize-TlsSkip
    [ErpTlsSkip]::On()
    try {
        $lastError = 'нет связи со сканером'
        foreach ($base in (Get-EsclBases $Address)) {
            foreach ($mime in @('application/pdf', 'image/jpeg')) {
                $r = Invoke-EsclScanBase -Base $base -Mime $mime -Settings $Settings
                if (-not $r.Connect) { $lastError = "нет связи со сканером $base ($($r.Error))"; break }
                if ($r.Bytes) { return $r }
                $lastError = $r.Error
                if (-not $r.Retry) { break }
            }
        }
        throw "Сканер: $lastError"
    } finally { [ErpTlsSkip]::Off() }
}

# Какое WIA-устройство сканирует: выбранное человеком ($Device = DeviceID или уникальное имя).
# Возвращает DeviceInfo или $null. Вынесено в функцию для тестов (на вход - любые объекты с Type/DeviceID/Name).
function Select-WiaDevice {
    param($DeviceInfos, [string]$Device)
    $scanners = @($DeviceInfos | Where-Object { $_.Type -eq 1 })
    if (-not $Device) {
        if ($scanners.Count -gt 1) { throw 'Найдено несколько сканеров WIA — выберите сканер в ERP' }
        if ($scanners.Count -eq 1) { return $scanners[0] }
        return $null
    }
    $matches = @()
    foreach ($di in $scanners) {
        if ([string]$di.DeviceID -eq $Device) { return $di }
        $name = ''
        try { $name = [string]$di.Properties.Item('Name').Value } catch { $name = [string]$di.Name }
        if ($name -and $name -eq $Device) { $matches += $di }
    }
    if ($matches.Count -eq 1) { return $matches[0] }
    if ($matches.Count -gt 1) { throw 'Имя сканера неоднозначно — выберите устройство по идентификатору в ERP' }
    return $null
}

# Normalize WIA driver output (including Pantum BMP) to JPEG quality 80.
function ConvertTo-ScanPage {
    param([byte[]]$Bytes)
    Add-Type -AssemblyName System.Drawing
    $inputStream = New-Object IO.MemoryStream(,$Bytes)
    $src = $rgb = $graphics = $outputStream = $ep = $null
    try {
        $src = [Drawing.Image]::FromStream($inputStream)
        $rgb = New-Object Drawing.Bitmap($src.Width, $src.Height, [Drawing.Imaging.PixelFormat]::Format24bppRgb)
        $graphics = [Drawing.Graphics]::FromImage($rgb)
        $graphics.DrawImage($src, 0, 0, $src.Width, $src.Height)
        $codec = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
        $ep = New-Object Drawing.Imaging.EncoderParameters 1
        $ep.Param[0] = New-Object Drawing.Imaging.EncoderParameter ([Drawing.Imaging.Encoder]::Quality, [long]80)
        $outputStream = New-Object IO.MemoryStream
        $rgb.Save($outputStream, $codec, $ep)
        return @{ Bytes = $outputStream.ToArray(); Width = $src.Width; Height = $src.Height }
    } finally {
        foreach ($resource in @($graphics, $rgb, $src, $outputStream, $ep, $inputStream)) {
            if ($null -ne $resource) { $resource.Dispose() }
        }
    }
}

# 2.13.8: наибольшее разрешение WIA, не выше Cap — из списка (SubType 2) или диапазона (SubType 1) свойства 6147.
function Select-WiaDpi {
    param($Property, [int]$Cap)
    $subType = [int]$Property.SubType
    if ($subType -eq 2) {
        $fit = @(@($Property.SubTypeValues) | ForEach-Object { [int]$_ } | Where-Object { $_ -gt 0 -and $_ -le $Cap } | Sort-Object -Descending)
        if ($fit.Count) { return $fit[0] }
    } elseif ($subType -eq 1) {
        $min = [int]$Property.SubTypeMin; $max = [int]$Property.SubTypeMax; $step = [Math]::Max(1, [int]$Property.SubTypeStep)
        $top = [Math]::Min($Cap, $max)
        if ($top -ge $min) { return $min + [Math]::Floor(($top - $min) / $step) * $step }
    }
    return $Cap
}

# Скан больше лимита ERP (20 МБ; цвет 600 dpi — 3–8 МБ на лист): страницы ужимаются до 300 dpi, чтобы файл дошёл.
$script:ScanBytesLimit = 18MB
function Resize-ScanPage {
    param($Page, [double]$Scale)
    Add-Type -AssemblyName System.Drawing
    $inStream = New-Object IO.MemoryStream(,[byte[]]$Page.Bytes)
    $src = $small = $graphics = $output = $ep = $null
    try {
        $src = [Drawing.Image]::FromStream($inStream)
        $width = [Math]::Max(1, [int][Math]::Round($src.Width * $Scale)); $height = [Math]::Max(1, [int][Math]::Round($src.Height * $Scale))
        $small = New-Object Drawing.Bitmap($width, $height, [Drawing.Imaging.PixelFormat]::Format24bppRgb)
        $graphics = [Drawing.Graphics]::FromImage($small)
        $graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $graphics.DrawImage($src, 0, 0, $width, $height)
        $codec = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
        $ep = New-Object Drawing.Imaging.EncoderParameters 1
        $ep.Param[0] = New-Object Drawing.Imaging.EncoderParameter ([Drawing.Imaging.Encoder]::Quality, [long]80)
        $output = New-Object IO.MemoryStream
        $small.Save($output, $codec, $ep)
        return @{ Bytes = $output.ToArray(); Width = $width; Height = $height }
    } finally {
        foreach ($resource in @($graphics, $small, $src, $output, $ep, $inStream)) { if ($null -ne $resource) { $resource.Dispose() } }
    }
}

function Limit-ScanPages {
    param([object[]]$Pages, [double]$DpiX, [double]$DpiY)
    $total = 0; foreach ($page in $Pages) { $total += ([byte[]]$page.Bytes).Length }
    if ($total -le $script:ScanBytesLimit -or $DpiX -le 300) { return @{ Pages = $Pages; DpiX = $DpiX; DpiY = $DpiY } }
    $scale = 300 / $DpiX
    Write-Log ("Скан: {0:N1} МБ при {1} dpi — больше лимита, ужимаю до 300 dpi" -f ($total / 1MB), $DpiX)
    return @{ Pages = @($Pages | ForEach-Object { Resize-ScanPage $_ $scale }); DpiX = 300; DpiY = $DpiY * $scale }
}

# Minimal PDF writer: one JPEG XObject per page; offsets and lengths are byte counts.
function New-ScanPdf {
    param([object[]]$Pages, [double]$DpiX = 300, [double]$DpiY = 300)
    if (-not $Pages.Count -or $DpiX -le 0 -or $DpiY -le 0) { throw 'Нет страниц или неверное разрешение скана' }
    $stream = New-Object IO.MemoryStream
    $offsets = New-Object 'Collections.Generic.List[long]'
    $ascii = [Text.Encoding]::ASCII
    $culture = [Globalization.CultureInfo]::InvariantCulture
    $write = { param([string]$text) $data = $ascii.GetBytes($text); $stream.Write($data, 0, $data.Length) }
    $object = { param([string]$text) $offsets.Add($stream.Position); & $write "$($offsets.Count) 0 obj`n$text`nendobj`n" }
    try {
        & $write "%PDF-1.4`n"
        & $object '<< /Type /Catalog /Pages 2 0 R >>'
        $kids = for ($i = 0; $i -lt $Pages.Count; $i++) { "$((3 + 3 * $i)) 0 R" }
        & $object "<< /Type /Pages /Count $($Pages.Count) /Kids [ $($kids -join ' ') ] >>"
        foreach ($page in $Pages) {
            if ($page.Width -le 0 -or $page.Height -le 0 -or -not $page.Bytes.Length) { throw 'Пустая страница скана' }
            $pageId = $offsets.Count + 1
            $width = ([double]$page.Width * 72 / $DpiX).ToString('0.####', $culture)
            $height = ([double]$page.Height * 72 / $DpiY).ToString('0.####', $culture)
            & $object "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 $width $height] /Resources << /XObject << /Im0 $($pageId + 1) 0 R >> >> /Contents $($pageId + 2) 0 R >>"
            $offsets.Add($stream.Position)
            & $write "$($offsets.Count) 0 obj`n<< /Type /XObject /Subtype /Image /Width $($page.Width) /Height $($page.Height) /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length $($page.Bytes.Length) >>`nstream`n"
            $stream.Write($page.Bytes, 0, $page.Bytes.Length)
            & $write "`nendstream`nendobj`n"
            $commands = "q $width 0 0 $height 0 0 cm /Im0 Do Q`n"
            & $object "<< /Length $($ascii.GetByteCount($commands)) >>`nstream`n$($commands)endstream"
        }
        $xref = $stream.Position
        & $write "xref`n0 $($offsets.Count + 1)`n0000000000 65535 f `n"
        foreach ($offset in $offsets) { & $write ($offset.ToString('0000000000', $culture) + " 00000 n `n") }
        & $write "trailer`n<< /Size $($offsets.Count + 1) /Root 1 0 R >>`nstartxref`n$xref`n%%EOF`n"
        return ,$stream.ToArray()
    } finally { $stream.Dispose() }
}

function ConvertTo-ScanDocument {
    param([object[]]$Pages, [double]$DpiX = 300, [double]$DpiY = 300)
    try {
        $pdf = New-ScanPdf -Pages $Pages -DpiX $DpiX -DpiY $DpiY
        return @{ Bytes = $pdf; Ext = 'pdf'; Mime = 'application/pdf' }
    } catch {
        Write-Log "Скан: создание PDF не удалось: $($_.Exception.Message)"
        # One upload per job: do not silently discard additional sheets on failure.
        if ($Pages.Count -ne 1) { throw 'Не удалось создать многостраничный PDF; повторите сканирование' }
        Write-Log 'Скан: отправляю единственную страницу в JPEG'
        return @{ Bytes = $Pages[0].Bytes; Ext = 'jpg'; Mime = 'image/jpeg' }
    }
}

function Invoke-WiaScan {
    param([string]$Device, $Settings)
    $options = Get-ScanOptions $Settings
    $dm = New-Object -ComObject WIA.DeviceManager
    $info = Select-WiaDevice -DeviceInfos $dm.DeviceInfos -Device $Device
    if (-not $info) { throw 'Выбранный сканер WIA не найден — проверьте подключение и выберите сканер в ERP' }
    $scanner = $info.Connect()
    $feeder = $false
    $originalSource = $null
    try {
        $originalSource = [int]$scanner.Properties.Item('3088').Value
        if (([int]$scanner.Properties.Item('3087').Value -band 1) -ne 0) {
            $scanner.Properties.Item('3088').Value = 1
        }
        $feeder = (([int]$scanner.Properties.Item('3088').Value -band 1) -ne 0)
    } catch { Write-Log "Скан: источник WIA по умолчанию: $($_.Exception.Message)" }
    try {
        $item = $scanner.Items.Item(1)
        # 6146 — тип изображения (1 цвет, 2 оттенки серого), 6147/6148 — разрешение; драйвер может их не принять.
        # 2.13.8: разрешение — наибольшее, что принимает сканер, не выше заданного ERP (до 600 dpi).
        $intent = if ($options.Color -eq 'color') { 1 } else { 2 }
        $best = $options.Dpi
        try { $best = Select-WiaDpi $item.Properties.Item('6147') $options.Dpi } catch {}
        foreach ($p in @(@(6146, $intent), @(6147, $best), @(6148, $best))) {
            try { $item.Properties.Item([string]$p[0]).Value = $p[1] } catch {}
        }
        $dpiX = $dpiY = $options.Dpi
        try { $dpiX = [double]$item.Properties.Item('6147').Value; $dpiY = [double]$item.Properties.Item('6148').Value } catch {}
        $pages = New-Object 'Collections.Generic.List[object]'
        do {
            try { $img = $item.Transfer('{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}') }
            catch {
                $cause = $_.Exception
                while ($cause) {
                    # WIA_ERROR_PAPER_EMPTY is normal only after a feeder page was read.
                    if ($feeder -and $pages.Count -gt 0 -and $cause.HResult -eq -2145320957) { break }
                    $cause = $cause.InnerException
                }
                if ($cause) { break }
                throw
            }
            $pages.Add((ConvertTo-ScanPage -Bytes ([byte[]]$img.FileData.BinaryData)))
        } while ($feeder)
        $fitted = Limit-ScanPages -Pages $pages.ToArray() -DpiX $dpiX -DpiY $dpiY
        return ConvertTo-ScanDocument -Pages $fitted.Pages -DpiX $fitted.DpiX -DpiY $fitted.DpiY
    } finally {
        if ($null -ne $originalSource) {
            try { $scanner.Properties.Item('3088').Value = $originalSource }
            catch { Write-Log "Скан: не удалось восстановить источник WIA: $($_.Exception.Message)" }
        }
    }
}

function Invoke-ScannerScan {
    param([string]$Address, [string]$Device, $Settings)
    if ($Address -and ((-not $Device) -or $Device -eq $Address)) {
        $scan = Invoke-EsclScan -Address $Address -Settings $Settings
        if ($scan.Mime -eq 'image/jpeg') {
            $dpi = (Get-ScanOptions $Settings).Dpi
            $fitted = Limit-ScanPages -Pages @((ConvertTo-ScanPage -Bytes $scan.Bytes)) -DpiX $dpi -DpiY $dpi
            return ConvertTo-ScanDocument -Pages $fitted.Pages -DpiX $fitted.DpiX -DpiY $fitted.DpiY
        }
        return $scan
    }
    return Invoke-WiaScan -Device $Device -Settings $Settings
}

# multipart/form-data байтами: тело бинарное, заголовки в UTF-8, CRLF.
function New-MultipartBody {
    param([string]$Boundary, [string]$FieldName, [string]$FileName, [string]$ContentType, [byte[]]$Bytes, $CaptureSettings)
    $ms = New-Object IO.MemoryStream
    $utf8 = New-Object Text.UTF8Encoding($false)
    $head = "--$Boundary`r`nContent-Disposition: form-data; name=`"$FieldName`"; filename=`"$FileName`"`r`nContent-Type: $ContentType`r`n`r`n"
    $h = $utf8.GetBytes($head)
    $ms.Write($h, 0, $h.Length)
    $ms.Write($Bytes, 0, $Bytes.Length)
    if ($null -ne $CaptureSettings) {
        $json = ConvertTo-Json -InputObject $CaptureSettings -Depth 4 -Compress
        $part = $utf8.GetBytes("`r`n--$Boundary`r`nContent-Disposition: form-data; name=`"capture_settings`"`r`nContent-Type: application/json; charset=utf-8`r`n`r`n$json")
        $ms.Write($part, 0, $part.Length)
    }
    $t = $utf8.GetBytes("`r`n--$Boundary--`r`n")
    $ms.Write($t, 0, $t.Length)
    # The comma keeps the byte[] whole: a bare `return` unrolls it into Object[] and the upload goes out as text (422).
    return ,$ms.ToArray()
}

function Send-ScanFile {
    param([string]$Url, [string]$AuthToken, [byte[]]$Bytes, [string]$FileName, [string]$ContentType, [string]$MachineId, $CaptureSettings)
    $boundary = 'frx' + [Guid]::NewGuid().ToString('N')
    [byte[]]$body = New-MultipartBody -Boundary $boundary -FieldName 'file' -FileName $FileName -ContentType $ContentType -Bytes $Bytes -CaptureSettings $CaptureSettings
    $headers = @{ Authorization = "Bearer $AuthToken" }
    if ($MachineId) { $headers['X-Agent-Machine-Id'] = $MachineId }
    Invoke-RestMethod -Method Post -Uri $Url -Body $body -ContentType "multipart/form-data; boundary=$boundary" `
        -Headers $headers -TimeoutSec 60 | Out-Null
}

# Один опрос заданий сканирования: 'idle' / 'done' / 'error'. Исключения наружу не выходят.
function Invoke-ScanPollOnce {
    param([string]$Base, [string]$AuthToken, [string]$ScannerAddress)
    $id = ''
    $machineId = Get-MachineId
    try {
        $claimBody = @{ host = $env:COMPUTERNAME; machine_id = $machineId; kinds = @('scan', 'vna') }
        if ($script:VnaControlInitialized -and -not $DryRun) {
            $sessionHeld = (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'owner.json')) -or
                (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'quarantine.json')) -or
                ($script:VnaWorker -and $script:VnaWorker.command)
            if ($sessionHeld) { $claimBody.kinds = @('vna_control') }
            # 2.15.2 (07.12.2026): while a session holds the PC the claim takes the same 120 s window as the heartbeat. With
            # 10 s the device probe started just before this claim never finished in time, the claim went without the serial,
            # the server refused it and the paused loop kept the next observation stale — the VNA was never claimed again.
            # The newest probe result always wins (a VNA gone since writes ready = false); the server checks the device too.
            $observation = if ($sessionHeld) { Get-VnaObservation -MaxAgeSec 120 } else { Get-VnaObservation }
            if ($observation -and $observation.ready) {
                if ($claimBody.kinds -notcontains 'vna_control') { $claimBody.kinds += 'vna_control' }
                $claimBody.observed_vna_serial = $observation.serial
            }
            # A configured UID can still poll for explicit connect/close after its observation expires.
            # This is routing identity only: it never renews the TTL or opens COM in the parent.
            $arinst = @((Read-AgentConfig $ConfigPath).arinstDevices | Where-Object {
                try { Assert-ArinstSerial $_.serial; $true } catch { $false }
            })
            if ($arinst.Count) {
                $serials = @($arinst | ForEach-Object { $_.serial })
                if ($claimBody.observed_vna_serial) { $serials = @($claimBody.observed_vna_serial) + $serials }
                if ($script:VnaWorker -and $script:VnaWorker.command) {
                    $claimBody.observed_vna_serial = $script:VnaWorker.command.instrument_serial
                } else {
                    $claimBody.observed_vna_serial = $serials[([int]$script:VnaPollIdentityIndex % $serials.Count)]
                    $script:VnaPollIdentityIndex = ([int]$script:VnaPollIdentityIndex + 1) % $serials.Count
                }
                if ($claimBody.kinds -notcontains 'vna_control') { $claimBody.kinds += 'vna_control' }
            }
        }
        $claim = Invoke-ErpApi -Url "$Base/api/stock/scan/agent/claim" -Body $claimBody -AuthToken $AuthToken
        $script:VnaPollAfterMs = $claim.poll_after_ms
        $script:ScanClaimError = ''
        if (-not $claim.job) { return 'idle' }
        if ($claim.job.kind -eq 'vna_control') {
            if ($DryRun) { throw 'ВАЦ: управление запрещено в пробном режиме' }
            $command = $claim.job
            [void][guid]::Parse($command.command_id); [void][guid]::Parse($command.session_id)
            if ($command.protocol_version -notin @(1,2,3) -or $command.id -cne $command.command_id -or
                ($command.protocol_version -eq 3 -and $command.source -cne 'arinst')) { throw 'ВАЦ: неподдерживаемый конверт команды' }
            if ($script:VnaWorker -and $script:VnaWorker.command) {
                if ($script:VnaWorker.command.command_id -cne $command.command_id) {
                    Stop-VnaWorker $script:VnaWorker 'ВАЦ: команда заменена сервером; выполнение неизвестно'
                } else { return 'active' }
            }
            $entry = Read-VnaJson (Get-VnaCommandPath $command)
            if ($entry) { [void](Get-VnaJournal $command); Sync-VnaReceipts $Base $AuthToken; return 'active' }
            # 2.15.0: a local restore is never killed mid-COM (that leaves a quarantine); it ends within 120 s and the
            # server hands the claimed command out again.
            if ($script:VnaWorker -and $script:VnaWorker.restore) { return 'active' }
            if ($script:VnaWorker) { Stop-VnaWorker $script:VnaWorker 'ВАЦ: проверка прибора завершена' }
            # 2.14.1: an owner.json of ANOTHER session is checked against the server now (not within 30 s), so a finished session's
            # leftover is released before this command — a new session must not inherit a stale ownership (review #1118).
            $staleOwner = Read-VnaJson (Join-Path (Get-VnaControlRoot) 'owner.json')
            if ($staleOwner -and [string]$staleOwner.session_id -cne [string]$command.session_id) {
                $script:VnaOwnerStatusNext = [DateTime]::MinValue
                try { Sync-VnaReceipts $Base $AuthToken } catch { Write-Log "ВАЦ: owner.json прежней сессии не проверен: $($_.Exception.Message)" }
            }
            Start-VnaWorker $Base $AuthToken $command
            return 'active'
        }
        $id = [string]$claim.job.id
        $device = [string]$claim.job.target_scanner
    } catch {
        $msg = $_.Exception.Message
        if ($msg -ne $script:ScanClaimError) { Write-Log "Скан: опрос заданий не удался: $msg"; $script:ScanClaimError = $msg }
        # 2.15.2: a server refusal (409 — e.g. the session's command waits for the VNA) is an answer, not a network failure:
        # the loop keeps its 3 s pace, so the probe and the claim stay in step; only failures back off (up to 30 s).
        if ((Get-ErpStatusCode $_.Exception) -eq 409) { return 'refused' }
        return 'error'
    }
    $how = if ($ScannerAddress) { "сканер $ScannerAddress (eSCL)" } elseif ($device) { "USB (WIA), выбран $device" } else { 'USB (WIA)' }
    Write-Log "Скан: задание $id, $how"
    $resultUrl = "$Base/api/stock/scan/agent/jobs/$id/result"
    try {
        if (($script:VnaWorker -and $script:VnaWorker.command) -or
            ($script:VnaControlInitialized -and (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'owner.json')))) {
            # P2 can fall through to scanner jobs even with kinds=['vna_control'].
            throw 'Сканирование отложено: ПК занят управляемой сессией ВАЦ; повторите после её завершения'
        }
        $scan = if ($claim.job.kind -eq 'vna') {
            if ($claim.job.source -eq 'arinst') { Invoke-ArinstCapture }
            elseif (-not $claim.job.source -or $claim.job.source -eq 's2vna') { Invoke-VnaCapture }
            else { throw 'Неизвестный источник ВАЦ — обновите агент ERP' }
        } elseif ($claim.job.settings) { Invoke-ScannerScan -Address $ScannerAddress -Device $device -Settings $claim.job.settings }
        else { Invoke-ScannerScan -Address $ScannerAddress -Device $device }
        $fileName = if ($scan.FileName) { $scan.FileName } else { "capture.$($scan.Ext)" }
        Send-ScanFile -Url $resultUrl -AuthToken $AuthToken -Bytes $scan.Bytes -FileName $fileName -ContentType $scan.Mime -MachineId $machineId -CaptureSettings $scan.CaptureSettings
        Write-Log "Скан отправлен: задание $id, $($scan.Bytes.Length) байт, $($scan.Mime)"
    } catch {
        $err = $_.Exception.Message
        Write-Log "Скан: ошибка задания ${id}: $err"
        try { Invoke-ErpApi -Url $resultUrl -Body @{ error = $err } -AuthToken $AuthToken -MachineId $machineId | Out-Null }
        catch { Write-Log "Скан: не удалось сообщить об ошибке: $($_.Exception.Message)" }
        return 'error'
    }
    return 'done'
}

# ---------------------------------------------------------------- Печать документов на МФУ (2.12.0)
# ERP отдаёт PDF (base64, SHA-256) заданию с попыткой attempt; агент рисует страницы движком PDF Windows (WinRT
# Windows.Data.Pdf, 300 dpi) и печатает их System.Drawing.Printing в очередь МФУ: страницы × копии подряд (разбор по
# копиям), страница в натуральную величину от угла листа, крупнее листа — уменьшается. Итог: spooled (Windows принял
# все страницы) или failed с причиной. Задание не повторяется: без ответа ERP пишет «не подтверждено».

function Initialize-PdfRenderer {
    if ($script:PdfAsTaskOperation) { return }
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    Add-Type -AssemblyName System.Drawing
    $null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
    $null = [Windows.Data.Pdf.PdfPageRenderOptions, Windows.Data.Pdf, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $methods = @([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 })
    $script:PdfAsTaskAction = $methods | Where-Object { -not $_.IsGenericMethod -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
    $script:PdfAsTaskOperation = $methods | Where-Object { $_.IsGenericMethod -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
}

function Wait-WinRt {
    param($Operation, [Type]$ResultType)
    $task = if ($ResultType) { $script:PdfAsTaskOperation.MakeGenericMethod($ResultType).Invoke($null, @($Operation)) }
        else { $script:PdfAsTaskAction.Invoke($null, @($Operation)) }
    if (-not $task.Wait(60000)) { throw 'Windows не открыл PDF за 60 с' }
    if ($ResultType) { return $task.Result }
}

function Open-PdfDocument {
    param([byte[]]$Bytes)
    Initialize-PdfRenderer
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $writer = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForWrite($stream)
    $writer.Write($Bytes, 0, $Bytes.Length)
    $writer.Flush()
    $stream.Seek(0)
    $document = Wait-WinRt ([Windows.Data.Pdf.PdfDocument]::LoadFromStreamAsync($stream)) ([Windows.Data.Pdf.PdfDocument])
    return @{ Document = $document; Stream = $stream; Writer = $writer }
}

# Страница PDF картинкой (Bitmap) и её размер в дюймах.
function ConvertFrom-PdfPage {
    param($Document, [int]$Index, [int]$Dpi = 300)
    $page = $Document.GetPage([uint32]$Index)
    $target = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    try {
        $options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
        $options.DestinationWidth = [uint32][Math]::Max(1, [Math]::Round($page.Size.Width * $Dpi / 96))
        $options.DestinationHeight = [uint32][Math]::Max(1, [Math]::Round($page.Size.Height * $Dpi / 96))
        Wait-WinRt ($page.RenderToStreamAsync($target, $options))
        $png = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($target.GetInputStreamAt(0))
        $copy = New-Object IO.MemoryStream
        try { $png.CopyTo($copy) } finally { $png.Dispose() }
        $copy.Position = 0
        $image = [Drawing.Image]::FromStream($copy)
        return @{ Image = $image; Stream = $copy; WidthIn = $page.Size.Width / 96; HeightIn = $page.Size.Height / 96 }
    } finally {
        $target.Dispose(); $page.Dispose()
    }
}

# Прямоугольник страницы на листе в сотых дюйма от физического угла листа; крупнее листа — уменьшается.
function Get-PrintRectangle {
    param([double]$WidthIn, [double]$HeightIn, [double]$PaperWidth, [double]$PaperHeight, [double]$HardX, [double]$HardY)
    $width = $WidthIn * 100; $height = $HeightIn * 100
    $scale = [Math]::Min([double]1, [Math]::Min($PaperWidth / $width, $PaperHeight / $height))  # [double]: an int 1 picks Min(int, int)
    return New-Object Drawing.RectangleF ([single](-$HardX)), ([single](-$HardY)), ([single]($width * $scale)), ([single]($height * $scale))
}

# Пока документ печатается, главный цикл стоит: не реже раза в 30 с агент продлевает задание и шлёт отчёт серверу
# (иначе через 3 мин МФУ «не на связи», через 5 мин задание «не подтверждено»). Сбой связи печать не прерывает.
$script:DocumentProgressEverySec = 30
function Invoke-DocumentProgress {
    param([hashtable]$State, [scriptblock]$OnProgress)
    if (-not $OnProgress -or [DateTime]::UtcNow -lt $State.nextProgress) { return }
    $State.nextProgress = [DateTime]::UtcNow.AddSeconds($script:DocumentProgressEverySec)
    try { & $OnProgress } catch { Write-Log "Печать документа: продление не ушло: $($_.Exception.Message)" }
}

# Наибольшее разрешение очереди (Custom с наибольшим X, иначе High) и с каким рисовать страницы: 300…600 dpi.
function Select-PrintResolution {
    param([object[]]$Resolutions)
    $custom = @($Resolutions | Where-Object { [string]$_.Kind -eq 'Custom' -and [int]$_.X -gt 0 } | Sort-Object { [int]$_.X } -Descending)
    $best = if ($custom.Count) { $custom[0] } else { @($Resolutions | Where-Object { [string]$_.Kind -eq 'High' })[0] }
    $dpi = if ($best -and [int]$best.X -gt 0) { [Math]::Min(600, [Math]::Max(300, [int]$best.X)) } else { 300 }
    if ($best -and [int]$best.X -le 0) { $dpi = 600 }
    return @{ Resolution = $best; Dpi = $dpi }
}

function Invoke-DocumentPrint {
    param([string]$PrinterName, [byte[]]$Bytes, [int]$Copies, [string]$Title, [string]$ToFile, [int]$ExpectedPages, [scriptblock]$OnProgress,
        [switch]$Duplex, [switch]$Color, [string]$JobId)
    Add-Type -AssemblyName System.Drawing
    $opened = Open-PdfDocument -Bytes $Bytes
    $document = $opened.Document
    $pages = [int]$document.PageCount
    $print = New-Object Drawing.Printing.PrintDocument
    $state = @{ next = 0; total = $pages * [Math]::Max(1, $Copies); failure = $null; printed = 0; dpi = 300
        nextProgress = [DateTime]::UtcNow.AddSeconds($script:DocumentProgressEverySec) }
    try {
        if ($pages -lt 1) { throw 'В PDF нет страниц' }
        # ERP проверил страницы (pypdf) и ограничил листы; Windows видит другое число — не печатаем ничего.
        if ($ExpectedPages -gt 0 -and $pages -ne $ExpectedPages) {
            throw "Windows видит в PDF $pages стр., а ERP — ${ExpectedPages}: документ не напечатан, сохраните PDF заново и отправьте снова"
        }
        $print.PrinterSettings.PrinterName = $PrinterName
        if (-not $print.PrinterSettings.IsValid) { throw "Очередь Windows «$PrinterName» не найдена" }
        # 2.13.7: паспорт ОТК — двусторонний лист (переворот по длинной стороне) в цвете, если драйвер умеет.
        if ($Duplex -and $print.PrinterSettings.CanDuplex) { $print.PrinterSettings.Duplex = [Drawing.Printing.Duplex]::Vertical }
        # 2.13.8: цвет или ч/б — как выбрано в ERP; наибольшее разрешение принтера, страницы рисуются с ним (до 600 dpi).
        $print.DefaultPageSettings.Color = [bool]$Color
        $chosen = Select-PrintResolution @($print.PrinterSettings.PrinterResolutions)
        if ($chosen.Resolution) { $print.DefaultPageSettings.PrinterResolution = $chosen.Resolution }
        $state.dpi = $chosen.Dpi
        # Только для проверки на ПК разработчика: «Microsoft Print to PDF» без окна выбора файла.
        if ($ToFile) { $print.PrinterSettings.PrintToFile = $true; $print.PrinterSettings.PrintFileName = $ToFile }
        # 2.15.1: знак задания в имени документа — агент узнаёт его в очереди Windows (Get-QueuedErpJobIds).
        $print.DocumentName = "ERP: $(Get-ErpPrintMark $JobId) · $Title"  # знак первым: драйвер может обрезать длинное имя
        $print.PrintController = New-Object Drawing.Printing.StandardPrintController
        $print.add_QueryPageSettings({
            param($sender, $e)
            try {
                $size = $document.GetPage([uint32]($state.next % $pages)).Size
                $e.PageSettings.Landscape = $size.Width -gt $size.Height
            } catch { $state.failure = $_.Exception.Message }
        })
        $print.add_PrintPage({
            param($sender, $e)
            $page = $null
            try {
                if ($state.failure) { throw $state.failure }
                $page = ConvertFrom-PdfPage -Document $document -Index ($state.next % $pages) -Dpi $state.dpi
                $bounds = $e.PageBounds
                $rect = Get-PrintRectangle $page.WidthIn $page.HeightIn $bounds.Width $bounds.Height $e.PageSettings.HardMarginX $e.PageSettings.HardMarginY
                $e.Graphics.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $e.Graphics.DrawImage($page.Image, $rect)
                $state.printed++
                $state.next++
                Invoke-DocumentProgress $state $OnProgress
                $e.HasMorePages = $state.next -lt $state.total
            } catch {
                $state.failure = $_.Exception.Message
                $e.HasMorePages = $false
                $e.Cancel = $true
            } finally {
                if ($page) { $page.Image.Dispose(); $page.Stream.Dispose() }
            }
        })
        $print.Print()
        if ($state.failure) { throw "Печать прервана на листе $($state.printed + 1) из $($state.total): $($state.failure)" }
        return $state.printed
    } finally {
        $print.Dispose()
        $opened.Writer.Dispose(); $opened.Stream.Dispose()
    }
}

# 2.13.7: SumatraPDF печатает PDF сам, без окна, с настройками принтера — паспорт ОТК двусторонним цветным листом.
# SumatraPDF печатает паспорт только из двух мест: sumatraPath в config.json или своя папка агента (рядом с config.json).
# Перед каждой печатью SHA-256 программы сверяется с закреплённым значением (Get-FileHash): не совпал — SumatraPDF не
# запускается, паспорт печатается движком Windows. Нет программы в своей папке — агент скачивает переносную версию с
# официального сайта, сверяет SHA-256 архива и программы и только тогда кладёт её к себе; не вышло — повтор через час.
$script:SumatraZipUrl = 'https://www.sumatrapdfreader.org/dl/rel/3.5.2/SumatraPDF-3.5.2-64.zip'
$script:SumatraZipSha256 = '66ccb395c9184dce6822dfbb9970c877383b3ead6d9417b5106a844aac512989'
$script:SumatraExeSha256 = '290e4aa7ed64c728138711c011e89aab7aa48dbc1ae430371dc2be4100b92bf0'
$script:SumatraRetryAfter = [DateTime]::MinValue

function Get-SumatraRoot { return Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'SumatraPDF' }

function Save-SumatraZip {
    param([string]$Url, [string]$OutFile)
    Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing -TimeoutSec 180
}

function Test-SumatraHash {
    param([string]$Path, [string]$Expected)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -eq $Expected
}

function Install-SumatraPdf {
    $root = Get-SumatraRoot
    $exe = Join-Path $root 'SumatraPDF.exe'
    if (-not (Test-Path -LiteralPath $root)) { New-Item -ItemType Directory -Path $root -Force | Out-Null }
    $zip = Join-Path $root 'download.zip'
    $unpacked = Join-Path $root 'download'
    try {
        Remove-Item -LiteralPath $unpacked -Recurse -Force -ErrorAction SilentlyContinue
        Save-SumatraZip -Url $script:SumatraZipUrl -OutFile $zip
        if (-not (Test-SumatraHash $zip $script:SumatraZipSha256)) { throw 'SHA-256 архива SumatraPDF не совпал с закреплённым' }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $unpacked)
        $found = Get-ChildItem -LiteralPath $unpacked -Filter 'SumatraPDF*.exe' -File | Select-Object -First 1
        if (-not $found) { throw 'В архиве SumatraPDF нет программы' }
        if (-not (Test-SumatraHash $found.FullName $script:SumatraExeSha256)) { throw 'SHA-256 программы SumatraPDF не совпал с закреплённым' }
        Move-Item -LiteralPath $found.FullName -Destination $exe -Force
        Write-Log "SumatraPDF скачан и проверен: $exe"
        return $exe
    } finally {
        Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $unpacked -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Find-SumatraPdf {
    if ($script:SumatraPath) {
        if (-not (Test-Path -LiteralPath $script:SumatraPath -PathType Leaf)) { Write-Log "sumatraPath: нет файла $($script:SumatraPath)"; return '' }
        if (Test-SumatraHash $script:SumatraPath $script:SumatraExeSha256) { return $script:SumatraPath }
        Write-Log "sumatraPath: SHA-256 $($script:SumatraPath) не совпал с закреплённым — SumatraPDF не запускается"
        return ''
    }
    $own = Join-Path (Get-SumatraRoot) 'SumatraPDF.exe'
    if (Test-Path -LiteralPath $own -PathType Leaf) {
        if (Test-SumatraHash $own $script:SumatraExeSha256) { return $own }
        Write-Log "SumatraPDF в папке агента изменён (SHA-256 не совпал) — удаляю и скачиваю заново"
        Remove-Item -LiteralPath $own -Force -ErrorAction SilentlyContinue
    }
    if ([DateTime]::UtcNow -lt $script:SumatraRetryAfter) { return '' }
    try { return Install-SumatraPdf }
    catch {
        $script:SumatraRetryAfter = [DateTime]::UtcNow.AddHours(1)
        Write-Log "SumatraPDF не скачан: $($_.Exception.Message). Паспорт печатается движком Windows"
        return ''
    }
}

function Get-SumatraSettings {
    param([int]$Copies, [switch]$Duplex, [switch]$Color)
    # 2.13.8: цвет задаётся всегда — color или monochrome (иначе драйвер решает сам).
    $parts = @(if ($Duplex) { 'duplexlong' }; if ($Color) { 'color' } else { 'monochrome' }; if ($Copies -gt 1) { "${Copies}x" })
    return ($parts -join ',')
}

function Start-SumatraProcess {
    param([string]$Exe, [string[]]$Arguments)
    return Start-Process -FilePath $Exe -ArgumentList $Arguments -PassThru -WindowStyle Hidden
}

$script:SumatraTimeoutSec = 300
function Invoke-SumatraPrint {
    param([string]$Exe, [string]$PrinterName, [byte[]]$Bytes, [int]$Copies, [string]$Title, [scriptblock]$OnProgress,
        [switch]$Duplex, [switch]$Color, [string]$JobId)
    # Имя очереди уходит в командную строку в кавычках: кавычка в нём сломала бы аргументы — не печатаем.
    if ($PrinterName.Contains('"')) { throw "Имя принтера «$PrinterName» содержит кавычку — SumatraPDF его не получит" }
    # 2.15.1: имя файла — имя документа в очереди Windows; в нём id задания ERP (Get-QueuedErpJobIds).
    # Случайный хвост: повтор того же задания не упирается в файл, ещё занятый прерванным SumatraPDF.
    $file = Join-Path ([IO.Path]::GetTempPath()) ((Get-ErpPrintMark $JobId) + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6) + '.pdf')
    [IO.File]::WriteAllBytes($file, $Bytes)
    try {
        $settings = Get-SumatraSettings -Copies $Copies -Duplex:$Duplex -Color:$Color
        $arguments = @('-print-to', ('"' + $PrinterName + '"'))
        if ($settings) { $arguments += @('-print-settings', ('"' + $settings + '"')) }
        $arguments += @('-silent', '-exit-when-done', ('"' + $file + '"'))
        $process = Start-SumatraProcess -Exe $Exe -Arguments $arguments
        $state = @{ nextProgress = [DateTime]::UtcNow.AddSeconds($script:DocumentProgressEverySec) }
        $deadline = [DateTime]::UtcNow.AddSeconds($script:SumatraTimeoutSec)
        while (-not $process.WaitForExit(1000)) {
            Invoke-DocumentProgress $state $OnProgress
            if ([DateTime]::UtcNow -gt $deadline) {
                try { $process.Kill() } catch {}
                throw "SumatraPDF не закончил печать «$Title» за $($script:SumatraTimeoutSec) с"
            }
        }
        if ($process.ExitCode -ne 0) { throw "SumatraPDF не напечатал «$Title» (код $($process.ExitCode))" }
    } finally {
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}

function Send-DocumentLease {
    param([string]$Base, [string]$AuthToken, [string]$MachineId, $Job)
    $body = @{ machine_id = $MachineId; attempt = [string]$Job.attempt }
    Invoke-ErpApi -Url "$Base/api/stock/documents/agent/jobs/$($Job.id)/lease" -Body $body -AuthToken $AuthToken -MachineId $MachineId | Out-Null
}

function Send-DocumentResult {
    param([string]$Base, [string]$AuthToken, [string]$MachineId, $Job, [string]$Outcome, [string]$Message)
    $body = @{ machine_id = $MachineId; attempt = [string]$Job.attempt; outcome = $Outcome; message = $Message }
    Invoke-ErpApi -Url "$Base/api/stock/documents/agent/jobs/$($Job.id)/result" -Body $body -AuthToken $AuthToken -MachineId $MachineId | Out-Null
}

# Один опрос очереди документов: 'idle' / 'done' / 'error'. Нет очереди документов — сервер не спрашиваем.
function Invoke-DocumentPollOnce {
    param([string]$Base, [string]$AuthToken, [switch]$DryRun)
    $printers = @($script:HeartbeatDevices.printers | Where-Object { $_ -and $_.kind -eq 'document' -and $_.present } | ForEach-Object { [string]$_.name })
    if (-not $printers.Count) { return 'idle' }
    $machineId = Get-MachineId
    # Большой PDF (до 20 МБ) идёт в ответе base64 — дольше обычного запроса.
    $claim = Invoke-ErpApi -Url "$Base/api/stock/documents/agent/claim" -Body @{ machine_id = $machineId; printers = $printers } `
        -AuthToken $AuthToken -MachineId $machineId -TimeoutSec 120
    $job = $claim.job
    if (-not $job) { return 'idle' }
    $outcome = 'failed'; $message = ''
    try {
        if ($printers -notcontains [string]$job.printer) { throw "Очередь «$($job.printer)» не на этом ПК" }
        $bytes = [Convert]::FromBase64String([string]$job.pdf_b64)
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $digest = -join ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') }) } finally { $sha.Dispose() }
        if ($digest -ne [string]$job.sha256) { throw 'PDF пришёл повреждённым (SHA-256 не совпал)' }
        $copies = [Math]::Max(1, [int]$job.copies)
        if ($DryRun) {
            $message = 'dry run'
            Write-Log "DRY RUN: документ $($job.id) «$($job.title)», $($job.pages) стр. × $copies — печать пропущена"
        } else {
            # Вызывается из печати, пока эта функция ждёт её: $Base, $job и прочие видны из её области.
            $progress = {
                try { Send-Heartbeat -Base $Base -AuthToken $AuthToken -Cached } catch { Write-Log "Отчёт серверу не ушёл: $($_.Exception.Message)" }
                Send-DocumentLease -Base $Base -AuthToken $AuthToken -MachineId $machineId -Job $job
            }
            # 2.13.8: любой документ — SumatraPDF (цвет / ч/б из ERP); прежний сервер цвета не присылает — цветная.
            $duplex = [bool]$job.duplex; $color = if ($null -eq $job.color) { $true } else { [bool]$job.color }
            $sumatra = Find-SumatraPdf
            if ($sumatra) {
                Invoke-SumatraPrint -Exe $sumatra -PrinterName ([string]$job.printer) -Bytes $bytes -Copies $copies -Title ([string]$job.title) `
                    -OnProgress $progress -Duplex:$duplex -Color:$color -JobId ([string]$job.id)
                $sheets = [int]$job.pages * $copies
            } else {
                $sheets = Invoke-DocumentPrint -PrinterName ([string]$job.printer) -Bytes $bytes -Copies $copies -Title ([string]$job.title) `
                    -ExpectedPages ([int]$job.pages) -OnProgress $progress -Duplex:$duplex -Color:$color -JobId ([string]$job.id)
            }
            $outcome = 'spooled'
            $how = if ($sumatra) { ', SumatraPDF' } else { '' }
            $how += if ($duplex) { ', двусторонняя' } else { '' }
            $how += if ($color) { ', цветная' } else { ', ч/б' }
            Write-Log "Документ отправлен на печать: $($job.id) «$($job.title)», страниц $sheets, очередь «$($job.printer)»$how"
        }
    } catch {
        $message = $_.Exception.Message
        Write-Log "Печать документа $($job.id) не удалась: $message"
    }
    Send-DocumentResult -Base $Base -AuthToken $AuthToken -MachineId $machineId -Job $job -Outcome $outcome -Message $message
    return $(if ($outcome -eq 'spooled') { 'done' } else { 'error' })
}

# -TestScan: один скан выбранным способом в файл, без ERP.
function Invoke-TestScan {
    param([string]$ScannerAddress, [string]$Dir)
    if (-not $Dir) { $Dir = Join-Path $env:ProgramData 'FraxisPrintAgent' }
    if (-not (Test-Path $Dir)) { New-Item -ItemType Directory -Path $Dir -Force | Out-Null }
    try {
        if ($ScannerAddress) {
            $caps = Get-EsclCapabilities -Address $ScannerAddress
            $line = if ($caps) { "возможности сканера - $caps" } else { "/eSCL/ScannerCapabilities на $ScannerAddress не отвечает" }
            Write-Log "Скан: $line"
            Write-Host $line
        }
        Write-Host 'Положите лист на стекло, сканирую...'
        $scan = Invoke-ScannerScan -Address $ScannerAddress
        $path = Join-Path $Dir "test-scan.$($scan.Ext)"
        [IO.File]::WriteAllBytes($path, $scan.Bytes)
        Write-Log "Скан: тест, $($scan.Bytes.Length) байт сохранено в $path"
        Write-Host "Готово: $path ($($scan.Bytes.Length) байт)"
    } catch {
        Write-Log "Скан: ошибка теста: $($_.Exception.Message)"
        Write-Host "Ошибка: $($_.Exception.Message)"
        throw
    }
}

# VNA control stays in this file: the existing release API ships one hashed script.
function Get-VnaControlRoot {
    $root = Join-Path (Split-Path -Parent ([IO.Path]::GetFullPath($ConfigPath))) 'vna-control'
    [void][IO.Directory]::CreateDirectory($root)
    return $root
}
# 2.14.1: owner.json читают и пишут разные потоки агента (цикл связи, исполнитель команд): чтение «занято другим процессом»
# в момент замены файла. Читаем с общим доступом (чтение/запись/удаление) и повторяем при IOException; запись — во
# временный файл и замена, тоже с повтором.
function Invoke-VnaFileRetry {
    param([scriptblock]$Action, [int]$Attempts = 8)
    for ($attempt = 1; ; $attempt++) {
        try { return (& $Action) }
        catch {
            $inner = $_.Exception
            while ($inner.InnerException -and -not ($inner -is [IO.IOException] -or $inner -is [UnauthorizedAccessException])) { $inner = $inner.InnerException }
            $transient = $inner -is [IO.IOException] -or $inner -is [UnauthorizedAccessException]
            if (-not $transient -or $attempt -ge $Attempts) { throw }
            Start-Sleep -Milliseconds (20 * $attempt)
        }
    }
}
function Write-VnaJson {
    param([string]$Path, $Value)
    $tmp = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    $json = ConvertTo-Json -InputObject $Value -Depth 70 -Compress
    $stream = [IO.File]::Open($tmp, 'CreateNew', 'Write', 'None')
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($json)
        $stream.Write($bytes, 0, $bytes.Length); $stream.Flush($true)
    } finally { $stream.Dispose() }
    try {
        Invoke-VnaFileRetry {
            if ([IO.File]::Exists($Path)) { [IO.File]::Replace($tmp, $Path, [NullString]::Value) }
            else { [IO.File]::Move($tmp, $Path) }
        }
    } catch {
        [IO.File]::Delete($tmp)
        throw
    }
}
function Read-VnaJson {
    param([string]$Path)
    $text = Invoke-VnaFileRetry {
        if (-not [IO.File]::Exists($Path)) { return $null }
        $stream = [IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite, Delete')
        try { return (New-Object IO.StreamReader($stream, [Text.Encoding]::UTF8)).ReadToEnd() } finally { $stream.Dispose() }
    }
    if ($null -eq $text) { return $null }
    return ($text | ConvertFrom-Json)
}
function Get-VnaDigest {
    param([string]$Text)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)))).Replace('-', '').ToLowerInvariant() }
    finally { $hash.Dispose() }
}
function ConvertTo-VnaCanonical {
    param($Value)
    # Stable local fingerprints. Registry fingerprints are pinned in the commissioned manifest,
    # rather than recomputed with PowerShell's different JSON number/Unicode serialization.
    if ($null -eq $Value) { return 'null' }
    if ($Value -is [Collections.IDictionary] -or $Value -is [pscustomobject]) {
        $names = if ($Value -is [Collections.IDictionary]) { @($Value.Keys) } else { @($Value.PSObject.Properties.Name) }
        $parts = foreach ($name in ($names | Sort-Object -CaseSensitive)) {
            (ConvertTo-Json -InputObject ([string]$name) -Compress) + ':' + (ConvertTo-VnaCanonical $Value.$name)
        }
        return '{' + ($parts -join ',') + '}'
    }
    if ($Value -is [Collections.IEnumerable] -and $Value -isnot [string]) {
        $parts = foreach ($item in $Value) { ConvertTo-VnaCanonical $item }
        return '[' + ($parts -join ',') + ']'
    }
    return (ConvertTo-Json -InputObject $Value -Compress -Depth 5)
}
function Assert-VnaEqual {
    param($Actual, $Expected, [string]$Label)
    if ((ConvertTo-VnaCanonical $Actual) -cne (ConvertTo-VnaCanonical $Expected)) {
        # COM numeric Variants may be integer or double for the same exact value.
        if ($Actual -is [ValueType] -and $Expected -is [ValueType] -and
            $Actual -isnot [bool] -and $Expected -isnot [bool] -and [double]$Actual -eq [double]$Expected) { return }
        throw "ВАЦ: проверка чтением не совпала: $Label"
    }
}
function Get-VnaSerial {
    param($Application)
    $parts = ([string]$Application.Name).Split(',')
    if (-not $Application.Ready -or $parts.Count -ne 4 -or -not $parts[2].Trim()) { throw 'ВАЦ: прибор не готов или серийный номер не прочитан' }
    return $parts[2].Trim()
}
function Test-VnaNormalToken {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return -not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
function New-VnaDeviceMutex {
    param([string]$Serial)
    return New-Object Threading.Mutex($false, ('Global\FraxisVna-' + (Get-VnaDigest $Serial)))
}
function Invoke-S2Io {
    param($Scpi, [string]$Path, [ValidateSet('get','set','call')][string]$Mode = 'get', $Value)
    # 2.13.6: the worker notes the COM call in progress, so a timeout names the call S2VNA did not answer.
    if ($script:S2ComTracePath) { try { [IO.File]::WriteAllText($script:S2ComTracePath, "$Mode $Path") } catch {} }
    # Paths are fixed driver literals; no command envelope can supply a COM path.
    $parts = $Path.Split('.'); $node = $Scpi
    for ($i = 0; $i -lt $parts.Count; $i++) {
        $part = $parts[$i]; $last = $i -eq $parts.Count - 1
        if ($part -match '^([A-Za-z0-9]+)\(([0-9]+)(?:,([12]))?\)$') {
            $member = $Matches[1]; $index = [int]$Matches[2]; $secondIndex = $Matches[3]
            if ($last -and $Mode -eq 'set') {
                $arguments = @($index); if ($secondIndex) { $arguments += [int]$secondIndex }; $arguments += ,$Value
                $node.GetType().InvokeMember($member, [Reflection.BindingFlags]::SetProperty, $null, $node, $arguments) | Out-Null
                return
            }
            $node = if ($secondIndex) { $node.$member($index, [int]$secondIndex) } else { $node.$member($index) }
        } elseif (-not $last) { $node = $node.$part }
        elseif ($Mode -eq 'set') { $node.$part = $Value; return }
        elseif ($Mode -eq 'call') { $node.$part() | Out-Null; return }
        else { return $node.$part }
    }
    return $node
}
function Set-S2Checked {
    param($Scpi, [string]$Path, $Value)
    Invoke-S2Io $Scpi $Path set $Value
    Assert-VnaEqual (Invoke-S2Io $Scpi $Path) $Value $Path
}
function Set-S2Ports {
    param($Scpi, [string]$Path, [int[]]$Ports)
    # Never retry an acquisition after an arbitrary COM exception: it may have executed.
    # The commissioned int[] Variant binding is used once. Ambiguous errors require recovery.
    Invoke-S2Io $Scpi $Path set ([int[]]$Ports)
}
function Invoke-S2KitFile {
    param($Scpi, [ValidateSet('STORe','LOAD')][string]$Direction, [int]$Slot, [string]$Path)
    $target = $Scpi.MMEMory.$Direction
    $target.GetType().InvokeMember('CKIT', [Reflection.BindingFlags]::SetProperty, $null, $target, @($Slot, $Path)) | Out-Null
}
function Get-S2ManualDefinition {
    param($Scpi, $Kit, $Profile)
    $prefix = 'SENSe(1).CORRection.COLLect.CKIT'
    Set-S2Checked $Scpi "$prefix.SELect" ([int]$Kit.slot)
    Assert-VnaEqual (Invoke-S2Io $Scpi "$prefix.LABel") $Kit.definition.label 'название набора SOLT'
    $actualStandards = @()
    foreach ($standard in @($Kit.definition.standards)) {
        if ($standard.index -lt 1 -or $standard.index -gt 100 -or $standard.properties.TYPE -cnotin @('OPEN','SHORT','LOAD','THRU')) { throw 'ВАЦ: неверный манифест мер SOLT' }
        $required = @('LABel','TYPE','FMINimum','FMAXimum','DELay','LOSS','Z0')
        if ($standard.properties.TYPE -ceq 'OPEN') { $required += @('C0','C1','C2','C3') }
        if ($standard.properties.TYPE -ceq 'SHORT') { $required += @('L0','L1','L2','L3') }
        $values = [ordered]@{}
        foreach ($property in $required) {
            if ($null -eq $standard.properties.$property) { throw 'ВАЦ: неполное определение меры SOLT' }
            $value = Invoke-S2Io $Scpi "$prefix.STAN($($standard.index)).$property"
            Assert-VnaEqual $value $standard.properties.$property ('мера SOLT ' + $property)
            $values[$property] = $value
        }
        if ($values.FMINimum -gt $Profile.start_hz -or $values.FMAXimum -lt $Profile.stop_hz -or $values.Z0 -ne 50) { throw 'ВАЦ: мера SOLT не покрывает профиль' }
        $actualStandards += @{ index = [int]$standard.index; properties = $values }
    }
    if (-not $actualStandards.Count) { throw 'ВАЦ: манифест SOLT пуст' }
    return @{ label = $Kit.definition.label; standards = $actualStandards }
}
function Get-S2TraceState {
    param($Scpi)
    $paths = @('FORMat','SMOothing.STATe','MATH.FUNCtion','CONVersion.STATe','FILTer.GATE.TIME.STATe',
        'LIMit.DATA','LIMit.DISPlay.STATe','CORRection.STATus')
    $state = [ordered]@{}
    foreach ($path in $paths) { $state[$path] = Invoke-S2Io $Scpi ('CALCulate(1).SELected.' + $path) }
    return $state
}
function Get-S2State {
    param($Scpi)
    $paths = @('SENSe(1).SWEep.TYPE','SENSe(1).SWEep.POINts','SENSe(1).FREQuency.STARt','SENSe(1).FREQuency.STOP',
        'SENSe(1).BANDwidth.RESolution','SENSe(1).AVERage.STATe','SENSe(1).AVERage.COUNt',
        'SENSe(1).CORRection.IMPedance.INPut.MAGNitude','SENSe(1).CORRection.STATe',
        'SENSe(1).CORRection.COLLect.CKIT.SELect','SENSe(1).CORRection.COLLect.CKIT.LABel',
        'SENSe(1).CORRection.TRIGger.FREE.STATe','INITiate(1).CONTinuous','TRIGger.SEQuence.SOURce',
        'MMEMory.STORe.STYPe','CALCulate(1).FSIMulator.STATe','CALCulate(1).PARameter(1).COUNt')
    foreach ($port in 1,2) {
        foreach ($tail in 'COUPle','LEVel.IMMediate.AMPLitude','LEVel.SLOPe.STATe') { $paths += "SOURce(1).POWer.PORT($port).$tail" }
    }
    $values = [ordered]@{}
    foreach ($path in $paths) { $values[$path] = Invoke-S2Io $Scpi $path }
    $selected = [int](Invoke-S2Io $Scpi 'SERVice.CHANnel(1).TRACe(1).ACTive')
    $count = [int]$values['CALCulate(1).PARameter(1).COUNt']
    if ($count -lt 1 -or $count -gt 16 -or $selected -lt 1 -or $selected -gt $count) { throw 'ВАЦ: невозможно сохранить набор трасс' }
    $traces = @()
    try {
        for ($traceIndex = 1; $traceIndex -le $count; $traceIndex++) {
            $parameter = Invoke-S2Io $Scpi "CALCulate(1).PARameter($traceIndex).DEFine"
            Invoke-S2Io $Scpi "CALCulate(1).PARameter($traceIndex).SELect" call
            $traces += @{ parameter = $parameter; settings = (Get-S2TraceState $Scpi) }
        }
    } finally { Invoke-S2Io $Scpi "CALCulate(1).PARameter($selected).SELect" call }
    Assert-VnaEqual (Invoke-S2Io $Scpi 'SERVice.CHANnel(1).TRACe(1).ACTive') $selected 'выбранная трасса после чтения состояния'
    return @{ values = $values; selected = $selected; traces = $traces }
}
function Get-S2ProfileWrites {
    param($Profile)
    $writes = [ordered]@{
        'SENSe(1).SWEep.TYPE' = 'LIN'; 'SENSe(1).FREQuency.STARt' = $Profile.start_hz
        'SENSe(1).FREQuency.STOP' = $Profile.stop_hz; 'SENSe(1).SWEep.POINts' = $Profile.points
        'SENSe(1).BANDwidth.RESolution' = $Profile.if_bandwidth_hz; 'SENSe(1).AVERage.STATe' = $false
        'SENSe(1).CORRection.IMPedance.INPut.MAGNitude' = 50; 'SOURce(1).POWer.PORT(1).COUPle' = $false
        # Port extension shifts the reference plane after calibration: always off, as tools/vna-measure set it.
        'SENSe(1).CORRection.EXTension.STATe' = $false
    }
    foreach ($port in 1,2) {
        $writes["SOURce(1).POWer.PORT($port).LEVel.IMMediate.AMPLitude"] = $Profile.power_dbm
        $writes["SOURce(1).POWer.PORT($port).LEVel.SLOPe.STATe"] = $false
    }
    $writes['CALCulate(1).PARameter(1).COUNt'] = @($Profile.traces).Count
    $writes['CALCulate(1).FSIMulator.STATe'] = $false
    return $writes
}
function Test-S2Slope {
    param($Scpi, [string]$Path)
    # 2.12.2: S2VNA 26.2.2 at СИ.002 has no per-port power slope — SOURce(1).POWer.PORT(n).LEVel exposes only IMMediate;
    # reading the path gives null, writing threw «The property 'STATe' cannot be found» and failed every apply_profile.
    # The slope write/check runs only where the instrument has it; no other missing property is tolerated.
    $parent = $Path.Substring(0, $Path.LastIndexOf('.'))
    try { $node = Invoke-S2Io $Scpi $parent } catch { return $false }
    return $null -ne $node -and @($node | Get-Member -Name 'STATe' -ErrorAction SilentlyContinue).Count -gt 0
}
function Assert-S2Profile {
    param($Scpi, $Profile, [switch]$Apply, [switch]$CheckOnly)
    if ($Profile.sweep -cne 'LIN' -or $Profile.impedance_ohm -ne 50 -or $Profile.averaging -ne $false -or
        $Profile.smoothing -ne $false -or $Profile.processing -cne 'off' -or $Profile.start_hz -le 0 -or
        $Profile.stop_hz -le $Profile.start_hz -or $Profile.points -lt 2 -or $Profile.points -gt 200001 -or
        $Profile.if_bandwidth_hz -lt 1 -or $Profile.if_bandwidth_hz -gt 1000 -or
        $Profile.power_dbm -lt -30 -or $Profile.power_dbm -gt 0 -or
        @($Profile.traces).Count -notin @(1,4) -or @($Profile.traces | Select-Object -Unique).Count -ne @($Profile.traces).Count -or
        @($Profile.traces | Where-Object { $_ -cnotin @('S11','S21','S12','S22') }).Count) { throw 'ВАЦ: недопустимый профиль' }
    foreach ($number in @($Profile.start_hz,$Profile.stop_hz,$Profile.points,$Profile.if_bandwidth_hz,$Profile.power_dbm,$Profile.vswr_limit)) {
        if ([double]::IsNaN([double]$number) -or [double]::IsInfinity([double]$number)) { throw 'ВАЦ: недопустимое число профиля' }
    }
    if ($Apply -or $CheckOnly) {
        if ($Profile.points -gt (Invoke-S2Io $Scpi 'SERVice.SWEep.POINts') -or
            $Profile.start_hz -lt (Invoke-S2Io $Scpi 'SERVice.SWEep.FREQuency.MINimum') -or
            $Profile.stop_hz -gt (Invoke-S2Io $Scpi 'SERVice.SWEep.FREQuency.MAXimum')) { throw 'ВАЦ: профиль превышает возможности прибора' }
        if ($CheckOnly) { return }
        Invoke-S2Io $Scpi 'ABORt' call
        Set-S2Checked $Scpi 'INITiate(1).CONTinuous' $false
    }
    $writes = Get-S2ProfileWrites $Profile
    foreach ($path in $writes.Keys) {
        if ($path -like '*.LEVel.SLOPe.STATe' -and -not (Test-S2Slope $Scpi $path)) { continue }
        if ($Apply) { Set-S2Checked $Scpi $path $writes[$path] }
        else { Assert-VnaEqual (Invoke-S2Io $Scpi $path) $writes[$path] $path }
    }
    for ($traceIndex = 1; $traceIndex -le @($Profile.traces).Count; $traceIndex++) {
        $parameter = [string]$Profile.traces[$traceIndex - 1]
        $path = "CALCulate(1).PARameter($traceIndex).DEFine"
        if ($Apply) { Set-S2Checked $Scpi $path $parameter } else { Assert-VnaEqual (Invoke-S2Io $Scpi $path) $parameter $path }
        Invoke-S2Io $Scpi "CALCulate(1).PARameter($traceIndex).SELect" call
        $reflection = $parameter -in @('S11','S22')
        $format = if ($reflection) { 'SWR' } else { 'MLOG' }
        $settings = [ordered]@{ FORMat = $format; 'SMOothing.STATe' = $false; 'MATH.FUNCtion' = 'OFF'
            'CONVersion.STATe' = $false; 'FILTer.GATE.TIME.STATe' = $false }
        # 2.13.4 (СИ.002, 27.11): the VSWR line belongs to reflection graphs only — on S21/S12 (dB) it is meaningless and
        # S2VNA kept the operator's table there; a transmission graph only hides its limit. The table goes over COM as
        # double[] like the ERP screens write it: an object[] write was not taken by S2VNA 26.2.2.
        if ($reflection) {
            $settings['LIMit.DATA'] = [double[]]@(1, 1, $Profile.start_hz, $Profile.stop_hz, $Profile.vswr_limit, $Profile.vswr_limit)
            $settings['LIMit.DISPlay.STATe'] = $true
        } else { $settings['LIMit.DISPlay.STATe'] = $false }
        foreach ($tail in $settings.Keys) {
            $path = 'CALCulate(1).SELected.' + $tail
            if ($Apply) { Set-S2Checked $Scpi $path $settings[$tail] } else { Assert-VnaEqual (Invoke-S2Io $Scpi $path) $settings[$tail] $path }
        }
    }
}
function Get-S2Correction {
    param($Scpi, $Traces)
    $found = @{}; $count = [int](Invoke-S2Io $Scpi 'CALCulate(1).PARameter(1).COUNt')
    for ($traceIndex = 1; $traceIndex -le $count; $traceIndex++) {
        $parameter = [string](Invoke-S2Io $Scpi "CALCulate(1).PARameter($traceIndex).DEFine")
        if ($parameter -in $Traces) {
            if ($found.ContainsKey($parameter)) { throw 'ВАЦ: повторная трасса' }
            Invoke-S2Io $Scpi "CALCulate(1).PARameter($traceIndex).SELect" call
            $status = [string](Invoke-S2Io $Scpi 'CALCulate(1).SELected.CORRection.STATus')
            if ($status -cne 'COR') { throw "ВАЦ: нет полной коррекции $parameter ($status)" }
            $found[$parameter] = $status
        }
    }
    if ($found.Count -ne @($Traces).Count) { throw 'ВАЦ: требуемые трассы отсутствуют' }
    return $found
}
$script:AcmNotOnUsb = 'АКМ не подключён к USB ПК ВАЦ — подключите АКМ и нажмите «Откалибровать АКМ»'
function ConvertFrom-S2AcmInfo {
    param([string]$Info)
    # 2.13.6 (СИ.002, 01.12): S2VNA answers ECAL.INFormation with nothing (or no single module row) when no ACM is on
    # USB — say so plainly; the receipt wrapper adds the «ВАЦ: » prefix itself.
    if ([string]::IsNullOrWhiteSpace($Info)) { throw $script:AcmNotOnUsb }
    $fields = @($Info | ConvertFrom-Csv -Header (0..30 | ForEach-Object { "f$_" }))
    if ($fields.Count -ne 1) { throw $script:AcmNotOnUsb }
    $row = $fields[0]
    $numbers = @()
    foreach ($field in @($row.f5, $row.f6)) {
        if ($field -notmatch '^\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*([kMG]?Hz)?\s*$') { throw 'ВАЦ: не прочитана полоса АКМ' }
        $number = [double]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture)
        $scale = switch -CaseSensitive ($Matches[2]) { 'kHz' { 1e3 } 'MHz' { 1e6 } 'GHz' { 1e9 } default { 1 } }
        $numbers += $number * $scale
    }
    if (-not $row.f0 -or -not $row.f1 -or $numbers[0] -ge $numbers[1]) { throw 'ВАЦ: не прочитаны сведения АКМ' }
    return @{ model = $row.f0.Trim(); serial = $row.f1.Trim(); min_hz = $numbers[0]; max_hz = $numbers[1]; raw = $Info }
}
function Assert-S2Acm {
    param($Scpi, [string]$Serial, [double]$StartHz, [double]$StopHz, $Definition)
    $info = ConvertFrom-S2AcmInfo ([string](Invoke-S2Io $Scpi 'SENSe(1).CORRection.COLLect.ECAL.INFormation'))
    if ($info.serial -cne $Serial -or $info.min_hz -gt $StartHz -or $info.max_hz -lt $StopHz -or $StartHz -ge $StopHz) { throw 'ВАЦ: серийный номер или полоса АКМ не соответствуют плану' }
    if ($Definition) {
        Assert-VnaEqual $info.model $Definition.model 'модель АКМ'
        Assert-VnaEqual $info.serial $Definition.serial 'номер АКМ'
        Assert-VnaEqual $info.min_hz $Definition.min_hz 'нижняя частота АКМ'
        Assert-VnaEqual $info.max_hz $Definition.max_hz 'верхняя частота АКМ'
        # Temperature is live telemetry, not a coefficient/characterization identity.
        $live = @($info.raw | ConvertFrom-Csv -Header (0..30 | ForEach-Object { "f$_" }))[0]
        foreach ($entry in $Definition.identity_fields.PSObject.Properties) {
            if ($entry.Name -notmatch '^f(?:[0-9]|[12][0-9]|30)$' -or $entry.Name -eq 'f2') { throw 'ВАЦ: неверный манифест АКМ' }
            Assert-VnaEqual ([string]$live.($entry.Name)).Trim() ([string]$entry.Value).Trim() ('АКМ ' + $entry.Name)
        }
        if (-not $Definition.identity_fields.f3 -or -not $Definition.identity_fields.f4 -or -not $Definition.identity_fields.f7) { throw 'ВАЦ: манифест не содержит характеризацию, дату и число точек АКМ' }
    }
    return $info
}
function ConvertTo-S2Artifact {
    param($Frequencies, $Data, $Profile)
    $frequenciesArray = @($Frequencies); $traces = @($Profile.traces)
    if ($frequenciesArray.Count -ne $Profile.points) { throw 'ВАЦ: неполная сетка частот' }
    $order = if ($traces.Count -eq 4) { @('S11','S21','S12','S22') } else { $traces }
    foreach ($traceName in $order) { if (@($Data[$traceName]).Count -ne 2 * $frequenciesArray.Count) { throw 'ВАЦ: неполные комплексные данные' } }
    $text = New-Object Text.StringBuilder
    [void]$text.AppendLine('# Hz S RI R 50')
    for ($i = 0; $i -lt $frequenciesArray.Count; $i++) {
        $expected = [double]$Profile.start_hz + ($Profile.stop_hz - $Profile.start_hz) * $i / ($frequenciesArray.Count - 1)
        $frequency = [double]$frequenciesArray[$i]
        if ([Math]::Abs($frequency - $expected) -gt [Math]::Max(0.001, [Math]::Abs($expected) * 1e-10)) { throw 'ВАЦ: сетка частот не соответствует профилю' }
        $values = @($frequency)
        foreach ($traceName in $order) { $values += @($Data[$traceName][2*$i], $Data[$traceName][2*$i+1]) }
        $row = foreach ($value in $values) {
            if ([double]::IsNaN([double]$value) -or [double]::IsInfinity([double]$value)) { throw 'ВАЦ: недопустимое число в трассе' }
            ([double]$value).ToString('G17', [Globalization.CultureInfo]::InvariantCulture)
        }
        [void]$text.AppendLine($row -join ' ')
        if ($text.Length -gt 6MB) { throw 'ВАЦ: файл больше 6 МиБ' }
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes($text.ToString())
    $extension = if ($traces.Count -eq 4) { 's2p' } else { 's1p' }
    return @{ file_name = "measurement.$extension"; content_base64 = [Convert]::ToBase64String($bytes); traces = $traces }
}
# ---------------------------------------------------------------- ВАЦ: рабочее место, протокол v2
# Contract: docs/vna/bench-protocol-v2.md. Typed ops only; every COM path below is a fixed driver literal.
# ERP owns norms, scales and limit lines; the agent applies its screen, reads it back and refuses on its own
# before every sweep when the operator changed S2VNA (screen, profile, smoothing, averaging, calibration, devices).
$script:VnaControlOps = @('device_status','apply_screen','acm_confidence','store_memory','release','read_kit')
# read_kit (2.11.1): kit slots are searched by label up to this number (6650F27 was commissioned in slot 28);
# a slot S2VNA refuses or reads back differently ends the search. A kit's list holds up to VnaKitEntriesMax entries
# (as the commissioned manifest's standard index), of which at most 12 OPEN/SHORT/LOAD/THRU (contract limit).
$script:VnaKitSlotsMax = 100
$script:VnaKitEntriesMax = 100
$script:VnaKitStandardsMax = 12
$script:VnaKitTypes = @('OPEN','SHORT','LOAD','THRU')
$script:VnaScreenFormats = @('SWR','MLOG','PHAS','GDEL','SMIT')
$script:VnaSParameters = @('S11','S21','S12','S22')
$script:VnaConfidencePointsMax = 4001

Add-Type -AssemblyName System.Numerics
function ConvertTo-VnaSig9 {
    param($Value)
    # Exactly Python's float(f"{x:.9g}") used by the ERP schema: the exact binary value of the double is rounded
    # half-to-even to 9 significant digits. .NET Framework 'G9' rounds through 15 digits first, and rounding the
    # 'R' string disagrees with Python on ties such as 1.000000015, so the rounding is done on exact integers.
    $number = [double]$Value
    if ([double]::IsNaN($number) -or [double]::IsInfinity($number)) { throw 'ВАЦ: недопустимое число экрана' }
    if ($number -eq 0) { return $number }
    $bits = [BitConverter]::DoubleToInt64Bits($number)
    $exponentBits = [int](($bits -shr 52) -band 0x7FF)
    $mantissa = $bits -band 0xFFFFFFFFFFFFF
    if ($exponentBits -eq 0) { $exponent = -1074 } else { $mantissa = $mantissa -bor 0x10000000000000; $exponent = $exponentBits - 1075 }
    $numerator = [Numerics.BigInteger]$mantissa; $denominator = [Numerics.BigInteger]::One
    if ($exponent -ge 0) { $numerator = $numerator * [Numerics.BigInteger]::Pow(2, $exponent) }
    else { $denominator = [Numerics.BigInteger]::Pow(2, -$exponent) }
    $low = [Numerics.BigInteger]::Pow(10, 8); $high = [Numerics.BigInteger]::Pow(10, 9)
    $decimalExponent = [int][Math]::Floor([Math]::Log10([Math]::Abs($number)))
    for ($attempt = 0; $attempt -lt 4; $attempt++) {
        # quotient = |x| * 10^(8 - e) must have exactly 9 digits; the log estimate can be off by one.
        $shift = 8 - $decimalExponent; $scaledNumerator = $numerator; $scaledDenominator = $denominator
        if ($shift -ge 0) { $scaledNumerator = $scaledNumerator * [Numerics.BigInteger]::Pow(10, $shift) }
        else { $scaledDenominator = $scaledDenominator * [Numerics.BigInteger]::Pow(10, -$shift) }
        $remainder = [Numerics.BigInteger]::Zero
        $quotient = [Numerics.BigInteger]::DivRem($scaledNumerator, $scaledDenominator, [ref]$remainder)
        if ($quotient -ge $high) { $decimalExponent++ } elseif ($quotient -lt $low) { $decimalExponent-- } else { break }
    }
    $half = [Numerics.BigInteger]::Compare($remainder * 2, $scaledDenominator)
    if ($half -gt 0 -or ($half -eq 0 -and -not $quotient.IsEven)) { $quotient = $quotient + 1 }
    if ($quotient -ge $high) { $quotient = $low; $decimalExponent++ }
    # .NET Framework double.Parse is not correctly rounded for every short decimal (seen at ~1e-11): build the nearest
    # double from the exact rational quotient * 10^(e - 8) instead.
    $power = $decimalExponent - 8
    if ($power -ge 0) { $rounded = ConvertFrom-VnaRational ($quotient * [Numerics.BigInteger]::Pow(10, $power)) ([Numerics.BigInteger]::One) }
    else { $rounded = ConvertFrom-VnaRational $quotient ([Numerics.BigInteger]::Pow(10, -$power)) }
    if ($number -lt 0) { return -$rounded }
    return $rounded
}
function ConvertFrom-VnaRational {
    param([Numerics.BigInteger]$Numerator, [Numerics.BigInteger]$Denominator)
    # Nearest double (ties to even) to a positive rational: a 53-bit mantissa m and a binary exponent b, assembled as bits.
    $two52 = [Numerics.BigInteger]::Pow(2, 52); $two53 = [Numerics.BigInteger]::Pow(2, 53)
    $binaryExponent = [int][Math]::Floor([Numerics.BigInteger]::Log($Numerator, 2) - [Numerics.BigInteger]::Log($Denominator, 2)) - 52
    for ($attempt = 0; $attempt -lt 6; $attempt++) {
        if ($binaryExponent -lt -1074) { $binaryExponent = -1074 }
        $scaledNumerator = $Numerator; $scaledDenominator = $Denominator
        if ($binaryExponent -ge 0) { $scaledDenominator = $scaledDenominator * [Numerics.BigInteger]::Pow(2, $binaryExponent) }
        else { $scaledNumerator = $scaledNumerator * [Numerics.BigInteger]::Pow(2, -$binaryExponent) }
        $remainder = [Numerics.BigInteger]::Zero
        $mantissa = [Numerics.BigInteger]::DivRem($scaledNumerator, $scaledDenominator, [ref]$remainder)
        if ($mantissa -ge $two53) { $binaryExponent++ }
        elseif ($mantissa -lt $two52 -and $binaryExponent -gt -1074) { $binaryExponent-- }
        else { break }
    }
    $half = [Numerics.BigInteger]::Compare($remainder * 2, $scaledDenominator)
    if ($half -gt 0 -or ($half -eq 0 -and -not $mantissa.IsEven)) { $mantissa = $mantissa + 1 }
    if ($mantissa -ge $two53) { $mantissa = $two52; $binaryExponent++ }
    if ($mantissa -lt $two52) { return [BitConverter]::Int64BitsToDouble([long]$mantissa) }  # subnormal, exponent field 0
    if ($binaryExponent + 1075 -ge 2047) { throw 'ВАЦ: число экрана вне диапазона' }
    $bits = ([long]($binaryExponent + 1075) -shl 52) -bor [long]($mantissa - $two52)
    return [BitConverter]::Int64BitsToDouble($bits)
}
function ConvertTo-VnaNumber {
    param($Value, [double]$Min, [double]$Max, [string]$Label, [switch]$ExclusiveMin)
    if ($null -eq $Value -or $Value -is [bool] -or $Value -isnot [ValueType]) { throw "ВАЦ: недопустимое число экрана ($Label)" }
    $number = [double]$Value
    if ([double]::IsNaN($number) -or [double]::IsInfinity($number) -or $number -lt $Min -or $number -gt $Max -or
        ($ExclusiveMin -and $number -le $Min)) { throw "ВАЦ: число экрана вне допустимых границ ($Label)" }
    return ConvertTo-VnaSig9 $number
}
function ConvertTo-VnaInteger {
    param($Value, [int]$Min, [int]$Max, [string]$Label)
    if ($null -eq $Value -or $Value -is [bool] -or $Value -isnot [ValueType] -or [double]::IsNaN([double]$Value) -or
        [double]$Value -ne [Math]::Truncate([double]$Value) -or [double]$Value -lt $Min -or [double]$Value -gt $Max) { throw "ВАЦ: недопустимое целое число ($Label)" }
    return [int]$Value
}
function Get-VnaFlag {
    param($Object, [string]$Name)
    $value = $Object.$Name
    if ($null -eq $value) { return $false }
    if ($value -isnot [bool]) { throw "ВАЦ: признак $Name должен быть логическим" }
    return $value
}
function Assert-VnaScreenHash {
    param($Value)
    # Also a journal file name: \A…\z, because $ accepts a trailing newline in .NET.
    if ($Value -isnot [string] -or $Value -cnotmatch '\A[0-9a-f]{64}\z') { throw 'ВАЦ: неверный отпечаток экрана' }
    return $Value
}
function Test-S2On {
    param($Value)
    if ($Value -is [bool]) { return $Value }
    return ([string]$Value).Trim().ToUpperInvariant() -in @('1','ON','TRUE')
}
function ConvertTo-VnaScreen {
    param($Screen)
    # Validated, normalized copy of a screen with the bounds of the Pydantic Screen schema. Readbacks pass through
    # the same function, so a requested screen and a COM readback compare after identical rounding.
    if ($null -eq $Screen) { throw 'ВАЦ: нет описания экрана' }
    $traces = @($Screen.traces | Where-Object { $null -ne $_ })
    if ($traces.Count -lt 1 -or $traces.Count -gt 16) { throw 'ВАЦ: на экране должно быть от 1 до 16 графиков' }
    $normalized = New-Object 'Collections.Generic.List[object]'
    foreach ($trace in $traces) {
        if ($trace.param -isnot [string] -or $trace.param -cnotin $script:VnaSParameters -or
            $trace.format -isnot [string] -or $trace.format -cnotin $script:VnaScreenFormats) { throw 'ВАЦ: неверный параметр или формат графика' }
        $smith = $trace.format -ceq 'SMIT'
        if ($trace.scale -is [string]) {
            if ($trace.scale -cne 'auto') { throw 'ВАЦ: неверная шкала графика' }
            $scale = 'auto'
        } elseif ($null -ne $trace.scale) {
            $pdiv = ConvertTo-VnaNumber $trace.scale.pdiv 0 1e6 'pdiv' -ExclusiveMin
            if ($smith) {
                if ($null -ne $trace.scale.rlev -or $null -ne $trace.scale.rpos) { throw 'ВАЦ: шкала Вольперта-Смита задаётся только pdiv' }
                $scale = [ordered]@{ pdiv = $pdiv; rlev = $null; rpos = $null }
            } else {
                $scale = [ordered]@{ pdiv = $pdiv; rlev = (ConvertTo-VnaNumber $trace.scale.rlev (-1e6) 1e6 'rlev')
                    rpos = (ConvertTo-VnaInteger $trace.scale.rpos 0 10 'rpos') }
            }
        } else { throw 'ВАЦ: не задана шкала графика' }
        $rawLimits = @($trace.limits | Where-Object { $null -ne $_ })
        if ($rawLimits.Count -gt 20 -or ($smith -and $rawLimits.Count)) { throw 'ВАЦ: недопустимые линии допуска графика' }
        $limits = New-Object 'Collections.Generic.List[object]'
        foreach ($segment in $rawLimits) {
            if ($segment.kind -isnot [string] -or $segment.kind -cnotin @('upper','lower')) { throw 'ВАЦ: неверный вид линии допуска' }
            $start = ConvertTo-VnaNumber $segment.start_hz 0 1e12 'start_hz' -ExclusiveMin
            $stop = ConvertTo-VnaNumber $segment.stop_hz 0 1e12 'stop_hz' -ExclusiveMin
            if ($start -ge $stop) { throw 'ВАЦ: отрезок линии допуска: начало должно быть меньше конца' }
            $limits.Add([ordered]@{ kind = $segment.kind; start_hz = $start; stop_hz = $stop
                start_value = (ConvertTo-VnaNumber $segment.start_value (-1e6) 1e6 'start_value')
                stop_value = (ConvertTo-VnaNumber $segment.stop_value (-1e6) 1e6 'stop_value') })
        }
        $normalized.Add([ordered]@{ param = $trace.param; format = $trace.format; scale = $scale
            hidden = (Get-VnaFlag $trace 'hidden'); memory = (Get-VnaFlag $trace 'memory'); limits = $limits.ToArray() })
    }
    $rawMarkers = @($Screen.markers_hz | Where-Object { $null -ne $_ })
    if ($rawMarkers.Count -gt 15) { throw 'ВАЦ: не более 15 маркеров' }
    $markers = New-Object 'Collections.Generic.List[double]'
    foreach ($marker in $rawMarkers) {
        $value = ConvertTo-VnaNumber $marker 0 1e12 'markers_hz' -ExclusiveMin
        if ($markers.Count -and $markers[$markers.Count - 1] -ge $value) { throw 'ВАЦ: маркеры задаются по возрастанию частоты без повторов' }
        $markers.Add($value)
    }
    $title = $Screen.title
    if ($null -eq $title) { $title = '' }
    if ($title -isnot [string] -or $title.Length -gt 256 -or $title -match '[\x00-\x1f\x7f]') { throw 'ВАЦ: недопустимый заголовок экрана' }
    return [ordered]@{ split = (ConvertTo-VnaInteger $Screen.split 1 16 'split'); traces = $normalized.ToArray()
        markers_hz = $markers.ToArray(); title = $title }
}
function Get-VnaScreenPath {
    param([string]$ScreenHash)
    [void](Assert-VnaScreenHash $ScreenHash)
    $directory = Join-Path (Get-VnaControlRoot) 'screens'
    [void][IO.Directory]::CreateDirectory($directory)
    return Join-Path $directory ($ScreenHash + '.json')
}
function Save-VnaScreenSpec {
    param([string]$ScreenHash, $Spec, [string]$Serial, [string]$SessionId)
    # The agent never recomputes ERP's fingerprint: it journals the description under it and later only echoes it.
    $path = Get-VnaScreenPath $ScreenHash
    $existing = Read-VnaJson $path
    if ($existing) {
        if ((ConvertTo-VnaCanonical (ConvertTo-VnaScreen $existing.screen)) -cne (ConvertTo-VnaCanonical $Spec)) { throw 'ВАЦ: под этим отпечатком в журнале агента другой экран' }
        return
    }
    Write-VnaJson $path @{ screen_hash = $ScreenHash; screen = $Spec; serial = $Serial; session_id = $SessionId; saved_at = [DateTime]::UtcNow.ToString('o') }
}
function Get-VnaScreenSpec {
    param([string]$ScreenHash)
    $entry = Read-VnaJson (Get-VnaScreenPath $ScreenHash)
    if (-not $entry -or $entry.screen_hash -cne $ScreenHash) { throw 'ВАЦ: экран с этим отпечатком не применялся агентом' }
    return ConvertTo-VnaScreen $entry.screen
}
function ConvertFrom-S2LimitData {
    param([object[]]$Data)
    # S2VNA limit table: N, then per segment type (1 upper, 2 lower), start/stop stimulus, start/stop response.
    $values = @($Data | Where-Object { $null -ne $_ } | ForEach-Object { [double]$_ })
    if (-not $values.Count) { return }
    $count = [int]$values[0]
    if ($count -lt 0 -or $values.Count -ne 1 + 5 * $count) { return [ordered]@{ kind = 'invalid' } }
    for ($segment = 0; $segment -lt $count; $segment++) {
        $offset = 1 + 5 * $segment
        $kind = switch ([int]$values[$offset]) { 1 { 'upper' } 2 { 'lower' } default { 'type' + [int]$values[$offset] } }
        [ordered]@{ kind = $kind; start_hz = $values[$offset + 1]; stop_hz = $values[$offset + 2]
            start_value = $values[$offset + 3]; stop_value = $values[$offset + 4] }
    }
}
function Read-S2Screen {
    param($Scpi, $Spec)
    # Reads the live screen in the shape of the ERP Screen. Scale of an "auto" graph has nothing to read back.
    $count = [int](Invoke-S2Io $Scpi 'CALCulate(1).PARameter(1).COUNt')
    if ($count -lt 1 -or $count -gt 16) { throw 'ВАЦ: на приборе недопустимое число графиков' }
    $selected = [int](Invoke-S2Io $Scpi 'SERVice.CHANnel(1).TRACe(1).ACTive')
    $specTraces = if ($Spec) { @($Spec.traces) } else { @() }
    $traces = New-Object 'Collections.Generic.List[object]'
    $markerSets = New-Object 'Collections.Generic.List[string]'
    $issues = New-Object 'Collections.Generic.List[string]'
    $firstMarkers = @()
    try {
        for ($index = 1; $index -le $count; $index++) {
            $param = ([string](Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).DEFine")).Trim().ToUpperInvariant()
            Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).SELect" call
            $format = ([string](Invoke-S2Io $Scpi 'CALCulate(1).SELected.FORMat')).Trim().ToUpperInvariant()
            # СТО ФРАК-002-2026 п. 11.1: smoothing hides ripple; time domain, gating, math and conversion change what is measured.
            if (Test-S2On (Invoke-S2Io $Scpi 'CALCulate(1).SELected.SMOothing.STATe')) { $issues.Add("график ${index} ($param): включено сглаживание — замер не принимается") }
            if (Test-S2On (Invoke-S2Io $Scpi 'CALCulate(1).SELected.TRANsform.TIME.STATe')) { $issues.Add("график ${index} ($param): включена временная область — замер не принимается") }
            if (Test-S2On (Invoke-S2Io $Scpi 'CALCulate(1).SELected.FILTer.GATE.TIME.STATe')) { $issues.Add("график ${index} ($param): включено стробирование — замер не принимается") }
            if (([string](Invoke-S2Io $Scpi 'CALCulate(1).SELected.MATH.FUNCtion')).Trim().ToUpperInvariant() -cne 'OFF') { $issues.Add("график ${index} ($param): включена математика трасс — замер не принимается") }
            if (Test-S2On (Invoke-S2Io $Scpi 'CALCulate(1).SELected.CONVersion.STATe')) { $issues.Add("график ${index} ($param): включено преобразование — замер не принимается") }
            $window = "DISPlay.WINDow(1).TRACe($index)"
            $auto = $index -le $specTraces.Count -and $specTraces[$index - 1].scale -is [string]
            $scale = if ($auto) { 'auto' } elseif ($format -ceq 'SMIT') {
                [ordered]@{ pdiv = (Invoke-S2Io $Scpi "$window.Y.SCALe.PDIVision"); rlev = $null; rpos = $null }
            } else {
                [ordered]@{ pdiv = (Invoke-S2Io $Scpi "$window.Y.SCALe.PDIVision"); rlev = (Invoke-S2Io $Scpi "$window.Y.SCALe.RLEVel")
                    rpos = [int](Invoke-S2Io $Scpi "$window.Y.SCALe.RPOSition") }
            }
            $limits = @()
            if (Test-S2On (Invoke-S2Io $Scpi 'CALCulate(1).SELected.LIMit.DISPlay.STATe')) {
                $limits = @(ConvertFrom-S2LimitData @(Invoke-S2Io $Scpi 'CALCulate(1).SELected.LIMit.DATA'))
            }
            $markers = New-Object 'Collections.Generic.List[double]'
            for ($marker = 1; $marker -le 15; $marker++) {
                if (Test-S2On (Invoke-S2Io $Scpi "CALCulate(1).SELected.MARKer($marker).STATe")) {
                    $markers.Add([double](Invoke-S2Io $Scpi "CALCulate(1).SELected.MARKer($marker).X"))
                }
            }
            if ($index -eq 1) { $firstMarkers = $markers.ToArray() }
            $markerSets.Add((ConvertTo-VnaCanonical @($markers.ToArray())))
            $traces.Add([ordered]@{ param = $param; format = $format; scale = $scale
                hidden = -not (Test-S2On (Invoke-S2Io $Scpi "$window.STATe")); memory = (Test-S2On (Invoke-S2Io $Scpi "$window.MEMory.STATe"))
                limits = $limits })
        }
    } finally {
        if ($selected -ge 1 -and $selected -le $count) { Invoke-S2Io $Scpi "CALCulate(1).PARameter($selected).SELect" call }
    }
    $title = if (Test-S2On (Invoke-S2Io $Scpi 'DISPlay.WINDow(1).TITLe.STATe')) { [string](Invoke-S2Io $Scpi 'DISPlay.WINDow(1).TITLe.DATA') } else { '' }
    $screen = [ordered]@{ split = [int](Invoke-S2Io $Scpi 'DISPlay.WINDow(1).SPLit'); traces = $traces.ToArray()
        markers_hz = @($firstMarkers); title = $title }
    return @{ screen = $screen; issues = $issues.ToArray(); markers_consistent = @($markerSets | Select-Object -Unique).Count -le 1 }
}
function Test-VnaScreenMatch {
    param($Read, $Spec)
    if (-not $Read.markers_consistent) { return $false }
    try { return (ConvertTo-VnaCanonical (ConvertTo-VnaScreen $Read.screen)) -ceq (ConvertTo-VnaCanonical $Spec) }
    catch { return $false }
}
function Set-S2Screen {
    param($Scpi, $Spec)
    # Ported from tools/vna-measure/s2vna.ps1 Set-VnaScreen; the content now comes only from ERP.
    $traces = @($Spec.traces)
    Invoke-S2Io $Scpi 'DISPlay.SPLit' set 1
    Set-S2Checked $Scpi 'CALCulate(1).PARameter(1).COUNt' $traces.Count
    Invoke-S2Io $Scpi 'DISPlay.WINDow(1).SPLit' set ([int]$Spec.split)
    $markers = @($Spec.markers_hz)
    for ($index = 1; $index -le $traces.Count; $index++) {
        $trace = $traces[$index - 1]; $window = "DISPlay.WINDow(1).TRACe($index)"
        Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).DEFine" set ([string]$trace.param)
        Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).SELect" call
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.FORMat' set ([string]$trace.format)
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.SMOothing.STATe' set $false
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.TRANsform.TIME.STATe' set $false
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.FILTer.GATE.TIME.STATe' set $false
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.MATH.FUNCtion' set 'OFF'
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.CONVersion.STATe' set $false
        Invoke-S2Io $Scpi "$window.STATe" set (-not $trace.hidden)
        Invoke-S2Io $Scpi "$window.MEMory.STATe" set ([bool]$trace.memory)
        if ($trace.scale -isnot [string]) {
            Invoke-S2Io $Scpi "$window.Y.SCALe.PDIVision" set ([double]$trace.scale.pdiv)
            if ($trace.format -cne 'SMIT') {
                Invoke-S2Io $Scpi "$window.Y.SCALe.RLEVel" set ([double]$trace.scale.rlev)
                # RPOSition is a COM Long; a Double there fails with «Specified cast is not valid» (seen live 18.11).
                Invoke-S2Io $Scpi "$window.Y.SCALe.RPOSition" set ([int]$trace.scale.rpos)
            }
        }
        $segments = @($trace.limits)
        if ($segments.Count) {
            $data = New-Object 'Collections.Generic.List[double]'
            $data.Add($segments.Count)
            foreach ($segment in $segments) {
                $type = if ($segment.kind -ceq 'upper') { 1 } else { 2 }
                foreach ($value in $type, $segment.start_hz, $segment.stop_hz, $segment.start_value, $segment.stop_value) { $data.Add([double]$value) }
            }
            Invoke-S2Io $Scpi 'CALCulate(1).SELected.LIMit.DATA' set ([double[]]$data.ToArray())
        }
        # S2VNA rejects an empty table (N = 0) over COM: a graph without a norm keeps its table, hidden and not tested.
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.LIMit.DISPlay.STATe' set ([bool]$segments.Count)
        Invoke-S2Io $Scpi 'CALCulate(1).SELected.LIMit.STATe' set ([bool]$segments.Count)
        # S2VNA chains markers: n on switches 1..n on, n off switches n..15 off.
        if ($markers.Count -lt 15) { Invoke-S2Io $Scpi "CALCulate(1).SELected.MARKer($($markers.Count + 1)).STATe" set $false }
        if ($markers.Count) { Invoke-S2Io $Scpi "CALCulate(1).SELected.MARKer($($markers.Count)).STATe" set $true }
        for ($marker = 1; $marker -le $markers.Count; $marker++) {
            Invoke-S2Io $Scpi "CALCulate(1).SELected.MARKer($marker).X" set ([double]$markers[$marker - 1])
        }
    }
    # The title is data: assigned to the COM property, never assembled into an instrument command.
    Invoke-S2Io $Scpi 'DISPlay.WINDow(1).TITLe.DATA' set ([string]$Spec.title)
    Invoke-S2Io $Scpi 'DISPlay.WINDow(1).TITLe.STATe' set ([bool]$Spec.title)
    Update-S2AutoScale $Scpi $Spec
}
function Update-S2AutoScale {
    param($Scpi, $Spec)
    if (-not $Spec) { return }
    $traces = @($Spec.traces)
    for ($index = 1; $index -le $traces.Count; $index++) {
        if ($traces[$index - 1].scale -is [string]) { Invoke-S2Io $Scpi "DISPlay.WINDow(1).TRACe($index).Y.SCALe.AUTO" call }
    }
}
function Restore-S2Selection {
    param($Scpi, [int]$Selected, [int]$Count)
    # The operator keeps the graph they had active; a graph beyond the new screen falls back to graph 1.
    $target = if ($Selected -ge 1 -and $Selected -le $Count) { $Selected } else { 1 }
    Invoke-S2Io $Scpi "CALCulate(1).PARameter($target).SELect" call
}
function Get-S2BenchCorrection {
    param($Scpi, [string[]]$Traces, [switch]$RequireAll, [switch]$Report)
    # Correction is read per graph after selecting it. -Report returns the worst code of each S-parameter on screen.
    $codes = [ordered]@{}
    $count = [int](Invoke-S2Io $Scpi 'CALCulate(1).PARameter(1).COUNt')
    $selected = [int](Invoke-S2Io $Scpi 'SERVice.CHANnel(1).TRACe(1).ACTive')
    try {
        for ($index = 1; $index -le $count; $index++) {
            $param = ([string](Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).DEFine")).Trim().ToUpperInvariant()
            if ($param -cnotin $script:VnaSParameters -or (-not $Report -and $param -cnotin $Traces)) { continue }
            Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).SELect" call
            $code = ([string](Invoke-S2Io $Scpi 'CALCulate(1).SELected.CORRection.STATus')).Trim().ToUpperInvariant()
            if ($code -cnotmatch '\A[A-Z?!]{1,8}\z') { throw "ВАЦ: не прочитано состояние калибровки $param" }
            if (-not $codes.Contains($param) -or $codes[$param] -ceq 'COR') { $codes[$param] = $code }
        }
    } finally {
        if ($selected -ge 1 -and $selected -le $count) { Invoke-S2Io $Scpi "CALCulate(1).PARameter($selected).SELect" call }
    }
    if ($Report) { return $codes }
    foreach ($param in @($Traces)) {
        if ($RequireAll -and -not $codes.Contains($param)) { throw "ВАЦ: трассы $param нет на экране ERP" }
    }
    if (-not $codes.Count) { throw 'ВАЦ: на экране нет трасс калибровочного профиля' }
    foreach ($param in @($codes.Keys)) {
        $code = $codes[$param]
        # СТО ФРАК-002-2026 п. 11.5: C? interpolated / C! extrapolated calibration lowers accuracy — refused.
        if ($code -cin @('C?','RC?')) { throw "ВАЦ: трасса ${param}: калибровка интерполирована (C?) — замер не принимается; откалибруйте на сетке замера" }
        if ($code -cin @('C!','RC!')) { throw "ВАЦ: трасса ${param}: калибровка экстраполирована (C!) — замер не принимается; откалибруйте на полосе замера" }
        if ($code -cne 'COR') { throw "ВАЦ: трасса ${param}: нет полной калибровки ($code)" }
    }
    return $codes
}
function Get-S2AcmInfoOptional {
    param($Scpi)
    # The ACM may be disconnected after calibration (the DUT takes its place): unknown, not an error.
    try { return ConvertFrom-S2AcmInfo ([string](Invoke-S2Io $Scpi 'SENSe(1).CORRection.COLLect.ECAL.INFormation')) } catch { return $null }
}
function Assert-S2AcmUnchanged {
    param($Scpi, $Owner)
    # 2.13.6 (owner 01.12): after the calibration is saved the ACM is unplugged (USB and RF) or another one appears —
    # neither touches the saved calibration; the ACM identity is checked only when calibrating (Assert-S2Acm).
    return
}
function ConvertTo-S2Temperature {
    param($Value)
    if ($null -eq $Value -or [string]::IsNullOrWhiteSpace([string]$Value)) { return $null }
    $number = 0.0
    $typeCode = [int][Type]::GetTypeCode($Value.GetType())
    if ($typeCode -ge 5 -and $typeCode -le 15) { $number = [double]$Value }
    elseif (-not [double]::TryParse([string]$Value, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$number)) { return $null }
    if ([double]::IsNaN($number) -or [double]::IsInfinity($number) -or $number -lt -50 -or $number -gt 150) { return $null }
    return $number
}
function Get-S2Temperatures {
    param($Scpi)
    # Unknown telemetry stays null; never a fabricated 0 °C.
    $vna = New-Object 'Collections.Generic.List[object]'
    foreach ($sensor in 1,2) {
        $reading = $null
        try { $reading = ConvertTo-S2Temperature (Invoke-S2Io $Scpi "SYSTem.TEMPerature.SENSor($sensor)") } catch {}
        $vna.Add($reading)
    }
    $acm = $null
    try { $acm = ConvertTo-S2Temperature (Invoke-S2Io $Scpi 'SYSTem.COMMunicate.ECAL.TEMPerature.SENSor') } catch {}
    return [ordered]@{ vna_c = $vna.ToArray(); acm_c = $acm }
}
function Get-VnaWarmupMinutes {
    # S2VNA start time stands in for the VNA power-on (the VNA is powered before S2VNA finds it).
    try {
        $process = @(Get-Process -Name S2VNA -ErrorAction Stop | Sort-Object StartTime | Select-Object -First 1)
        if (-not $process.Count -or -not $process[0].StartTime) { return $null }
        $minutes = ([DateTime]::Now - $process[0].StartTime).TotalMinutes
        if ($minutes -lt 0) { return $null }
        return [Math]::Round($minutes, 1)
    } catch { return $null }
}
function Get-S2TraceIndex {
    param($Scpi, [string]$Parameter)
    $count = [int](Invoke-S2Io $Scpi 'CALCulate(1).PARameter(1).COUNt')
    for ($index = 1; $index -le $count; $index++) {
        if (([string](Invoke-S2Io $Scpi "CALCulate(1).PARameter($index).DEFine")).Trim().ToUpperInvariant() -ceq $Parameter) { return $index }
    }
    throw "ВАЦ: трассы $Parameter нет на экране ERP"
}
function Set-VnaOwnerField {
    param($Owner, [string]$Name, $Value)
    $Owner | Add-Member NoteProperty $Name $Value -Force
}
function Get-S2ActiveScreenHash {
    param($Scpi, [string]$Serial)
    $active = Read-VnaJson (Join-Path (Get-VnaControlRoot) 'screen-active.json')
    if (-not $active -or $active.serial -cne $Serial) { return $null }
    try { $spec = Get-VnaScreenSpec ([string]$active.screen_hash) } catch { return $null }
    $read = Read-S2Screen $Scpi $spec
    if (@($read.issues).Count -or -not (Test-VnaScreenMatch $read $spec)) { return $null }
    return [string]$active.screen_hash
}
function Assert-S2BenchReady {
    param($Scpi, $Owner, $Profile, [string]$ScreenHash, [switch]$RequireAllTraces, [switch]$SkipScreen)
    # The agent's own refusal before every sweep or screen write; ERP checks the receipts again.
    if (-not $Owner.profile) { throw 'ВАЦ: профиль ещё не применён' }
    if ($null -ne $Profile) { Assert-VnaEqual $Profile $Owner.profile 'сохранённый профиль' }
    if (Test-S2On (Invoke-S2Io $Scpi 'SENSe(1).AVERage.STATe')) { throw 'ВАЦ: включено усреднение — замер не принимается; профиль задаёт только ERP' }
    if (Test-S2On (Invoke-S2Io $Scpi 'SENSe(1).CORRection.EXTension.STATe')) { throw 'ВАЦ: включено расширение портов — замер не принимается; профиль задаёт только ERP' }
    $writes = Get-S2ProfileWrites $Owner.profile
    $writes.Remove('CALCulate(1).PARameter(1).COUNt')
    # 2.14.0: the fixture simulator is ERP's de-embedding of the item (on) or off — checked by Assert-S2Deembed below.
    $writes.Remove('CALCulate(1).FSIMulator.STATe')
    foreach ($path in @($writes.Keys)) {
        if ($path -like '*.LEVel.SLOPe.STATe' -and -not (Test-S2Slope $Scpi $path)) { continue }   # 2.12.2: no per-port slope
        $actual = Invoke-S2Io $Scpi $path
        $same = $true
        try { Assert-VnaEqual $actual $writes[$path] $path } catch { $same = $false }
        if (-not $same) { throw "ВАЦ: профиль или сетка частот изменены после настройки из ERP ($path)" }
    }
    if (-not $SkipScreen) {
        $spec = $null
        if ($ScreenHash) {
            if ($Owner.screen_hash -cne $ScreenHash) { throw 'ВАЦ: экран ERP с этим отпечатком не применялся в этой сессии' }
            $spec = Get-VnaScreenSpec $ScreenHash
        }
        $read = Read-S2Screen $Scpi $spec
        if (@($read.issues).Count) { throw ('ВАЦ: ' + $read.issues[0]) }
        if ($spec -and -not (Test-VnaScreenMatch $read $spec)) { throw 'ВАЦ: экран S2VNA изменён после настройки из ERP; повторите настройку экрана из ERP' }
    }
    Assert-S2Deembed $Scpi $Owner
    [void](Get-S2BenchCorrection $Scpi @($Owner.profile.traces) -RequireAll:$RequireAllTraces)
    Assert-S2AcmUnchanged $Scpi $Owner
}
function Assert-S2Grid {
    param($Frequencies, $Profile)
    $values = @($Frequencies)
    if ($values.Count -ne [int]$Profile.points) { throw 'ВАЦ: неполная сетка частот' }
    for ($i = 0; $i -lt $values.Count; $i++) {
        $expected = [double]$Profile.start_hz + ([double]$Profile.stop_hz - [double]$Profile.start_hz) * $i / ($values.Count - 1)
        $frequency = [double]$values[$i]
        if ([double]::IsNaN($frequency) -or [Math]::Abs($frequency - $expected) -gt [Math]::Max(0.001, [Math]::Abs($expected) * 1e-10)) { throw 'ВАЦ: сетка частот не соответствует профилю калибровки' }
    }
}
function ConvertTo-S2Pairs {
    param($Raw, [int]$Count, [string]$Label)
    $values = @($Raw)
    if ($values.Count -ne 2 * $Count) { throw "ВАЦ: неполные данные трассы $Label" }
    $pairs = New-Object 'Collections.Generic.List[object]'
    for ($i = 0; $i -lt $Count; $i++) {
        $re = [double]$values[2 * $i]; $im = [double]$values[2 * $i + 1]
        if ([double]::IsNaN($re) -or [double]::IsInfinity($re) -or [double]::IsNaN($im) -or [double]::IsInfinity($im)) { throw "ВАЦ: недопустимое число в трассе $Label" }
        $pairs.Add([double[]]@($re, $im))
    }
    return ,$pairs.ToArray()
}
function Set-S2Hold {
    param($Scpi, [ValidateSet('INT','BUS')][string]$Source = 'INT')
    # Stop the sweep and hold («Удержание») with the trigger source the step needs.
    Invoke-S2Io $Scpi 'ABORt' call
    Set-S2Checked $Scpi 'INITiate(1).CONTinuous' $false
    Set-S2Checked $Scpi 'TRIGger.SEQuence.SOURce' $Source
}
function Enter-S2Hold {
    param($Scpi, $Owner, [string]$OwnerPath, [ValidateSet('INT','BUS')][string]$Source = 'INT')
    # 2.13.6 (СИ.002, 01.12): the owner keeps S2VNA sweeping continuously while connecting and tightening, to watch
    # the live trace. A screen, a sweep and every calibration step hold the sweep for that operation only; the
    # operator's trigger mode is kept in owner.json first, so an interrupted operation (timeout, killed worker) is
    # restored by the next one. → the operator's mode, for Exit-S2Hold.
    $before = if ($Owner -and $Owner.trigger_before) { $Owner.trigger_before } else {
        [pscustomobject]@{ continuous = [bool](Invoke-S2Io $Scpi 'INITiate(1).CONTinuous')
                           source = [string](Invoke-S2Io $Scpi 'TRIGger.SEQuence.SOURce') } }
    if ($Owner -and $OwnerPath) { Set-VnaOwnerField $Owner 'trigger_before' $before; Write-VnaJson $OwnerPath $Owner }
    Set-S2Hold $Scpi $Source
    return $before
}
function Exit-S2Hold {
    param($Scpi, $Owner, [string]$OwnerPath, $Before, [switch]$Quiet)
    # Back to the operator's mode on every path; -Quiet keeps the operation's own error when restoring fails too
    # (owner.trigger_before then stays for the next operation to restore).
    try {
        Set-S2Checked $Scpi 'TRIGger.SEQuence.SOURce' ([string]$Before.source)
        Set-S2Checked $Scpi 'INITiate(1).CONTinuous' ([bool]$Before.continuous)
        if ($Owner -and $OwnerPath) { Set-VnaOwnerField $Owner 'trigger_before' $null; Write-VnaJson $OwnerPath $Owner }
    } catch { if (-not $Quiet) { throw } }
}
function Invoke-S2SweepOnce {
    param($Scpi)
    # Proven fresh-sweep sequence (16.11): BUS trigger, continuous (armed, waits for the bus), single, then *OPC? as
    # the completion barrier. 2.13.6: hold first and the BUS source before continuous — never a free-running sweep.
    Set-S2Hold $Scpi 'BUS'
    Set-S2Checked $Scpi 'INITiate(1).CONTinuous' $true
    Invoke-S2Io $Scpi 'TRIGger.SEQuence.SINGle' call
    if ((Invoke-S2Io $Scpi 'IEEE4882.OPC') -ne 1) { throw 'ВАЦ: развёртка не завершена' }
}
# ---------------------------------------------------------------- 2.14.0: поправка на переходы стенда в S2VNA
# Owner 02.12.2026: the stand adapters (СИ.008/СИ.009 …, put on the cable ends after the ACM calibration) were removed in
# ERP only, so the live S2VNA trace showed them («на ВАЦ брак, в ERP годно»). Now apply_screen may carry `deembed`: one
# .s2p network per VNA port (its port 1 toward that VNA port, built by ERP from the adapter files, oriented and cascaded),
# which the agent downloads from ERP by SHA-256 into its own folder and loads into the S2VNA fixture simulator.
# COM paths = the SCPI tree of Planar «S2VNA Programming Manual» (same help: coppermountaintech.com/help-s2/):
#   CALCulate<Ch>:FSIMulator:STATe                              — Fixture Simulator ON/OFF        (calcfsimstat.html)
#   CALCulate<Ch>:FSIMulator:SENDed:DEEMbed:STATe               — De-Embedding ON/OFF             (calcfsimsenddeemstat.html)
#   CALCulate<Ch>:FSIMulator:SENDed:DEEMbed:PORT<Pt>:STATe      — De-Embedding Port n ON/OFF      (calcfsimsenddeemportstat.html)
#   CALCulate<Ch>:FSIMulator:SENDed:DEEMbed:PORT<Pt>:USER:FILename — the *.S2P of port n          (calcfsimsenddeemportuserfil.html)
#   CALCulate<Ch>:FSIMulator:SENDed:PMCircuit:STATe / …:ZCONversion:STATe — embedding / port Z conversion: kept off, so
#   only ERP's networks act. CALC:DATA:SDATa is the data with all processing but formatting (calcdatasdat.html), i.e.
#   de-embedded while the simulator is on — so the raw sweep for ERP is taken with the simulator off, then the
#   de-embedded one with it on, in one held sequence (nothing moves between them).
$script:S2Fsim = 'CALCulate(1).FSIMulator'
$script:S2FsimPaths = @('CALCulate(1).FSIMulator.SENDed.DEEMbed.PORT(1).USER.FILename', 'CALCulate(1).FSIMulator.SENDed.DEEMbed.PORT(2).USER.FILename',
    'CALCulate(1).FSIMulator.SENDed.DEEMbed.PORT(1).STATe', 'CALCulate(1).FSIMulator.SENDed.DEEMbed.PORT(2).STATe',
    'CALCulate(1).FSIMulator.SENDed.DEEMbed.STATe', 'CALCulate(1).FSIMulator.SENDed.PMCircuit.STATe',
    'CALCulate(1).FSIMulator.SENDed.ZCONversion.STATe', 'CALCulate(1).FSIMulator.STATe')
$script:VnaDeembedMaxBytes = 2097152
$script:S2DeembedChanged = 'ВАЦ: поправка на переходы стенда в S2VNA (симулятор оснастки) изменена после настройки из ERP; повторите настройку экрана из ERP'
function Assert-VnaDeembedArgs {
    param($Deembed)
    # The typed envelope only: hashes, port numbers and sizes — never a path or a COM name from ERP.
    if ([string]$Deembed.hash -notmatch '^[0-9a-f]{64}$') { throw 'ВАЦ: неверный отпечаток поправки на переходы' }
    $ports = @($Deembed.ports)
    if ($ports.Count -gt 2) { throw 'ВАЦ: поправка на переходы — не больше двух портов' }
    $seen = @{}
    foreach ($port in $ports) {
        $number = ConvertTo-VnaInteger $port.port 1 2 'порт поправки'
        if ($seen.ContainsKey($number)) { throw 'ВАЦ: порт поправки на переходы повторяется' }
        $seen[$number] = $true
        if ([string]$port.sha256 -notmatch '^[0-9a-f]{64}$') { throw 'ВАЦ: неверная контрольная сумма файла поправки' }
        [void](ConvertTo-VnaInteger $port.size 1 $script:VnaDeembedMaxBytes 'размер файла поправки')
    }
}
function Get-VnaDeembedPath {
    param([string]$Sha256)
    if ($Sha256 -notmatch '^[0-9a-f]{64}$') { throw 'ВАЦ: неверная контрольная сумма файла поправки' }
    $directory = Join-Path (Get-VnaControlRoot) 'fixtures'
    [void][IO.Directory]::CreateDirectory($directory)
    return Join-Path $directory ($Sha256 + '.s2p')
}
function Test-VnaDeembedFile {
    param($Port)
    $path = Get-VnaDeembedPath ([string]$Port.sha256)
    if (-not [IO.File]::Exists($path)) { return $false }
    return (Get-Item -LiteralPath $path).Length -eq [long]$Port.size -and
        (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ceq [string]$Port.sha256
}
function Save-VnaDeembedDownload {
    param([string]$Base, [string]$AuthToken, [string]$SessionId, [string]$Sha256, [string]$OutFile)
    $headers = @{ Authorization = "Bearer $AuthToken"; 'X-Agent-Machine-Id' = (Get-MachineId) }
    Invoke-WebRequest -UseBasicParsing -Method Get -Uri ($Base + '/api/stock/vna/sessions/' + $SessionId + '/deembed/' + $Sha256) `
        -Headers $headers -TimeoutSec 15 -OutFile $OutFile | Out-Null
}
$script:VnaDeembedNote = ''
function Save-VnaDeembedFiles {
    param([string]$Base, [string]$AuthToken, $Command)
    # Before any COM: the files apply_screen names are fetched and checked by SHA-256 (a cached one is reused).
    # Review #1112: a failed download never fails the screen — the file stays absent, apply_screen leaves S2VNA
    # without the correction and says why ($script:VnaDeembedNote); ERP corrects by itself as always.
    $script:VnaDeembedNote = ''
    $deembed = $Command.args.deembed
    if ($Command.op -cne 'apply_screen' -or $null -eq $deembed) { return }
    try { Assert-VnaDeembedArgs $deembed } catch { $script:VnaDeembedNote = $_.Exception.Message; return }
    foreach ($port in @($deembed.ports)) {
        if (Test-VnaDeembedFile $port) { continue }
        $path = Get-VnaDeembedPath ([string]$port.sha256)
        $temporary = $path + '.download'
        try {
            # 2.16.0: two connections of 15 s instead of one of 30 s (the same time in all): a connection that does not open is
            # not opened by waiting for it.
            try { Save-VnaDeembedDownload $Base $AuthToken ([string]$Command.session_id) ([string]$port.sha256) $temporary }
            catch {
                if (-not (Test-VnaErpTransient $_.Exception)) { throw }
                Save-VnaDeembedDownload $Base $AuthToken ([string]$Command.session_id) ([string]$port.sha256) $temporary
            }
            $size = (Get-Item -LiteralPath $temporary).Length
            if ($size -gt $script:VnaDeembedMaxBytes) { throw 'файл поправки больше 2 МиБ' }
            $hash = (Get-FileHash -LiteralPath $temporary -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($size -ne [long]$port.size -or $hash -cne [string]$port.sha256) { throw 'файл поправки из ERP не совпал по контрольной сумме' }
            Move-Item -LiteralPath $temporary -Destination $path -Force
        } catch {
            $script:VnaDeembedNote = "файл поправки порта $($port.port) не загружен из ERP: $($_.Exception.Message)"
            Write-Log ('ВАЦ: ' + $script:VnaDeembedNote)
        } finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force } }
    }
}
function Get-S2FixtureState {
    param($Scpi)
    $state = [ordered]@{}
    foreach ($path in $script:S2FsimPaths) { $state[$path] = Invoke-S2Io $Scpi $path }
    return [pscustomobject]$state
}
function Test-S2DeembedFileName {
    param($Actual, [string]$Expected)
    # S2VNA may read the name back with or without its folder: the file name decides (ours is the SHA-256).
    $text = [string]$Actual
    return $text -and [IO.Path]::GetFileName($text) -ieq [IO.Path]::GetFileName($Expected)
}
function Clear-S2Deembed {
    param($Scpi, $Owner, [string]$OwnerPath)
    # ERP's de-embedding off, then the fixture simulator as before the first ERP de-embedding of this session.
    # Review #1112: switches go OFF first (that is what a raw sweep needs); the operator's file names come back best
    # effort (a deleted file is not worth a blocked session); the owner record is cleared on every path.
    if (-not $Owner -or (-not $Owner.fsim_before -and -not $Owner.deembed)) { return }
    $before = $Owner.fsim_before
    try {
        foreach ($path in @("$($script:S2Fsim).STATe", "$($script:S2Fsim).SENDed.DEEMbed.STATe",
                            "$($script:S2Fsim).SENDed.DEEMbed.PORT(1).STATe", "$($script:S2Fsim).SENDed.DEEMbed.PORT(2).STATe")) {
            Set-S2Checked $Scpi $path $false
        }
        if ($before) {
            foreach ($path in $script:S2FsimPaths) {
                $value = $before.$path
                if ($path -like '*.USER.FILename') {
                    if ([string]$value) {
                        try { Invoke-S2Io $Scpi $path set ([string]$value) }
                        catch { Write-Log ("ВАЦ: прежний файл симулятора оснастки не возвращён ($path): " + $_.Exception.Message) }
                    }
                    continue
                }
                Set-S2Checked $Scpi $path ([bool]$value)
            }
        }
    } finally {
        Set-VnaOwnerField $Owner 'deembed' $null; Set-VnaOwnerField $Owner 'fsim_before' $null
        if ($OwnerPath) { Write-VnaJson $OwnerPath $Owner }
    }
}
function Set-S2Deembed {
    param($Scpi, $Owner, [string]$OwnerPath, $Deembed)
    $ports = @($Deembed.ports)
    if (-not $ports.Count) { Clear-S2Deembed $Scpi $Owner $OwnerPath; return }
    # The fixture simulator state before ERP's first de-embedding is kept in owner.json (like the trigger mode).
    if (-not $Owner.fsim_before) { Set-VnaOwnerField $Owner 'fsim_before' (Get-S2FixtureState $Scpi); Write-VnaJson $OwnerPath $Owner }
    $active = @()
    foreach ($number in 1,2) {
        $prefix = "$($script:S2Fsim).SENDed.DEEMbed.PORT($number)"
        $port = @($ports | Where-Object { [int]$_.port -eq $number })
        if (-not $port.Count) { Set-S2Checked $Scpi "$prefix.STATe" $false; continue }
        if (-not (Test-VnaDeembedFile $port[0])) { throw 'ВАЦ: файл поправки на переход не загружен из ERP' }
        $path = Get-VnaDeembedPath ([string]$port[0].sha256)
        Invoke-S2Io $Scpi "$prefix.USER.FILename" set $path
        if (-not (Test-S2DeembedFileName (Invoke-S2Io $Scpi "$prefix.USER.FILename") $path)) { throw "ВАЦ: S2VNA не принял файл поправки порта $number" }
        Set-S2Checked $Scpi "$prefix.STATe" $true
        $active += [pscustomobject]@{ port = $number; sha256 = [string]$port[0].sha256; path = $path }
    }
    Set-S2Checked $Scpi "$($script:S2Fsim).SENDed.PMCircuit.STATe" $false
    Set-S2Checked $Scpi "$($script:S2Fsim).SENDed.ZCONversion.STATe" $false
    Set-S2Checked $Scpi "$($script:S2Fsim).SENDed.DEEMbed.STATe" $true
    Set-S2Checked $Scpi "$($script:S2Fsim).STATe" $true
    Set-VnaOwnerField $Owner 'deembed' ([pscustomobject]@{ hash = [string]$Deembed.hash; ports = $active }); Write-VnaJson $OwnerPath $Owner
}
function Test-S2Deembed {
    param($Scpi, $Owner)
    # True when the fixture simulator holds exactly ERP's de-embedding of this item (owner.deembed).
    $active = $Owner.deembed
    if (-not (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).STATe")) -or
        -not (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).SENDed.DEEMbed.STATe")) -or
        (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).SENDed.PMCircuit.STATe")) -or
        (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).SENDed.ZCONversion.STATe"))) { return $false }
    foreach ($number in 1,2) {
        $prefix = "$($script:S2Fsim).SENDed.DEEMbed.PORT($number)"
        $port = @($active.ports | Where-Object { [int]$_.port -eq $number })
        if ((Test-S2On (Invoke-S2Io $Scpi "$prefix.STATe")) -ne [bool]$port.Count) { return $false }
        if ($port.Count -and -not (Test-S2DeembedFileName (Invoke-S2Io $Scpi "$prefix.USER.FILename") ([string]$port[0].path))) { return $false }
    }
    return $true
}
function Assert-S2Deembed {
    param($Scpi, $Owner)
    # Before every sweep and screen: the fixture simulator holds exactly ERP's de-embedding of this item, or is off.
    $active = if ($Owner) { $Owner.deembed } else { $null }
    if (-not $active) {
        if (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).STATe")) { throw 'ВАЦ: в S2VNA включён симулятор оснастки — замер не принимается; поправку на переходы задаёт только ERP' }
        return
    }
    if (-not (Test-S2Deembed $Scpi $Owner)) { throw $script:S2DeembedChanged }
}
function Repair-S2Deembed {
    param($Scpi, $Owner, [string]$OwnerPath)
    # Review #1112: ERP's de-embedding changed on S2VNA (by hand, or half set) is taken back instead of blocking the
    # item: ERP judges the raw sweep anyway. → the reason, or '' when nothing was wrong.
    if (-not $Owner) { return '' }
    # 2.16.0: an apply_screen stopped after its first write leaves the «before» state and no record of what is on. With the
    # simulator on, every later screen and sweep was refused — until a stop erased the calibration. Now it is taken back.
    if (-not $Owner.deembed -and $Owner.fsim_before -and (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).STATe"))) {
        $null = Clear-S2Deembed $Scpi $Owner $OwnerPath
        return 'прошлая установка поправки на переходы в S2VNA прервалась — поправка выключена'
    }
    if (-not $Owner.deembed -or (Test-S2Deembed $Scpi $Owner)) { return '' }
    $null = Clear-S2Deembed $Scpi $Owner $OwnerPath
    return 'поправка на переходы в S2VNA была изменена на приборе — выключена'
}
function Test-VnaKitText {
    param($Value, [int]$MinLength)
    # Contract KitLabel / standard label: up to 64 characters, no control characters.
    return $Value -is [string] -and $Value.Length -ge $MinLength -and $Value.Length -le 64 -and $Value -notmatch '[\x00-\x1f\x7f]' -and
        ($MinLength -eq 0 -or $Value.Trim().Length -gt 0)
}
function ConvertTo-VnaKitNumber {
    param($Value, [string]$Label)
    $number = [double]$Value
    if ([double]::IsNaN($number) -or [double]::IsInfinity($number)) { throw "ВАЦ: недопустимое число в описании меры ($Label)" }
    return $number
}
function Get-S2KitStandardType {
    param($Scpi, [int]$Index)
    # $null: S2VNA rejected the index (no such standard) or has no type for it.
    try { $type = ([string](Invoke-S2Io $Scpi "SENSe(1).CORRection.COLLect.CKIT.STAN($Index).TYPE")).Trim().ToUpperInvariant() } catch { return $null }
    if (-not $type) { return $null }
    return $type
}
function Read-S2KitStandards {
    param($Scpi)
    # Reads the selected kit as S2VNA defines it (ported from tools/vna-measure Get-VnaKitStandards). Units are S2VNA's
    # own and pass through unchanged: C0…C3 in 1e-15/-27/-36/-45 F, L0…L3 in 1e-12/-24/-33/-42 H, delay s, loss Ω/s, Z0 Ω.
    # S2VNA's COM has no standard count, so the list runs until the instrument rejects an index. A rejection counts as
    # the end only when it repeats and the next index is rejected too: a COM failure inside the list fails the op
    # instead of returning a truncated kit. Any failure reading a standard's fields fails the op as well.
    $prefix = 'SENSe(1).CORRection.COLLect.CKIT.STAN'
    $standards = @(); $ended = $false
    for ($index = 1; $index -le $script:VnaKitEntriesMax; $index++) {
        $type = Get-S2KitStandardType $Scpi $index
        if ($null -eq $type) {
            if ($null -ne (Get-S2KitStandardType $Scpi $index) -or $null -ne (Get-S2KitStandardType $Scpi ($index + 1))) {
                throw "ВАЦ: мера $index набора не прочитана — список мер прочитан не полностью"
            }
            $ended = $true; break
        }
        if ($type -cnotin $script:VnaKitTypes) { continue }
        $label = ([string](Invoke-S2Io $Scpi "$prefix($index).LABel")).Trim()
        if (-not (Test-VnaKitText $label 0)) { throw "ВАЦ: недопустимое название меры $index набора" }
        $c = [double[]]@(0, 0, 0, 0); $l = [double[]]@(0, 0, 0, 0)
        for ($k = 0; $k -lt 4; $k++) {
            if ($type -ceq 'OPEN') { $c[$k] = ConvertTo-VnaKitNumber (Invoke-S2Io $Scpi "$prefix($index).C$k") "C$k" }
            if ($type -ceq 'SHORT') { $l[$k] = ConvertTo-VnaKitNumber (Invoke-S2Io $Scpi "$prefix($index).L$k") "L$k" }
        }
        $standards += [ordered]@{ label = $label; type = $type
            delay = (ConvertTo-VnaKitNumber (Invoke-S2Io $Scpi "$prefix($index).DELay") 'задержка')
            loss = (ConvertTo-VnaKitNumber (Invoke-S2Io $Scpi "$prefix($index).LOSS") 'потери')
            z0 = (ConvertTo-VnaKitNumber (Invoke-S2Io $Scpi "$prefix($index).Z0") 'Z0')
            c = $c; l = $l }
    }
    if (-not $ended) { throw "ВАЦ: конец списка мер набора не найден за $($script:VnaKitEntriesMax) позиций" }
    if ($standards.Count -gt $script:VnaKitStandardsMax) { throw "ВАЦ: в наборе больше $($script:VnaKitStandardsMax) мер OPEN/SHORT/LOAD/THRU ($($standards.Count))" }
    return ,@($standards)
}
function Test-S2KitSlot {
    param($Scpi, [int]$Slot)
    # $true when S2VNA accepted this kit number and reads it back; the selection is restored by the caller.
    $select = 'SENSe(1).CORRection.COLLect.CKIT.SELect'
    try { Invoke-S2Io $Scpi $select set $Slot; return ([int](Invoke-S2Io $Scpi $select) -eq $Slot) } catch { return $false }
}
function Read-S2KitByLabel {
    param($Scpi, [string]$Label)
    # Read-only: the kit is found by its S2VNA label (never a slot from ERP), read, and the operator's selected kit
    # is put back and verified by reading, also when the search or the reading fails.
    $select = 'SENSe(1).CORRection.COLLect.CKIT.SELect'
    $previous = [int](Invoke-S2Io $Scpi $select)
    try {
        $found = @()
        for ($slot = 1; $slot -le $script:VnaKitSlotsMax; $slot++) {
            if (-not (Test-S2KitSlot $Scpi $slot)) {
                # Same rule as for standards: a refused number ends the list only if it repeats and the next one is refused.
                if ((Test-S2KitSlot $Scpi $slot) -or (Test-S2KitSlot $Scpi ($slot + 1))) { throw "ВАЦ: набор №$slot в S2VNA не выбран — список наборов прочитан не полностью" }
                break
            }
            if (([string](Invoke-S2Io $Scpi 'SENSe(1).CORRection.COLLect.CKIT.LABel')).Trim() -ceq $Label) { $found += $slot }
        }
        if (-not $found.Count) { throw "ВАЦ: в S2VNA нет калибровочного набора «$Label»" }
        if ($found.Count -gt 1) { throw "ВАЦ: в S2VNA несколько наборов «$Label» (номера $($found -join ', ')) — оставьте один" }
        Set-S2Checked $Scpi $select ([int]$found[0])
        $standards = Read-S2KitStandards $Scpi
        if (-not @($standards).Count) { throw "ВАЦ: в наборе «$Label» нет мер OPEN/SHORT/LOAD/THRU" }
    } finally { Set-S2Checked $Scpi $select $previous }
    return @{ label = $Label; standards = @($standards) }
}
function Invoke-S2BenchOp {
    param($Application, $Scpi, $Command, $Owner, [string]$OwnerPath, [string]$Serial, [hashtable]$Result)
    $argsValue = $Command.args
    switch -CaseSensitive ($Command.op) {
        'device_status' {
            $Result.name = [string]$Application.Name; $Result.ready = [bool]$Application.Ready
            $Result.warmup_min = Get-VnaWarmupMinutes
            $Result.temperatures = Get-S2Temperatures $Scpi
            $acm = Get-S2AcmInfoOptional $Scpi
            $Result.acm = if ($acm) { [ordered]@{ model = $acm.model; serial = $acm.serial; min_hz = $acm.min_hz; max_hz = $acm.max_hz } } else { $null }
            $Result.correction = Get-S2BenchCorrection $Scpi $null -Report
            $Result.screen_hash = Get-S2ActiveScreenHash $Scpi $Serial
        }
        'apply_screen' {
            $screenHash = Assert-VnaScreenHash $argsValue.screen_hash
            $spec = ConvertTo-VnaScreen $argsValue.screen
            # 2.14.0: `deembed` — the item's adapters removed on S2VNA too (none: ERP's de-embedding off); absent — as is.
            $deembed = $argsValue.deembed
            if ($null -ne $deembed) { Assert-VnaDeembedArgs $deembed }
            $deembedNote = Repair-S2Deembed $Scpi $Owner $OwnerPath
            # 2.13.6: the screen is written on a held sweep (a continuous one blocked it, 01.12), then the operator's
            # trigger mode comes back.
            Assert-S2BenchReady $Scpi $Owner $null '' -SkipScreen   # reads only: a refusal changes nothing
            $before = Enter-S2Hold $Scpi $Owner $OwnerPath 'INT'; $done = $false
            try {
                Save-VnaScreenSpec $screenHash $spec $Serial $Command.session_id
                $selected = [int](Invoke-S2Io $Scpi 'SERVice.CHANnel(1).TRACe(1).ACTive')
                try { Set-S2Screen $Scpi $spec }
                finally { Restore-S2Selection $Scpi $selected @($spec.traces).Count }
                if ($null -ne $deembed) {
                    # Review #1112: the instrument's correction is extra — a file S2VNA refuses (or one that never
                    # arrived) leaves S2VNA without it and the item goes on with ERP's own correction.
                    try {
                        if (@($deembed.ports).Count -and $script:VnaDeembedNote) { throw $script:VnaDeembedNote }
                        Set-S2Deembed $Scpi $Owner $OwnerPath $deembed
                        $deembedSet = $true
                    } catch {
                        $deembedSet = $false
                        $deembedNote = ($_.Exception.Message -replace '^ВАЦ: ', '')
                        Write-Log ('ВАЦ: поправка на переходы в S2VNA не включена: ' + $deembedNote)
                        try { Clear-S2Deembed $Scpi $Owner $OwnerPath } catch { Write-Log ('ВАЦ: ' + $_.Exception.Message) }
                    }
                }
                $read = Read-S2Screen $Scpi $spec
                $done = $true
            } finally { Exit-S2Hold $Scpi $Owner $OwnerPath $before -Quiet:(-not $done) }
            if (@($read.issues).Count) { throw ('ВАЦ: ' + $read.issues[0]) }
            if (-not (Test-VnaScreenMatch $read $spec)) { throw 'ВАЦ: прочитанный экран S2VNA не совпадает с заданным в ERP' }
            Set-VnaOwnerField $Owner 'screen_hash' $screenHash; Write-VnaJson $OwnerPath $Owner
            Write-VnaJson (Join-Path (Get-VnaControlRoot) 'screen-active.json') @{
                serial = $Serial; screen_hash = $screenHash; session_id = $Command.session_id; applied_at = [DateTime]::UtcNow.ToString('o') }
            $Result.screen = $read.screen; $Result.screen_hash = $screenHash
            if ($null -ne $deembed -and $deembedSet) { $Result.deembed_hash = [string]$deembed.hash }
            elseif ($null -ne $deembed) { $Result.deembed_hash = $null }
            if ($deembedNote) { $Result.deembed_warning = $deembedNote.Substring(0, [Math]::Min(500, $deembedNote.Length)) }
        }
        'acm_confidence' {
            if (-not $Owner.calibration -or $Owner.calibration.method -cne 'acm') { throw 'ВАЦ: доверительный тест выполняется только после калибровки АКМ' }
            $profile = $argsValue.profile
            if ([int]$profile.points -gt $script:VnaConfidencePointsMax) { throw "ВАЦ: доверительный тест АКМ — не более $($script:VnaConfidencePointsMax) точек" }
            $screenHash = if ($Owner.screen_hash) { [string]$Owner.screen_hash } else { '' }
            Assert-S2BenchReady $Scpi $Owner $profile $screenHash -RequireAllTraces
            $info = Assert-S2Acm $Scpi ([string]$argsValue.module_serial) ([double]$profile.start_hz) ([double]$profile.stop_hz) $Owner.calibration.definition
            $indices = [ordered]@{}
            foreach ($param in @($profile.traces)) { $indices[[string]$param] = Get-S2TraceIndex $Scpi ([string]$param) }
            # Hold sweeps and use the internal trigger, as during the ECAL itself: a BUS trigger left by a capture
            # must not block the module's own acquisition, and free-running sweeps must not overwrite its data.
            $before = Enter-S2Hold $Scpi $Owner $OwnerPath 'INT'; $done = $false
            try {
                # 2.14.0 (review #1112): the ACM confidence test compares raw data with the module's memory — never
                # through the fixture simulator: ERP's de-embedding off, and an operator's one refuses.
                Clear-S2Deembed $Scpi $Owner $OwnerPath
                if (Test-S2On (Invoke-S2Io $Scpi "$($script:S2Fsim).STATe")) { throw 'ВАЦ: в S2VNA включён симулятор оснастки — доверительный тест АКМ не выполняется' }
                Invoke-S2Io $Scpi 'SENSe(1).CORRection.COLLect.ECAL.CCHeck.ACQuire' call
                if ((Invoke-S2Io $Scpi 'IEEE4882.OPC') -ne 1) { throw 'ВАЦ: доверительный тест не завершён' }
                $frequencies = [double[]]@(Invoke-S2Io $Scpi 'SENSe(1).FREQuency.DATA')
                Assert-S2Grid $frequencies $profile
                $data = [ordered]@{}; $memory = [ordered]@{}
                foreach ($param in @($indices.Keys)) {
                    $index = $indices[$param]
                    $data[$param] = ConvertTo-S2Pairs (Invoke-S2Io $Scpi "CALCulate(1).TRACe($index).DATA.SDATa") $frequencies.Count $param
                    $memory[$param] = ConvertTo-S2Pairs (Invoke-S2Io $Scpi "CALCulate(1).TRACe($index).DATA.SMEMory") $frequencies.Count ($param + ' (память АКМ)')
                }
                $done = $true
            } finally { Exit-S2Hold $Scpi $Owner $OwnerPath $before -Quiet:(-not $done) }
            if ($screenHash) { Update-S2AutoScale $Scpi (Get-VnaScreenSpec $screenHash) }
            $after = Assert-S2Acm $Scpi ([string]$argsValue.module_serial) ([double]$profile.start_hz) ([double]$profile.stop_hz) $Owner.calibration.definition
            if ($after.serial -cne $info.serial -or (Get-VnaSerial $Application) -cne $Serial) { throw 'ВАЦ: прибор или АКМ заменены во время доверительного теста' }
            $Result.module_serial = $info.serial; $Result.frequencies_hz = $frequencies
            $Result.data = $data; $Result.memory = $memory; $Result.temperatures = Get-S2Temperatures $Scpi
        }
        'store_memory' {
            $screenHash = Assert-VnaScreenHash $argsValue.screen_hash
            Assert-S2BenchReady $Scpi $Owner $null $screenHash
            $count = @((Get-VnaScreenSpec $screenHash).traces).Count
            $numbers = @(foreach ($number in @($argsValue.traces)) { ConvertTo-VnaInteger $number 1 $count 'номер графика' })
            if (-not $numbers.Count -or @($numbers | Select-Object -Unique).Count -ne $numbers.Count) { throw 'ВАЦ: графики для памяти повторяются или не заданы' }
            $selected = [int](Invoke-S2Io $Scpi 'SERVice.CHANnel(1).TRACe(1).ACTive')
            try {
                foreach ($number in $numbers) {
                    Invoke-S2Io $Scpi "CALCulate(1).PARameter($number).SELect" call
                    Invoke-S2Io $Scpi 'CALCulate(1).SELected.MATH.MEMorize' call
                }
            } finally { Restore-S2Selection $Scpi $selected $count }
            $Result.screen_hash = $screenHash; $Result.memorized = $numbers
        }
        'release' {
            $screenHash = $null
            if ($null -ne $argsValue.screen_hash) {
                $screenHash = Assert-VnaScreenHash $argsValue.screen_hash
                if ($Owner.screen_hash -cne $screenHash) { throw 'ВАЦ: экран ERP с этим отпечатком не применялся в этой сессии' }
            }
            # Unlike restore, the operator state is not loaded: the ERP screen and calibration stay for viewing.
            # 2.14.0: ERP's de-embedding goes off — the fixture simulator as it was before it (held while written).
            if ($Owner.fsim_before) {
                $before = Enter-S2Hold $Scpi $Owner $OwnerPath 'INT'; $done = $false
                try { Clear-S2Deembed $Scpi $Owner $OwnerPath; $done = $true }
                finally { Exit-S2Hold $Scpi $Owner $OwnerPath $before -Quiet:(-not $done) }
            }
            Set-S2Checked $Scpi 'TRIGger.SEQuence.SOURce' 'INT'
            Set-S2Checked $Scpi 'INITiate(1).CONTinuous' $true
            Set-VnaOwnerField $Owner 'released' $true; Write-VnaJson $OwnerPath $Owner
            $Result.released = $true; $Result.continuous = $true; $Result.screen_hash = $screenHash
        }
        'read_kit' {
            if (-not (Test-VnaKitText $argsValue.label 1)) { throw 'ВАЦ: неверная метка калибровочного набора' }
            # Both labels are compared trimmed; the receipt echoes the ERP label exactly as sent (server checks equality).
            $kit = Read-S2KitByLabel $Scpi ([string]$argsValue.label).Trim()
            if ((Get-VnaSerial $Application) -cne $Serial) { throw 'ВАЦ: прибор заменён во время чтения набора' }
            $Result.label = [string]$argsValue.label; $Result.standards = @($kit.standards)
        }
        default { throw 'ВАЦ: неизвестная операция рабочего места' }
    }
}
function Invoke-S2CaptureV2 {
    param($Application, $Scpi, $ArgsValue, $Owner, [string]$Serial, [hashtable]$Result)
    $screenHash = Assert-VnaScreenHash $ArgsValue.screen_hash
    $profile = $ArgsValue.profile
    $ownerPath = Join-Path (Get-VnaControlRoot) 'owner.json'
    # 2.14.0: with ERP's de-embedding on S2VNA the raw sweep (ERP's reference) is taken with the fixture simulator off,
    # then the instrument-de-embedded one with it on — one held sequence, nothing moves in between; the live screen
    # keeps the de-embedding. `deembed` in the args asks for the second sweep. Review #1112: whatever goes wrong with
    # the instrument's correction, the raw sweep is still taken and returned, with the reason (`deembed_warning`).
    $wanted = $ArgsValue.deembed
    $note = Repair-S2Deembed $Scpi $Owner $ownerPath
    $active = $Owner.deembed
    $second = $null -ne $wanted -and @($wanted.ports).Count -gt 0
    if ($second) {
        Assert-VnaDeembedArgs $wanted
        if (-not $active -or [string]$active.hash -cne [string]$wanted.hash) {
            $second = $false
            if (-not $note) { $note = 'поправка на переходы в S2VNA не включена для этого изделия' }
        }
    }
    Assert-S2BenchReady $Scpi $Owner $profile $screenHash -RequireAllTraces
    $indices = [ordered]@{}
    foreach ($param in @($profile.traces)) { $indices[[string]$param] = Get-S2TraceIndex $Scpi ([string]$param) }
    $fsim = "$($script:S2Fsim).STATe"
    # 2.13.6: the sweep and its reads run held; then the operator's trigger mode (continuous) comes back.
    $before = Enter-S2Hold $Scpi $Owner $ownerPath 'BUS'; $done = $false
    try {
        if ($active) { Set-S2Checked $Scpi $fsim $false }
        Invoke-S2SweepOnce $Scpi
        $frequencies = @(Invoke-S2Io $Scpi 'SENSe(1).FREQuency.DATA')
        $data = @{}
        foreach ($param in @($indices.Keys)) { $data[$param] = @(Invoke-S2Io $Scpi "CALCulate(1).TRACe($($indices[$param])).DATA.SDATa") }
        $corrected = $null
        if ($active) {
            try {
                Set-S2Checked $Scpi $fsim $true
                if ($second) {
                    Invoke-S2SweepOnce $Scpi
                    Assert-VnaEqual @(Invoke-S2Io $Scpi 'SENSe(1).FREQuency.DATA') $frequencies 'частоты развёртки с поправкой'
                    $values = @{}
                    foreach ($param in @($indices.Keys)) { $values[$param] = @(Invoke-S2Io $Scpi "CALCulate(1).TRACe($($indices[$param])).DATA.SDATa") }
                    $corrected = $values
                }
            } catch {
                # The raw sweep stands; S2VNA is left without the correction (switched off, the session not blocked).
                $corrected = $null
                $note = 'развёртка с поправкой S2VNA не снята: ' + ($_.Exception.Message -replace '^ВАЦ: ', '')
                Write-Log ('ВАЦ: ' + $note)
                try { Clear-S2Deembed $Scpi $Owner $ownerPath } catch { Write-Log ('ВАЦ: ' + $_.Exception.Message) }
            }
        }
        Update-S2AutoScale $Scpi (Get-VnaScreenSpec $screenHash)
        Assert-S2BenchReady $Scpi $Owner $profile $screenHash -RequireAllTraces
        Assert-VnaEqual @(Invoke-S2Io $Scpi 'SENSe(1).FREQuency.DATA') $frequencies 'частоты после чтения'
        $done = $true
    } finally {
        # An interrupted raw sweep still leaves the item's de-embedding on the live screen.
        if ($Owner.deembed -and -not $done) { try { Set-S2Checked $Scpi $fsim $true } catch {} }
        Exit-S2Hold $Scpi $Owner $ownerPath $before -Quiet:(-not $done)
    }
    if ((Get-VnaSerial $Application) -cne $Serial) { throw 'ВАЦ: прибор заменён во время развёртки' }
    $correction = @{}; foreach ($param in @($indices.Keys)) { $correction[$param] = 'COR' }
    $Result.correction = $correction; $Result.profile = $profile
    $Result.artifacts = @((ConvertTo-S2Artifact $frequencies $data $profile))
    if ($second -and $null -ne $corrected) {
        $artifact = ConvertTo-S2Artifact $frequencies $corrected $profile
        $artifact.file_name = 's2vna-deembedded.s2p'
        $Result.deembed_hash = [string]$wanted.hash; $Result.deembedded = $artifact
    }
    if ($note) { $Result.deembed_warning = $note.Substring(0, [Math]::Min(500, $note.Length)) }
    $Result.temperatures = Get-S2Temperatures $Scpi; $Result.screen_hash = $screenHash
}
function Get-VnaManifest {
    return Read-VnaJson (Join-Path (Get-VnaControlRoot) 'commissioned.json')
}
function New-VnaControlAdvert {
    param([string[]]$Methods)
    # Protocol 2 (bench ops) is a superset of 1: the server still hands this agent v1 session commands.
    return @{ version = 2; methods = @($Methods); ops = @($script:VnaControlOps) }
}
function Get-VnaControlCapability {
    param($Observation)
    if (-not $Observation -or -not $Observation.ready) { return $null }
    $methods = @(); $manifest = Get-VnaManifest
    if ($manifest -and $manifest.instrument_serial -ceq $Observation.serial -and $manifest.ordinary_state_verified -eq $true) {
        foreach ($kit in @($manifest.kits)) {
            if ($kit.method -ceq 'acm' -and $kit.registry_fingerprint -match '^[a-f0-9]{64}$' -and $kit.definition.serial) { $methods = @('acm'); break }
        }
    }
    return New-VnaControlAdvert $methods
}
function Invoke-VnaSessionApi {
    param([string]$Base, [string]$AuthToken, [string]$Path, $Body, [string]$Method = 'Get', [int]$TimeoutSec = 10)
    $headers = @{ Authorization = "Bearer $AuthToken"; 'X-Agent-Machine-Id' = (Get-MachineId) }
    $parameters = @{ Method = $Method; Uri = $Base + $Path; Headers = $headers; TimeoutSec = $TimeoutSec }
    if ($null -ne $Body) {
        $parameters.ContentType = 'application/json; charset=utf-8'
        $parameters.Body = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $Body -Depth 70 -Compress))
    }
    return Invoke-RestMethod @parameters
}
# 2.16.0 (СИ.002, 22.12.2026). Every command runs in a new process, and that process used to open its OWN connection to ERP
# for the lease check: one attempt, 10 s. Over the shop's public address a new connection takes 0,65 s (half of them), 3,2 s
# (one of ten), 5,4 s (the slowest of 40 measured) — and on that day five of 25 did not open in 10 s, while the agent's open
# connection kept answering the very same request. So the parent makes the check on its open connection right before it
# starts the process and hands the answer over (it also repeats it every 2 s and stops the process when the lease is lost).
# The process asks by itself only when that answer is missing or old: 8 s an attempt (half as long again as the slowest one
# measured), 1, 2, 4, 4 … s apart, for 25 s: three connections that never open, or eight quick «502» while ERP restarts (9 s to
# 100 s by the log of the bench PC). At worst 27 s — the COM work still fits the 45 s of a settings command.
$script:VnaLeaseMaxAgeSec = 15
$script:VnaLeaseTimeoutSec = 8
$script:VnaLeaseBudgetSec = 25
$script:VnaUnsentMark = 'команда на прибор не отправлялась'   # ERP knows a command the instrument never saw by these words
function Test-VnaErpTransient {
    param($Exception)
    # No answer at all, or a gateway without its server (an ERP update): worth another connection. 4xx is ERP's answer.
    for ($cause = $Exception; $cause; $cause = $cause.InnerException) {
        if ($cause -is [Net.WebException]) { return (Get-ErpStatusCode $cause) -in @(0, 500, 502, 503, 504) }
    }
    return $false
}
function Get-VnaCommandStatus {
    param([string]$Base, [string]$AuthToken, $Command, $Lease)
    if ($Lease -and $Lease.status -and $Lease.command_id -ceq $Command.command_id) {
        $age = ([DateTime]::UtcNow - [DateTime]::Parse($Lease.at).ToUniversalTime()).TotalSeconds
        if ($age -ge 0 -and $age -le $script:VnaLeaseMaxAgeSec) { return $Lease.status }
    }
    $spent = 0.0
    for ($attempt = 1; ; $attempt++) {
        $watch = [Diagnostics.Stopwatch]::StartNew()
        try { return (Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $Command.session_id) -TimeoutSec $script:VnaLeaseTimeoutSec) }
        catch {
            if (-not (Test-VnaErpTransient $_.Exception)) { throw }
            $timedOut = $_.Exception -is [Net.WebException] -and $_.Exception.Status -eq [Net.WebExceptionStatus]::Timeout
            $spent += [Math]::Max($watch.Elapsed.TotalSeconds, $(if ($timedOut) { $script:VnaLeaseTimeoutSec } else { 0 }))
            $pause = [Math]::Min(4, [Math]::Pow(2, $attempt - 1))
            Write-Log "ВАЦ: ERP не ответил на проверку сеанса перед «$($Command.op)» (попытка $attempt): $($_.Exception.Message)"
            if ($spent + $pause -gt $script:VnaLeaseBudgetSec) {
                throw "ВАЦ: ERP не ответил агенту (попыток: $attempt за $([int]$spent) с) — $($script:VnaUnsentMark)`n$($_.Exception.Message)"
            }
            Start-Sleep -Seconds $pause; $spent += $pause
        }
    }
}
# S2VNA rejects a COM call while it shows a window of its own or finishes a sweep: the call was not carried out.
$script:S2BusyCodes = @(-2147418111, -2147417846)   # RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER
$script:VnaRepeatableOps = @('device_status','apply_screen','apply_profile','prepare','restore')
function Test-S2Busy {
    param($Exception)
    for ($cause = $Exception; $cause; $cause = $cause.InnerException) {
        if ($cause -is [Runtime.InteropServices.COMException] -and $cause.ErrorCode -in $script:S2BusyCodes) { return $true }
    }
    return $false
}
function Invoke-S2CommandPatiently {
    param($Application, $Command, $Status, [string]$OwnerPath, [hashtable]$Preparation, $Watch, [double]$UntilSec = 0)
    # Only ops that write the same thing again, only while S2VNA says «busy», and never so late that the parent would stop
    # the process in the middle of the last attempt. A refusal in words would be the same the next time.
    for ($attempt = 1; ; $attempt++) {
        $began = if ($Watch) { $Watch.Elapsed.TotalSeconds } else { 0 }
        try { return (Invoke-S2Command $Application $Command $Status $OwnerPath -Preparation $Preparation) }
        catch {
            $now = if ($Watch) { $Watch.Elapsed.TotalSeconds } else { 0 }
            if ($attempt -gt 2 -or [string]$Command.op -cnotin $script:VnaRepeatableOps -or -not (Test-S2Busy $_.Exception) -or
                ([string]$Command.op -ceq 'prepare' -and (Test-Path -LiteralPath $OwnerPath)) -or
                ($UntilSec -and $now + $attempt + ($now - $began) -gt $UntilSec)) { throw }
            Write-Log "ВАЦ: S2VNA занята, «$($Command.op)» повторяется (попытка $attempt из 3): $($_.Exception.Message)"
            Start-Sleep -Seconds $attempt
        }
    }
}
function Assert-VnaLease {
    param($Command, $Status)
    $receipt = @($Status.commands | Where-Object { $_.command_id -ceq $Command.command_id })
    if (-not $Status.lease_held -or $Status.session_id -cne $Command.session_id -or
        $Status.instrument_serial -cne $Command.instrument_serial -or $Status.instrument_id -cne $Command.instrument_id -or
        $Status.version -ne $Command.expected_version -or $Status.step -ne $Command.expected_step -or
        $receipt.Count -ne 1 -or $receipt[0].status -cne 'claimed' -or
        $receipt[0].expected_version -ne $Command.expected_version -or $receipt[0].expected_step -ne $Command.expected_step -or
        ($Status.state -in @('aborted','recorded','failed','recovery_required')) -or
        ($Status.state -eq 'aborting' -and $Command.op -notin @('abort','restore'))) { throw 'ВАЦ: команда больше не владеет прибором или шагом сессии' }
}
function Get-VnaCommandPath {
    param($Command)
    $name = ([guid]::Parse($Command.command_id)).ToString() + '.json'
    $root = Get-VnaControlRoot
    $archive = Join-Path (Join-Path $root 'acknowledged') $name
    if ([IO.File]::Exists($archive)) { return $archive }
    return Join-Path $root $name
}
function New-VnaReceipt {
    param($Command, $Result, [string]$ErrorText, [Nullable[bool]]$BackupSaved = $null)
    $payload = @{ session_id = $Command.session_id; expected_version = $Command.expected_version; expected_step = $Command.expected_step }
    if ($ErrorText) { $payload.error = $ErrorText.Substring(0, [Math]::Min(2000, $ErrorText.Length)) } else { $payload.result = $Result }
    if ($ErrorText -and $Command.op -ceq 'prepare' -and $null -ne $BackupSaved) { $payload.backup_saved = [bool]$BackupSaved }
    return $payload
}
function Get-VnaJournal {
    param($Command)
    $path = Get-VnaCommandPath $Command
    $hash = Get-VnaDigest (ConvertTo-VnaCanonical $Command)
    $entry = Read-VnaJson $path
    if ($entry) {
        if ($entry.command_hash -cne $hash) { throw 'ВАЦ: содержимое повторной команды изменилось' }
        if ($entry.state -in @('received','executing')) {
            # The parent only consults an active worker after fencing it. On restart no COM is repeated.
            if ($entry.state -ceq 'executing' -and -not (Test-VnaHarmless $Command)) {
                Write-VnaJson (Get-VnaQuarantinePath $Command) @{
                    session_id = $Command.session_id; serial = $Command.instrument_serial; created_at = [DateTime]::UtcNow.ToString('o') }
            }
            $entry.state = 'uncertain'; $entry.payload = New-VnaReceipt $Command $null 'ВАЦ: выполнение прервано; результат неизвестен, требуется восстановление'
            Write-VnaJson $path $entry
        }
        return $entry
    }
    $entry = [pscustomobject]@{ command = $Command; command_hash = $hash; state = 'received'; received_at = [DateTime]::UtcNow.ToString('o')
        executing_at = $null; completed_at = $null; acknowledged = $false; payload = $null }
    Write-VnaJson $path $entry
    return $entry
}
# The operator's backup back on S2VNA: the `restore` op and, 2.15.0, the local restore of a session closed without its VNA
# (Restore-VnaOwnerBackup). The backup is checked against the SHA-256 kept in owner.json before any COM write.
function Restore-S2OwnerState {
    param($Scpi, $Owner)
    foreach ($pair in @(@($Owner.state_path,$Owner.state_hash),@($Owner.kit_path,$Owner.kit_hash))) {
        if (-not $pair[1] -or -not [IO.File]::Exists($pair[0]) -or (Get-FileHash -LiteralPath $pair[0] -Algorithm SHA256).Hash -cne $pair[1]) { throw 'ВАЦ: резервная копия отсутствует или повреждена' }
    }
    Invoke-S2Io $Scpi 'ABORt' call
    Set-S2Checked $Scpi 'INITiate(1).CONTinuous' $false
    Invoke-S2Io $Scpi 'SENSe(1).CORRection.COLLect.CLEar' call   # as the abort op: no half-collected calibration under the load
    Invoke-S2KitFile $Scpi LOAD ([int]$Owner.slot) ([string]$Owner.kit_path)
    Invoke-S2Io $Scpi 'MMEMory.LOAD.STATe' set $Owner.state_path
    # CDST contains the measurement/calibration; restore the store mode changed to create it.
    Set-S2Checked $Scpi 'MMEMory.STORe.STYPe' $Owner.original.values.'MMEMory.STORe.STYPe'
    # 2.12.1: the state file does not carry the sweep trigger; restore stopped it above (26.11 СИ.002 readback failure).
    Set-S2Checked $Scpi 'TRIGger.SEQuence.SOURce' $Owner.original.values.'TRIGger.SEQuence.SOURce'
    Set-S2Checked $Scpi 'INITiate(1).CONTinuous' $Owner.original.values.'INITiate(1).CONTinuous'
    Assert-VnaEqual (Get-S2State $Scpi) $Owner.original 'восстановленное состояние и назначения набора'
    $verifyKitPath = $Owner.kit_path + '.verify'
    Invoke-S2KitFile $Scpi STORe ([int]$Owner.slot) $verifyKitPath
    if ((Get-FileHash -LiteralPath $verifyKitPath -Algorithm SHA256).Hash -cne $Owner.kit_hash) { throw 'ВАЦ: восстановленные определения набора не совпали' }
}
# Killing a COM client does not cancel an operation in S2VNA's separate process: a quarantine of this session/serial is
# lifted only by an operator restart of S2VNA after it (one S2VNA process started later than the quarantine).
function Test-VnaQuarantineLifted {
    param($Quarantine, [string]$SessionId, [string]$Serial)
    if (-not $Quarantine) { return $true }
    $processes = @(Get-Process -Name S2VNA -ErrorAction Stop)
    return $Quarantine.serial -ceq $Serial -and $Quarantine.session_id -ceq $SessionId -and $processes.Count -eq 1 -and
        $processes[0].StartTime.ToUniversalTime() -gt [DateTime]::Parse($Quarantine.created_at).ToUniversalTime()
}
function Get-S2NoCorrection {
    param($Scpi)
    # $true — no correction is active on the instrument; $null — it could not be read (the stop itself is done).
    try { return -not (Test-S2On (Invoke-S2Io $Scpi 'SENSe(1).CORRection.STATe')) } catch { return $null }
}
# ---------------------------------------------------------------- 2.17.0: калибровка АКМ в файле на ПК ВАЦ
# S2VNA holds an ACM calibration in its memory only: `restore`, a restart of S2VNA or another calibration took it away for good
# (СИ.002, 22.12.2026). When ERP asks (`store` of save_calibration) the agent saves the channel state WITH the calibration — the CDST
# file `restore` already relies on — and every error coefficient read back over COM (help-s2/senscorrcoef.html):
#   SENSe<Ch>:CORRection:COEFficient[:DATA] <term>,<rcvport>,<srcport>   ES/ER/ED per port, EL/ET/EX per direction
# apply_profile brings it back when ERP asks (`calibration`). It counts only when the files, the instrument, the grid and the ACM
# definition are the same, S2VNA says «Кор» on every graph and every coefficient reads back as it was saved. Anything else: the
# correction is switched off, the profile is written as ever, the reason goes to ERP. ERP never takes the agent's «yes» alone: it
# compares the hashes with the receipt of the calibration it accepted, then reads the device.
# One calibration per instrument and profile: a newer one replaces it, an expired one is deleted (`keep_s` is ERP's rule, 4 h).
$script:S2CalibrationTerms = @('ES 1 1','ER 1 1','ED 1 1','ES 2 2','ER 2 2','ED 2 2','EL 2 1','ET 2 1','EX 2 1','EL 1 2','ET 1 2','EX 1 2')
$script:S2CoefficientTolerance = 1e-6   # the state file may round to single precision; a millionth is −120 dB
$script:VnaCalibrationFiles = @('.json','.sta','.coef')   # the description first: files without it are nobody's
function Get-VnaCalibrationRoot { return (Join-Path (Get-VnaControlRoot) 'calibrations') }
function Get-VnaCalibrationPath {
    param([string]$Serial, [string]$ProfileHash, [string]$Extension)
    if ($ProfileHash -cnotmatch '^[0-9a-f]{64}$') { throw 'ВАЦ: неверный отпечаток профиля калибровки' }
    $folder = if ($Serial -cmatch '^[0-9A-Za-z_-]{1,64}$') { $Serial } else { Get-VnaDigest $Serial }
    $directory = Join-Path (Get-VnaCalibrationRoot) $folder
    [void][IO.Directory]::CreateDirectory($directory)
    return (Join-Path $directory ($ProfileHash + $Extension))
}
function Remove-VnaCalibration {
    param([string]$Description)
    foreach ($extension in $script:VnaCalibrationFiles) {
        $path = [IO.Path]::ChangeExtension($Description, $extension)
        Invoke-VnaFileRetry { [IO.File]::Delete($path) }
    }
}
function Remove-VnaExpiredCalibrations {
    # With every report to ERP, and before one is stored or brought back.
    $root = Get-VnaCalibrationRoot
    if (-not [IO.Directory]::Exists($root)) { return }
    $now = [DateTime]::UtcNow
    foreach ($file in [IO.Directory]::GetFiles($root, '*', 'AllDirectories')) {
        $description = [IO.Path]::ChangeExtension($file, '.json')
        if ($file -ceq $description) {
            # Unreadable is not expired: the other process may be writing it. A day later nobody is.
            $until = [IO.File]::GetLastWriteTimeUtc($file).AddDays(1)
            try { $until = [DateTime]::Parse([string](Read-VnaJson $file).expires_at).ToUniversalTime() } catch {}
            if ($until -le $now) { Remove-VnaCalibration $file; Write-Log 'ВАЦ: срок сохранённой калибровки истёк — файл удалён' }
        } elseif (-not [IO.File]::Exists($description) -and [IO.File]::GetLastWriteTimeUtc($file).AddHours(1) -le $now) {
            [IO.File]::Delete($file)   # left by a process stopped while storing
        }
    }
}
function Read-S2CalibrationTerm {
    param($Scpi, [string]$Term, [int]$Receive, [int]$Source)
    if ($script:S2ComTracePath) { try { [IO.File]::WriteAllText($script:S2ComTracePath, "get SENSe(1).CORRection.COEFficient.DATA($Term,$Receive,$Source)") } catch {} }
    return $Scpi.SENSe(1).CORRection.COEFficient.DATA($Term, $Receive, $Source)
}
function Read-S2Coefficients {
    param($Scpi, [int]$Points)
    # Every term in one array, re/im per point. Isolation (EX) is not measured by every calibration: absent — zeros.
    $all = New-Object 'Collections.Generic.List[double]'
    foreach ($name in $script:S2CalibrationTerms) {
        $term, $receive, $source = $name.Split(' ')
        $values = $null
        try { $values = [double[]]@(Read-S2CalibrationTerm $Scpi $term ([int]$receive) ([int]$source)) }
        catch { if ($term -cne 'EX' -or (Test-S2Busy $_.Exception)) { throw } }
        if ($null -eq $values -or ($term -ceq 'EX' -and -not $values.Length)) { $values = New-Object double[] (2 * $Points) }
        if ($values.Length -ne 2 * $Points) { throw "ВАЦ: коэффициенты калибровки $term прочитаны не полностью" }
        $sum = [Linq.Enumerable]::Sum($values)   # not a number, or an infinite one, anywhere makes the sum such
        if ([double]::IsNaN($sum) -or [double]::IsInfinity($sum)) { throw "ВАЦ: недопустимое число в коэффициентах калибровки $term" }
        # The tracking terms of a calibration are never all zero: nothing to keep, nothing to go on with.
        if ($term -cin @('ER','ET') -and [Linq.Enumerable]::Max($values) -eq 0 -and [Linq.Enumerable]::Min($values) -eq 0) { throw 'ВАЦ: на приборе нет калибровки' }
        $all.AddRange($values)
    }
    return ,$all.ToArray()
}
function ConvertTo-S2CoefficientBytes {
    param([double[]]$Values)
    $bytes = New-Object byte[] ($Values.Length * 8)
    [Buffer]::BlockCopy($Values, 0, $bytes, 0, $bytes.Length)
    return ,$bytes
}
function Compare-S2Coefficients {
    param([double[]]$Actual, [byte[]]$SavedBytes)
    # → the largest difference of one number.
    if ($SavedBytes.Length -ne $Actual.Length * 8) { throw 'ВАЦ: число коэффициентов калибровки другое' }
    $saved = New-Object double[] $Actual.Length
    [Buffer]::BlockCopy($SavedBytes, 0, $saved, 0, $SavedBytes.Length)
    $worst = 0.0
    for ($i = 0; $i -lt $saved.Length; $i++) { $delta = [Math]::Abs($saved[$i] - $Actual[$i]); if ($delta -gt $worst) { $worst = $delta } }
    return $worst
}
function Get-VnaFileSha256 { param([string]$Path) return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Get-VnaReason {
    param([string]$Text)
    while ($Text.StartsWith('ВАЦ: ')) { $Text = $Text.Substring(5) }
    return $Text.Substring(0, [Math]::Min(500, $Text.Length))
}
function Save-S2Calibration {
    param($Scpi, $Owner, $Store)
    # Inside the hold of save_calibration, after «Кор» was read on every graph. → what ERP keeps to ask for this very calibration.
    $serial = [string]$Owner.serial; $profileHash = [string]$Store.profile_hash; $keep = 0
    if (-not [int]::TryParse([string]$Store.keep_s, [ref]$keep) -or $keep -lt 60 -or $keep -gt 86400) { throw 'ВАЦ: неверный срок хранения калибровки' }
    Remove-VnaExpiredCalibrations
    $values = Read-S2Coefficients $Scpi ([int]$Owner.profile.points)
    $newState = Get-VnaCalibrationPath $serial $profileHash '.new.sta'; $newCoefficients = Get-VnaCalibrationPath $serial $profileHash '.new.coef'
    foreach ($path in $newState, $newCoefficients) { [IO.File]::Delete($path) }
    $type = Invoke-S2Io $Scpi 'MMEMory.STORe.STYPe'
    try {
        Set-S2Checked $Scpi 'MMEMory.STORe.STYPe' 'CDST'
        Invoke-S2Io $Scpi 'MMEMory.STORe.STATe' set $newState
    } finally { Set-S2Checked $Scpi 'MMEMory.STORe.STYPe' $type }
    if (-not [IO.File]::Exists($newState) -or (Get-Item -LiteralPath $newState).Length -eq 0) { throw 'ВАЦ: файл калибровки не записан' }
    [IO.File]::WriteAllBytes($newCoefficients, (ConvertTo-S2CoefficientBytes $values))
    $stored = [ordered]@{ state_sha256 = (Get-VnaFileSha256 $newState); coefficients_sha256 = (Get-VnaFileSha256 $newCoefficients)
        definition_hash = [string]$Owner.definition_hash }
    # The old one goes with its description first: a description never stands beside the files of another calibration.
    $description = Get-VnaCalibrationPath $serial $profileHash '.json'
    Remove-VnaCalibration $description
    Invoke-VnaFileRetry { [IO.File]::Move($newState, [IO.Path]::ChangeExtension($description, '.sta')) }
    Invoke-VnaFileRetry { [IO.File]::Move($newCoefficients, [IO.Path]::ChangeExtension($description, '.coef')) }
    $now = [DateTime]::UtcNow
    Write-VnaJson $description @{ serial = $serial; profile_hash = $profileHash; part_hash = [string]$Store.part_hash; session_id = $Owner.session_id
        profile = $Owner.profile; calibration = $Owner.calibration; stored = $stored; temperatures = (Get-S2Temperatures $Scpi)
        saved_at = $now.ToString('o'); expires_at = $now.AddSeconds($keep).ToString('o') }
    return $stored
}
function Get-VnaStoredCalibration {
    param($Wanted, $Profile, [string]$Serial)
    # Everything that can be refused without the instrument is refused here, before the first write. → the description.
    $path = Get-VnaCalibrationPath $Serial ([string]$Wanted.profile_hash) '.json'
    $saved = Read-VnaJson $path
    if (-not $saved) { throw 'ВАЦ: файла калибровки нет на ПК ВАЦ' }
    if ($saved.serial -cne $Serial) { throw 'ВАЦ: калибровка сделана на другом приборе' }
    if ([DateTime]::Parse([string]$saved.expires_at).ToUniversalTime() -le [DateTime]::UtcNow) { throw 'ВАЦ: срок сохранённой калибровки истёк' }
    if ((ConvertTo-VnaCanonical $saved.profile) -cne (ConvertTo-VnaCanonical $Profile)) { throw 'ВАЦ: калибровка сделана на другой сетке частот' }
    if ([string]$saved.part_hash -cne [string]$Wanted.part_hash) { throw 'ВАЦ: калибровка сделана с другими кабелями или переходами портов' }
    foreach ($name in 'state_sha256','coefficients_sha256','definition_hash') {
        if ([string]$saved.stored.$name -cne [string]$Wanted.$name) { throw 'ВАЦ: файл калибровки не тот, что приняла ERP' }
    }
    foreach ($pair in @(@('.sta','state_sha256'),@('.coef','coefficients_sha256'))) {
        $file = [IO.Path]::ChangeExtension($path, $pair[0])
        if (-not [IO.File]::Exists($file) -or (Get-VnaFileSha256 $file) -cne [string]$Wanted.($pair[1])) { throw 'ВАЦ: файл калибровки изменён или утерян' }
    }
    $manifest = Get-VnaManifest
    $kits = @($manifest.kits | Where-Object { $_.kit_id -ceq $saved.calibration.kit_id -and $_.method -ceq 'acm' })
    if ($kits.Count -ne 1 -or (Get-VnaDigest (ConvertTo-VnaCanonical $kits[0].definition)) -cne [string]$Wanted.definition_hash) {
        throw 'ВАЦ: описание АКМ на станции с тех пор изменилось' }
    return $saved
}
function Restore-S2Calibration {
    param($Scpi, $Wanted, $Profile, [string]$Serial)
    # Inside the hold of apply_profile. → @{ saved; difference } of a proven calibration, or @{ reason }: the caller writes the profile.
    $loading = $false
    try {
        Remove-VnaExpiredCalibrations
        $saved = Get-VnaStoredCalibration $Wanted $Profile $Serial
        $state = Get-VnaCalibrationPath $Serial ([string]$Wanted.profile_hash) '.sta'
        $loading = $true
        Invoke-S2Io $Scpi 'MMEMory.LOAD.STATe' set $state
        Set-S2Hold $Scpi 'INT'   # the sweep trigger is not in the file (2.12.1); held whatever the load did to it
        # The state of the calibration's moment is back whole. It is read, not written: a sweep setting written again may cost the correction.
        Assert-S2Profile $Scpi $Profile
        Assert-S2Grid ([double[]]@(Invoke-S2Io $Scpi 'SENSe(1).FREQuency.DATA')) $Profile
        [void](Get-S2Correction $Scpi $Profile.traces)
        $difference = Compare-S2Coefficients (Read-S2Coefficients $Scpi ([int]$Profile.points)) ([IO.File]::ReadAllBytes([IO.Path]::ChangeExtension($state, '.coef')))
        if ($difference -gt $script:S2CoefficientTolerance) { throw "ВАЦ: коэффициенты на приборе не совпали с сохранёнными (расхождение $difference)" }
        return @{ saved = $saved; difference = $difference }
    } catch {
        if (Test-S2Busy $_.Exception) { throw }   # not a refusal: the whole operation is repeated (Invoke-S2CommandPatiently)
        $reason = Get-VnaReason $_.Exception.Message
        Write-Log "ВАЦ: сохранённая калибровка не возвращена: $reason"
        # Loaded and not proven, or loaded by half: it must not read «Кор» on the instrument.
        if ($loading) { Set-S2Checked $Scpi 'SENSe(1).CORRection.STATe' $false }
        return @{ reason = $reason }
    }
}
function Invoke-S2Command {
    param($Application, $Command, $Status, [string]$OwnerPath, [hashtable]$Preparation)
    # A pre-existing owner/fence means missing files do not prove an untouched instrument.
    if ($Preparation -and ((Test-Path -LiteralPath $OwnerPath) -or
        (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'quarantine.json')))) { $Preparation.backup_saved = $null }
    # Protocol 2 is a superset of 1; bench ops exist only in protocol 2 (docs/vna/bench-protocol-v2.md).
    $protocol = if ($null -eq $Command.protocol_version) { 1 } else { [int]$Command.protocol_version }
    if ($protocol -notin @(1,2)) { throw 'ВАЦ: неподдерживаемая версия протокола управления' }
    if ($Command.op -cin $script:VnaControlOps -and $protocol -ne 2) { throw 'ВАЦ: операция рабочего места требует протокол управления версии 2' }
    $serial = Get-VnaSerial $Application
    if ($serial -cne $Command.instrument_serial) { throw 'ВАЦ: серийный номер прибора не соответствует сессии' }
    Assert-VnaLease $Command $Status
    $quarantinePath = Join-Path (Get-VnaControlRoot) 'quarantine.json'
    $quarantine = Read-VnaJson $quarantinePath
    if ($quarantine) {
        # Only an explicit abort after an operator restart of S2VNA may clear this fence.
        if ($Command.op -cne 'abort' -or -not (Test-VnaQuarantineLifted $quarantine $Command.session_id $serial)) {
            throw 'ВАЦ: прежняя COM-операция могла продолжиться; перезапустите S2VNA и выполните восстановление сессии в ERP'
        }
    }
    $scpi = $Application.SCPI; $argsValue = $Command.args
    $owner = Read-VnaJson $OwnerPath
    if ($owner -and ($owner.session_id -cne $Command.session_id -or $owner.serial -cne $serial)) { throw 'ВАЦ: локальная копия принадлежит другой сессии; требуется сверка с ERP' }
    # device_status only reads: it may run before prepare to show the station header.
    if ($Command.op -cnotin @('prepare','device_status') -and -not $owner) { throw 'ВАЦ: исходное состояние не сохранено' }
    if ($owner -and $owner.released -and $Command.op -cnotin @('abort','restore','device_status')) { throw 'ВАЦ: управление прибором в этой сессии уже завершено' }
    $result = @{ serial = $serial }
    $collect = 'SENSe(1).CORRection.COLLect'
    if ($Command.op -cin $script:VnaControlOps) {
        Invoke-S2BenchOp $Application $scpi $Command $owner $OwnerPath $serial $result
        return $result
    }
    if ($Command.op -ceq 'capture' -and $protocol -eq 2) {
        Assert-VnaEqual $argsValue.profile $owner.profile 'сохранённый профиль'
        Invoke-S2CaptureV2 $Application $scpi $argsValue $owner $serial $result
        return $result
    }
    switch -CaseSensitive ($Command.op) {
        'prepare' {
            if ($owner) { throw 'ВАЦ: исходное состояние этой сессии уже сохранено' }
            $backupId = [guid]::NewGuid().ToString()
            $root = Get-VnaControlRoot
            $statePath = Join-Path $root ($backupId + '.sta')
            $kitPath = Join-Path $root ($backupId + '.ckit')
            # Reading all traces temporarily selects them. A failed selection/restore is ambiguous.
            if ($Preparation) { $Preparation.backup_saved = $null }
            $original = Get-S2State $scpi
            if ($Preparation) { $Preparation.backup_saved = $false }
            foreach ($capabilityPath in @('SERVice.SWEep.POINts','SERVice.SWEep.FREQuency.MINimum','SERVice.SWEep.FREQuency.MAXimum')) {
                $capacityValue = [double](Invoke-S2Io $scpi $capabilityPath)
                if ([double]::IsNaN($capacityValue) -or [double]::IsInfinity($capacityValue) -or $capacityValue -le 0) { throw 'ВАЦ: возможности прибора не прочитаны' }
            }
            $slot = [int](Invoke-S2Io $scpi "$collect.CKIT.SELect")
            $owner = [pscustomobject]@{ session_id = $Command.session_id; serial = $serial; backup_id = $backupId
                state_path = $statePath; kit_path = $kitPath; slot = $slot; original = $original
                state_hash = ''; kit_hash = ''; definition_hash = ''; calibration = $null; profile = $null; restored = $false
                prepare_command_id = $Command.command_id; screen_hash = $null; released = $false }
            # 2.14.1: a fixture simulator left on by a session the agent released on its own (stale-fixture.json) is taken over:
            # the item-end path then switches it off and returns the operator's state, as for any de-embedding of this session.
            $stalePath = Join-Path (Get-VnaControlRoot) 'stale-fixture.json'
            $stale = Read-VnaJson $stalePath
            if ($stale -and [string]$stale.serial -ceq $serial) {
                Set-VnaOwnerField $owner 'fsim_before' $stale.fsim_before; Set-VnaOwnerField $owner 'deembed' $stale.deembed
                Write-Log "ВАЦ: принят симулятор оснастки от завершённой сессии $($stale.session_id): будет выключен"
                Remove-Item -LiteralPath $stalePath -Force
            }            # Reserve durable ownership before any state/kit store write, even if backup subsequently fails.
            Write-VnaJson $OwnerPath $owner
            if ($Preparation) { $Preparation.backup_saved = $null }
            Set-S2Checked $scpi 'MMEMory.STORe.STYPe' 'CDST'
            Invoke-S2Io $scpi 'MMEMory.STORe.STATe' set $statePath
            if (-not [IO.File]::Exists($statePath) -or (Get-Item -LiteralPath $statePath).Length -eq 0) { throw 'ВАЦ: резервная копия состояния не записана' }
            if ($Preparation) { $Preparation.backup_saved = $true }
            $owner.state_hash = (Get-FileHash -LiteralPath $statePath -Algorithm SHA256).Hash
            Write-VnaJson $OwnerPath $owner
            Invoke-S2KitFile $scpi STORe $slot $kitPath
            foreach ($file in @($statePath,$kitPath)) { if (-not [IO.File]::Exists($file) -or (Get-Item -LiteralPath $file).Length -eq 0) { throw 'ВАЦ: резервная копия не записана' } }
            $owner.kit_hash = (Get-FileHash -LiteralPath $kitPath -Algorithm SHA256).Hash
            Write-VnaJson $OwnerPath $owner
            $result.ready = $true; $result.backup_id = $backupId; $result.state_saved = $true; $result.kit_assignments_saved = $true
        }
        'apply_profile' {
            # 2.13.6: the grid is written held; the operator's trigger mode (continuous) comes back after it.
            Assert-S2Profile $scpi $argsValue.profile -CheckOnly   # an impossible profile is refused before ABORt
            $before = Enter-S2Hold $scpi $owner $OwnerPath 'INT'; $done = $false; $wanted = $argsValue.calibration; $kept = $null
            # 2.14.0: the profile switches the fixture simulator off — ERP's de-embedding is taken back first.
            try {
                Clear-S2Deembed $scpi $owner $OwnerPath
                # 2.17.0: a kept calibration comes back with its own profile. Its refusal never fails the profile.
                if ($wanted) { $kept = Restore-S2Calibration $scpi $wanted $argsValue.profile $serial }
                if (-not $kept -or $kept.reason) { Assert-S2Profile $scpi $argsValue.profile -Apply }
                $done = $true
            } finally { Exit-S2Hold $scpi $owner $OwnerPath $before -Quiet:(-not $done) }
            $owner.profile = $argsValue.profile
            if ($kept -and -not $kept.reason) { $owner.calibration = $kept.saved.calibration; $owner.definition_hash = [string]$wanted.definition_hash }
            Write-VnaJson $OwnerPath $owner
            $result.profile = $argsValue.profile
            if ($wanted) {
                $result.calibration = [ordered]@{ loaded = -not $kept.reason; state_sha256 = [string]$wanted.state_sha256
                    coefficients_sha256 = [string]$wanted.coefficients_sha256; definition_hash = [string]$wanted.definition_hash }
                if ($kept.reason) { $result.calibration.reason = $kept.reason } else { $result.calibration.largest_difference = $kept.difference }
            }
        }
        'begin_calibration' {
            $manifest = Get-VnaManifest
            if (-not $manifest -or $manifest.instrument_serial -cne $serial -or $manifest.ordinary_state_verified -ne $true) { throw 'ВАЦ: нет проверенного манифеста станции' }
            $kits = @($manifest.kits | Where-Object { $_.kit_id -ceq $argsValue.kit_id -and $_.method -ceq $argsValue.method })
            if ($kits.Count -ne 1 -or $kits[0].registry_fingerprint -cne $argsValue.kit_fingerprint) { throw 'ВАЦ: определение набора в ERP не соответствует манифесту станции' }
            $kit = $kits[0]
            if (-not $owner.profile) { throw 'ВАЦ: профиль ещё не применён' }
            # 2.13.6: every calibration step runs held on the internal trigger, the operator's mode restored after.
            $before = Enter-S2Hold $scpi $owner $OwnerPath 'INT'; $done = $false
            try {
                # 2.14.0: a calibration runs without the fixture simulator; ERP sets the item's de-embedding again after it.
                Clear-S2Deembed $scpi $owner $OwnerPath
                Assert-S2Profile $scpi $owner.profile
                foreach ($standard in $argsValue.standards) {
                    $matches = @($kit.standards | Where-Object { (ConvertTo-VnaCanonical $_) -ceq (ConvertTo-VnaCanonical $standard) })
                    if ($matches.Count -ne 1) { throw 'ВАЦ: стандарт или перестановка портов отсутствуют в манифесте' }
                }
                $actualDefinition = $kit.definition
                if ($argsValue.method -ceq 'acm') {
                    $definition = $Status.kit_definitions.($argsValue.kit_id)
                    [void](Assert-S2Acm $scpi $definition.serial_number $owner.profile.start_hz $owner.profile.stop_hz $kit.definition)
                } elseif ($argsValue.method -cin @('solt1','solt2')) {
                    # The implementation is available for commissioning but never advertised as a station method yet.
                    # Refuse changing a kit that was not backed up during prepare.
                    if ([int]$kit.slot -ne [int]$owner.slot) { throw 'ВАЦ: набор SOLT должен быть выбран до начала сессии для резервирования' }
                    $actualDefinition = Get-S2ManualDefinition $scpi $kit $owner.profile
                    foreach ($standard in @($argsValue.standards)) {
                        $mapping = @($kit.assignments | Where-Object { $_.kind -ceq $standard.kind -and $_.label -ceq $standard.label -and
                            (ConvertTo-VnaCanonical @($_.ports)) -ceq (ConvertTo-VnaCanonical @($standard.ports)) })
                        if ($mapping.Count -ne 1) { throw 'ВАЦ: назначение меры отсутствует в манифесте' }
                        $item = $mapping[0]
                        $definition = @($actualDefinition.standards | Where-Object { $_.index -eq $item.standard_index })
                        if ($definition.Count -ne 1 -or $definition[0].properties.TYPE -cne $standard.kind -or $definition[0].properties.LABel -cne $standard.label) { throw 'ВАЦ: мера не соответствует назначению' }
                        Set-S2Checked $scpi "$collect.CKIT.ORDer.SELect" ([int]$item.class_index)
                        $indices = @($standard.ports) -join ','
                        Set-S2Checked $scpi ("$collect.CKIT.ORDer." + $standard.kind + "($indices)") ([int]$item.standard_index)
                    }
                    Invoke-S2Io $scpi "$collect.CLEar" call
                    Set-S2Checked $scpi 'TRIGger.SEQuence.SOURce' 'INT'
                    Set-S2Checked $scpi 'SENSe(1).CORRection.TRIGger.FREE.STATe' $true
                    if ($argsValue.method -ceq 'solt1') { Invoke-S2Io $scpi "$collect.METHod.SOLT1" set 1 }
                    else { Set-S2Ports $scpi "$collect.METHod.SOLT2" @(1,2) }
                } else {
                    throw 'ВАЦ: неизвестный способ калибровки'
                }
                $owner.definition_hash = Get-VnaDigest (ConvertTo-VnaCanonical $actualDefinition)
                $owner.calibration = @{ method = $argsValue.method; kit_id = $argsValue.kit_id; standards = @($argsValue.standards); definition = $kit.definition; kit = $kit }
                Write-VnaJson $OwnerPath $owner
                $done = $true
            } finally {
                # SOLT keeps the internal free trigger it set for its standards; the ACM path — and any failure —
                # returns to the operator's mode.
                if (-not $done -or $argsValue.method -ceq 'acm') { Exit-S2Hold $scpi $owner $OwnerPath $before -Quiet:(-not $done) }
            }
            $result.kit_fingerprint = $argsValue.kit_fingerprint; $result.definition_hash = $owner.definition_hash
        }
        'acm_calibrate' {
            if (-not $owner.calibration -or $owner.calibration.method -cne 'acm') { throw 'ВАЦ: АКМ не проверен' }
            $standard = @($owner.calibration.standards | Where-Object { $_.kind -ceq 'ACM' })
            if ($standard.Count -ne 1) { throw 'ВАЦ: нет схемы подключения АКМ' }
            Assert-VnaEqual @($argsValue.ports) @(1,2) 'порты прибора'
            Assert-VnaEqual @($argsValue.kit_ports) @($standard[0].kit_ports) 'порты АКМ'
            Assert-VnaEqual $argsValue.start_hz $owner.profile.start_hz 'полоса АКМ'
            Assert-VnaEqual $argsValue.stop_hz $owner.profile.stop_hz 'полоса АКМ'
            # 2.13.6: the ECAL acquires held on the internal trigger, never during a free sweep; then the operator's mode.
            $before = Enter-S2Hold $scpi $owner $OwnerPath 'INT'; $done = $false
            try {
                Assert-S2Profile $scpi $owner.profile
                $info = Assert-S2Acm $scpi $argsValue.module_serial $argsValue.start_hz $argsValue.stop_hz $owner.calibration.definition
                Set-S2Checked $scpi "$collect.ECAL.ORIentation.STATe" $true
                # Auto orientation detects the physically connected permutation, which was checked against the plan.
                Set-S2Ports $scpi "$collect.ECAL.SOLT2" @(1,2)
                $done = $true
            } finally { Exit-S2Hold $scpi $owner $OwnerPath $before -Quiet:(-not $done) }
            $result.acquired = $true; $result.module_serial = $info.serial; $result.module_min_hz = $info.min_hz; $result.module_max_hz = $info.max_hz
        }
        'measure_standard' {
            if (-not $owner.calibration -or $owner.calibration.method -cnotin @('solt1','solt2')) { throw 'ВАЦ: ручная калибровка не начата' }
            $standard = $argsValue.standard
            $matching = @($owner.calibration.standards | Where-Object { (ConvertTo-VnaCanonical $_) -ceq (ConvertTo-VnaCanonical $standard) })
            if ($matching.Count -ne 1 -or $standard.kind -cnotin @('OPEN','SHORT','LOAD','THRU')) { throw 'ВАЦ: мера не соответствует плану' }
            Assert-S2Profile $scpi $owner.profile
            $actualDefinition = Get-S2ManualDefinition $scpi $owner.calibration.kit $owner.profile
            Assert-VnaEqual (Get-VnaDigest (ConvertTo-VnaCanonical $actualDefinition)) $owner.definition_hash 'определения перед получением меры'
            Assert-VnaEqual (Invoke-S2Io $scpi 'TRIGger.SEQuence.SOURce') 'INT' 'триггер SOLT'
            Assert-VnaEqual (Invoke-S2Io $scpi 'SENSe(1).CORRection.TRIGger.FREE.STATe') $true 'свободный триггер SOLT'
            if ($standard.kind -ceq 'THRU') { Set-S2Ports $scpi "$collect.ACQuire.THRU" @($standard.ports) }
            else {
                if (@($standard.ports).Count -ne 1 -or $standard.ports[0] -notin @(1,2)) { throw 'ВАЦ: неверный порт меры' }
                Invoke-S2Io $scpi ("$collect.ACQuire." + $standard.kind) set ([int]$standard.ports[0])
            }
            $result.acquired = $true
        }
        'save_calibration' {
            if (-not $owner.calibration -or $argsValue.method -cne $owner.calibration.method) { throw 'ВАЦ: способ калибровки не соответствует сессии' }
            $before = Enter-S2Hold $scpi $owner $OwnerPath 'INT'; $done = $false
            try {
                Assert-S2Profile $scpi $owner.profile
                Assert-VnaEqual @($argsValue.traces) @($owner.profile.traces) 'трассы калибровки'
                if ($argsValue.method -cne 'acm') { Invoke-S2Io $scpi "$collect.SAVE" call }
                # 2.17.0: the file is an extra — a good calibration is never refused because it could not be kept.
                if ($argsValue.store -and $argsValue.method -ceq 'acm') {
                    try { [void](Get-S2Correction $scpi $argsValue.traces); $result.stored = Save-S2Calibration $scpi $owner $argsValue.store }
                    catch {
                        $result.store_warning = Get-VnaReason $_.Exception.Message
                        Write-Log "ВАЦ: калибровка не сохранена в файл: $($result.store_warning)"
                    }
                }
                $done = $true
            } finally { Exit-S2Hold $scpi $owner $OwnerPath $before -Quiet:(-not $done) }
            $result.method = $argsValue.method; $result.correction = Get-S2Correction $scpi $argsValue.traces
        }
        'capture' {
            Assert-VnaEqual $argsValue.profile $owner.profile 'сохранённый профиль'
            Assert-S2Profile $scpi $argsValue.profile
            [void](Get-S2Correction $scpi $argsValue.profile.traces)
            $before = Enter-S2Hold $scpi $owner $OwnerPath 'BUS'; $done = $false
            try {
                Invoke-S2SweepOnce $scpi
                $frequencies = @(Invoke-S2Io $scpi 'SENSe(1).FREQuency.DATA')
                $data = @{}
                for ($traceIndex = 1; $traceIndex -le @($argsValue.profile.traces).Count; $traceIndex++) {
                    $parameter = [string](Invoke-S2Io $scpi "CALCulate(1).PARameter($traceIndex).DEFine")
                    $data[$parameter] = @(Invoke-S2Io $scpi "CALCulate(1).TRACe($traceIndex).DATA.SDATa")
                }
                $done = $true
            } finally { Exit-S2Hold $scpi $owner $OwnerPath $before -Quiet:(-not $done) }
            Assert-S2Profile $scpi $argsValue.profile
            Assert-VnaEqual @(Invoke-S2Io $scpi 'SENSe(1).FREQuency.DATA') $frequencies 'частоты после чтения'
            $result.correction = Get-S2Correction $scpi $argsValue.profile.traces
            $result.profile = $argsValue.profile; $result.artifacts = @((ConvertTo-S2Artifact $frequencies $data $argsValue.profile))
        }
        'abort' {
            Invoke-S2Io $scpi 'ABORt' call
            Set-S2Checked $scpi 'INITiate(1).CONTinuous' $false
            Invoke-S2Io $scpi "$collect.CLEar" call
            if ($quarantine) { Remove-Item -LiteralPath $quarantinePath -Force }
            $result.stopped = $true
            # 2.16.0: COLLect.CLEar drops half-collected standards only. The correction in effect stays on the instrument until
            # `restore` loads the state of before the session over it — say what S2VNA holds, not what was meant. A server
            # that does not ask (`read_back`) accepts nothing but the old constant.
            $result.calibration_cleared = if ($Command.read_back) { Get-S2NoCorrection $scpi } else { $true }
        }
        'restore' {
            Restore-S2OwnerState $scpi $owner
            $owner.restored = $true; Write-VnaJson $OwnerPath $owner
            $result.restored = $true
            # The state of before the session came with its own calibration: S2VNA then shows «Кор» for one ERP never made.
            if ($Command.read_back) { $cleared = Get-S2NoCorrection $scpi; $result.correction_active = if ($null -eq $cleared) { $null } else { -not $cleared } }
        }
        default { throw 'ВАЦ: неизвестная типовая операция' }
    }
    return $result
}

function Format-VnaError {
    # 2.13.6: one «ВАЦ: » prefix — a message that already carries it is not prefixed again («ВАЦ: ВАЦ: …»).
    param([string]$Message)
    if ($Message.StartsWith('ВАЦ: ')) { return $Message }
    return 'ВАЦ: ' + $Message
}
function Invoke-VnaWorker {
    param([string]$RequestPath)
    $script:S2ComTracePath = Join-Path (Get-VnaControlRoot) 'com-last.txt'
    $request = Read-VnaJson $RequestPath
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $application = $null; $mutex = $null; $locked = $false; $entry = $null; $preparation = $null
    try {
        if ($request.command) {
            $entry = Get-VnaJournal $request.command
            if ($entry.state -ne 'received') { return }
            if ($request.command.op -ceq 'prepare') {
                $preparation = @{ backup_saved = $null }
                if (-not (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'owner.json')) -and
                    -not (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'quarantine.json'))) { $preparation.backup_saved = $false }
            }
        }
        if (-not (Test-VnaNormalToken)) { throw 'ВАЦ: запустите агент без прав администратора Windows' }
        if ($request.command -and $request.command.source -ceq 'arinst') {
            $command = $request.command
            Assert-ArinstSerial $command.instrument_serial
            $mutex = New-VnaDeviceMutex $command.instrument_serial
            try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
            if (-not $locked) { throw 'Arinst: другой исполнитель уже владеет прибором' }
            $auth = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR((ConvertTo-SecureString $request.token_protected)))
            $status = Get-VnaCommandStatus $request.base $auth $command $request.lease
            Assert-VnaLease $command $status
            $entry.state = 'executing'; $entry.executing_at = [DateTime]::UtcNow.ToString('o')
            Write-VnaJson (Get-VnaCommandPath $command) $entry
            $result = Invoke-ArinstCommand $command $status
            $entry.payload = New-VnaReceipt $command $result
            $entry.state = 'completed'; $entry.completed_at = [DateTime]::UtcNow.ToString('o')
            Write-VnaJson (Get-VnaCommandPath $command) $entry
            return
        }
        if (-not (Test-VnaRegistered) -or -not (Get-Process -Name S2VNA -ErrorAction SilentlyContinue)) { throw 'ВАЦ: S2VNA не запущена' }
        $application = Get-VnaApplication -RunningOnly
        $serial = Get-VnaSerial $application
        Write-VnaJson (Join-Path (Get-VnaControlRoot) 'observation.json') @{
            serial = $serial; name = [string]$application.Name; ready = $true; observed_at = [DateTime]::UtcNow.ToString('o') }
        if (-not $request.command) {
            if ($request.local_restore) {
                $auth = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR((ConvertTo-SecureString $request.token_protected)))
                [void](Restore-VnaOwnerBackup $application $serial ([string]$request.local_restore) $request.base $auth)
            }
            return
        }
        $command = $request.command
        $beforeLockBackup = $preparation.backup_saved
        if ($preparation) { $preparation.backup_saved = $null }
        $mutex = New-VnaDeviceMutex $serial
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) {
            if ($preparation) { $preparation.backup_saved = $null }
            throw 'ВАЦ: другой исполнитель ещё владеет прибором'
        }
        if ($preparation) { $preparation.backup_saved = $beforeLockBackup }
        $auth = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR((ConvertTo-SecureString $request.token_protected)))
        $status = Get-VnaCommandStatus $request.base $auth $command $request.lease
        Assert-VnaLease $command $status
        # 2.14.0: the adapter networks of apply_screen come from ERP before any COM (checked by SHA-256).
        Save-VnaDeembedFiles $request.base $auth $command
        # Persist before entering any mutating driver operation, including the state store.
        $entry.state = 'executing'; $entry.executing_at = [DateTime]::UtcNow.ToString('o')
        Write-VnaJson (Get-VnaCommandPath $command) $entry
        $result = Invoke-S2CommandPatiently $application $command $status (Join-Path (Get-VnaControlRoot) 'owner.json') $preparation $watch `
            ((Get-VnaWorkerLimitSec $command) - 10)
        $entry.payload = New-VnaReceipt $command $result
        $entry.state = 'completed'; $entry.completed_at = [DateTime]::UtcNow.ToString('o')
        Write-VnaJson (Get-VnaCommandPath $command) $entry
    } catch {
        if ($entry) {
            $entry.payload = New-VnaReceipt $request.command $null (Format-VnaError $_.Exception.Message) -BackupSaved $preparation.backup_saved
            $entry.state = 'completed'; $entry.completed_at = [DateTime]::UtcNow.ToString('o')
            Add-ArinstCheckpointReference $entry $request.command
            Write-VnaJson (Get-VnaCommandPath $request.command) $entry
        } else {
            Write-VnaJson (Join-Path (Get-VnaControlRoot) 'observation.json') @{
                ready = $false; serial = ''; name = 'S2VNA'; registered = (Test-VnaRegistered); observed_at = [DateTime]::UtcNow.ToString('o') }
        }
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        if ($mutex) { $mutex.Dispose() }
        Release-VnaApplication $application
    }
}
function Start-VnaWorker {
    param([string]$Base, [string]$AuthToken, $Command, [string]$LocalRestore = '')
    $root = Get-VnaControlRoot
    $path = Join-Path $root 'worker-request.json'
    $request = @{ base = $Base; command = $Command; token_protected = (ConvertFrom-SecureString (ConvertTo-SecureString $AuthToken -AsPlainText -Force)) }
    if ($LocalRestore) { $request.local_restore = $LocalRestore }
    if ($Command) {
        # The connection the command has just come over (Get-VnaCommandStatus). Without this answer the process asks by itself.
        $asked = [DateTime]::UtcNow.ToString('o')
        try {
            $request.lease = @{ at = $asked; command_id = $Command.command_id
                status = (Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $Command.session_id)) }
        } catch { Write-Log "ВАЦ: сеанс перед «$($Command.op)» не проверен: $($_.Exception.Message) — проверит исполнитель" }
    }
    Write-VnaJson $path $request
    $executable = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = '-NoProfile -NonInteractive -Sta -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $PSCommandPath +
        '" -ConfigPath "' + ([IO.Path]::GetFullPath($ConfigPath)) + '" -VnaWorkerRequest "' + $path + '"'
    $process = Start-Process -FilePath $executable -ArgumentList $arguments -WindowStyle Hidden -PassThru
    $script:VnaWorker = @{ process = $process; command = $Command; started = [DateTime]::UtcNow; restore = $LocalRestore }
}
function Stop-VnaWorker {
    param($Worker, [string]$Reason)
    if (-not $Worker.process.HasExited) {
        $Worker.process.Kill()
        if (-not $Worker.process.WaitForExit(5000)) { throw 'ВАЦ: не удалось остановить прежнего исполнителя; восстановление запрещено' }
    }
    if ($Worker.command) {
        $path = Get-VnaCommandPath $Worker.command; $entry = Read-VnaJson $path
        if (-not $entry) { $entry = Get-VnaJournal $Worker.command }
        # Cancellation can race completion. Preserve the exact finished receipt for reconciliation.
        if ($entry.state -ne 'completed') {
            if ($entry.state -in @('executing','uncertain') -and -not (Test-VnaHarmless $Worker.command)) {
                Write-VnaJson (Get-VnaQuarantinePath $Worker.command) @{
                    session_id = $Worker.command.session_id; serial = $Worker.command.instrument_serial; created_at = [DateTime]::UtcNow.ToString('o') }
            }
            $entry.state = 'uncertain'; $entry.payload = New-VnaReceipt $Worker.command $null $Reason
            Add-ArinstCheckpointReference $entry $Worker.command
            Write-VnaJson $path $entry
        }
    } elseif ($Worker.restore) {
        # 2.15.0: the local restore was stopped mid-way — S2VNA may still be loading the backup.
        $owner = Read-VnaJson (Join-Path (Get-VnaControlRoot) 'owner.json')
        if ($owner -and -not $owner.restored) {
            Write-VnaJson (Join-Path (Get-VnaControlRoot) 'quarantine.json') @{
                session_id = [string]$Worker.restore; serial = $owner.serial; created_at = [DateTime]::UtcNow.ToString('o') }
            $text = if ($Reason.StartsWith('Восстановление настроек ВАЦ')) { $Reason } else { "Восстановление не удалось: $($Reason -replace '^ВАЦ: ', '') — карантин" }
            Write-Log "$text; owner.json и резервная копия сохранены"
        }
    }
    $Worker.process.Dispose()
    $script:VnaWorker = $null
}
function Initialize-VnaControl {
    if (-not $script:VnaParentMutex) {
        # One control parent per PC, including copies started with another config path/user session.
        # Otherwise separate journals could replay the same claimed command after a device-mutex handoff.
        $script:VnaParentMutex = New-Object Threading.Mutex($false, 'Global\FraxisVnaParent')
        $acquired = $false
        try { $acquired = $script:VnaParentMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) {
            $script:VnaParentMutex.Dispose(); $script:VnaParentMutex = $null
            throw 'ВАЦ: другой экземпляр агента уже управляет этим ПК'
        }
    }
    # A parent crash must not leave an orphaned COM client racing the replacement agent.
    $marker = '-VnaWorkerRequest "' + (Join-Path (Get-VnaControlRoot) 'worker-request.json') + '"'
    foreach ($process in @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object {
        $_.CommandLine -and $_.CommandLine.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and $_.ProcessId -ne $PID
    })) {
        $handle = Get-Process -Id $process.ProcessId -ErrorAction Stop
        $request = Read-VnaJson (Join-Path (Get-VnaControlRoot) 'worker-request.json')
        Stop-VnaWorker @{ process = $handle; command = $request.command; restore = [string]$request.local_restore } 'ВАЦ: агент перезапущен; выполнение неизвестно'
    }
    $script:VnaControlInitialized = $true
    $script:VnaNextProbe = [DateTime]::MinValue
    $script:VnaOwnerStatusNext = [DateTime]::MinValue
    $script:VnaNextFence = [DateTime]::MinValue
    $script:VnaFirstObservationReported = $false
}
function Get-VnaObservation {
    param([int]$MaxAgeSec = 0)
    $observation = Read-VnaJson (Join-Path (Get-VnaControlRoot) 'observation.json')
    if ($observation -and $observation.registered -eq $false) { return $null }
    $maxAge = if ($MaxAgeSec -gt 0) { $MaxAgeSec } elseif ($script:VnaWorker -and $script:VnaWorker.command) { 120 } else { 10 }
    if ($observation -and ([DateTime]::UtcNow - [DateTime]::Parse($observation.observed_at).ToUniversalTime()).TotalSeconds -le $maxAge) { return $observation }
    return $null
}
function Sync-VnaReceipts {
    param([string]$Base, [string]$AuthToken)
    foreach ($file in @(Get-ChildItem -LiteralPath (Get-VnaControlRoot) -Filter '*.json')) {
        if ($file.BaseName -notmatch '^[a-f0-9-]{36}$') { continue }
        $entry = Read-VnaJson $file.FullName
        if ($entry.acknowledged) { continue }
        if ($script:VnaWorker -and $script:VnaWorker.command.command_id -ceq $entry.command.command_id) { continue }
        if ($entry.state -in @('received','executing')) { $entry = Get-VnaJournal $entry.command }
        if ($entry.state -notin @('completed','uncertain')) { continue }
        $accepted = $false
        try {
            $null = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/commands/" + $entry.command.command_id + '/result') $entry.payload Post
            $accepted = $true
        } catch {
            $statusCode = 0
            if ($_.Exception.Response) { $statusCode = [int]$_.Exception.Response.StatusCode }
            if ($statusCode -notin @(403,404,409,422)) { throw }
            $status = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $entry.command.session_id)
            $remote = @($status.commands | Where-Object { $_.command_id -ceq $entry.command.command_id })
            if ($remote.Count -ne 1 -or $remote[0].status -notin @('done','failed','cancelled','uncertain')) { throw }
            # A rejected invalid payload is not marked accepted while the server still says claimed.
        }
        $entry | Add-Member NoteProperty receipt_accepted $accepted -Force
        $entry.acknowledged = $true; Write-VnaJson $file.FullName $entry
        $archive = Join-Path (Get-VnaControlRoot) 'acknowledged'; [void][IO.Directory]::CreateDirectory($archive)
        [IO.File]::Move($file.FullName, (Join-Path $archive $file.Name))
    }
    $ownerPath = Join-Path (Get-VnaControlRoot) 'owner.json'; $owner = Read-VnaJson $ownerPath
    if ($owner -and -not $script:VnaWorker) {
        # 2.15.0: a session closed in ERP without its VNA — owner.json stays until the backup is back on the instrument.
        if ($owner.pending_local_restore) { Sync-VnaLocalRestore $Base $AuthToken $owner $ownerPath; return }
        $untouched = $false
        if ($owner.prepare_command_id -and -not (Test-Path -LiteralPath (Join-Path (Get-VnaControlRoot) 'quarantine.json'))) {
            $receipt = Read-VnaJson (Get-VnaCommandPath @{ command_id = $owner.prepare_command_id })
            $untouched = $receipt -and $receipt.acknowledged -and $receipt.receipt_accepted -and $receipt.state -ceq 'completed' -and
                $receipt.command.op -ceq 'prepare' -and $receipt.command.session_id -ceq $owner.session_id -and
                $receipt.command.instrument_serial -ceq $owner.serial -and $receipt.payload.error -and
                $receipt.payload.backup_saved -is [bool] -and $receipt.payload.backup_saved -eq $false
        }
        # release (protocol 2) ends control like restore, leaving the ERP screen on the instrument.
        $settled = $owner.restored -or $owner.released
        $status = $null
        if (-not $settled -and -not $untouched) {
            # 2.14.1: the server ended the session (aborted / recorded; failed after prepare keeps its backup and the restore path) and nobody holds the lease — no restore command will
            # ever come, so the agent releases the instrument itself (ERP screen stays on it) and clears owner.json; otherwise the
            # stale file kept the agent in control mode for good (03.12.2026). Asked at most every 30 s while a session is open.
            if ([DateTime]::UtcNow -lt $script:VnaOwnerStatusNext) { return }
            $script:VnaOwnerStatusNext = [DateTime]::UtcNow.AddSeconds(30)
            $status = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $owner.session_id)
            if ($status.lease_held -or $status.session_id -cne $owner.session_id -or $status.state -cnotin @('recorded','aborted')) { return }
            if (Set-VnaPendingLocalRestore $status $owner $ownerPath) { return }
            Write-Log "ВАЦ: сессия $($owner.session_id) на сервере завершена ($($status.state)) — отпускаю прибор и снимаю owner.json"
            $owner | Add-Member NoteProperty released $true -Force
            Write-VnaJson $ownerPath $owner
            $settled = $true
        }
        if (-not $status) { $status = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $owner.session_id) }
        if (-not $untouched -and (Set-VnaPendingLocalRestore $status $owner $ownerPath)) { return }
        $prepareFailed = $untouched -and $status.state -ceq 'failed' -and
            @($status.commands | Where-Object { $_.command_id -ceq $owner.prepare_command_id -and $_.status -ceq 'failed' }).Count -eq 1
        if (-not $status.lease_held -and $status.session_id -ceq $owner.session_id -and $status.instrument_serial -ceq $owner.serial -and
            (($settled -and $status.state -in @('recorded','aborted','failed')) -or $prepareFailed)) {
            Remove-VnaOwner $owner $ownerPath
        }
    }
}
function Remove-VnaOwner {
    param($Owner, [string]$OwnerPath)
    # 2.14.1: the fixture simulator may still hold ERP's de-embedding (S2VNA is not touched here: a COM call cannot be
    # interrupted on this thread). Its «before» state goes to stale-fixture.json; the next prepare takes it over, so the
    # next session neither fails Assert-S2Deembed nor saves the ON state as the operator's (review #1118).
    if ($Owner.fsim_before -or $Owner.deembed) {
        Write-VnaJson (Join-Path (Get-VnaControlRoot) 'stale-fixture.json') @{ session_id = $Owner.session_id; serial = $Owner.serial
            fsim_before = $Owner.fsim_before; deembed = $Owner.deembed; saved_at = [DateTime]::UtcNow.ToString('o') }
        Write-Log "ВАЦ: симулятор оснастки S2VNA мог остаться включённым — состояние до ERP сохранено в stale-fixture.json, его вернёт следующая подготовка"
    }
    # Keep private backup files and journals for diagnostics; release only the local ownership marker.
    Remove-Item -LiteralPath $OwnerPath -Force
}
# 2.15.0 «Закрыть без ВАЦ»: the server closed this owner's session without its VNA (`closed_unrestored`). The agent must not
# drop owner.json as for an ordinary finished session — the operator's settings are not back. It waits for the VNA instead.
function Set-VnaPendingLocalRestore {
    param($Status, $Owner, [string]$OwnerPath)
    if ($Status.closed_unrestored -ne $true -or $Status.lease_held -or $Status.state -cne 'aborted' -or
        $Status.session_id -cne $Owner.session_id -or $Status.instrument_serial -cne $Owner.serial) { return $false }
    Set-VnaOwnerField $Owner 'pending_local_restore' $true
    Write-VnaJson $OwnerPath $Owner
    Write-Log "Сеанс $($Owner.session_id) закрыт без ВАЦ — жду прибор для восстановления настроек"
    return $true
}
function Send-VnaLocalRestore {
    param([string]$Base, [string]$AuthToken, $Owner, [string]$OwnerPath)
    $body = @{ serial = [string]$Owner.serial; sta_sha256 = ([string]$Owner.state_hash).ToLowerInvariant()
        ckit_sha256 = ([string]$Owner.kit_hash).ToLowerInvariant() }
    $null = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $Owner.session_id + '/restored-locally') $body Post
    Remove-VnaOwner $Owner $OwnerPath
    Write-Log "Настройки восстановлены, сервер уведомлён, owner.json снят (сеанс $($Owner.session_id))"
}
# The parent's part (no COM): a restored backup not yet reported is reported again; a waiver in ERP (the backup is lost,
# the admin checks S2VNA by hand) ends the wait. The device steps run in the worker (Restore-VnaOwnerBackup).
function Sync-VnaLocalRestore {
    param([string]$Base, [string]$AuthToken, $Owner, [string]$OwnerPath)
    # One server call per 30 s, the resend of a restored session included; a failure is logged once per attempt.
    if ([DateTime]::UtcNow -lt $script:VnaOwnerStatusNext) { return }
    $script:VnaOwnerStatusNext = [DateTime]::UtcNow.AddSeconds(30)
    if ($Owner.restored) {
        try { Send-VnaLocalRestore $Base $AuthToken $Owner $OwnerPath }
        catch { Write-Log "ВАЦ: настройки сеанса $($Owner.session_id) восстановлены, но сервер не уведомлён: $($_.Exception.Message) — повторю через 30 с" }
        return
    }
    $status = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $Owner.session_id)
    if ($status.session_id -cne $Owner.session_id -or $status.lease_held -or $status.state -cne 'aborted' -or
        $status.closed_unrestored -ne $false) { return }
    $quarantinePath = Join-Path (Get-VnaControlRoot) 'quarantine.json'
    $quarantine = Read-VnaJson $quarantinePath
    $own = $quarantine -and $quarantine.session_id -ceq $Owner.session_id
    if ($own) {
        # A restore killed mid-COM: S2VNA may still be loading the old state — a new prepare would back up a mixed one.
        try { $lifted = Test-VnaQuarantineLifted $quarantine $Owner.session_id $Owner.serial } catch { $lifted = $false }
        if (-not $lifted) {
            Write-Log "ВАЦ: блокировка сеанса $($Owner.session_id) снята в ERP, но идёт карантин — перезапустите S2VNA"
            return
        }
    }
    Write-Log "ВАЦ: блокировка сеанса $($Owner.session_id) снята в ERP без восстановления — снимаю owner.json; настройки S2VNA проверяют вручную"
    if ($own) {
        Remove-Item -LiteralPath $quarantinePath -Force
        Write-Log "ВАЦ: карантин сеанса $($Owner.session_id) снят вместе с блокировкой (S2VNA перезапущен)"
    }
    Remove-VnaOwner $Owner $OwnerPath
}
# Which session's backup the next device probe should restore ('' — none): owner.json waits for it, the VNA of that
# session is on this PC now, and no quarantine stands (or S2VNA was restarted after it, as for a recovery abort).
function Get-VnaLocalRestoreDue {
    $root = Get-VnaControlRoot
    $owner = Read-VnaJson (Join-Path $root 'owner.json')
    if (-not $owner -or -not $owner.pending_local_restore -or $owner.restored) { return '' }
    $observation = Get-VnaObservation -MaxAgeSec 30
    if (-not $observation -or -not $observation.ready -or [string]$observation.serial -cne [string]$owner.serial) { return '' }
    try { $lifted = Test-VnaQuarantineLifted (Read-VnaJson (Join-Path $root 'quarantine.json')) $owner.session_id $owner.serial }
    catch { $lifted = $false }
    if (-not $lifted) { return '' }
    return [string]$owner.session_id
}
# 2.15.0, in the device worker: the operator's backup of a session closed without its VNA goes back on the instrument.
# Under the device mutex, before any new work (the claim loop keeps refusing other sessions while owner.json exists).
# A failure leaves a quarantine as after an interrupted operation; owner.json and the backup files always stay.
function Restore-VnaOwnerBackup {
    param($Application, [string]$Serial, [string]$SessionId, [string]$Base, [string]$AuthToken)
    $root = Get-VnaControlRoot; $ownerPath = Join-Path $root 'owner.json'; $quarantinePath = Join-Path $root 'quarantine.json'
    $mutex = New-VnaDeviceMutex $Serial; $locked = $false; $owner = $null
    try {
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { Write-Log 'ВАЦ: восстановление настроек отложено — прибором владеет другой исполнитель'; return $false }
        $owner = Read-VnaJson $ownerPath
        if (-not $owner -or -not $owner.pending_local_restore) { return $false }
        if ([string]$owner.session_id -cne $SessionId) {
            Write-Log "ВАЦ: owner.json принадлежит другому сеансу ($($owner.session_id)) — восстановление сеанса $SessionId отменено"
            return $false
        }
        if ($Serial -cne [string]$owner.serial) {
            Write-Log "ВАЦ: подключён ВАЦ $Serial, а сеанс $SessionId был на $($owner.serial) — восстановление не начато"
            return $false
        }
        if (-not $owner.restored) {
            $quarantine = Read-VnaJson $quarantinePath
            if (-not (Test-VnaQuarantineLifted $quarantine $owner.session_id $owner.serial)) {
                Write-Log "ВАЦ: прежняя COM-операция могла продолжиться — перезапустите S2VNA, восстановление сеанса $SessionId ждёт"
                return $false
            }
            Write-Log "ВАЦ подключён — восстанавливаю настройки сеанса $SessionId"
            try {
                Restore-S2OwnerState $Application.SCPI $owner
                if ((Get-VnaSerial $Application) -cne $Serial) { throw 'ВАЦ: прибор заменён во время восстановления' }
            } catch {
                Write-VnaJson $quarantinePath @{ session_id = $owner.session_id; serial = $owner.serial; created_at = [DateTime]::UtcNow.ToString('o') }
                Write-Log "Восстановление не удалось: $($_.Exception.Message -replace '^ВАЦ: ', '') — карантин; owner.json и резервная копия сохранены"
                return $false
            }
            if ($quarantine) { Remove-Item -LiteralPath $quarantinePath -Force }
            $owner.restored = $true; Write-VnaJson $ownerPath $owner
        }
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
    # No server command is involved; a lost answer is reported again by the parent (Sync-VnaLocalRestore).
    try { Send-VnaLocalRestore $Base $AuthToken $owner $ownerPath }
    catch { Write-Log "ВАЦ: настройки сеанса $SessionId восстановлены, но сервер не уведомлён: $($_.Exception.Message) — повторю" }
    return $true
}
# 2.13.6 (СИ.002, 01.12): a COM call cannot be interrupted inside the worker, so the worker itself is bounded: an op
# that only reads or writes settings gets 45 s, a sweep or calibration 120 s, the presence probe 8 s. On expiry the
# worker is stopped and the receipt names the likely cause instead of waiting for the lease to expire.
$script:VnaQuickOps = @('apply_screen','device_status','store_memory','release','apply_profile','begin_calibration','save_calibration')
# 2.13.6 (owner 01.12): a lost answer on these does not touch the calibration or the channel: no COM fence, and ERP
# offers «Повторить» (it re-reads the device and keeps the calibration when it is intact).
$script:VnaHarmlessOps = @('apply_screen','capture','device_status','store_memory')
function Test-VnaHarmless {
    param($Command)
    # Only a bench session (protocol 2): a lost screen, sweep, reading or memory there leaves the calibration alone and
    # ERP offers «Повторить». The measurement sessions of protocol 1 and Arinst keep the strict COM fence.
    return $Command -and [string]$Command.source -cne 'arinst' -and [int]$Command.protocol_version -eq 2 -and
        [string]$Command.op -cin $script:VnaHarmlessOps
}
function Get-VnaWorkerLimitSec {
    param($Command)
    if (-not $Command) { return 8 }
    # 2.14.0: a screen with adapter networks may first download them (≤ 2 × 30 s, review #1112).
    if ([string]$Command.op -ceq 'apply_screen' -and $Command.args -and $Command.args.deembed -and
        @($Command.args.deembed.ports | Where-Object { $null -ne $_ }).Count) { return 120 }
    # 2.17.0: a calibration written to a file or brought back from it takes longer than a setting.
    $keeps = $Command.args -and ($Command.args.store -or $Command.args.calibration)
    if ([string]$Command.op -cin $script:VnaQuickOps -and -not $keeps) { return 45 }
    # 2.14.3 (СТО ФРАК-002-2026 ред. 3, прил. А.2): калибровка и развёртка КБ на своей полосе (до максимума ВАЦ) дольше —
    # ERP присылает срок сеанса `limit_s` (120 с × точки / 4001); без него, меньше 120 или больше часа — 120 с.
    $limit = 0
    if ($null -ne $Command.limit_s -and [int]::TryParse([string]$Command.limit_s, [ref]$limit) -and $limit -gt 120 -and $limit -le 3600) {
        return $limit
    }
    return 120
}
# 2.15.0: a local restore (no command) has 120 s, not the 8 s of a device probe.
function Get-VnaWorkerDeadlineSec {
    param($Worker)
    if ($Worker.restore) { return 120 }
    return Get-VnaWorkerLimitSec $Worker.command
}
function Get-VnaWorkerTimeoutReason {
    param($Worker)
    if ($Worker.restore) { return 'Восстановление настроек ВАЦ не завершилось за 120 с — карантин; перезапустите S2VNA' }
    return Get-VnaTimeoutMessage $Worker.command
}
function Get-VnaTimeoutMessage {
    param($Command)
    $op = if ($Command) { [string]$Command.op } else { 'проверка прибора' }
    $last = ''
    try {
        $trace = Join-Path (Get-VnaControlRoot) 'com-last.txt'
        if ([IO.File]::Exists($trace)) { $last = " (последний вызов COM: $([IO.File]::ReadAllText($trace).Trim()))" }
    } catch {}
    $next = if (Test-VnaHarmless $Command) { 'нажмите «Повторить»: ERP перечитает прибор и, если калибровка цела, повторит шаг' }
            else { 'сеанс нужно прервать' }
    return ("ВАЦ не ответил за $(Get-VnaWorkerLimitSec $Command) с на «$op»$last; результат неизвестен — $next. " +
            'Проверьте S2VNA (окна и сообщения на экране прибора); режим запуска оператора агент вернёт при следующей операции')
}
function Update-VnaWorker {
    param([string]$Base, [string]$AuthToken)
    if (-not $script:VnaControlInitialized) { Initialize-VnaControl }
    $worker = $script:VnaWorker
    if ($worker) {
        if ($worker.process.HasExited) { $worker.process.Dispose(); $script:VnaWorker = $null }
        elseif (([DateTime]::UtcNow - $worker.started).TotalSeconds -gt (Get-VnaWorkerDeadlineSec $worker)) {
            Stop-VnaWorker $worker (Get-VnaWorkerTimeoutReason $worker)
        } elseif ($worker.command -and [DateTime]::UtcNow -ge $script:VnaNextFence) {
            $script:VnaNextFence = [DateTime]::UtcNow.AddSeconds(2)
            # Network failure uses the caller's backoff, which also services the 120 s watchdog.
            $status = Invoke-VnaSessionApi $Base $AuthToken ("/api/stock/vna/sessions/" + $worker.command.session_id)
            try { Assert-VnaLease $worker.command $status }
            catch { Stop-VnaWorker $worker 'ВАЦ: команда отменена сервером; прежний исполнитель остановлен' }
        }
    }
    Sync-VnaReceipts $Base $AuthToken
    if (-not $script:VnaWorker -and [DateTime]::UtcNow -ge $script:VnaNextProbe) {
        $script:VnaNextProbe = [DateTime]::UtcNow.AddSeconds(3)
        # 2.15.0: the probe that finds the VNA of a session closed without it also restores that session's backup.
        Start-VnaWorker $Base $AuthToken $null -LocalRestore (Get-VnaLocalRestoreDue)
    }
}

# Точка входа; при dot-source (тесты) не запускается.
if ($MyInvocation.InvocationName -ne '.') {
    if ($ArinstIdentifySerial) { Invoke-ArinstIdentification $ArinstIdentifySerial -Worker:$ArinstIdentifyWorker; return }
    if ($VnaWorkerRequest) { Invoke-VnaWorker $VnaWorkerRequest; return }
    $cfg = Read-AgentConfig -Path $ConfigPath
    if ($Server) { $cfg.server = $Server }
    if ($Token) { $cfg.token = $Token }
    if ($Printer) { $cfg.printer = $Printer }
    if ($MarkingPrinter) { $cfg.markingPrinter = $MarkingPrinter }
    if ($Scanner) { $cfg.scanner = $Scanner }
    $script:DocumentPrinterName = [string]$cfg.documentPrinter
    $script:SumatraPath = [string]$cfg.sumatraPath
    if ($TestScan) { Invoke-TestScan -ScannerAddress $cfg.scanner; return }
    if (-not $cfg.server -or -not $cfg.token) {
        Write-Log "Нет настроек (сервер/токен) в $ConfigPath"
        throw "Агент не настроен: запустите install.ps1"
    }
    Start-AgentLoop -Base $cfg.server.TrimEnd('/') -AuthToken $cfg.token -PrinterName $cfg.printer -DryRun:$DryRun -Once:$Once -ScannerAddress $cfg.scanner -MarkingPrinterName $cfg.markingPrinter
}
