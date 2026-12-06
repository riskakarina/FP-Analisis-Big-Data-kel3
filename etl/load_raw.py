"""LOAD - Raw data storage (PostgreSQL, schema `raw`).

Data mentah dimuat APA ADANYA (semua kolom bertipe teks) ke tabel raw.*,
ditambah metadata _ingested_at dan _source_file. Tidak ada pembersihan di sini;
semua pembersihan dilakukan di transform.py. Tiap batch = full refresh (idempotent).
"""
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
from db import get_engine  # noqa: E402

KAL_COLS = {"Date": "date", "Weekday": "weekday", "Holiday (EN)": "holiday_en",
            "Hari Libur (ID)": "hari_libur_id", "Category": "category", "Status": "status"}


def to_pg(df, name, engine):
    df.to_sql(name, engine, schema="raw", if_exists="replace", index=False,
              method="multi", chunksize=5000)


def load_harga(engine, ts):
    df = pd.read_csv(config.HARGA_CSV, encoding="utf-8-sig", dtype=str)
    df["_source_file"] = config.HARGA_CSV.name
    df["_ingested_at"] = ts
    to_pg(df, "raw_harga_pangan", engine)
    with engine.begin() as con:
        con.execute(text("CREATE INDEX IF NOT EXISTS ix_raw_harga ON raw.raw_harga_pangan (tanggal, komoditas_id)"))
    return len(df)


def load_kalender(engine, ts):
    frames = []
    for f in sorted(config.KALENDER_DIR.glob("indonesia-holidays-*.csv")):
        d = pd.read_csv(f, dtype=str).rename(columns=KAL_COLS)  # rename hanya agar SQL-friendly
        d["_source_file"], d["_ingested_at"] = f.name, ts
        frames.append(d)
    if not frames:
        raise FileNotFoundError("Belum ada CSV kalender. Jalankan etl/extract_kalender.py dulu.")
    df = pd.concat(frames, ignore_index=True)
    to_pg(df, "raw_hari_besar", engine)
    return len(df)


def load_geo(engine, ts):
    g = json.loads(config.GEO_FILE.read_text(encoding="utf-8"))
    rows = [{
        "geo_id": str(f["properties"].get("id")),
        "kode_prov": str(f["properties"].get("KODE_PROV")),
        "provinsi": f["properties"].get("PROVINSI"),
        "geometry_json": json.dumps(f["geometry"], separators=(",", ":")),
        "_source_file": config.GEO_FILE.name,
        "_ingested_at": ts,
    } for f in g["features"]]
    to_pg(pd.DataFrame(rows), "raw_geo_provinsi", engine)
    return len(rows)


def main():
    engine = get_engine()
    ts = datetime.now().isoformat(timespec="seconds")
    print("raw.raw_harga_pangan :", load_harga(engine, ts), "baris")
    print("raw.raw_hari_besar   :", load_kalender(engine, ts), "baris")
    print("raw.raw_geo_provinsi :", load_geo(engine, ts), "baris")
    print(f"Raw storage -> PostgreSQL {config.PG['host']}:{config.PG['port']}/{config.PG['db']} (schema raw)")


if __name__ == "__main__":
    main()
