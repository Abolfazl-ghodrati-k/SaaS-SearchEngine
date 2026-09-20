$ErrorActionPreference = 'Stop'
$tenant = 'generation-catchup-restart-' + [guid]::NewGuid().ToString()
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Generation catch-up restart qualification failed' } }

docker compose up -d --build --wait postgres migrate api worker opensearch
Check-Exit
docker compose stop indexer
Check-Exit
try {
    docker compose --profile test run --rm probe python tests/generation_catchup_restart_probe.py prepare $tenant
    Check-Exit
    docker compose restart postgres
    Check-Exit
    docker compose up -d --wait postgres migrate api
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_catchup_restart_probe.py resume-drain $tenant
    Check-Exit
    docker compose stop opensearch
    Check-Exit
    docker compose --profile test run --rm --no-deps probe python tests/generation_catchup_restart_probe.py outage $tenant
    Check-Exit
    docker compose up -d --wait opensearch indexer
    Check-Exit
    docker compose restart indexer
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_catchup_restart_probe.py recovered $tenant
    Check-Exit
    docker compose stop indexer
    Check-Exit
    $leaseOutput = docker compose --profile test run --rm probe python tests/generation_catchup_restart_probe.py lease-before $tenant
    Check-Exit
    $staleToken = (($leaseOutput | Select-String '^STALE_TOKEN=').ToString() -replace '^STALE_TOKEN=', '')
    if (-not $staleToken) { throw 'Catch-up lease probe did not return a stale token' }
    docker compose --profile test run --rm probe python tests/generation_catchup_restart_probe.py lease-after $tenant $staleToken
    Check-Exit
    docker compose up -d --wait indexer
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_catchup_restart_probe.py final $tenant
    Check-Exit
    Write-Output "Generation catch-up restart qualification verified for $tenant"
} finally {
    docker compose up -d indexer
}
