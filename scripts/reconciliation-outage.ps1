$ErrorActionPreference = 'Stop'
$tenant = 'reconciliation-outage-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Reconciliation outage verification failed' } }
docker compose stop worker indexer reconciler
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/reconciliation_outage_probe.py before $tenant
    Check-Exit
    docker compose stop opensearch
    Check-Exit
    docker compose --profile test run --rm --no-deps probe python tests/reconciliation_outage_probe.py outage $tenant
    Check-Exit
    docker compose up -d --wait opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/reconciliation_outage_probe.py after $tenant
    Check-Exit
    Write-Output "Reconciliation OpenSearch outage verified for $tenant"
} finally {
    docker compose up -d opensearch worker indexer reconciler
}
