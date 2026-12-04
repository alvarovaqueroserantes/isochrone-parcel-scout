$ErrorActionPreference = 'Stop'
$projectDir = (Resolve-Path -LiteralPath (Split-Path -Parent $MyInvocation.MyCommand.Path)).Path
$port = if ($env:AIRPORT_PARCEL_PORT) { [int]$env:AIRPORT_PARCEL_PORT } else { 8768 }
$serverPath = Join-Path $projectDir 'server.py'
$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -eq '127.0.0.1' } | Select-Object -First 1
if (-not $listener) { Write-Host "No server is listening on 127.0.0.1:$port."; exit 0 }
$process = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.OwningProcess)"
if ($process.CommandLine.Contains($serverPath)) {
    Stop-Process -Id $process.ProcessId
    Write-Host 'Airport Parcel Scout stopped.'
} else {
    throw "Port $port is being used by another process; it was not stopped."
}
