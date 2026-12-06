"""EXTRACT 2/3 - Kalender hari libur nasional & cuti bersama (indonesiakalender.com)."""
import argparse
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="unduh ulang walau file sudah ada")
    args = ap.parse_args()

    config.KALENDER_DIR.mkdir(parents=True, exist_ok=True)
    for year in config.YEARS:
        dest = config.KALENDER_DIR / f"indonesia-holidays-{year}.csv"
        if dest.exists() and not args.force:
            print(f"skip {dest.name} (sudah ada)")
            continue
        r = requests.get(config.KALENDER_URL.format(year=year), timeout=60,
                         headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        dest.write_bytes(r.content)
        print(f"ok   {dest.name} ({len(r.content)} bytes)")


if __name__ == "__main__":
    main()
