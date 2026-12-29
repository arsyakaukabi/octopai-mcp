"""Check API access: login, one asset query, one lineage query. Prints structure, not metadata."""

import json
import sys

from octopai_tools.client import OctopaiClient, OctopaiError
from octopai_tools.config import PROJECT_ROOT, ConfigError, load_credentials


def shape(value: object, depth: int = 0) -> object:
    """Field names and types only."""
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in value.items()} if depth < 4 else "object"
    if isinstance(value, list):
        return [f"{len(value)} items", shape(value[0], depth + 1)] if value else ["0 items"]
    return type(value).__name__


def save(name: str, value: object) -> None:
    folder = PROJECT_ROOT / "captures"  # gitignored: holds real metadata
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    try:
        with OctopaiClient(load_credentials()) as client:
            client.login()
            print("LOGIN OK", json.dumps(client.login_info, indent=2))

            assets = client.request("POST", "/api/v2.0/assets/query", {"assetType": 1, "limit": 5})
            save("check_assets.json", assets)
            print("ASSETS OK", json.dumps(shape(assets), indent=2))

            items = assets.get("items") if isinstance(assets, dict) else None
            if not items:
                print("LINEAGE SKIPPED: the asset query returned no items")
                return 1
            lineage = client.request(
                "POST",
                "/api/v2.0/lineage",
                {"assetKey": items[0]["_key"], "assetType": 1, "depth": 1, "limit": 20},
            )
            save("check_lineage.json", lineage)
            print("LINEAGE OK", json.dumps(shape(lineage), indent=2))
    except (ConfigError, OctopaiError) as exc:
        print(f"FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
