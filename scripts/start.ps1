<#
.SYNOPSIS
一键启动：支持预构建发行包（免 Node.js）与源码模式；缺少 uv 时可交互式安装。

.DESCRIPTION
已启动时直接打开浏览器；否则确保 uv 可用后按目录形态分流：
- 预构建发行包（无 web\src）：跳过 npm，执行 `uv sync --frozen --no-dev`；
- 源码模式（含 web\src）：执行 `uv sync`，仅在需要构建/重建前端时检查 npm 并构建。
随后使用 `uv run --no-sync origintheater` 启动并等待 /api/health 就绪。

.PARAMETER NoBrowser
启动后不打开浏览器。

.PARAMETER Rebuild
仅源码模式可用：无论产物是否过期都重新构建前端。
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

function Write-UvManualHelp {
    Write-Host "请手动安装 uv 后重试："
    Write-Host '  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    Write-Host "文档：https://docs.astral.sh/uv/getting-started/installation/"
}

function Ensure-Uv {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        return
    }
    $candidates = @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:USERPROFILE ".cargo\bin\uv.exe"),
        (Join-Path $env:LOCALAPPDATA "uv\uv.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) {
            $env:PATH = "$(Split-Path -Parent $candidate);$env:PATH"
            return
        }
    }

    $interactive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
    if ($interactive) {
        Write-Host "未检测到 uv。OriginTheater 需要 uv 来自动管理 Python 环境（无需手动安装 Python）。"
        $answer = (Read-Host "是否现在自动安装 uv？[Y/n]").Trim()
        if ([string]::IsNullOrWhiteSpace($answer) -or $answer -match '^(y|yes)$') {
            $installCmd = "[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression"
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command $installCmd
            if ($LASTEXITCODE -ne 0) {
                throw "uv 自动安装失败，退出码 $LASTEXITCODE"
            }
            $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
            $extra = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:LOCALAPPDATA\uv"
            $env:PATH = "$extra;$userPath;$env:PATH"
            if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
                throw "uv 已安装但尚未进入当前终端 PATH，请重新打开终端或重新双击 start.bat。"
            }
            return
        }
        Write-UvManualHelp
        exit 1
    }

    Write-UvManualHelp
    throw "未检测到 uv（当前为非交互环境，无法自动询问安装）。"
}

$hasFrontendSource = (Test-Path (Join-Path $root "web\src")) -and (Test-Path (Join-Path $root "web\package.json"))

if (-not $hasFrontendSource -and $Rebuild) {
    [Console]::Error.WriteLine("当前为预构建发行包，不含前端源码，不支持 -Rebuild。")
    exit 2
}

if (Test-Server) {
    if ($Rebuild) {
        [Console]::Error.WriteLine("OriginTheater 已在运行：$baseUrl；-Rebuild 需要先停止服务。")
        exit 1
    }
    Write-Host "OriginTheater 已在运行：$baseUrl"
    if (-not $NoBrowser) {
        Start-Process $baseUrl
    }
    exit 0
}

Ensure-Uv

$exitCode = 0
$server = $null
Push-Location $root
try {
    $distIndex = Join-Path $root "web\dist\index.html"

    if (-not $hasFrontendSource) {
        if (-not (Test-Path $distIndex)) {
            throw "缺少预构建前端产物 web\dist\index.html，请重新下载完整发行包。"
        }
        Write-Host "同步 Python 运行环境（预构建发行包模式）…"
        uv sync --frozen --no-dev
        if ($LASTEXITCODE -ne 0) {
            throw "uv sync 失败，退出码 $LASTEXITCODE"
        }
    }
    else {
        Write-Host "同步 Python 环境…"
        uv sync
        if ($LASTEXITCODE -ne 0) {
            throw "uv sync 失败，退出码 $LASTEXITCODE"
        }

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
            if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
                throw "需要构建前端但未检测到 npm，请安装 Node.js 20.19+ / 22.12+，或改用 GitHub Releases 预构建发行包。"
            }
            $nodeMarker = Join-Path $root "web\node_modules\.package-lock.json"
            if (-not (Test-Path $nodeMarker)) {
                Write-Host "安装前端依赖…"
                npm ci --prefix web
                if ($LASTEXITCODE -ne 0) {
                    throw "npm ci 失败，退出码 $LASTEXITCODE"
                }
            }
            Write-Host "构建前端…"
            npm run build --prefix web
            if ($LASTEXITCODE -ne 0) {
                throw "npm run build 失败，退出码 $LASTEXITCODE"
            }
        }
    }

    Write-Host "启动 OriginTheater：$baseUrl（Ctrl+C 停止）"
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = (Get-Command uv).Source
    $startInfo.Arguments = "run --no-sync origintheater"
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
