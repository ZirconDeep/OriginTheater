"""Export the FastAPI OpenAPI schema for frontend type generation.

Uses a throwaway data layout so exporting never touches the real runtime
data directory.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from server.app import create_app
from server.runtime.dirs import DataLayout

OUTPUT = Path(__file__).resolve().parents[1] / "web" / "openapi.json"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="origintheater-openapi-") as tmp:
        root = Path(tmp)
        app = create_app(
            layout=DataLayout(root=root),
            web_dist=root / "dist",
            mount_web=False,
        )
        schema = app.openapi()
    OUTPUT.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
