#!/usr/bin/env sh
# Regenerate web/src/api/schema.d.ts from the FastAPI OpenAPI schema.
# openapi-typescript is run through npx because its peer range predates
# the TypeScript version used by the Vite template.
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

cd "$root"
uv run python scripts/export_openapi.py
cd web
npx --yes openapi-typescript@7.13.0 openapi.json -o src/api/schema.d.ts
