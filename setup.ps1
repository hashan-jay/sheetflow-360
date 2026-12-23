$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
. (Join-Path $root "scripts\sheetflow-runtime.ps1")

function Write-SetupStep {
    param([string]$Message)
    Write-Host $Message
}

Ensure-SheetflowNpmDir

$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    Write-Host "Python was not found. Install Python 3, then run setup again."
    exit 1
}

$npmCmd = Get-Command npm -ErrorAction SilentlyContinue
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $npmCmd -or -not $nodeCmd) {
    Write-Host "Node.js was not found. Install Node.js, then run setup again."
    exit 1
}

Write-SetupStep "Installing backend dependencies..."
$backend = Join-Path $root "backend"
$venvPython = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    & python -m venv (Join-Path $backend ".venv")
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPython)) {
        Write-Host "Could not create the backend virtual environment."
        exit 1
    }
}
& $venvPython -m pip install -r (Join-Path $backend "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Host "Backend dependency install failed."
    exit 1
}

Write-SetupStep "Installing frontend dependencies..."
Push-Location (Join-Path $root "frontend")
try {
    & npm install
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Frontend dependency install failed."
        exit 1
    }
} finally {
    Pop-Location
}

$envExample = Join-Path $backend ".env.example"
$envFile = Join-Path $backend ".env"
if (-not (Test-Path $envFile)) {
    if (-not (Test-Path $envExample)) {
        Write-Host "backend\.env.example is missing, so backend\.env could not be created."
        exit 1
    }
    Copy-Item -Path $envExample -Destination $envFile
    Write-SetupStep "Created backend\.env from backend\.env.example. Set POSTGRES_PASSWORD and the brand keys before signing in."
} else {
    Write-SetupStep "Keeping the existing backend\.env file."
}

$secrets = Join-Path $root "secrets"
if (-not (Test-Path $secrets)) {
    New-Item -ItemType Directory -Path $secrets | Out-Null
}

Write-SetupStep "Starting PostgreSQL and Redis if they are not already running..."
& (Join-Path $root "start-postgres.ps1")
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
& (Join-Path $root "start-redis.ps1")
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$envValues = Read-SheetflowEnv -Path $envFile
$dbName = if ($envValues["POSTGRES_DB"]) { $envValues["POSTGRES_DB"] } else { "finance_sheet" }
$dbUser = if ($envValues["POSTGRES_USER"]) { $envValues["POSTGRES_USER"] } else { "postgres" }
$dbPassword = if ($envValues.ContainsKey("POSTGRES_PASSWORD")) { $envValues["POSTGRES_PASSWORD"] } else { "" }
$dbHost = if ($envValues["POSTGRES_HOST"]) { $envValues["POSTGRES_HOST"] } else { "127.0.0.1" }
$dbPort = if ($envValues["POSTGRES_PORT"]) { $envValues["POSTGRES_PORT"] } else { "5432" }

if ($dbName -notmatch "^[A-Za-z_][A-Za-z0-9_]*$") {
    Write-Host "POSTGRES_DB must be a simple database name."
    exit 1
}

$createDb = @"
import os
import sys
import psycopg

db_name = os.environ["SHEETFLOW_DB_NAME"]
conn = psycopg.connect(
    dbname="postgres",
    user=os.environ["SHEETFLOW_DB_USER"],
    password=os.environ["SHEETFLOW_DB_PASSWORD"],
    host=os.environ["SHEETFLOW_DB_HOST"],
    port=os.environ["SHEETFLOW_DB_PORT"],
    autocommit=True,
)
with conn.cursor() as cur:
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
    if cur.fetchone():
        print(f"Database {db_name} is ready.")
    else:
        cur.execute(f'CREATE DATABASE "{db_name}"')
        print(f"Created database {db_name}.")
conn.close()
"@

$env:SHEETFLOW_DB_NAME = $dbName
$env:SHEETFLOW_DB_USER = $dbUser
$env:SHEETFLOW_DB_PASSWORD = $dbPassword
$env:SHEETFLOW_DB_HOST = $dbHost
$env:SHEETFLOW_DB_PORT = $dbPort

Write-SetupStep "Checking the PostgreSQL database..."
$createDb | & $venvPython -
if ($LASTEXITCODE -ne 0) {
    Write-Host "Could not open PostgreSQL. Set POSTGRES_PASSWORD in backend\.env to the password for this PC, then run setup again."
    exit 1
}

Push-Location $backend
try {
    Write-SetupStep "Applying database migrations..."
    & $venvPython manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Database migrate failed."
        exit $LASTEXITCODE
    }

    $userCount = & $venvPython -c "import django, os; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings'); django.setup(); from django.contrib.auth.models import User; print(User.objects.count())"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Could not check the console users."
        exit 1
    }
    if ([int]$userCount -eq 0) {
        Write-SetupStep "Creating the first admin user..."
        & $venvPython manage.py bootstrap
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Bootstrap failed."
            exit $LASTEXITCODE
        }
    } else {
        Write-SetupStep "Console users already exist, so bootstrap was skipped."
    }
} finally {
    Pop-Location
    Remove-Item Env:SHEETFLOW_DB_NAME -ErrorAction SilentlyContinue
    Remove-Item Env:SHEETFLOW_DB_USER -ErrorAction SilentlyContinue
    Remove-Item Env:SHEETFLOW_DB_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SHEETFLOW_DB_HOST -ErrorAction SilentlyContinue
    Remove-Item Env:SHEETFLOW_DB_PORT -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "Setup finished. Start the system with:"
Write-Host "  .\start-postgres.ps1"
Write-Host "  .\start-redis.ps1"
Write-Host "  .\start-backend.ps1"
Write-Host "  .\start-frontend.ps1"
Write-Host "Then open http://127.0.0.1:5177"
