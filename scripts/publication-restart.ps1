$ErrorActionPreference = 'Stop'
$tenant = 'publication-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Publication restart verification failed' } }
docker compose stop worker indexer
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/publication_restart_probe.py before $tenant
    Check-Exit
    docker compose restart postgres
    Check-Exit
    docker compose up -d --wait postgres api
    Check-Exit
    docker compose --profile test run --rm probe python tests/publication_restart_probe.py after $tenant
    Check-Exit
    Write-Output "Atomic publication restart verified for $tenant"
} finally {
    docker compose up -d worker indexer
}
