$ErrorActionPreference = 'Stop'
$tenant = 'search-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Search restart verification failed' } }
docker compose stop indexer worker
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/search_restart_probe.py before $tenant
    Check-Exit
    docker compose restart postgres opensearch
    Check-Exit
    docker compose up -d --wait postgres opensearch api
    Check-Exit
    docker compose --profile test run --rm probe python tests/search_restart_probe.py after $tenant
    Check-Exit
    Write-Output "Public search storage restart verified for $tenant"
} finally {
    docker compose up -d worker indexer
}
