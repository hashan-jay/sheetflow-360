$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "scripts\sheetflow-runtime.ps1")

if (Test-SheetflowPort -Port 5432) {
    Write-Host "PostgreSQL is already running."
    exit 0
}

$service = Get-Service -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "postgresql*" } |
    Select-Object -First 1

if ($service) {
    if ($service.Status -ne "Running") {
        Start-Service -Name $service.Name
    }
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {
        if (Test-SheetflowPort -Port 5432) {
            Write-Host "PostgreSQL is running."
            exit 0
        }
        Start-Sleep -Milliseconds 400
    }
    Write-Host "PostgreSQL service started, but port 5432 is not listening yet."
    exit 1
}

$ctl = Find-SheetflowPostgresCtl
$data = Find-SheetflowPostgresData -CtlPath $ctl
if (-not $ctl -or -not $data) {
    Write-Host "PostgreSQL was not found. Install PostgreSQL, then run this script again."
    exit 1
}

$log = Join-Path (Split-Path -Parent $data) "postgres.log"
& $ctl -D $data status | Out-Null
if ($LASTEXITCODE -eq 0) {
    Write-Host "PostgreSQL is already running."
    exit 0
}

& $ctl -D $data -l $log start
$deadline = (Get-Date).AddSeconds(20)
while ((Get-Date) -lt $deadline) {
    if (Test-SheetflowPort -Port 5432) {
        Write-Host "PostgreSQL was started."
        exit 0
    }
    Start-Sleep -Milliseconds 400
}

Write-Host "PostgreSQL did not start. Check $log"
exit 1
