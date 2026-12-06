"""Orkestrasi ETL batch: Extract -> Raw storage -> Transform.

    python etl/run_pipeline.py                 # semua tahap
    python etl/run_pipeline.py --skip-harga    # lewati scraping PIHPS (pakai CSV yang sudah ada)
    python etl/run_pipeline.py --only transform
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
STEPS = [
    ("harga", "extract_harga.py"),
    ("kalender", "extract_kalender.py"),
    ("geo", "extract_geo.py"),
    ("load", "load_raw.py"),
    ("transform", "transform.py"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=[s for s, _ in STEPS])
    ap.add_argument("--skip-harga", action="store_true")
    args = ap.parse_args()
    for name, script in STEPS:
        if args.only and name != args.only:
            continue
        if args.skip_harga and name == "harga":
            continue
        print(f"\n=== {name.upper()} ({script}) ===")
        subprocess.run([sys.executable, str(HERE / script)], check=True)


if __name__ == "__main__":
    main()
