"""Utilitas bersama untuk script pemodelan (modelling_01_forecasting ... modelling_05_alert_status).

Isi:
  * path dan konfigurasi (mengikuti etl/config.py, jadi tidak ada konfigurasi ganda)
  * pembacaan keluaran feature engineering (schema `features` di PostgreSQL atau CSV di data/processed/)
  * penulisan hasil pemodelan (schema `modelling` di PostgreSQL + CSV di data/processed/)
  * metrik evaluasi (MAE, RMSE, MAPE)

Konvensi yang diwarisi dari feature_engineering.py
  * Semua deret adalah HARI KERJA (Senin-Jumat). "5 hari" berarti 5 HARI KERJA.
  * `train_end` dibaca dari features.ambang_lonjakan, jadi pemodelan dan feature engineering selalu memakai
    pembagian latih/uji yang sama.
  * Kolom berawalan `label_` dan `dq_` memakai informasi masa depan: JANGAN dipakai sebagai fitur.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

CSV_DIR = config.PROCESSED_DIR
SKEMA_DB = "modelling"
SKEMA_FITUR = "features"


# ----------------------------------------------------------------------------- baca masukan
def _baca(nama_tabel: str, dari_csv: bool, kolom=None, skema: str = SKEMA_FITUR) -> pd.DataFrame:
    """Baca tabel dari CSV (data/processed) atau PostgreSQL (schema `skema`, bawaan features)."""
    if dari_csv:
        path = CSV_DIR / f"{nama_tabel}.csv"
        if not path.exists():
            sys.exit(f"{path} tidak ada. Jalankan etl/feature_engineering.py dulu.")
        return pd.read_csv(path, usecols=kolom)
    from db import get_engine
    daftar = ", ".join(kolom) if kolom else "*"
    return pd.read_sql(f"SELECT {daftar} FROM {skema}.{nama_tabel}", get_engine())


def baca_fitur_harga(kolom, dari_csv: bool = False) -> pd.DataFrame:
    """features.fitur_harga (satu baris per tanggal, komoditas_id, provinsi; hari kerja)."""
    f = _baca("fitur_harga", dari_csv, kolom)
    f["tanggal"] = pd.to_datetime(f["tanggal"])
    return f.sort_values(["komoditas_id", "provinsi", "tanggal"]).reset_index(drop=True)


def baca_kalender(dari_csv: bool = False) -> pd.DataFrame:
    """features.fitur_kalender (satu baris per tanggal, sudah diperpanjang beberapa hari ke depan)."""
    k = _baca("fitur_kalender", dari_csv)
    k["tanggal"] = pd.to_datetime(k["tanggal"])
    return k.sort_values("tanggal").reset_index(drop=True)


def baca_ambang(dari_csv: bool = False) -> pd.DataFrame:
    """features.ambang_lonjakan (batas lonjakan tau per komoditas, dari data latih)."""
    return _baca("ambang_lonjakan", dari_csv)


def baca_dim_komoditas(dari_csv: bool = False) -> pd.DataFrame:
    """clean.dim_komoditas (komoditas_id, komoditas, kategori, satuan) dari tahap transform."""
    return _baca("dim_komoditas", dari_csv, skema="clean")


def baca_train_end(dari_csv: bool = False) -> pd.Timestamp:
    return pd.Timestamp(baca_ambang(dari_csv)["train_end"].iloc[0])


# ----------------------------------------------------------------------------- tulis keluaran
def _untuk_sql(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    for c in d.select_dtypes("datetime").columns:
        d[c] = d[c].dt.date
    return d


def simpan_tabel(tabel: dict, ke_db: bool, skema: str = SKEMA_DB) -> None:
    """Tulis {nama: DataFrame} ke data/processed/<nama>.csv dan (opsional) ke PostgreSQL schema `modelling`."""
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    if ke_db:
        from db import get_engine
        from sqlalchemy import text
        eng = get_engine()
        with eng.begin() as con:
            con.execute(text(f"CREATE SCHEMA IF NOT EXISTS {skema}"))
    for nama, df in tabel.items():
        out = df.copy()
        for c in out.select_dtypes("datetime").columns:
            out[c] = out[c].dt.strftime("%Y-%m-%d")
        out.to_csv(CSV_DIR / f"{nama}.csv", index=False, encoding="utf-8")
        if ke_db:
            _untuk_sql(df).to_sql(nama, eng, schema=skema, if_exists="replace", index=False, chunksize=10000)
        print(f"{skema}.{nama:<28} {len(df):>8} baris x {df.shape[1]} kolom")


# ----------------------------------------------------------------------------- metrik evaluasi
def mae(aktual, prediksi) -> float:
    return float(np.nanmean(np.abs(np.asarray(prediksi) - np.asarray(aktual))))


def rmse(aktual, prediksi) -> float:
    return float(np.sqrt(np.nanmean((np.asarray(prediksi) - np.asarray(aktual)) ** 2)))


def mape(aktual, prediksi) -> float:
    """Dalam persen. Harga pangan selalu > 0, jadi aman dari pembagian nol."""
    a = np.asarray(aktual, dtype=float)
    return float(np.nanmean(np.abs(np.asarray(prediksi) - a) / a) * 100)
