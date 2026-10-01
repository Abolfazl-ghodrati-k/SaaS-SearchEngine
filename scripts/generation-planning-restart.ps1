$ErrorActionPreference = 'Stop'
$probeTenant = "generation-planning-restart-$([guid]::NewGuid())"
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Generation planning qualification failed' } }
try {
    docker compose up -d --build --wait
    Check-Exit
    docker compose --profile test build probe
    Check-Exit
    docker compose stop worker indexer reconciler snapshot-applier
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py prepare $probeTenant
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py before $probeTenant
    Check-Exit
    $planOutput = docker compose --profile test run --rm probe python tests/generation_planning_probe.py before $probeTenant
    Check-Exit
    $planOutput | Write-Output
    $digestLine = $planOutput | Where-Object { $_ -match '^PLAN_DIGEST=sha256:[0-9a-f]{64}$' }
    if (@($digestLine).Count -ne 1) { throw 'Missing exact generation-plan digest' }
    $planDigest = $digestLine.Substring('PLAN_DIGEST='.Length)
    docker compose restart postgres api
    Check-Exit
    docker compose up -d --wait postgres api
    Check-Exit
    docker compose --profile test run --rm probe python tests/generation_planning_probe.py after $probeTenant $planDigest
    Check-Exit
}
finally {
    docker compose up -d --wait postgres opensearch api worker indexer reconciler snapshot-applier
    Check-Exit
}
