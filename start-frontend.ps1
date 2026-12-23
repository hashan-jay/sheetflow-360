$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
. (Join-Path $root "scripts\sheetflow-runtime.ps1")

if (Test-SheetflowPort -Port 5177) {
    Write-Host "Frontend is already running at http://127.0.0.1:5177"
    exit 0
}

Ensure-SheetflowNpmDir

$frontend = Join-Path $root "frontend"
$nodeModules = Join-Path $frontend "node_modules"
if (-not (Test-Path $nodeModules)) {
    Write-Host "Frontend dependencies are not installed yet. Run .\setup.ps1 first."
    exit 1
}

$npm = Get-Command npm -ErrorAction SilentlyContinue
if (-not $npm) {
    Write-Host "npm was not found. Install Node.js, then run .\setup.ps1."
    exit 1
}

Push-Location $frontend
try {
    Write-Host "Starting frontend at http://127.0.0.1:5177"
    & npm run dev
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
