"""FEATURE ENGINEERING - membangun fitur untuk pemodelan dari hasil transform (schema `clean`).

Dijalankan sebagai tugas DAG Airflow SESUDAH `quality_gate`:
    transform -> quality_gate -> feature_engineering

Masukan  : clean.fact_harga_harian  (PostgreSQL)  atau data/processed/fact_harga_harian.csv  (--dari-csv)
           data/raw/kalender/indonesia-holidays-*.csv   (kalender hari besar, dari extract_kalender.py)
Keluaran : schema `features` di PostgreSQL + CSV di data/processed/
           - fitur_harga        satu baris per (tanggal, komoditas_id, provinsi), HARI KERJA saja
           - fitur_kalender     satu baris per tanggal (data + beberapa hari ke depan untuk prakiraan)
           - ambang_lonjakan    batas lonjakan (tau) per komoditas, dari data latih saja
           - quality_report_fe.json   hasil pemeriksaan kualitas fitur

Konvensi penting
  * Fitur dihitung pada deret HARI KERJA (Senin-Jumat). Baris akhir pekan di tabel fakta hanya salinan harga
    Jumat, jadi dibuang. "5 hari" di semua kolom berarti 5 HARI KERJA.
  * Batas lonjakan tau = Q3 + 1,5 x IQR dari kenaikan harga 5 hari kerja, per komoditas, semua provinsi digabung,
    dihitung HANYA dari data latih (tanggal <= TRAIN_END), jadi tidak berubah-ubah tiap hari dan tidak bocor.
  * Kolom berawalan `label_` dan `dq_` memakai informasi MASA DEPAN. Jangan dipakai sebagai fitur model.
  * hari_ke_<hari besar> = tanggal - tanggal hari besar terdekat. NEGATIF = sebelum hari besar.
"""
import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402

# ----------------------------------------------------------------------------- parameter
TRAIN_END = "2025-12-31"        # data latih = tanggal <= TRAIN_END (uji = sesudahnya). Ubah di sini saja.
LAG_HARI = (1, 5, 10, 20)       # lag dan perubahan harga dalam HARI KERJA
IQR_PENGALI = 1.5               # tau = Q3 + IQR_PENGALI x IQR
MIN_STALE_HARI = 20             # harga sama >= segini hari kerja berturut-turut = "beku"
SPIKE_SALAH_CATAT_PCT = 40      # perubahan 1 hari > segini % lalu kembali dalam 3 hari kerja = dicurigai salah catat
HARI_KE_DEPAN = 21              # kalender diperpanjang segini hari KALENDER setelah data terakhir (untuk prakiraan)
MAKS_JARAK_HARI = 200           # jarak ke hari besar lebih jauh dari ini dianggap tidak relevan -> kosong (NaN)
RAMADAN_SEBELUM_IDULFITRI = 30  # awal Ramadan ~ Idulfitri - 30 hari (PERKIRAAN; cek penetapan Kemenag)
JENDELA_MENJELANG = (-14, 7)    # "menjelang" hari besar = H-14 sampai H+7
KUNCI = ["tanggal", "komoditas_id", "provinsi"]

CSV_DIR = config.PROCESSED_DIR


# ----------------------------------------------------------------------------- baca masukan
def baca_fakta(dari_csv: bool) -> pd.DataFrame:
    cols = ["tanggal", "komoditas_id", "provinsi", "harga", "harga_asli", "is_imputed", "jenis_data"]
    if dari_csv:
        f = pd.read_csv(CSV_DIR / "fact_harga_harian.csv", usecols=cols)
    else:
        from db import get_engine
        f = pd.read_sql(f"SELECT {', '.join(cols)} FROM clean.fact_harga_harian", get_engine())
    f["tanggal"] = pd.to_datetime(f["tanggal"])
    f["is_imputed"] = f["is_imputed"].astype(bool)
    return f


def baca_hari_besar() -> pd.DataFrame:
    files = sorted(config.KALENDER_DIR.glob("indonesia-holidays-*.csv"))
    if not files:
        sys.exit("Tidak ada file kalender di data/raw/kalender. Jalankan etl/extract_kalender.py dulu.")
    k = pd.concat([pd.read_csv(p) for p in files], ignore_index=True)
    k = k.rename(columns={"Date": "tanggal", "Hari Libur (ID)": "nama", "Category": "kategori"})
    k["tanggal"] = pd.to_datetime(k["tanggal"])
    k["nasional"] = k["kategori"].str.contains("National", case=False, na=False)
    k["cuti"] = k["kategori"].str.contains("Cuti", case=False, na=False)
    return k[["tanggal", "nama", "nasional", "cuti"]]


# ----------------------------------------------------------------------------- kalender
def _jarak_bertanda(tanggal: pd.Series, anchor: np.ndarray) -> np.ndarray:
    """tanggal - hari besar terdekat (hari). Negatif = sebelum. NaN jika tidak ada anchor atau terlalu jauh."""
    d = tanggal.to_numpy().astype("datetime64[ns]")
    a = np.sort(np.asarray(anchor).astype("datetime64[ns]"))
    if len(a) == 0:
        return np.full(len(d), np.nan)
    idx = np.searchsorted(a, d)
    prev, nxt = a[np.clip(idx - 1, 0, len(a) - 1)], a[np.clip(idx, 0, len(a) - 1)]
    hari = np.timedelta64(1, "D")
    sel_prev, sel_next = (d - prev) / hari, (d - nxt) / hari
    pilih = np.where(np.abs(sel_prev) <= np.abs(sel_next), sel_prev, sel_next)
    return np.where(np.abs(pilih) > MAKS_JARAK_HARI, np.nan, pilih)


def bangun_kalender(hb: pd.DataFrame, awal, akhir) -> pd.DataFrame:
    cal = pd.DataFrame({"tanggal": pd.date_range(awal, akhir, freq="D")})
    tahun_ada = set(hb["tanggal"].dt.year)
    cal["kalender_tersedia"] = cal["tanggal"].dt.year.isin(tahun_ada)
    cal["bulan"] = cal["tanggal"].dt.month
    cal["hari_pekan"] = cal["tanggal"].dt.dayofweek          # 0 = Senin
    cal["minggu_ke"] = cal["tanggal"].dt.isocalendar().week.astype(int)
    cal["is_libur_nasional"] = cal["tanggal"].isin(hb.loc[hb.nasional, "tanggal"])
    cal["is_cuti_bersama"] = cal["tanggal"].isin(hb.loc[hb.cuti, "tanggal"])
    cal["is_hari_libur"] = cal["is_libur_nasional"] | cal["is_cuti_bersama"]

    nas = hb.loc[hb.nasional, "tanggal"].drop_duplicates().sort_values().to_numpy().astype("datetime64[ns]")
    t = cal["tanggal"].to_numpy().astype("datetime64[ns]")
    hari = np.timedelta64(1, "D")
    nx, pv = np.searchsorted(nas, t, side="left"), np.searchsorted(nas, t, side="right") - 1
    cal["hari_ke_libur_berikutnya"] = [(nas[i] - x) / hari if i < len(nas) else np.nan for i, x in zip(nx, t)]
    cal["hari_sejak_libur_terakhir"] = [(x - nas[i]) / hari if i >= 0 else np.nan for i, x in zip(pv, t)]

    # hari besar yang relevan untuk harga pangan
    nm = hb["nama"].fillna("")
    ied = hb.loc[hb.nasional & nm.str.contains(r"idul\s*fitri", case=False) & ~nm.str.contains("kedua|cuti", case=False), "tanggal"]
    iad = hb.loc[hb.nasional & nm.str.contains(r"idul\s*adha", case=False) & ~nm.str.contains("cuti", case=False), "tanggal"]
    tahun = range(cal.tanggal.dt.year.min() - 1, cal.tanggal.dt.year.max() + 2)
    anchors = {
        "idulfitri": ied.to_numpy(),
        "iduladha": iad.to_numpy(),
        "ramadan_awal": (ied - pd.Timedelta(days=RAMADAN_SEBELUM_IDULFITRI)).to_numpy(),
        "natal": np.array([pd.Timestamp(y, 12, 25) for y in tahun], dtype="datetime64[ns]"),
        "tahun_baru": np.array([pd.Timestamp(y, 1, 1) for y in tahun], dtype="datetime64[ns]"),
    }
    for nama, arr in anchors.items():
        dlt = _jarak_bertanda(cal["tanggal"], arr)
        cal[f"hari_ke_{nama}"] = dlt
        cal[f"menjelang_{nama}"] = (dlt >= JENDELA_MENJELANG[0]) & (dlt <= JENDELA_MENJELANG[1])
    r = cal["hari_ke_ramadan_awal"]
    cal["selama_ramadan"] = (r >= 0) & (r < RAMADAN_SEBELUM_IDULFITRI)
    return cal


# ----------------------------------------------------------------------------- fitur harga
def bangun_fitur_harga(fakta: pd.DataFrame, train_end: str):
    # 1) deret hari kerja saja
    f = fakta[fakta["tanggal"].dt.dayofweek < 5].copy()
    f = f.sort_values(KUNCI[1:] + ["tanggal"]).reset_index(drop=True)
    seri = ["komoditas_id", "provinsi"]
    g = f.groupby(seri, sort=False)

    # 2) lag dan perubahan (persen) dalam hari kerja
    for h in LAG_HARI:
        f[f"lag_{h}"] = g["harga"].shift(h)
        f[f"ret_{h}_pct"] = (f["harga"] / f[f"lag_{h}"] - 1) * 100
    g = f.groupby(seri, sort=False)
    f["ma_5"] = g["harga"].transform(lambda s: s.rolling(5).mean())
    f["ma_20"] = g["harga"].transform(lambda s: s.rolling(20).mean())
    f["vol_20"] = g["ret_1_pct"].transform(lambda s: s.rolling(20).std())

    # 3) harga relatif terhadap nasional (100 = sama dengan nasional)
    nas = (f.loc[f.provinsi == "Nasional", ["tanggal", "komoditas_id", "harga"]]
           .rename(columns={"harga": "harga_nasional"}))
    f = f.merge(nas, on=["tanggal", "komoditas_id"], how="left")
    f["indeks_relatif_nasional"] = f["harga"] / f["harga_nasional"] * 100
    f = f.sort_values(seri + ["tanggal"]).reset_index(drop=True)
    g = f.groupby(seri, sort=False)

    # 4) harga "beku": berapa hari kerja berturut-turut harganya persis sama
    baru = g["harga"].diff().ne(0)
    f["_run"] = baru.groupby([f["komoditas_id"], f["provinsi"]]).cumsum()
    f["hari_harga_sama_berturut"] = f.groupby(seri + ["_run"]).cumcount() + 1
    f["is_stale"] = f["hari_harga_sama_berturut"] >= MIN_STALE_HARI

    # 5) batas lonjakan tau per komoditas (data latih saja, semua provinsi digabung)
    imp_lag5 = g["is_imputed"].shift(5)
    f["_asli5"] = (~f["is_imputed"]) & imp_lag5.eq(False)          # harga hari ini dan 5 hari lalu sama-sama asli
    latih = f[(f.provinsi != "Nasional") & (f.tanggal <= pd.Timestamp(train_end)) & f["_asli5"] & f["ret_5_pct"].notna()]
    baris = []
    for kom, d in latih.groupby("komoditas_id"):
        q1, q3 = d["ret_5_pct"].quantile([0.25, 0.75])
        iqr = q3 - q1
        if iqr > 0:
            tau, metode = q3 + IQR_PENGALI * iqr, f"Q3 + {IQR_PENGALI} x IQR"
        else:                                                       # cadangan jika IQR = 0 (harga sangat sering sama)
            tau, metode = d["ret_5_pct"].quantile(0.90), "persentil ke-90 (IQR = 0)"
        baris.append(dict(komoditas_id=kom, q1=q1, q3=q3, iqr=iqr, tau_pct=tau, metode=metode,
                          n_data_latih=len(d), train_end=train_end))
    ambang = pd.DataFrame(baris)
    f = f.merge(ambang[["komoditas_id", "tau_pct"]], on="komoditas_id", how="left")
    f = f.sort_values(seri + ["tanggal"]).reset_index(drop=True)
    g = f.groupby(seri, sort=False)

    # 6) penanda lonjakan (kenaikan 5 hari kerja >= tau) dan awal episode (gabung lonjakan <= 5 hari kerja)
    f["is_lonjakan"] = (f["ret_5_pct"] >= f["tau_pct"]) & f["_asli5"]
    f["_l"] = f["is_lonjakan"].astype(float)
    g = f.groupby(seri, sort=False)
    sebelum = g["_l"].transform(lambda s: s.shift(1).rolling(5, min_periods=1).max()).fillna(0)
    f["is_awal_episode_lonjakan"] = f["is_lonjakan"] & (sebelum == 0)

    # 7) kolom MASA DEPAN (label untuk evaluasi, JANGAN dipakai sebagai fitur)
    f["label_ret_5_depan_pct"] = (g["harga"].shift(-5) / f["harga"] - 1) * 100
    ke_depan = pd.concat([g["_l"].shift(-k) for k in range(1, 6)], axis=1)
    f["label_lonjakan_5_depan"] = np.where(ke_depan.notna().sum(axis=1) == 5, ke_depan.max(axis=1), np.nan)
    kembali = (g["harga"].shift(-3) / g["harga"].shift(1) - 1).abs() < 0.10
    f["dq_dicurigai_salah_catat"] = (f["ret_1_pct"].abs() > SPIKE_SALAH_CATAT_PCT) & kembali & ~f["is_imputed"]

    f = f.drop(columns=["_run", "_asli5", "_l"])
    return f, ambang


# ----------------------------------------------------------------------------- pemeriksaan kualitas
def periksa(hasil: pd.DataFrame, ambang: pd.DataFrame, cal: pd.DataFrame, fakta: pd.DataFrame, rep: dict) -> bool:
    n_hk = int((fakta["tanggal"].dt.dayofweek < 5).sum())
    obs = cal[cal["tanggal"].isin(hasil["tanggal"].unique())]
    kritis = {
        "jumlah baris = jumlah baris hari kerja di tabel fakta": len(hasil) == n_hk,
        "tidak ada duplikat (tanggal, komoditas, provinsi)": not hasil.duplicated(KUNCI).any(),
        "batas lonjakan (tau) ada dan > 0 untuk semua komoditas": (
            len(ambang) == hasil["komoditas_id"].nunique() and bool((ambang["tau_pct"] > 0).all())),
        "indeks relatif nasional tidak kosong": hasil["indeks_relatif_nasional"].notna().all(),
        "kalender tersedia untuk semua tanggal data": bool(obs["kalender_tersedia"].all()),
        "tanggal data latih tidak kosong": bool((hasil["tanggal"] <= pd.Timestamp(TRAIN_END)).any()),
    }
    rel = hasil["indeks_relatif_nasional"]
    peringatan = {
        "indeks relatif di luar 20-300": int(((rel < 20) | (rel > 300)).sum()),
        "seri dengan harga beku >= %d hari" % MIN_STALE_HARI: int(hasil.loc[hasil.is_stale].groupby(["komoditas_id", "provinsi"]).ngroups),
        "baris dicurigai salah catat": int(hasil["dq_dicurigai_salah_catat"].sum()),
        "tanggal prakiraan tanpa kalender (mis. tahun 2027)": int((~cal["kalender_tersedia"]).sum()),
        "data uji kosong (TRAIN_END >= tanggal terakhir)": int(hasil["tanggal"].max() <= pd.Timestamp(TRAIN_END)),
    }
    rep["pemeriksaan_kritis"] = {k: bool(v) for k, v in kritis.items()}
    rep["peringatan"] = peringatan
    for k, v in kritis.items():
        print(("  OK   " if v else "  GAGAL ") + k)
    for k, v in peringatan.items():
        if v:
            print(f"  ! peringatan: {k}: {v}")
    return all(kritis.values())


# ----------------------------------------------------------------------------- simpan
def _untuk_sql(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    for c in d.select_dtypes("datetime").columns:
        d[c] = d[c].dt.date
    return d


def simpan(tabel: dict, ke_db: bool):
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    if ke_db:
        from db import get_engine
        from sqlalchemy import text
        eng = get_engine()
        with eng.begin() as con:
            con.execute(text("CREATE SCHEMA IF NOT EXISTS features"))
    for nama, df in tabel.items():
        out = df.copy()
        for c in out.select_dtypes("datetime").columns:
            out[c] = out[c].dt.strftime("%Y-%m-%d")
        out.to_csv(CSV_DIR / f"{nama}.csv", index=False, encoding="utf-8")
        if ke_db:
            # method=None (bawaan SQLAlchemy 2.x) jauh lebih cepat daripada method="multi" untuk tabel selebar ini
            _untuk_sql(df).to_sql(nama, eng, schema="features", if_exists="replace", index=False, chunksize=10000)
        print(f"features.{nama:<18} {len(df):>8} baris x {df.shape[1]} kolom")
    if ke_db:
        with eng.begin() as con:
            con.execute(text("ALTER TABLE features.fitur_harga ADD PRIMARY KEY (tanggal, komoditas_id, provinsi)"))
            con.execute(text("ALTER TABLE features.fitur_kalender ADD PRIMARY KEY (tanggal)"))


# ----------------------------------------------------------------------------- main
def main():
    global TRAIN_END
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca data/processed/fact_harga_harian.csv, bukan PostgreSQL")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    ap.add_argument("--train-end", default=TRAIN_END, help="akhir data latih (YYYY-MM-DD)")
    a = ap.parse_args()
    TRAIN_END = a.train_end

    fakta = baca_fakta(a.dari_csv)
    hb = baca_hari_besar()
    rep = {"train_end": TRAIN_END, "tanggal_min": str(fakta.tanggal.min().date()),
           "tanggal_max": str(fakta.tanggal.max().date())}

    hasil, ambang = bangun_fitur_harga(fakta, TRAIN_END)
    akhir_kal = fakta["tanggal"].max() + timedelta(days=HARI_KE_DEPAN)
    cal = bangun_kalender(hb, fakta["tanggal"].min(), akhir_kal)
    cal["is_masa_depan"] = cal["tanggal"] > fakta["tanggal"].max()

    kal_fitur = [c for c in cal.columns if c not in ("is_masa_depan",)]
    hasil = hasil.merge(cal[kal_fitur], on="tanggal", how="left")
    print("\nPemeriksaan kualitas fitur:")
    lolos = periksa(hasil, ambang, cal, fakta, rep)
    rep["jumlah_baris_fitur"], rep["jumlah_kolom_fitur"] = len(hasil), hasil.shape[1]
    rep["ambang_lonjakan_pct"] = {r.komoditas_id: round(float(r.tau_pct), 3) for r in ambang.itertuples()}
    rep["lonjakan_persen_hari"] = {
        "latih": round(float(hasil.loc[hasil.tanggal <= TRAIN_END, "is_lonjakan"].mean() * 100), 2),
        "uji": round(float(hasil.loc[hasil.tanggal > TRAIN_END, "is_lonjakan"].mean() * 100), 2)
        if (hasil.tanggal > TRAIN_END).any() else None}

    print()
    simpan({"fitur_harga": hasil, "fitur_kalender": cal, "ambang_lonjakan": ambang}, ke_db=not (a.tanpa_db or a.dari_csv))
    (CSV_DIR / "quality_report_fe.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nAmbang lonjakan (tau, % kenaikan 5 hari kerja):", rep["ambang_lonjakan_pct"])
    if not lolos:
        sys.exit("\nQUALITY CHECK FITUR GAGAL - lihat daftar di atas.")
    print("\nFeature engineering selesai.")


if __name__ == "__main__":
    main()
