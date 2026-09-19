$ErrorActionPreference = 'Stop'
$tenant = 'snapshot-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Snapshot restart verification failed' } }
docker compose --profile test run --rm probe python tests/snapshot_restart_probe.py before $tenant
Check-Exit
docker compose restart postgres
Check-Exit
docker compose up -d --wait postgres api
Check-Exit
docker compose --profile test run --rm probe python tests/snapshot_restart_probe.py resume $tenant
Check-Exit
docker compose restart postgres
Check-Exit
docker compose up -d --wait postgres api
Check-Exit
docker compose --profile test run --rm probe python tests/snapshot_restart_probe.py after $tenant
Check-Exit
Write-Output "Snapshot receiving/resume/completion restart verified for $tenant"

