#!/usr/bin/env pwsh
# Run the backend and the Vite dev server in one console.
# The Vite dev server proxies /api to 127.0.0.1:$ORIGINTHEATER_PORT (default 8765).

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$port = if ($env:ORIGINTHEATER_PORT) { $env:ORIGINTHEATER_PORT } else { "8765" }

if ($port -notmatch '^\d+$') {
    throw "ORIGINTHEATER_PORT must be a number, got '$port'"
}
foreach ($tool in @("uv", "npm.cmd")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool was not found on PATH"
    }
}
if (-not (Test-Path (Join-Path $root "web\node_modules"))) {
    throw "web dependencies are missing; run: npm ci --prefix web"
}

Write-Host "backend  http://127.0.0.1:$port"
Write-Host "frontend http://localhost:5173"

$backend = $null
$frontend = $null
$exitCode = 0

Push-Location $root
try {
    $backendInfo = New-Object System.Diagnostics.ProcessStartInfo
    $backendInfo.FileName = (Get-Command uv).Source
    $backendInfo.Arguments = "run uvicorn server.main:create --factory --host 127.0.0.1 --port $port --reload"
    $backendInfo.UseShellExecute = $false
    $backendInfo.WorkingDirectory = $root

    $frontendInfo = New-Object System.Diagnostics.ProcessStartInfo
    $frontendInfo.FileName = "cmd.exe"
    $frontendInfo.Arguments = "/c npm run dev --prefix web"
    $frontendInfo.UseShellExecute = $false
    $frontendInfo.WorkingDirectory = $root

    $backend = [System.Diagnostics.Process]::Start($backendInfo)
    $frontend = [System.Diagnostics.Process]::Start($frontendInfo)
    try {
        while (-not $backend.HasExited -and -not $frontend.HasExited) {
            Start-Sleep -Milliseconds 500
        }
        $failed = if ($backend.HasExited) { $backend } else { $frontend }
        $failed.WaitForExit()
        $exitCode = $failed.ExitCode
    }
    finally {
        foreach ($process in @($backend, $frontend)) {
            if ($process -and -not $process.HasExited) {
                & taskkill.exe /T /F /PID $process.Id | Out-Null
                if (-not $process.HasExited) {
                    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
}
finally {
    Pop-Location
}

exit $exitCode
