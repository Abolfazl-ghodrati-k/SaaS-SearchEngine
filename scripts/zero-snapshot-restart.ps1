$ErrorActionPreference = 'Stop'
$tenant = 'zero-snapshot-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Zero-item snapshot restart verification failed' } }
docker compose stop snapshot-applier
Check-Exit
docker compose up -d --wait postgres api
Check-Exit
docker compose --profile test run --rm probe python tests/zero_snapshot_restart_probe.py before $tenant
Check-Exit
docker compose restart postgres
Check-Exit
docker compose up -d --wait postgres api
Check-Exit
docker compose --profile test run --rm probe python tests/zero_snapshot_restart_probe.py resume $tenant
Check-Exit
docker compose restart postgres
Check-Exit
docker compose up -d --wait postgres api snapshot-applier
Check-Exit
docker compose --profile test run --rm probe python tests/zero_snapshot_restart_probe.py after $tenant
Check-Exit
Write-Output "Zero-item snapshot bounded apply/restart verified for $tenant"
