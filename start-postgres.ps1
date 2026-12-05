$ctl = "C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe"
$data = "C:\Program Files\PostgreSQL\19\data"
$log = "C:\Program Files\PostgreSQL\19\postgres.log"
$serviceName = "postgresql-x64-19"

$service = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
if ($service) {
    if ($service.Status -eq "Running") {
        Write-Host "PostgreSQL is already running."
        exit 0
    }
    Start-Service -Name $serviceName
    Write-Host "PostgreSQL service started."
    exit 0
}

if (-not (Test-Path $ctl)) {
    Write-Host "PostgreSQL was not found at $ctl"
    exit 1
}

& $ctl -D $data status
if ($LASTEXITCODE -eq 0) {
    Write-Host "PostgreSQL is already running."
    exit 0
}
& $ctl -D $data -l $log start
Write-Host "PostgreSQL was started."
