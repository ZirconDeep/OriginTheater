<#
.SYNOPSIS
一键启动：检查依赖、必要时安装并构建前端，然后启动单进程并打开浏览器。

.DESCRIPTION
已启动时直接打开浏览器；否则依次执行 uv sync、缺失时 npm ci、前端产物过期时重建，
随后启动 `uv run origintheater` 并等待 /api/health 就绪。

.PARAMETER NoBrowser
启动后不打开浏览器。

.PARAMETER Rebuild
无论产物是否过期都重新构建前端。
#>
param(
    [switch]$NoBrowser,
    [switch]$Rebuild
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$port = if ($env:ORIGINTHEATER_PORT) { $env:ORIGINTHEATER_PORT } else { "8765" }
if ($port -notmatch '^\d+$' -or [int]$port -lt 1 -or [int]$port -gt 65535) {
    throw "ORIGINTHEATER_PORT 必须是 1-65535 的整数，当前为 '$port'"
}
$baseUrl = "http://127.0.0.1:$port"
$healthUrl = "$baseUrl/api/health"
$buildInputs = @(
    "web\src",
    "web\public",
    "web\index.html",
    "web\vite.config.ts",
    "web\package.json",
    "web\package-lock.json",
    "web\tsconfig.json",
    "web\tsconfig.app.json",
    "web\tsconfig.node.json"
)

function Test-Server {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $healthUrl
        if ($response.StatusCode -ne 200) {
            return $false
        }
        return ($response.Content | ConvertFrom-Json).status -eq "ok"
    }
    catch {
        return $false
    }
}

if (Test-Server) {
    Write-Host "OriginTheater 已在运行：$baseUrl"
    if (-not $NoBrowser) {
        Start-Process $baseUrl
    }
    exit 0
}

foreach ($tool in @("uv", "npm.cmd")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool 不在 PATH 中"
    }
}

$exitCode = 0
$server = $null
Push-Location $root
try {
    Write-Host "同步 Python 环境…"
    uv sync
    if ($LASTEXITCODE -ne 0) {
        throw "uv sync 失败，退出码 $LASTEXITCODE"
    }

    $nodeMarker = Join-Path $root "web\node_modules\.package-lock.json"
    if (-not (Test-Path $nodeMarker)) {
        Write-Host "安装前端依赖…"
        npm ci --prefix web
        if ($LASTEXITCODE -ne 0) {
            throw "npm ci 失败，退出码 $LASTEXITCODE"
        }
    }

    $distIndex = Join-Path $root "web\dist\index.html"
    $needsBuild = $Rebuild -or -not (Test-Path $distIndex)
    if (-not $needsBuild) {
        $distTime = (Get-Item $distIndex).LastWriteTimeUtc
        foreach ($input in $buildInputs) {
            $item = Get-Item (Join-Path $root $input) -ErrorAction SilentlyContinue
            if (-not $item) {
                continue
            }
            if ($item -is [System.IO.DirectoryInfo]) {
                $newest = Get-ChildItem -Recurse -File $item |
                    Measure-Object -Property LastWriteTimeUtc -Maximum
                if ($newest.Maximum -gt $distTime) {
                    $needsBuild = $true
                    break
                }
            }
            elseif ($item.LastWriteTimeUtc -gt $distTime) {
                $needsBuild = $true
                break
            }
        }
    }
    if ($needsBuild) {
        Write-Host "构建前端…"
        npm run build --prefix web
        if ($LASTEXITCODE -ne 0) {
            throw "npm run build 失败，退出码 $LASTEXITCODE"
        }
    }

    Write-Host "启动 OriginTheater：$baseUrl（Ctrl+C 停止）"
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = (Get-Command uv).Source
    $startInfo.Arguments = "run origintheater"
    $startInfo.UseShellExecute = $false
    $startInfo.WorkingDirectory = $root
    $server = [System.Diagnostics.Process]::Start($startInfo)

    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Test-Server)) {
        if ($server.HasExited) {
            $server.WaitForExit()
            throw "服务在就绪前退出，退出码 $($server.ExitCode)"
        }
        if ((Get-Date) -gt $deadline) {
            throw "服务在 30 秒内未就绪"
        }
        Start-Sleep -Milliseconds 300
    }

    if (-not $NoBrowser) {
        Start-Process $baseUrl
    }

    $server.WaitForExit()
    $exitCode = $server.ExitCode
}
finally {
    if ($server -and -not $server.HasExited) {
        & taskkill.exe /T /F /PID $server.Id | Out-Null
    }
    Pop-Location
}

exit $exitCode
