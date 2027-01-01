#!/usr/bin/env sh
# 一键启动：支持预构建发行包（免 Node.js）与源码模式；缺少 uv 时可交互式安装。
# 选项：--no-browser 不打开浏览器；--rebuild 仅源码模式可用，强制重建前端。
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
port=${ORIGINTHEATER_PORT:-8765}

case $port in
    '' | *[!0-9]*)
        echo "ORIGINTHEATER_PORT 必须是 1-65535 的整数，当前为 '$port'" >&2
        exit 1
        ;;
esac
if [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
    echo "ORIGINTHEATER_PORT 必须是 1-65535 的整数，当前为 '$port'" >&2
    exit 1
fi

base_url="http://127.0.0.1:$port"
health_url="$base_url/api/health"

no_browser=0
rebuild=0
for arg in "$@"; do
    case $arg in
        --no-browser) no_browser=1 ;;
        --rebuild) rebuild=1 ;;
        *)
            echo "未知选项：$arg" >&2
            exit 2
            ;;
    esac
done

server_ready() {
    curl -fsS --max-time 2 "$health_url" 2>/dev/null | grep -q '"status":"ok"'
}

open_browser() {
    if command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$base_url" >/dev/null 2>&1 || true
    elif command -v open >/dev/null 2>&1; then
        open "$base_url" >/dev/null 2>&1 || true
    else
        echo "未找到 xdg-open/open，请手动访问 $base_url"
    fi
}

print_uv_manual_help() {
    echo "请手动安装 uv 后重试：" >&2
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    echo "文档：https://docs.astral.sh/uv/getting-started/installation/" >&2
}

ensure_uv() {
    if command -v uv >/dev/null 2>&1; then
        return 0
    fi
    for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then
            PATH="$(dirname "$candidate"):$PATH"
            export PATH
            return 0
        fi
    done
    if [ -t 0 ]; then
        echo "未检测到 uv。OriginTheater 需要 uv 来自动管理 Python 环境（无需手动安装 Python）。"
        printf '是否现在自动安装 uv？[Y/n] '
        if ! read -r answer; then
            echo ""
            print_uv_manual_help
            exit 1
        fi
        case $answer in
            '' | [yY] | [yY][eE][sS])
                installer=$(curl -LsSf https://astral.sh/uv/install.sh)
                printf '%s\n' "$installer" | sh
                PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
                export PATH
                if ! command -v uv >/dev/null 2>&1; then
                    echo "uv 已安装但尚未进入当前终端 PATH，请重启终端后重试。" >&2
                    exit 1
                fi
                return 0
                ;;
            *)
                print_uv_manual_help
                exit 1
                ;;
        esac
    fi
    echo "未检测到 uv（当前为非交互终端，无法自动询问安装）。" >&2
    print_uv_manual_help
    exit 1
}

if ! command -v curl >/dev/null 2>&1; then
    echo "curl 不在 PATH 中" >&2
    exit 1
fi

has_frontend_source=0
if [ -d "$root/web/src" ] && [ -f "$root/web/package.json" ]; then
    has_frontend_source=1
fi

if [ "$has_frontend_source" -eq 0 ] && [ "$rebuild" -eq 1 ]; then
    echo "当前为预构建发行包，不含前端源码，不支持 --rebuild" >&2
    exit 2
fi

if server_ready; then
    if [ "$rebuild" -eq 1 ]; then
        echo "OriginTheater 已在运行：$base_url；--rebuild 需要先停止服务" >&2
        exit 1
    fi
    echo "OriginTheater 已在运行：$base_url"
    [ "$no_browser" -eq 1 ] || open_browser
    exit 0
fi

ensure_uv

cd "$root"

if [ "$has_frontend_source" -eq 0 ]; then
    if [ ! -f "$root/web/dist/index.html" ]; then
        echo "缺少预构建前端产物 web/dist/index.html，请重新下载完整发行包" >&2
        exit 1
    fi
    echo "同步 Python 运行环境（预构建发行包模式）…"
    uv sync --frozen --no-dev
else
    echo "同步 Python 环境…"
    uv sync

    needs_build=$rebuild
    if [ "$needs_build" -eq 0 ] && [ ! -f web/dist/index.html ]; then
        needs_build=1
    fi
    if [ "$needs_build" -eq 0 ]; then
        newest=$(find web/src web/public web/index.html web/vite.config.ts \
            web/package.json web/package-lock.json \
            web/tsconfig.json web/tsconfig.app.json web/tsconfig.node.json \
            -type f -newer web/dist/index.html -print -quit 2>/dev/null || true)
        if [ -n "$newest" ]; then
            needs_build=1
        fi
    fi
    if [ "$needs_build" -eq 1 ]; then
        if ! command -v npm >/dev/null 2>&1; then
            echo "需要构建前端但未检测到 npm，请安装 Node.js 20.19+ / 22.12+，或改用 GitHub Releases 预构建发行包" >&2
            exit 1
        fi
        if [ ! -f web/node_modules/.package-lock.json ]; then
            echo "安装前端依赖…"
            npm ci --prefix web
        fi
        echo "构建前端…"
        npm run build --prefix web
    fi
fi

echo "启动 OriginTheater：$base_url（Ctrl+C 停止）"
uv run --no-sync origintheater &
server_pid=$!

cleanup() {
    trap - INT TERM EXIT
    if command -v pkill >/dev/null 2>&1; then
        pkill -TERM -P "$server_pid" 2>/dev/null || true
    fi
    kill -TERM "$server_pid" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

waited=0
while ! server_ready; do
    if ! kill -0 "$server_pid" 2>/dev/null; then
        echo "服务在就绪前退出" >&2
        status=0
        wait "$server_pid" || status=$?
        cleanup
        exit "$status"
    fi
    if [ "$waited" -ge 30 ]; then
        echo "服务在 30 秒内未就绪" >&2
        cleanup
        exit 1
    fi
    sleep 1
    waited=$((waited + 1))
done

[ "$no_browser" -eq 1 ] || open_browser

status=0
wait "$server_pid" || status=$?
cleanup
exit "$status"
