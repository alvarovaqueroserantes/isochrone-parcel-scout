$ErrorActionPreference = 'Stop'
$projectDir = (Resolve-Path -LiteralPath (Split-Path -Parent $MyInvocation.MyCommand.Path)).Path
Set-Location -LiteralPath $projectDir
$port = if ($env:AIRPORT_PARCEL_PORT) { [int]$env:AIRPORT_PARCEL_PORT } else { 8768 }
$url = "http://127.0.0.1:$port"
$serverPath = Join-Path $projectDir 'server.py'
$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -eq '127.0.0.1' } | Select-Object -First 1
$healthy = $false
if ($listener) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.OwningProcess)"
    if (-not $process.CommandLine.Contains($serverPath)) {
        throw "Port $port is already in use by another process. Set AIRPORT_PARCEL_PORT to a free port."
    }
    try {
        $health = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 2
        $healthy = $health.ok -eq $true
    } catch { }
    if (-not $healthy) { throw "The Airport Parcel Scout server on port $port is not responding correctly." }
} else {
    $previousPort = $env:PORT
    try {
        $env:PORT = [string]$port
        Start-Process -FilePath 'python' -ArgumentList ('"{0}"' -f $serverPath) -WorkingDirectory $projectDir -WindowStyle Hidden | Out-Null
    } finally {
        if ($null -eq $previousPort) { Remove-Item Env:PORT -ErrorAction SilentlyContinue }
        else { $env:PORT = $previousPort }
    }
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Milliseconds 300
        try {
            $health = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 2
            if ($health.ok -eq $true) { $healthy = $true; break }
        } catch { }
    }
}
if (-not $healthy) { throw "Could not start the local server at $url." }
Start-Process $url
Write-Host "Airport Parcel Scout is open at $url"
Write-Host 'To stop the server, run stop.ps1.'
