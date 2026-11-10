#!/usr/bin/env sh
# Run the backend and the Vite dev server in one terminal.
# The Vite dev server proxies /api to 127.0.0.1:$ORIGINTHEATER_PORT (default 8765).
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
port=${ORIGINTHEATER_PORT:-8765}

case $port in
    '' | *[!0-9]*)
        echo "ORIGINTHEATER_PORT must be a number, got '$port'" >&2
        exit 1
        ;;
esac

for tool in uv npm; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "$tool was not found on PATH" >&2
        exit 1
    fi
done
if [ ! -d "$root/web/node_modules" ]; then
    echo "web dependencies are missing; run: npm ci --prefix web" >&2
    exit 1
fi

echo "backend  http://127.0.0.1:$port"
echo "frontend http://localhost:5173"

cd "$root"

uv run uvicorn server.main:create --factory --host 127.0.0.1 --port "$port" --reload &
backend_pid=$!
npm run dev --prefix web &
frontend_pid=$!

cleanup() {
    trap - INT TERM EXIT
    for pid in "$backend_pid" "$frontend_pid"; do
        if command -v pkill >/dev/null 2>&1; then
            pkill -TERM -P "$pid" 2>/dev/null || true
        fi
        kill -TERM "$pid" 2>/dev/null || true
    done
}
trap cleanup INT TERM EXIT

while kill -0 "$backend_pid" 2>/dev/null && kill -0 "$frontend_pid" 2>/dev/null; do
    sleep 1
done

status=0
if ! kill -0 "$backend_pid" 2>/dev/null; then
    wait "$backend_pid" || status=$?
else
    wait "$frontend_pid" || status=$?
fi

cleanup
exit "$status"
