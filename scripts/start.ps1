<#
.SYNOPSIS
一键启动：支持预构建发行包（免 Node.js）与源码模式；缺少 uv 时可交互式安装。

.DESCRIPTION
已启动时直接打开浏览器；否则确保 uv 可用后按目录形态分流：
- 预构建发行包（无 web\src）：跳过 npm，执行 `uv sync --frozen --no-dev`，并托管应用内暂存更新的替换、提交与失败回滚；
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
$PSNativeCommandUseErrorActionPreference = $false

$root = Split-Path -Parent $PSScriptRoot
$port = if ($env:ORIGINTHEATER_PORT) { $env:ORIGINTHEATER_PORT } else { "8765" }
if ($port -notmatch '^\d+$' -or [int]$port -lt 1 -or [int]$port -gt 65535) {
    throw "ORIGINTHEATER_PORT 必须是 1-65535 的整数，当前为 '$port'"
}
$baseUrl = "http://127.0.0.1:$port"
$healthUrl = "$baseUrl/api/health"
$updateExitCode = 75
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

function Invoke-Updater {
    param([string[]]$ScriptArgs)
    $applier = Join-Path $root ".update\apply.py"
    if (-not (Test-Path $applier)) {
        $applier = Join-Path $root "scripts\apply_update.py"
    }
    if (-not (Test-Path $applier)) {
        return 1
    }
    # Prefer uv's managed/system Python outside .venv so rollback never depends on a broken or locked .venv.
    $pyBin = $null
    try {
        $found = & uv python find --no-project --system --no-python-downloads ">=3.11" 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) {
            $candidate = ($found | Select-Object -First 1).Trim()
            if ($candidate -and (Test-Path $candidate)) {
                $pyBin = $candidate
            }
        }
    }
    catch {
        $pyBin = $null
    }

    if ($pyBin) {
        & $pyBin $applier @ScriptArgs | Out-Host
    }
    elseif (Test-Path (Join-Path $root ".venv\Scripts\python.exe")) {
        & (Join-Path $root ".venv\Scripts\python.exe") $applier @ScriptArgs | Out-Host
    }
    else {
        & uv run --no-project --python ">=3.11" python $applier @ScriptArgs | Out-Host
    }
    return [int]$LASTEXITCODE
}

function Stop-ServerProcess {
    param($Process)
    if ($Process -and -not $Process.HasExited) {
        & taskkill.exe /T /F /PID $Process.Id | Out-Null
        try {
            $Process.WaitForExit(5000) | Out-Null
        }
        catch {
        }
    }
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
$openBrowserNow = -not $NoBrowser
$previousCwd = [System.IO.Directory]::GetCurrentDirectory()

Push-Location $root
[System.IO.Directory]::SetCurrentDirectory($root)
try {
    while ($true) {
        $hasFrontendSource = (Test-Path (Join-Path $root "web\src")) -and (Test-Path (Join-Path $root "web\package.json"))

        $canSelfUpdate = (-not $hasFrontendSource) -and (-not (Test-Path (Join-Path $root ".git")))
        $distIndex = Join-Path $root "web\dist\index.html"
        $applyingUpdate = $false

        if ($canSelfUpdate -and (Test-Path (Join-Path $root ".update\pending.json"))) {
            if ((Invoke-Updater @("--has-pending", "--root", $root)) -eq 0) {
                Write-Host "检测到已就绪的更新，正在应用…"
                if ((Invoke-Updater @("--apply", "--root", $root)) -eq 0) {
                    $applyingUpdate = $true
                }
                else {
                    Write-Warning "应用更新失败，将继续启动当前版本。"
                }
            }
        }

        if (-not $hasFrontendSource) {
            if (-not (Test-Path $distIndex)) {
                throw "缺少预构建前端产物 web\dist\index.html，请重新下载完整发行包。"
            }
            Write-Host "同步 Python 运行环境（预构建发行包模式）…"
            uv sync --frozen --no-dev
            if ($LASTEXITCODE -ne 0) {
                if ($applyingUpdate) {
                    Write-Warning "新版本依赖同步失败，正在自动回滚到上一版本…"
                    $rbCode = Invoke-Updater @("--rollback", "--root", $root, "--reason", "依赖同步（uv sync）失败")
                    if ($rbCode -ne 0) {
                        throw "自动回滚失败（退出码 $rbCode），请检查安装目录并重新解压发行包（data/ 不受影响）。"
                    }
                    $applyingUpdate = $false
                    uv sync --frozen --no-dev
                    if ($LASTEXITCODE -ne 0) {
                        throw "回滚后 uv sync 仍失败，退出码 $LASTEXITCODE"
                    }
                }
                else {
                    throw "uv sync 失败，退出码 $LASTEXITCODE"
                }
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
        $startInfo.EnvironmentVariables["ORIGINTHEATER_SUPERVISED"] = "1"
        $server = [System.Diagnostics.Process]::Start($startInfo)

        $ready = $false
        $bootFailedReason = $null
        $deadline = (Get-Date).AddSeconds(30)
        while (-not $ready) {
            if (Test-Server) {
                $ready = $true
                break
            }
            if ($server.HasExited) {
                $server.WaitForExit()
                $bootFailedReason = "服务在就绪前退出，退出码 $($server.ExitCode)"
                break
            }
            if ((Get-Date) -gt $deadline) {
                $bootFailedReason = "服务在 30 秒内未就绪"
                break
            }
            Start-Sleep -Milliseconds 300
        }

        if (-not $ready) {
            Stop-ServerProcess $server
            $server = $null
            if ($applyingUpdate) {
                Write-Warning "新版本启动或健康检查失败，正在自动回滚到上一版本…"
                Start-Sleep -Milliseconds 300
                $rbCode = Invoke-Updater @("--rollback", "--root", $root, "--reason", "新版本启动或健康检查失败")
                if ($rbCode -ne 0) {
                    throw "自动回滚失败（退出码 $rbCode），请检查安装目录并重新解压发行包（data/ 不受影响）。"
                }
                $applyingUpdate = $false
                continue
            }
            throw $bootFailedReason
        }

        if ($applyingUpdate) {
            $commitCode = Invoke-Updater @("--commit", "--root", $root)
            if ($commitCode -eq 0) {
                Write-Host "更新已成功应用。"
            }
            else {
                Write-Warning "更新提交清理失败（退出码 $commitCode），服务将继续以新版本运行。"
            }
            $applyingUpdate = $false
        }

        if ($openBrowserNow) {
            Start-Process $baseUrl
            $openBrowserNow = $false
        }

        $server.WaitForExit()
        $exitCode = $server.ExitCode
        $server = $null

        if ($exitCode -eq $updateExitCode -and $canSelfUpdate) {
            Write-Host "服务已退出，正在应用待安装更新并重启…"
            Start-Sleep -Milliseconds 300
            continue
        }
        break
    }
}
finally {
    Stop-ServerProcess $server
    Pop-Location
    if (Test-Path $previousCwd) {
        [System.IO.Directory]::SetCurrentDirectory($previousCwd)
    }
}

exit $exitCode
