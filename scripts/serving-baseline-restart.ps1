$ErrorActionPreference = 'Stop'
$probeTenant = "serving-baseline-restart-$([guid]::NewGuid())"
function Check-Exit { if ($LASTEXITCODE -ne 0) { throw 'Serving baseline qualification failed' } }
try {
    docker compose up -d --build --wait
    Check-Exit
    docker compose --profile test build probe
    Check-Exit
    docker compose stop worker indexer reconciler snapshot-applier
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py prepare $probeTenant
    Check-Exit
    $evidenceOutput = docker compose --profile test run --rm probe python tests/serving_baseline_probe.py before $probeTenant
    Check-Exit
    $evidenceOutput | Write-Output
    $digestLine = $evidenceOutput | Where-Object { $_ -match '^EVIDENCE_DIGEST=sha256:[0-9a-f]{64}$' }
    if (@($digestLine).Count -ne 1) { throw 'Missing exact evidence digest' }
    $evidenceDigest = $digestLine.Substring('EVIDENCE_DIGEST='.Length)
    docker compose restart postgres api
    Check-Exit
    docker compose up -d --wait postgres api
    Check-Exit
    docker compose --profile test run --rm probe python tests/serving_baseline_probe.py after $probeTenant $evidenceDigest
    Check-Exit
}
finally {
    docker compose up -d --wait postgres opensearch api worker indexer reconciler snapshot-applier
    Check-Exit
}
