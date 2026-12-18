# CYBERDECK agent (Windows): только встроенный PowerShell, ничего ставить не нужно
$ErrorActionPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$cfg = Get-Content "$env:APPDATA\cyberdeck\config.json" -Raw | ConvertFrom-Json
$cs = Get-CimInstance Win32_ComputerSystem
$cpus = @(Get-CimInstance Win32_Processor)
$logical = [int]$cs.NumberOfLogicalProcessors
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '169.*' -and $_.IPAddress -ne '127.0.0.1' } | Select-Object -First 1).IPAddress
$osr = Get-CimInstance Win32_OperatingSystem
$info = @{ hostname = $env:COMPUTERNAME; os = $osr.Caption; python = 'agent-ps1'; cpu_model = ($cpus[0].Name -replace '\s+', ' ').Trim();
  cores_physical = [int](($cpus | Measure-Object NumberOfCores -Sum).Sum); cores_logical = $logical; ram_total = [int64]$cs.TotalPhysicalMemory; ip = $ip }
$n = 0
$procs = @()
while ($true) {
  $t0 = Get-Date
  try {
    $cores = @(Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor | Where-Object { $_.Name -ne '_Total' } | Sort-Object Name | ForEach-Object { [double]$_.PercentProcessorTime })
    $total = 0
    if ($cores.Count -gt 0) { $total = [math]::Round(($cores | Measure-Object -Average).Average, 1) }
    $o = Get-CimInstance Win32_OperatingSystem
    $tot = [double]$o.TotalVisibleMemorySize * 1KB; $free = [double]$o.FreePhysicalMemory * 1KB; $used = $tot - $free
    $swT = [math]::Max(0, ([double]$o.TotalVirtualMemorySize * 1KB) - $tot); $swF = [math]::Max(0, ([double]$o.FreeVirtualMemory * 1KB) - $free)
    $swU = [math]::Max(0, $swT - $swF)
    $d = Get-PSDrive -Name ($env:SystemDrive.TrimEnd(':'))
    $dUsed = [double]$d.Used; $dTot = [double]($d.Used + $d.Free)
    $nets = @(Get-CimInstance Win32_PerfFormattedData_Tcpip_NetworkInterface)
    $up = [double](($nets | Measure-Object BytesSentPersec -Sum).Sum); $down = [double](($nets | Measure-Object BytesReceivedPersec -Sum).Sum)
    if ($n % 3 -eq 0) {
      $procs = @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | Where-Object { $_.Name -ne '_Total' -and $_.Name -ne 'Idle' } | Sort-Object PercentProcessorTime -Descending | Select-Object -First 8 | ForEach-Object {
        $nm = ($_.Name -replace '#\d+$', ''); if ($nm.Length -gt 22) { $nm = $nm.Substring(0, 22) }
        @{ pid = [int]$_.IDProcess; name = $nm; cpu = [math]::Round([double]$_.PercentProcessorTime / [math]::Max($logical, 1), 1); mem = [math]::Round([double]$_.WorkingSet / $tot * 100, 1) } })
    }
    $bat = Get-CimInstance Win32_Battery | Select-Object -First 1
    $battery = $null
    if ($bat) { $battery = @{ percent = [int]$bat.EstimatedChargeRemaining; plugged = ($bat.BatteryStatus -ne 1) } }
    $temp = $null
    $tz = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature | Select-Object -First 1
    if ($tz) { $temp = [math]::Round($tz.CurrentTemperature / 10 - 273.15, 1) }
    $stats = @{ ts = [double]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000); cpu = $cores; cpu_total = $total; freq = [int]$cpus[0].CurrentClockSpeed;
      mem = @{ percent = [math]::Round($used / $tot * 100, 1); used = [int64]$used; total = [int64]$tot };
      swap = @{ percent = $(if ($swT -gt 0) { [math]::Round($swU / $swT * 100, 1) } else { 0 }); used = [int64]$swU; total = [int64]$swT };
      disk = @{ percent = [math]::Round($dUsed / $dTot * 100, 1); used = [int64]$dUsed; total = [int64]$dTot };
      net = @{ up = $up; down = $down }; load = $null; temp = $temp; battery = $battery; procs = $procs;
      uptime = [int]((Get-Date) - $o.LastBootUpTime).TotalSeconds; nproc = [int]$o.NumberOfProcesses }
    $body = @{ stats = $stats; info = $info } | ConvertTo-Json -Depth 6 -Compress
    Invoke-RestMethod -Uri "$($cfg.url)/api/agent/push" -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json; charset=utf-8' -Headers @{ Authorization = "Bearer $($cfg.token)" } -TimeoutSec 10 | Out-Null
  } catch { Start-Sleep -Seconds 5 }
  $n++
  $el = ((Get-Date) - $t0).TotalMilliseconds
  if ($el -lt 1000) { Start-Sleep -Milliseconds ([int](1000 - $el)) }
}
