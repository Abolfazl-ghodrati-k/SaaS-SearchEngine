$ErrorActionPreference = 'Stop'
$tenant = 'index-outage-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Container verification failed' } }
docker compose stop indexer
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/index_outage_probe.py before $tenant
    Check-Exit
    docker compose stop opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/index_outage_probe.py down $tenant
    Check-Exit
    docker compose up -d --wait opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/index_outage_probe.py recover $tenant
    Check-Exit
    docker compose restart postgres opensearch
    Check-Exit
    docker compose up -d --wait postgres opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/index_outage_probe.py persisted $tenant
    Check-Exit
    Write-Output "OpenSearch outage, recovery, and PostgreSQL/OpenSearch restart verified for $tenant"
} finally {
    docker compose up -d opensearch indexer
}
