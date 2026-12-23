function Get-SheetflowRoot {
    if ($PSScriptRoot) {
        $scriptsDir = $PSScriptRoot
        if ((Split-Path -Leaf $scriptsDir) -eq "scripts") {
            return (Split-Path -Parent $scriptsDir)
        }
    }
    return (Get-Location).Path
}

function Test-SheetflowPort {
    param([Parameter(Mandatory = $true)][int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $opened = $async.AsyncWaitHandle.WaitOne(400)
        if (-not $opened) {
            return $false
        }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Read-SheetflowEnv {
    param([Parameter(Mandatory = $true)][string]$Path)
    $values = @{}
    if (-not (Test-Path $Path)) {
        return $values
    }
    foreach ($raw in Get-Content -Path $Path) {
        $line = $raw.Trim()
        if (-not $line -or $line.StartsWith("#")) {
            continue
        }
        $split = $line.IndexOf("=")
        if ($split -lt 1) {
            continue
        }
        $key = $line.Substring(0, $split).Trim()
        $value = $line.Substring($split + 1).Trim()
        if (
            ($value.StartsWith('"') -and $value.EndsWith('"') -and $value.Length -ge 2) -or
            ($value.StartsWith("'") -and $value.EndsWith("'") -and $value.Length -ge 2)
        ) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        $values[$key] = $value
    }
    return $values
}

function Find-SheetflowPostgresCtl {
    $command = Get-Command pg_ctl -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }
    $roots = @(
        (Join-Path $env:ProgramFiles "PostgreSQL"),
        (Join-Path ${env:ProgramFiles(x86)} "PostgreSQL")
    )
    foreach ($root in $roots) {
        if (-not $root -or -not (Test-Path $root)) {
            continue
        }
        $found = Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue |
            Sort-Object { $_.Name } -Descending |
            ForEach-Object { Join-Path $_.FullName "bin\pg_ctl.exe" } |
            Where-Object { Test-Path $_ } |
            Select-Object -First 1
        if ($found) {
            return $found
        }
    }
    return $null
}

function Find-SheetflowPostgresData {
    param([string]$CtlPath)
    if (-not $CtlPath) {
        return $null
    }
    $versionDir = Split-Path -Parent (Split-Path -Parent $CtlPath)
    $data = Join-Path $versionDir "data"
    if (Test-Path $data) {
        return $data
    }
    return $null
}

function Find-SheetflowRedisServer {
    $command = Get-Command redis-server -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }
    $candidates = @(
        "D:\Redis\redis-server.exe",
        "C:\Redis\redis-server.exe",
        (Join-Path $env:ProgramFiles "Redis\redis-server.exe"),
        (Join-Path $env:LOCALAPPDATA "Redis\redis-server.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) {
            return $candidate
        }
    }
    return $null
}

function Find-SheetflowRedisConf {
    param([string]$ServerPath)
    if (-not $ServerPath) {
        return $null
    }
    $dir = Split-Path -Parent $ServerPath
    $candidates = @(
        (Join-Path $dir "redis.windows-service.conf"),
        (Join-Path $dir "redis.windows.conf"),
        (Join-Path $dir "redis.conf")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    return $null
}

function Get-SheetflowPython {
    param([Parameter(Mandatory = $true)][string]$Root)
    $venvPython = Join-Path $Root "backend\.venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        return $venvPython
    }
    return $null
}

function Ensure-SheetflowNpmDir {
    $npmDir = Join-Path $env:APPDATA "npm"
    if (-not (Test-Path $npmDir)) {
        New-Item -ItemType Directory -Path $npmDir -Force | Out-Null
    }
}
