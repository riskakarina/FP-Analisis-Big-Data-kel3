"""EXTRACT 1/3 - Harga pangan harian PIHPS (Bank Indonesia).

Memakai pihps_scraper.py milik tim apa adanya. Script ini hanya:
  1. mencari ID kategori (cat_N) dari NAMA komoditas (supaya tidak salah tebak ID),
  2. memanggil scraper untuk 5 komoditas x periode 2023-01-01 s/d hari ini.

Contoh:
    python etl/extract_harga.py --dry-run          # cek pemetaan nama -> ID saja
    python etl/extract_harga.py                     # scraping penuh
    python etl/extract_harga.py --chunk month       # kalau per-tahun gagal / timeout
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
import pihps_scraper as ps  # noqa: E402


def resolve_ids(targets):
    config.HARGA_CACHE.mkdir(parents=True, exist_ok=True)
    session = ps.make_session()
    items = ps.load_commodities(session, config.HARGA_CACHE, set(), with_cats=True)
    cats = {k: v[0] for k, v in items.items() if k.startswith("cat_")}
    if not cats:
        sys.exit(
            "Daftar kategori tidak terbaca dari server PIHPS.\n"
            f"Cek {config.HARGA_CACHE / 'commodities_tree.json'} lalu isi ID manual "
            "lewat --comcat-id (mis. cat_1,cat_4)."
        )
    mapping = {}
    for t in targets:
        hit = [k for k, n in cats.items() if n.strip().lower() == t.lower()]
        if not hit:  # fallback: cocok sebagian
            hit = [k for k, n in cats.items() if t.lower() in n.lower()]
        if not hit:
            sys.exit(f"Komoditas '{t}' tidak ditemukan. Kategori tersedia: {cats}")
        mapping[t] = hit[0]
    return mapping


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=config.START_DATE)
    ap.add_argument("--end", default=config.END_DATE)
    ap.add_argument("--chunk", choices=["year", "month"], default="year")
    ap.add_argument("--sleep", default="3")
    ap.add_argument("--comcat-id", default="", help="override manual, mis. cat_1,cat_4")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.comcat_id:
        ids = [x.strip() for x in args.comcat_id.split(",") if x.strip()]
    else:
        mapping = resolve_ids(config.KOMODITAS_TARGET)
        print("Pemetaan komoditas -> ID PIHPS:")
        for nama, cid in mapping.items():
            print(f"  {nama:<14} -> {cid}")
        ids = list(mapping.values())

    if args.dry_run:
        print("Dry-run selesai. Kalau pemetaan sudah benar, jalankan tanpa --dry-run.")
        return

    config.HARGA_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, str(Path(__file__).parent / "pihps_scraper.py"),
        "--kategori", "--comcat-id", ",".join(ids),
        "--start", args.start, "--end", args.end, "--chunk", args.chunk,
        "--sleep", args.sleep,
        "--out", str(config.HARGA_CSV), "--outdir", str(config.HARGA_CACHE),
    ]
    print("Menjalankan:", " ".join(cmd))
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
