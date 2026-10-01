$ErrorActionPreference = 'Stop'
$probeTenant = "compiled-index-outage-$([guid]::NewGuid())"
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Compiled index outage qualification failed' } }
try {
    docker compose up -d --build --wait
    Check-Exit
    docker compose --profile test build probe
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py prepare $probeTenant
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py before $probeTenant
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_planning_probe.py before $probeTenant
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_construction_probe.py before $probeTenant
    Check-Exit
    docker compose stop opensearch
    Check-Exit
    docker compose --profile test run --rm probe python tests/compiled_index_construction_probe.py offline $probeTenant
    Check-Exit
    docker compose up -d --wait opensearch
    Check-Exit
    docker compose exec -T postgres psql -U search_admin -d search -c "UPDATE platform.generation_index_construction SET next_attempt_at=clock_timestamp() WHERE tenant_id='$probeTenant' AND status='retry_wait'"
    Check-Exit
    docker compose --profile test run --rm probe python tests/compiled_index_construction_probe.py recovered $probeTenant
    Check-Exit
}
finally {
    docker compose up -d --wait postgres opensearch api worker indexer reconciler snapshot-applier
    Check-Exit
}
