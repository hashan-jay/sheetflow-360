$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "scripts\sheetflow-runtime.ps1")

if (Test-SheetflowPort -Port 6379) {
    Write-Host "Redis is already running."
    exit 0
}

$service = Get-Service -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "redis*" -or $_.DisplayName -like "redis*" } |
    Select-Object -First 1

if ($service -and $service.Status -ne "Running") {
    Start-Service -Name $service.Name
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        if (Test-SheetflowPort -Port 6379) {
            Write-Host "Redis is running."
            exit 0
        }
        Start-Sleep -Milliseconds 400
    }
}

$server = Find-SheetflowRedisServer
if (-not $server) {
    Write-Host "Redis was not found. Install Redis, then run this script again."
    exit 1
}

$conf = Find-SheetflowRedisConf -ServerPath $server
$workDir = Split-Path -Parent $server
if ($conf) {
    Start-Process -FilePath $server -ArgumentList "`"$conf`"" -WorkingDirectory $workDir -WindowStyle Hidden
} else {
    Start-Process -FilePath $server -WorkingDirectory $workDir -WindowStyle Hidden
}

$deadline = (Get-Date).AddSeconds(15)
while ((Get-Date) -lt $deadline) {
    if (Test-SheetflowPort -Port 6379) {
        Write-Host "Redis was started."
        exit 0
    }
    Start-Sleep -Milliseconds 400
}

Write-Host "Redis did not start on port 6379."
exit 1
