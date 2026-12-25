"""Lapisan data dashboard. Membaca paket serving (hasil load_serving.py) — satu-satunya sumber data aplikasi.

Sumber: CSV di data/serving/ (default, cocok untuk Streamlit Cloud) atau PostgreSQL schema `serving` (PANGAN_SOURCE=db).
"""
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
SERV = ROOT / "data" / "serving"
KOMODITAS = ["Beras", "Cabai Merah", "Bawang Putih", "Telur Ayam", "Bawang Merah"]
PERIODE = {"Harian": "harian", "Mingguan": "mingguan", "Bulanan": "bulanan"}
PULAU = {"1": "Sumatera", "2": "Sumatera", "3": "Jawa", "5": "Bali & Nusa Tenggara", "6": "Kalimantan",
         "7": "Sulawesi", "8": "Maluku & Papua", "9": "Maluku & Papua"}
HORIZON = {"5 hari kerja (±7 hari)": 5, "10 hari kerja (±14 hari)": 10}


def _engine():
    sys.path.insert(0, str(ROOT / "etl"))
    import config
    from sqlalchemy import create_engine
    from sqlalchemy.engine import URL
    pg = config.PG
    return create_engine(URL.create("postgresql+psycopg2", username=pg["user"], password=pg["password"],
                                    host=pg["host"], port=int(pg["port"]), database=pg["db"]))


def versi():
    """Kunci cache: berubah otomatis begitu pipeline menulis paket serving baru.
    CSV -> waktu modifikasi info_pembaruan.csv; database -> jendela 5 menit."""
    if os.environ.get("PANGAN_SOURCE", "csv").lower() == "db":
        return int(time.time() // 300)
    p = SERV / "info_pembaruan.csv"
    return p.stat().st_mtime_ns if p.exists() else 0


def tbl(nama):
    return _tbl(nama, versi())


@st.cache_data(show_spinner="Memuat data…", ttl=3600, max_entries=60)
def _tbl(nama, v):
    if os.environ.get("PANGAN_SOURCE", "csv").lower() == "db":
        d = pd.read_sql(f'SELECT * FROM serving."{nama}"', _engine())
    else:
        d = pd.read_csv(SERV / f"{nama}.csv", dtype={"geo_id": str, "kode_prov": str})
    for c in d.columns:
        if c.startswith("tanggal") or c in ("train_end", "riwayat_mulai", "dimuat_pada", "waktu_run"):
            d[c] = pd.to_datetime(d[c], errors="coerce")
        if c in ("geo_id", "kode_prov"):
            d[c] = d[c].astype("object").map(lambda v: None if pd.isna(v) else str(v).removesuffix(".0"))
    return d


def geojson():
    return _geojson(versi())


@st.cache_data
def _geojson(v):
    return json.loads((SERV / "peta_provinsi.geojson").read_text(encoding="utf-8"))


def manifest():
    p = SERV / "load_manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def info():
    return tbl("info_pembaruan").iloc[0]


def kid(kom):
    d = tbl("dim_komoditas")
    return d.set_index("komoditas")["komoditas_id"][kom]


def kartu():
    """komoditas_terkini diindeks nama komoditas."""
    return tbl("komoditas_terkini").set_index("komoditas")


def wilayah(kom):
    w = tbl("wilayah_terkini")
    w = w[w.komoditas == kom].copy()
    w["pulau"] = w.kode_prov.str[0].map(PULAU)
    return w


def peta_df(kom):
    """Semua provinsi di peta; yang tidak punya data harga (4 provinsi Papua baru) berisi NaN."""
    dp = tbl("dim_provinsi")[["provinsi", "geo_id"]].dropna(subset=["geo_id"])
    return dp.merge(wilayah(kom).drop(columns="geo_id"), on="provinsi", how="left")


def pivot(kom):
    return _pivot(kom, versi())


@st.cache_data(ttl=3600, max_entries=10)
def _pivot(kom, v):
    h = tbl("harga_harian")
    h = h[h.komoditas_id == kid(kom)]
    return h.pivot(index="tanggal", columns="provinsi", values="harga").sort_index()


def seri(kom, prov="Nasional", days=None):
    s = pivot(kom)[prov].dropna()
    return s[s.index > s.index[-1] - pd.Timedelta(days=days)] if days else s


def agregasi(s):
    """Titik data tiap 3 hari kerja, berujung di data terakhir (untuk grafik perubahan)."""
    return s.iloc[::-1].iloc[::3].iloc[::-1]


# ------------------------------------------------------------------ prakiraan & akurasi
def katalog_model():
    return tbl("katalog_model").set_index("model")


def model_terpilih(kom, prov):
    p = tbl("prakiraan")
    return p[(p.komoditas_id == kid(kom)) & (p.provinsi == prov) & p.is_model_terpilih]["model"].iloc[0]


def prakiraan(kom, prov, model=None, horizon=10):
    """Prakiraan 1..horizon hari kerja; model=None -> model rekomendasi per seri. Return (df, model)."""
    model = model or model_terpilih(kom, prov)
    p = tbl("prakiraan")
    r = p[(p.komoditas_id == kid(kom)) & (p.provinsi == prov) & (p.model == model) & (p.horizon <= horizon)]
    return r.sort_values("horizon").set_index("tanggal_target"), model


def akurasi(kom, prov, horizon):
    """Akurasi semua model pada satu seri dan horizon (MAE, RMSE, MAPE, skill vs Naive)."""
    a = tbl("akurasi_model")
    a = a[(a.komoditas_id == kid(kom)) & (a.provinsi == prov) & (a.horizon == horizon)]
    return a.merge(tbl("katalog_model")[["model", "nama_tampil"]], on="model").set_index("model")


# ------------------------------------------------------------------ klaster, peringatan, kualitas
def klaster():
    """Klaster K-Means dengan k yang direkomendasikan (satu baris per provinsi) + ringkasannya."""
    cp, cr = tbl("klaster_provinsi"), tbl("klaster_ringkasan")
    return cp[cp.k_direkomendasikan], cr[cr.k_direkomendasikan]


def peringatan():
    s = tbl("status_peringatan")
    return s[s.provinsi != "Nasional"]


def kualitas():
    """Hasil quality check. Mode database: tabel quality.quality_check_hasil (ditulis etl/quality_check.py).
    Mode CSV: data/serving/kualitas_data.csv (salinan yang dibuat quality_check.py)."""
    if os.environ.get("PANGAN_SOURCE", "csv").lower() == "db":
        return _kualitas_db(versi())
    return tbl("kualitas_data")


@st.cache_data(show_spinner=False, ttl=3600)
def _kualitas_db(v):
    d = pd.read_sql('SELECT * FROM quality."quality_check_hasil"', _engine())
    for c in ("waktu_run", "tanggal_data_terakhir"):
        if c in d.columns:
            d[c] = pd.to_datetime(d[c], errors="coerce")
    return d


def klaster_eval():
    return tbl("klaster_evaluasi").set_index("k")


def dendrogram_data():
    """Matriks linkage (format scipy) dan nama provinsi per indeks daun."""
    d = tbl("klaster_dendrogram")
    n = len(d) + 1
    nama = {}
    for _, r in d.iterrows():
        if r.simpul_kiri < n:
            nama[int(r.simpul_kiri)] = r.nama_kiri
        if r.simpul_kanan < n:
            nama[int(r.simpul_kanan)] = r.nama_kanan
    return d[["simpul_kiri", "simpul_kanan", "jarak", "ukuran"]].to_numpy(float), [nama[i] for i in range(n)]


def uji_mundur(kom, prov, model, horizon, hari=45):
    """Prakiraan masa lalu (dibuat `horizon` hari kerja sebelumnya) untuk dibandingkan dengan harga aktual."""
    b = tbl("backtest")
    r = b[(b.komoditas_id == kid(kom)) & (b.provinsi == prov) & (b.horizon == horizon)]
    s = r.set_index("tanggal_target")[f"prediksi_{model}"].sort_index()
    return s[s.index > s.index[-1] - pd.Timedelta(days=hari)]


NAMA_KOM = {"beras": "Beras", "telur_ayam": "Telur Ayam", "bawang_merah": "Bawang Merah",
            "bawang_putih": "Bawang Putih", "cabai_merah": "Cabai Merah"}


def _label_klaster(level, z_vol):
    """Aturan label sama dengan modelling_03_clustering.py (ambang level ±3 poin, z volatilitas ±0,5)."""
    harga = "harga di atas nasional" if level > 103 else "harga di bawah nasional" if level < 97 else "harga sekitar nasional"
    gejolak = "bergejolak" if z_vol > .5 else "stabil" if z_vol < -.5 else "volatilitas sedang"
    return f"{harga}, {gejolak}"


def profil_klaster(kolom):
    """Profil tiap klaster untuk metode apa pun (kolom = klaster_kmeans / klaster_hierarki), dengan rumus yang
    sama seperti tabel klaster_ringkasan (yang hanya memuat K-Means)."""
    cp, _ = klaster()
    X = cp.set_index("provinsi")[[c for c in cp.columns if c.startswith(("level_", "vol_"))]]
    Z = (X - X.mean()) / X.std(ddof=0)
    baris = []
    for kl in sorted(cp[kolom].unique()):
        ang = cp.provinsi[cp[kolom] == kl].tolist()
        z = Z.loc[ang].mean()
        level = X.loc[ang].filter(like="level_").mean(axis=1).mean()
        zl = z.filter(like="level_")
        zl.index = [NAMA_KOM[i.replace("level_", "")] for i in zl.index]
        pembeda = [f"{n} {'lebih mahal' if v > 0 else 'lebih murah'}"
                   for n, v in zl.reindex(zl.abs().sort_values(ascending=False).index).head(2).items() if abs(v) >= .5]
        baris.append({"klaster": int(kl), "label": _label_klaster(level, z.filter(like="vol_").mean()),
                      "n_provinsi": len(ang), "provinsi": ", ".join(sorted(ang)),
                      "komoditas_pembeda": "; ".join(pembeda) if pembeda else "tidak ada yang menonjol"})
    return pd.DataFrame(baris)
