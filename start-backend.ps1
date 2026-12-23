$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
. (Join-Path $root "scripts\sheetflow-runtime.ps1")

if (Test-SheetflowPort -Port 8021) {
    Write-Host "Backend is already running at http://127.0.0.1:8021"
    exit 0
}

$python = Get-SheetflowPython -Root $root
$envFile = Join-Path $root "backend\.env"
if (-not $python -or -not (Test-Path $envFile)) {
    Write-Host "Backend dependencies are not installed yet. Run .\setup.ps1 first."
    exit 1
}

& (Join-Path $root "start-postgres.ps1")
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
& (Join-Path $root "start-redis.ps1")
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Push-Location (Join-Path $root "backend")
try {
    & $python manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Database migrate failed."
        exit $LASTEXITCODE
    }
    Write-Host "Starting backend at http://127.0.0.1:8021"
    & $python manage.py runserver 127.0.0.1:8021
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
