$ErrorActionPreference = 'Stop'
$tenant = 'unversioned-live-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Unversioned connector live verification failed' } }
docker compose --profile connector up -d --wait postgres api snapshot-applier fixture-source
Check-Exit
docker compose --profile test --profile connector run --rm probe python tests/unversioned_connector_live_probe.py $tenant
Check-Exit
Write-Output "Unversioned connector live process verified for $tenant"
