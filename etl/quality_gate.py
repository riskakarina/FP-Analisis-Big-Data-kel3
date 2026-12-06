"""QUALITY GATE - pemeriksaan otomatis hasil transform di PostgreSQL (schema clean).

Dijalankan sebagai tugas terakhir DAG Airflow. Exit code 1 (tugas gagal) jika ada pemeriksaan KRITIS yang gagal,
sehingga batch yang datanya rusak langsung terlihat di Airflow. Hasil disimpan ke data/processed/quality_gate_last_run.json.
"""
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
from db import get_engine  # noqa: E402

Q = {
    "jumlah_baris_mart": "SELECT COUNT(*) FROM clean.mart_harga_pangan",
    "duplikat_fact": """SELECT COUNT(*) FROM (SELECT 1 FROM clean.fact_harga_harian
                        GROUP BY tanggal, komoditas_id, provinsi HAVING COUNT(*) > 1) x""",
    "harga_kosong": "SELECT COUNT(*) FROM clean.fact_harga_harian WHERE harga IS NULL",
    "harga_nol_atau_negatif": "SELECT COUNT(*) FROM clean.fact_harga_harian WHERE harga <= 0",
    "kunci_kosong": """SELECT COUNT(*) FROM clean.fact_harga_harian
                       WHERE tanggal IS NULL OR komoditas_id IS NULL OR provinsi IS NULL""",
    "jumlah_komoditas": "SELECT COUNT(DISTINCT komoditas_id) FROM clean.fact_harga_harian",
    "tanggal_terakhir": "SELECT MAX(tanggal) FROM clean.fact_harga_harian",
}


def main():
    engine = get_engine()
    with engine.connect() as con:
        r = {k: con.execute(text(q)).scalar() for k, q in Q.items()}

    n_kom = len(config.KOMODITAS_TARGET)
    kritis = {
        "mart tidak kosong": r["jumlah_baris_mart"] > 0,
        "tidak ada duplikat (tanggal, komoditas, provinsi)": r["duplikat_fact"] == 0,
        "tidak ada harga kosong setelah imputasi": r["harga_kosong"] == 0,
        "tidak ada harga <= 0": r["harga_nol_atau_negatif"] == 0,
        "kolom kunci terisi": r["kunci_kosong"] == 0,
        f"jumlah komoditas = {n_kom}": r["jumlah_komoditas"] == n_kom,
    }
    terakhir = r["tanggal_terakhir"]
    usia = (date.today() - terakhir).days if terakhir else None
    peringatan = []
    if usia is not None and usia > 10 and date.today() <= date.fromisoformat(config.END_DATE) + timedelta(days=10):
        peringatan.append(f"data terakhir {terakhir} sudah {usia} hari lalu (BI belum update / scraping gagal?)")

    print("=== QUALITY GATE ===")
    for nama, ok in kritis.items():
        print(f"[{'OK ' if ok else 'GAGAL'}] {nama}")
    for p in peringatan:
        print(f"[PERINGATAN] {p}")
    print({k: str(v) for k, v in r.items()})

    out = {
        "waktu_run": datetime.now().isoformat(timespec="seconds"),
        "hasil": {k: str(v) for k, v in r.items()},
        "pemeriksaan_kritis": kritis,
        "peringatan": peringatan,
        "lolos": all(kritis.values()),
    }
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    (config.PROCESSED_DIR / "quality_gate_last_run.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if not out["lolos"]:
        sys.exit("Quality gate GAGAL: ada pemeriksaan kritis yang tidak terpenuhi.")
    print("Quality gate LOLOS.")


if __name__ == "__main__":
    main()
