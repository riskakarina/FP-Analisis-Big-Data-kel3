"""TRANSFORM - raw.* -> clean.* (cleaning, dedup, standardisasi, missing value,
normalisasi, join). Membaca dari PostgreSQL schema `raw`, menulis ke schema `clean` + CSV di data/processed.

Output (PostgreSQL schema clean & CSV):
  dim_tanggal, dim_provinsi, dim_komoditas, fact_harga_harian, mart_harga_pangan (hasil join)
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
from db import get_engine  # noqa: E402

HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
# Standardisasi nama wilayah PIHPS -> nama di GeoJSON (satu-satunya selisih pada 34 provinsi lama)
ALIAS_WILAYAH = {
    "Semua Provinsi": "Nasional",
    "DI Yogyakarta": "Daerah Istimewa Yogyakarta",
    "D.I. Yogyakarta": "Daerah Istimewa Yogyakarta",
    "DIY": "Daerah Istimewa Yogyakarta",
    "Kep. Riau": "Kepulauan Riau",
    "Kep. Bangka Belitung": "Kepulauan Bangka Belitung",
    "Bangka Belitung": "Kepulauan Bangka Belitung",
}
report = {}


def clean_text(s):
    return s.astype(str).str.strip().str.replace(r"\s+", " ", regex=True)


# ---------------------------------------------------------------- harga
def transform_harga(con):
    h = pd.read_sql("SELECT * FROM raw.raw_harga_pangan", con)
    report["raw_rows"] = len(h)

    # 1. CLEANING
    for c in ["komoditas_id", "kategori", "komoditas", "wilayah"]:
        h[c] = clean_text(h[c])
    h["tanggal"] = pd.to_datetime(h["tanggal"], errors="coerce")
    h["harga"] = pd.to_numeric(h["harga"], errors="coerce")
    h["level"] = pd.to_numeric(h["level"], errors="coerce")
    h = h.dropna(subset=["tanggal", "wilayah", "komoditas_id"])
    report["harga_tidak_valid_jadi_null"] = int((h["harga"] <= 0).sum())
    h.loc[h["harga"] <= 0, "harga"] = np.nan  # harga 0/negatif = tidak ada data

    # 2. STANDARDISASI
    h["wilayah"] = h["wilayah"].replace(ALIAS_WILAYAH)
    h["komoditas"] = h["komoditas"].str.title()
    h["level"] = np.where(h["wilayah"] == "Nasional", 0, 1)

    # 3. DEDUPLIKASI (kunci: tanggal + komoditas + wilayah; ambil ingest terbaru)
    n0 = len(h)
    h = (h.sort_values("_ingested_at")
          .drop_duplicates(["tanggal", "komoditas_id", "wilayah"], keep="last"))
    report["duplikat_dibuang"] = n0 - len(h)

    dim_kom = (h[["komoditas_id", "komoditas", "kategori"]].drop_duplicates("komoditas_id")
               .sort_values("komoditas_id").reset_index(drop=True))
    dim_kom["satuan"] = "Rp/kg"

    # 4. MISSING VALUE: grid lengkap tanggal x komoditas x wilayah, lalu forward-fill terbatas
    dates = pd.date_range(h["tanggal"].min(), h["tanggal"].max(), freq="D")
    wil = sorted(h["wilayah"].unique(), key=lambda w: (w != "Nasional", w))
    grid = pd.MultiIndex.from_product(
        [dim_kom["komoditas_id"], wil, dates], names=["komoditas_id", "wilayah", "tanggal"])
    f = (h.set_index(["komoditas_id", "wilayah", "tanggal"])["harga"]
          .reindex(grid).rename("harga_asli").reset_index())
    key = ["komoditas_id", "wilayah"]
    f["harga"] = f.groupby(key)["harga_asli"].ffill(limit=config.FFILL_LIMIT_HARI)
    f["is_imputed"] = f["harga"].notna() & f["harga_asli"].isna()
    f = f[f.groupby(key)["harga_asli"].transform(lambda s: s.notna().any())]  # buang seri kosong total

    # PIHPS hanya mencatat hari kerja, jadi Sabtu-Minggu kosong itu WAJAR (bukan data hilang).
    wk = f["tanggal"].dt.dayofweek >= 5
    f["jenis_data"] = np.select(
        [f["harga_asli"].notna(), f["is_imputed"] & wk, f["is_imputed"]],
        ["asli", "imputasi_akhir_pekan", "imputasi_hari_kerja"], default="kosong")
    hk = ~wk
    report["persen_kosong_hari_kerja_sebelum_imputasi"] = round(float(f.loc[hk, "harga_asli"].isna().mean() * 100), 2)
    report["jumlah_per_jenis_data"] = {k: int(v) for k, v in f["jenis_data"].value_counts().items()}
    report["harga_masih_kosong"] = int(f["harga"].isna().sum())

    # 5. NORMALISASI per (komoditas, wilayah)
    g = f.groupby(key)["harga"]
    rng = (g.transform("max") - g.transform("min")).replace(0, np.nan)
    f["harga_minmax"] = (f["harga"] - g.transform("min")) / rng
    f["harga_zscore"] = (f["harga"] - g.transform("mean")) / g.transform("std").replace(0, np.nan)
    f["perubahan_harian_pct"] = (g.pct_change(fill_method=None) * 100).where(~f["is_imputed"])
    return f, dim_kom, dates


# ---------------------------------------------------------------- kalender
def build_dim_tanggal(con, dates):
    k = pd.read_sql("SELECT * FROM raw.raw_hari_besar", con)
    k["tanggal"] = pd.to_datetime(k["date"], errors="coerce")
    k = k.dropna(subset=["tanggal"])
    k["nasional"] = k["category"].str.contains("National", case=False, na=False)
    k["cuti"] = k["category"].str.contains("Cuti", case=False, na=False)
    kd = k.groupby("tanggal").agg(
        is_libur_nasional=("nasional", "max"), is_cuti_bersama=("cuti", "max"),
        nama_libur=("hari_libur_id", lambda x: "; ".join(sorted(set(x.dropna())))),
    ).reset_index()

    d = pd.DataFrame({"tanggal": dates})
    d["tahun"], d["bulan"], d["hari_dalam_bulan"] = d.tanggal.dt.year, d.tanggal.dt.month, d.tanggal.dt.day
    d["minggu_ke"] = d.tanggal.dt.isocalendar().week.astype(int)
    d["nama_hari"] = d.tanggal.dt.dayofweek.map(dict(enumerate(HARI)))
    d["is_weekend"] = d.tanggal.dt.dayofweek >= 5
    d = d.merge(kd, on="tanggal", how="left")
    for c in ["is_libur_nasional", "is_cuti_bersama"]:
        d[c] = d[c].eq(True)
    d["nama_libur"] = d["nama_libur"].fillna("")
    d["is_hari_libur"] = d.is_libur_nasional | d.is_cuti_bersama
    d["is_hari_non_kerja"] = d.is_hari_libur | d.is_weekend

    # jarak ke/dari libur nasional terdekat (indikator efek hari besar terhadap harga)
    # pakai kalender penuh (bukan hanya tanggal di rentang harga) agar tepi rentang tidak kosong
    lib = np.sort(kd.loc[kd.is_libur_nasional, "tanggal"].values)
    t = d["tanggal"].values
    nxt = np.searchsorted(lib, t, side="left")
    prv = np.searchsorted(lib, t, side="right") - 1
    day = np.timedelta64(1, "D")
    d["hari_ke_libur_berikutnya"] = [(lib[i] - x) / day if i < len(lib) else np.nan for i, x in zip(nxt, t)]
    d["hari_sejak_libur_terakhir"] = [(x - lib[i]) / day if i >= 0 else np.nan for i, x in zip(prv, t)]

    miss = sorted(set(d.tahun) - set(k.tanggal.dt.year))
    report["tahun_tanpa_data_kalender"] = [int(y) for y in miss]
    if miss:
        print(f"! PERINGATAN: tidak ada data kalender untuk tahun {miss}")
    return d


# ---------------------------------------------------------------- geo
def build_dim_provinsi(con, wilayah):
    geo = pd.read_sql("SELECT geo_id, kode_prov, provinsi FROM raw.raw_geo_provinsi", con)
    geo["provinsi"] = clean_text(geo["provinsi"])
    harga = pd.DataFrame({"provinsi": [w for w in wilayah if w != "Nasional"]})
    harga["ada_data_harga"] = True
    geo["ada_geometri"] = True
    dp = harga.merge(geo, on="provinsi", how="outer")
    dp["ada_data_harga"] = dp["ada_data_harga"].eq(True)
    dp["ada_geometri"] = dp["ada_geometri"].eq(True)
    dp = dp.sort_values("provinsi").reset_index(drop=True)
    report["provinsi_harga_tanpa_geometri"] = dp.loc[~dp.ada_geometri, "provinsi"].tolist()
    report["provinsi_geometri_tanpa_harga"] = dp.loc[~dp.ada_data_harga, "provinsi"].tolist()
    return dp


# ---------------------------------------------------------------- main
def main():
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    engine = get_engine()
    with engine.connect() as con:
        fact, dim_kom, dates = transform_harga(con)
        dim_tgl = build_dim_tanggal(con, dates)
        dim_prov = build_dim_provinsi(con, fact["wilayah"].unique())

        fact = fact.rename(columns={"wilayah": "provinsi"})
        fact_cols = ["tanggal", "komoditas_id", "provinsi", "harga", "harga_asli", "is_imputed",
                     "jenis_data", "harga_minmax", "harga_zscore", "perubahan_harian_pct"]
        fact_out = fact[fact_cols]

        # 6. JOIN: fakta + dim komoditas + dim tanggal + dim provinsi (geo)
        mart = (fact_out.merge(dim_kom, on="komoditas_id", how="left")
                .merge(dim_tgl, on="tanggal", how="left")
                .merge(dim_prov[["provinsi", "geo_id", "kode_prov"]], on="provinsi", how="left"))
        report["mart_rows"] = len(mart)
        report["tanggal_min"] = str(dates.min().date())
        report["tanggal_max"] = str(dates.max().date())
        report["null_per_kolom_mart"] = {k: int(v) for k, v in mart.isna().sum().items() if v}

        tables = {"dim_tanggal": dim_tgl, "dim_provinsi": dim_prov, "dim_komoditas": dim_kom,
                  "fact_harga_harian": fact_out, "mart_harga_pangan": mart}
        for name, df in tables.items():
            sql_df = df.copy()
            for c in sql_df.select_dtypes("datetime").columns:
                sql_df[c] = sql_df[c].dt.date            # tipe DATE di PostgreSQL
            sql_df.to_sql(name, engine, schema="clean", if_exists="replace", index=False,
                          method="multi", chunksize=5000)
            csv_df = df.copy()
            for c in csv_df.select_dtypes("datetime").columns:
                csv_df[c] = csv_df[c].dt.strftime("%Y-%m-%d")
            csv_df.to_csv(config.PROCESSED_DIR / f"{name}.csv", index=False, encoding="utf-8")
            print(f"clean.{name:<20} {len(df):>8} baris")

    (config.PROCESSED_DIR / "quality_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nLaporan kualitas data:")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
