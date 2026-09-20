$ErrorActionPreference = 'Stop'
$tenant = 'generation-rebuild-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Generation rebuild restart qualification failed' } }

docker compose up -d --build --wait postgres migrate api worker opensearch
Check-Exit
docker compose stop indexer
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/generation_rebuild_restart_probe.py scan-before $tenant
    Check-Exit
    docker compose restart postgres
    Check-Exit
    docker compose up -d --wait postgres migrate api
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_rebuild_restart_probe.py scan-after $tenant
    Check-Exit
    docker compose up -d --wait indexer
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_rebuild_restart_probe.py drain-before $tenant
    Check-Exit
    docker compose restart indexer
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_rebuild_restart_probe.py drain-after $tenant
    Check-Exit
    Write-Output "Generation rebuild scan/drain restart qualification verified for $tenant"
} finally {
    docker compose up -d indexer
}
