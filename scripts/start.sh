#!/usr/bin/env sh
# 一键启动：检查依赖、必要时安装并构建前端，然后启动单进程并打开浏览器。
# 选项：--no-browser 不打开浏览器；--rebuild 强制重建前端。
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

if server_ready; then
    echo "OriginTheater 已在运行：$base_url"
    [ "$no_browser" -eq 1 ] || open_browser
    exit 0
fi

for tool in uv npm curl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "$tool 不在 PATH 中" >&2
        exit 1
    fi
done

cd "$root"

echo "同步 Python 环境…"
uv sync

if [ ! -f web/node_modules/.package-lock.json ]; then
    echo "安装前端依赖…"
    npm ci --prefix web
fi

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
    echo "构建前端…"
    npm run build --prefix web
fi

echo "启动 OriginTheater：$base_url（Ctrl+C 停止）"
uv run origintheater &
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
