"""Orkestrasi PEMODELAN: menjalankan modelling_01 ... modelling_05 berurutan (sesudah feature_engineering).

    python etl/run_modelling.py                          # semua tahap, baca PostgreSQL, tulis PostgreSQL + CSV
    python etl/run_modelling.py --dari-csv               # semua tahap, baca CSV, tulis CSV saja
    python etl/run_modelling.py --dari-csv --tanpa-db    # sama (--tanpa-db sudah tersirat oleh --dari-csv)
    python etl/run_modelling.py --only outlier alert     # hanya tahap tertentu (urutan tetap 01 -> 05)
    python etl/run_modelling.py --mulai-dari outlier     # dari tahap 04 sampai akhir
    python etl/run_modelling.py --lanjutkan-jika-gagal   # tahap yang tidak bergantung pada tahap gagal tetap dijalankan

Urutan dan ketergantungan
    01 forecasting   : features.*                                   -> forecast_*
    02 ranking       : features.*                                   -> ranking_*
    03 clustering    : features.*                                   -> cluster_*
    04 outlier       : features.*                                   -> outlier_*
    05 alert         : forecast_* (01) + outlier_* (04) + kalender  -> alert_*
  Tahap 01-04 saling bebas; 05 membutuhkan hasil 01 DAN 04 dari data yang sama. Karena itu urutan tetap 01 -> 05 dan,
  saat memakai --only atau --mulai-dari, hasil tahap yang dilewati harus masih ada dan berasal dari run yang sama
  (modelling_05 berhenti jika tanggal asal prakiraan berbeda dari tanggal status lonjakan).

Opsi khusus tiap tahap (mis. --k di clustering, --pengali di outlier, --komoditas di forecasting, --hari-beruntun di alert)
tidak diteruskan dari sini; jalankan script tahap itu langsung bila perlu.

Kode keluar: 0 jika semua tahap yang dijalankan berhasil, 1 jika ada yang gagal atau dilewati karena tahap prasyaratnya gagal.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent

# (nama pendek, file, ringkasan, prasyarat)
STEPS = [
    ("forecasting", "modelling_01_forecasting.py", "prakiraan harga 7-14 hari + evaluasi vs Naive", ()),
    ("ranking", "modelling_02_ranking.py", "peringkat wilayah dan komoditas", ()),
    ("clustering", "modelling_03_clustering.py", "klaster provinsi (hierarchical + K-Means)", ()),
    ("outlier", "modelling_04_outlier_iqr.py", "batas lonjakan IQR dan episode lonjakan", ()),
    ("alert", "modelling_05_alert_status.py", "status Normal / Waspada / Siaga", ("forecasting", "outlier")),
]
NAMA = [s[0] for s in STEPS]


def pilih_tahap(only, mulai_dari):
    if only:
        return [s for s in STEPS if s[0] in only]
    if mulai_dari:
        return STEPS[NAMA.index(mulai_dari):]
    return list(STEPS)


def format_durasi(detik: float) -> str:
    return f"{detik:.1f} dtk" if detik < 60 else f"{int(detik // 60)} mnt {int(detik % 60)} dtk"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--only", nargs="+", choices=NAMA, metavar="TAHAP", help=f"hanya tahap ini ({', '.join(NAMA)})")
    g.add_argument("--mulai-dari", choices=NAMA, metavar="TAHAP", help="jalankan dari tahap ini sampai akhir")
    ap.add_argument("--lanjutkan-jika-gagal", action="store_true",
                    help="jika satu tahap gagal, tahap lain yang tidak bergantung padanya tetap dijalankan (bawaan: berhenti)")
    a = ap.parse_args()

    bendera = [f for f, aktif in (("--dari-csv", a.dari_csv), ("--tanpa-db", a.tanpa_db)) if aktif]
    tahap = pilih_tahap(a.only, a.mulai_dari)
    dijalankan = {s[0] for s in tahap}
    for nama, _, _, prasyarat in tahap:
        lewat = [p for p in prasyarat if p not in dijalankan]
        if lewat:
            print(f"Catatan: tahap '{nama}' memakai hasil {', '.join(lewat)} yang TIDAK dijalankan sekarang; "
                  "pastikan hasilnya masih ada dan dari data yang sama.")

    hasil = {}          # nama -> (status, detik)
    gagal = set()
    mulai_total = time.time()
    for nama, script, ringkas, prasyarat in tahap:
        if any(p in gagal for p in prasyarat):
            hasil[nama] = ("DILEWATI", 0.0)
            gagal.add(nama)
            print(f"\n=== {nama.upper()} dilewati: prasyarat gagal ({', '.join(p for p in prasyarat if p in gagal)}) ===")
            continue
        print(f"\n=== {nama.upper()} ({script}) - {ringkas} ===", flush=True)
        t0 = time.time()
        proses = subprocess.run([sys.executable, str(HERE / script), *bendera])
        dur = time.time() - t0
        if proses.returncode == 0:
            hasil[nama] = ("OK", dur)
            continue
        hasil[nama] = (f"GAGAL (kode {proses.returncode})", dur)
        gagal.add(nama)
        if not a.lanjutkan_jika_gagal:
            print(f"\nBerhenti: tahap '{nama}' gagal. Perbaiki lalu jalankan ulang dengan --mulai-dari {nama}, "
                  "atau pakai --lanjutkan-jika-gagal.")
            break

    print("\n=== RINGKASAN PEMODELAN ===")
    for nama, _, _, _ in tahap:
        status, dur = hasil.get(nama, ("BELUM DIJALANKAN", 0.0))
        print(f"  {nama:<12} {status:<22} {format_durasi(dur) if dur else ''}")
    print(f"  total {format_durasi(time.time() - mulai_total)}")
    if any(not s.startswith("OK") for s, _ in hasil.values()) or len(hasil) < len(tahap):
        sys.exit(1)
    print("Pemodelan selesai.")


if __name__ == "__main__":
    main()
