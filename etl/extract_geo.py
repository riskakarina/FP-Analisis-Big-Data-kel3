"""EXTRACT 3/3 - Peta GeoJSON 38 provinsi Indonesia (GitHub denyherianto)."""
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402


def main():
    config.GEO_DIR.mkdir(parents=True, exist_ok=True)
    r = requests.get(config.GEO_URL, timeout=60)
    r.raise_for_status()
    config.GEO_FILE.write_bytes(r.content)
    print(f"ok {config.GEO_FILE.name} ({len(r.content)} bytes)")


if __name__ == "__main__":
    main()
