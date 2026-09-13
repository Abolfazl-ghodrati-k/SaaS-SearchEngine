$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$probeTenant = 'restart-' + [guid]::NewGuid().ToString()
$preparedOutput = & docker compose --profile test run --rm probe python tests/restart_probe.py prepare $probeTenant
if ($LASTEXITCODE -ne 0) { throw 'Acceptance before restart failed' }
$prepared = $preparedOutput | ConvertFrom-Json
& docker compose restart postgres api worker
if ($LASTEXITCODE -ne 0) { throw 'Container restart failed' }
& docker compose up -d --wait
if ($LASTEXITCODE -ne 0) { throw 'Readiness after restart failed' }
$verifiedOutput = & docker compose --profile test run --rm probe python tests/restart_probe.py verify $probeTenant $prepared.receipt_id
if ($LASTEXITCODE -ne 0) { throw 'Persistence verification failed' }
$verified = $verifiedOutput | ConvertFrom-Json
@{ before_restart = $prepared; after_restart = $verified; verified_at = [DateTime]::UtcNow.ToString('o') } | ConvertTo-Json -Depth 4
