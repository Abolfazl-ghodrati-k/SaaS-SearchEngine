$ErrorActionPreference = 'Stop'
$probeTenant = "compiled-index-restart-$([guid]::NewGuid())"
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Compiled index restart qualification failed' } }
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
    $result = docker compose --profile test run --rm probe python tests/compiled_index_construction_probe.py before $probeTenant
    Check-Exit
    $result | Write-Output
    $digestLine = $result | Where-Object { $_ -match '^COMPILED_INDEX_DIGEST=sha256:[0-9a-f]{64}$' }
    if (@($digestLine).Count -ne 1) { throw 'Missing compiled index digest' }
    $digest = $digestLine.Substring('COMPILED_INDEX_DIGEST='.Length)
    docker compose restart postgres api indexer
    Check-Exit
    docker compose up -d --wait postgres api indexer
    Check-Exit
    docker compose --profile test run --rm probe python tests/compiled_index_construction_probe.py after $probeTenant $digest
    Check-Exit
}
finally {
    docker compose up -d --wait postgres opensearch api worker indexer reconciler snapshot-applier
    Check-Exit
}
