$ErrorActionPreference = 'Stop'
$d = "$env:APPDATA\cyberdeck"
New-Item -ItemType Directory -Force $d | Out-Null
@{ url = '@@URL@@'; token = '@@TOKEN@@' } | ConvertTo-Json | Set-Content "$d\config.json" -Encoding UTF8
$agent = @'
@@AGENT@@
'@
Set-Content "$d\agent.ps1" $agent -Encoding UTF8
$vbs = 'CreateObject("Wscript.Shell").Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""' + "$d\agent.ps1" + '""", 0'
$st = [Environment]::GetFolderPath('Startup')
Set-Content "$st\cyberdeck-agent.vbs" $vbs -Encoding ASCII
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like '*cyberdeck*agent.ps1*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Process wscript.exe "`"$st\cyberdeck-agent.vbs`""
Write-Host 'CYBERDECK: устройство подключено. Окно можно закрыть. Агент запускается сам при входе в Windows.'
