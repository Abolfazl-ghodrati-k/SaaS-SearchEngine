param(
  [int]$Items = 100000,
  [int]$Seed = 20260912,
  [int]$DurationSeconds = 30,
  [string]$Rates = '50,100,250,500'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$env:TASK09_RUN_DIR = Join-Path $root "results\$runId"
New-Item -ItemType Directory -Force -Path $env:TASK09_RUN_DIR | Out-Null
& (Join-Path $root 'scripts\capture-environment.ps1')
$startScript = (wsl -d Ubuntu-24.04 -- wslpath -a (Join-Path $root 'scripts\start-opensearch.sh')).Trim()
wsl -d Ubuntu-24.04 -- bash $startScript
if ($LASTEXITCODE -ne 0) { throw 'OpenSearch failed to start' }
$api = $null
try {
  node (Join-Path $root 'correctness.mjs')
  if ($LASTEXITCODE -ne 0) { throw 'Correctness gate failed; load qualification is forbidden' }
  node (Join-Path $root 'generate-dataset.mjs') --items $Items --seed $Seed --bulk 500 --shards 1 --replicas 0
  if ($LASTEXITCODE -ne 0) { throw 'Dataset generation failed' }
  $api = Start-Process -FilePath 'node' -ArgumentList (Join-Path $root 'api-server.mjs') -WorkingDirectory $root -WindowStyle Hidden -PassThru
  for ($i=0; $i -lt 60; $i++) {
    try { Invoke-RestMethod -Uri 'http://127.0.0.1:8090/health' -TimeoutSec 1 | Out-Null; break } catch { Start-Sleep -Seconds 1 }
  }
  if ($api.HasExited) { throw 'API process exited before benchmark' }
  node (Join-Path $root 'benchmark.mjs') --duration $DurationSeconds --warmup 10 --rates $Rates
  if ($LASTEXITCODE -ne 0) { throw 'Benchmark runner failed' }
} finally {
  if ($api -and -not $api.HasExited) { Stop-Process -Id $api.Id }
  node (Join-Path $root 'report.mjs')
}
Write-Host "Raw results: $env:TASK09_RUN_DIR"
