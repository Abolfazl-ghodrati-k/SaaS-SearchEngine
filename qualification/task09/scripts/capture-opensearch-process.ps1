$ErrorActionPreference = 'Stop'
$runDir = if ($env:TASK09_RUN_DIR) { $env:TASK09_RUN_DIR } else { Join-Path $PSScriptRoot '..\results\environment' }
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$nodes = Invoke-RestMethod -Uri 'http://127.0.0.1:9200/_nodes' -TimeoutSec 10
$node = $nodes.nodes.PSObject.Properties.Value | Select-Object -First 1
$pidValue = [int]$node.jvm.pid
$processLine = wsl -d Ubuntu-24.04 -- ps -p $pidValue -o pid=,etimes=,pcpu=,pmem=,rss=,vsz=,nlwp=,comm=
[ordered]@{
  captured_at = (Get-Date).ToUniversalTime().ToString('o')
  pid = $pidValue
  columns = 'pid elapsed_seconds cpu_percent memory_percent rss_kib virtual_kib threads command'
  process_line = ($processLine -join ' ').Trim()
  note = 'Point-in-time RSS after qualification; JVM heap and GC were sampled every second during load.'
} | ConvertTo-Json -Depth 3 | Set-Content -Encoding utf8 (Join-Path $runDir 'opensearch-process.json')
