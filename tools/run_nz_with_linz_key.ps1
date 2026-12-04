$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$secureKey = $null
$keyPtr = [IntPtr]::Zero
$extractExitCode = 1

Push-Location $projectRoot
try {
    $secureKey = Read-Host 'LINZ API key for Auckland and Christchurch (hidden input)' -AsSecureString
    $keyPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    $env:LINZ_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPtr)

    python tools\extract_parcel_pilot.py `
        --airport AKL --airport CHC `
        --minutes 15 30 45 60 `
        --tolerance-m 10 `
        --base-url http://127.0.0.1:8767 `
        --direct
    $extractExitCode = $LASTEXITCODE
}
finally {
    Remove-Item Env:LINZ_API_KEY -ErrorAction SilentlyContinue
    if ($keyPtr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPtr)
    }
    if ($null -ne $secureKey) {
        $secureKey.Dispose()
    }
    Pop-Location
}

if ($extractExitCode -eq 0) {
    Write-Host 'New Zealand extraction finished. The key has been removed from this process environment.'
} else {
    Write-Host "New Zealand extraction exited with code $extractExitCode. The key has been removed from this process environment."
}
