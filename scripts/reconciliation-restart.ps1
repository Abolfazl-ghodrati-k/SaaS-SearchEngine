$ErrorActionPreference = 'Stop'
$tenant = 'reconciliation-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Reconciliation restart verification failed' } }
docker compose stop worker indexer reconciler
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/reconciliation_restart_probe.py before $tenant
    Check-Exit
    docker compose restart postgres
    Check-Exit
    docker compose up -d --wait postgres api
    Check-Exit
    docker compose --profile test run --rm probe python tests/reconciliation_restart_probe.py after $tenant
    Check-Exit
    Write-Output "Reconciliation restart verified for $tenant"
} finally {
    docker compose up -d worker indexer reconciler
}

