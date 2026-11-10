# Regenerate web/src/api/schema.d.ts from the FastAPI OpenAPI schema.
# openapi-typescript is run through npx because its peer range predates
# the TypeScript version used by the Vite template.
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot

Push-Location $root
try {
    uv run python scripts/export_openapi.py
    if ($LASTEXITCODE -ne 0) {
        throw "export_openapi.py failed with exit code $LASTEXITCODE"
    }
    Push-Location web
    try {
        npx --yes openapi-typescript@7.13.0 openapi.json -o src/api/schema.d.ts
        if ($LASTEXITCODE -ne 0) {
            throw "openapi-typescript failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    Pop-Location
}
