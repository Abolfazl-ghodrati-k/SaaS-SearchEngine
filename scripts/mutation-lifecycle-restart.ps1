$ErrorActionPreference = 'Stop'
$tenant = 'mutation-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Mutation lifecycle restart verification failed' } }
docker compose stop worker indexer
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/mutation_lifecycle_restart_probe.py before $tenant
    Check-Exit
    docker compose restart postgres
    Check-Exit
    docker compose up -d --wait postgres api
    Check-Exit
    docker compose --profile test run --rm probe python tests/mutation_lifecycle_restart_probe.py after $tenant
    Check-Exit
    docker compose up -d worker indexer
    Check-Exit
    Write-Output "Canonical mutation restart verified for $tenant"
} finally {
    docker compose up -d worker indexer
}

