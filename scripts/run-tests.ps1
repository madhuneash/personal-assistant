# Run every test in the repo: the Python components, then the phone app.
# Needs uv; the phone app also needs Flutter (skip it with -NoFlutter).
param([switch]$NoFlutter)

$root = Split-Path $PSScriptRoot -Parent
$failed = @()

# The Python tests share the phone gateway's environment: it holds the speech libraries the voice code imports.
# The data service's tests also need cryptography.
$python = 'sidecars/laptop-voice', 'sidecars/phone-gateway', 'services/data-service',
          'modules/notes', 'modules/calendar', 'modules/linkedin', 'modules/page-reader'
foreach ($dir in $python) {
    Write-Host "== $dir" -ForegroundColor Cyan
    # One run per component: each puts its own folder on the import path.
    uv run --quiet --project "$root/sidecars/phone-gateway" --with cryptography pytest -q -p no:cacheprovider "$root/$dir/tests"
    if ($LASTEXITCODE -ne 0) { $failed += $dir }
}

if (-not $NoFlutter) {
    Write-Host "== apps/phone" -ForegroundColor Cyan
    Push-Location "$root/apps/phone"
    try {
        flutter pub get | Out-Null
        flutter test
        if ($LASTEXITCODE -ne 0) { $failed += 'apps/phone' }
    } finally { Pop-Location }
}

if ($failed) { Write-Host "FAILED: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
Write-Host 'All tests passed.' -ForegroundColor Green
