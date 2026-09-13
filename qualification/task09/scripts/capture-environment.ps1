$ErrorActionPreference = 'Stop'
$runDir = if ($env:TASK09_RUN_DIR) { $env:TASK09_RUN_DIR } else { Join-Path $PSScriptRoot '..\results\environment' }
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$os = Get-ComputerInfo -Property WindowsProductName,WindowsVersion,OsBuildNumber,OsArchitecture,CsTotalPhysicalMemory
$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed
$disk = Get-Volume -DriveLetter D | Select-Object DriveLetter,FileSystem,Size,SizeRemaining
$wsl = wsl -d Ubuntu-24.04 -- bash -lc "uname -a; nproc; free -b; cat /proc/sys/vm/max_map_count; df -h /tmp"
$node = node --version
[ordered]@{ captured_at=(Get-Date).ToUniversalTime().ToString('o'); windows=$os; processors=$cpu; disk=$disk; wsl=$wsl; node=$node } | ConvertTo-Json -Depth 6 | Set-Content -Encoding utf8 (Join-Path $runDir 'environment.json')
