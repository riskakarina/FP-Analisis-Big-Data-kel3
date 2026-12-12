"""LOAD - penyimpanan akhir (serving layer) untuk dashboard Streamlit.

Tahap "Load" pada arsitektur pipeline (PPT) dan README ("tahap lanjutan sesudah feature engineering"; BERBEDA dari
load_raw.py yang memuat data mentah). Dijalankan SESUDAH pemodelan:
    feature_engineering -> modelling_01..05 (run_modelling.py) -> load_serving

Masukan  : schema clean, features, modelling (PostgreSQL) atau CSV di data/processed/ (--dari-csv)
Keluaran : 1) PostgreSQL schema `serving`  : tabel siap-pakai untuk aplikasi, lengkap dengan primary key, indeks, dan komentar tabel
           2) data/serving/*.csv           : paket CSV yang SAMA, kecil dan aman di-commit, untuk Streamlit Community Cloud
                                             (tidak bisa menjangkau PostgreSQL lokal; lihat catatan README nomor 9)
              data/serving/peta_provinsi.geojson  batas provinsi dengan id = geo_id (siap untuk peta choropleth)
              data/serving/load_manifest.json     daftar tabel, jumlah baris/kolom, ukuran, tanggal data, waktu muat
           3) data/processed/quality_report_load.json   hasil pemeriksaan sebelum dan sesudah muat

Tabel serving (satu tabel per kebutuhan tampilan; tabel `katalog_tabel` menjelaskan sumber dan kunci tiap tabel)
  info_pembaruan        satu baris: tanggal data terakhir, tanggal asal prakiraan, waktu muat (untuk label "data per ...")
  katalog_tabel         kamus tabel serving: deskripsi, sumber, kunci, jumlah baris dan kolom
  dim_komoditas, dim_provinsi, peta_provinsi, kalender
  harga_harian          tren harga per komoditas x provinsi (+ MA20, perubahan, indeks relatif, penanda lonjakan)
  komoditas_terkini     kartu ringkasan per komoditas: harga nasional, perubahan (% dan Rp) + arah, peringkat naik/turun/bergejolak,
                        disparitas, status peringatan, model, batas lonjakan
  wilayah_terkini       satu baris per komoditas x provinsi: harga, kelas_harga (1-5, untuk warna peta), peringkat termahal/termurah/
                        naik/turun/bergejolak, perubahan (% dan Rp) + arah, status_data, status Normal/Waspada/Siaga, klaster, geo_id
  prakiraan             prakiraan 10 hari kerja SEMUA model (pengguna memilih model di aplikasi), dengan rentang 80%;
                        kolom is_model_terpilih menandai model rekomendasi (bawaan aplikasi)
  akurasi_model         MAE/RMSE/MAPE dan skill terhadap Naive per komoditas x provinsi x model x horizon
  katalog_model         daftar model prakiraan: nama tampilan, jenis (baseline/pembanding/kandidat), penjelasan singkat
  backtest              prediksi vs aktual pada masa uji, SEMUA model (format lebar: kolom prediksi_<model>), horizon 5 dan 10
  status_peringatan, ringkasan_peringatan
  lonjakan_ambang, lonjakan_episode, efek_hari_besar
  klaster_provinsi, klaster_profil, klaster_ringkasan, klaster_evaluasi, klaster_dendrogram

Catatan untuk aplikasi (peta dan top 5; sumber: modelling_02_ranking)
  * Peta  : gambar SEMUA polygon di peta_provinsi.geojson (id = geo_id). Provinsi yang tidak ada di wilayah_terkini = "tidak ada data".
            Untuk komoditas terpilih: warna dari kelas_harga (1 = termurah ... 5 = termahal; palet ditentukan aplikasi);
            status_data == "Tidak update" (harga diimputasi atau beku) = "tidak update".
  * Top 5 : JANGAN pakai rank <= 5 (ikatan nilai bisa menghasilkan > 5 baris). Termahal/termurah: urut harga (menurun/menaik) lalu
            head(5). Naik/turun: saring arah_<periode> == "naik"/"turun" lalu urut perubahan_<periode>_pct dan head(5); bisa < 5 baris.
  * Kartu : komoditas_terkini (harga_nasional_rp, perubahan_<periode>_pct/_rp, arah_<periode>) dan harga_harian provinsi == "Nasional"
            untuk sparkline.

Cara memuat (aman bagi aplikasi yang sedang berjalan)
  * Semua tabel dibangun di memori, DIPERIKSA (kritis), lalu ditulis ke schema sementara `serving_stg` dan paket CSV sementara.
  * Setelah jumlah baris di database dan di CSV cocok dengan yang dibangun, schema `serving_stg` diganti nama menjadi `serving`
    dalam SATU transaksi, dan folder CSV sementara menggantikan data/serving. Aplikasi tidak pernah melihat data setengah jadi.
  * Jika pemeriksaan kritis gagal, data serving yang lama TIDAK diubah dan script keluar dengan kode 1.
  * Tiap muat adalah full refresh (idempotent).

Catatan
  * fitur_harga (±68 MB) dan mart_harga_pangan (±52 MB) tidak disalin utuh; `harga_harian` hanya memuat kolom yang dipakai grafik.
    Gunakan --riwayat-mulai atau --tanpa-backtest bila paket CSV perlu lebih kecil.
  * Pemeriksaan di sini adalah rekonsiliasi muat (baris, kunci, konsistensi tanggal dan wilayah). Quality check menyeluruh
    sebagai tahap tersendiri bersifat terpisah.

Cara menjalankan (dari root repo):
    python etl/load_serving.py                        # baca PostgreSQL, tulis schema serving + paket CSV
    python etl/load_serving.py --dari-csv             # baca CSV data/processed, tulis paket CSV saja (tanpa database)
    python etl/load_serving.py --tanpa-db             # baca PostgreSQL, tulis paket CSV saja
    python etl/load_serving.py --riwayat-mulai 2024-01-01 --tanpa-backtest   # paket lebih kecil
"""
import argparse
import json
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
import modelling_common as cm  # noqa: E402

# ----------------------------------------------------------------------------- parameter
SKEMA = "serving"
SKEMA_STG = "serving_stg"
BUNDLE_DIR = config.ROOT / "data" / "serving"
BUNDLE_TMP = config.ROOT / "data" / "serving_tmp"
BUNDLE_OLD = config.ROOT / "data" / "serving_old"
NASIONAL = "Nasional"
KUNCI = ["komoditas_id", "provinsi"]
BATAS_FILE_MB = 50          # file CSV lebih besar dari ini -> peringatan (batas file GitHub 100 MB)
BATAS_BUNDLE_MB = 100       # total paket CSV lebih besar dari ini -> peringatan
STATUS_VALID = {"Normal", "Waspada", "Siaga"}
MODEL_INFO = {      # penjelasan model untuk pilihan di aplikasi (sesuai modelling_01_forecasting)
    "naive": {"nama_tampil": "Naive (baseline)", "jenis": "baseline", "urutan": 1,
              "deskripsi": "Harga terakhir dianggap tidak berubah. Dipakai sebagai pembanding semua model lain."},
    "seasonal_naive": {"nama_tampil": "Seasonal Naive", "jenis": "pembanding", "urutan": 2,
                       "deskripsi": "Harga pada pekan yang sama tahun lalu; menguji apakah harga punya pola musiman."},
    "ses": {"nama_tampil": "Simple Exponential Smoothing", "jenis": "kandidat", "urutan": 3,
            "deskripsi": "Data terbaru diberi bobot lebih besar daripada data lama."},
    "damped_trend": {"nama_tampil": "Damped Trend", "jenis": "kandidat", "urutan": 4,
                     "deskripsi": "Memperhitungkan tren naik atau turun, tetapi dilandaikan agar prakiraan tidak melenceng jauh."},
    "dynamic_regression": {"nama_tampil": "Dynamic Regression", "jenis": "kandidat", "urutan": 5,
                           "deskripsi": "Regresi dari kondisi harga saat ini dan kalender hari besar (sebelum dan sesudah)."},
    "ensemble": {"nama_tampil": "Ensemble", "jenis": "kandidat", "urutan": 6,
                 "deskripsi": "Rata-rata Damped Trend dan Dynamic Regression, sehingga hasilnya lebih stabil."},
}
KOLOM_HARGA_HARIAN = ["tanggal", "komoditas_id", "provinsi", "harga", "ma_20", "ret_1_pct", "ret_5_pct",
                      "indeks_relatif_nasional", "is_imputed", "is_stale", "is_lonjakan", "tau_pct"]


@dataclass
class Tabel:
    nama: str
    df: pd.DataFrame
    kunci: list
    deskripsi: str
    sumber: str
    indeks: list = field(default_factory=list)      # daftar kolom (atau list kolom) untuk indeks tambahan


# ----------------------------------------------------------------------------- baca masukan
def baca(nama: str, dari_csv: bool, skema: str, asal: str, kolom=None) -> pd.DataFrame:
    """Baca satu tabel; jika tidak ada, beri pesan yang menunjuk tahap penghasilnya."""
    if dari_csv and not (cm.CSV_DIR / f"{nama}.csv").exists():
        sys.exit(f"{cm.CSV_DIR / (nama + '.csv')} tidak ada. Jalankan {asal} dulu.")
    try:
        d = cm._baca(nama, dari_csv, kolom, skema=skema)
    except SystemExit:
        raise
    except Exception as e:  # tabel belum ada di database, dsb.
        sys.exit(f"Tabel {skema}.{nama} tidak bisa dibaca ({type(e).__name__}). Jalankan {asal} dulu.")
    for c in d.columns:
        if c.startswith("tanggal"):
            d[c] = pd.to_datetime(d[c], errors="coerce")
    return d


def _kode(s: pd.Series) -> pd.Series:
    """Kode wilayah sebagai teks tanpa '.0' (CSV bisa membacanya sebagai angka)."""
    return s.map(lambda v: None if pd.isna(v) else str(v).removesuffix(".0")).astype("object")


def baca_geo(dari_csv: bool) -> pd.DataFrame:
    """Batas provinsi: dari raw.raw_geo_provinsi (database) atau langsung dari file GeoJSON (mode CSV)."""
    if not dari_csv:
        try:
            g = cm._baca("raw_geo_provinsi", False, ["provinsi", "geo_id", "kode_prov", "geometry_json"], skema="raw")
        except Exception as e:
            sys.exit(f"Tabel raw.raw_geo_provinsi tidak bisa dibaca ({type(e).__name__}). Jalankan etl/load_raw.py dulu.")
    else:
        if not config.GEO_FILE.exists():
            sys.exit(f"{config.GEO_FILE} tidak ada. Jalankan etl/extract_geo.py dulu.")
        gj = json.loads(config.GEO_FILE.read_text(encoding="utf-8"))
        g = pd.DataFrame([{"provinsi": f["properties"].get("PROVINSI"), "geo_id": f["properties"].get("id"),
                           "kode_prov": f["properties"].get("KODE_PROV"),
                           "geometry_json": json.dumps(f["geometry"], separators=(",", ":"))} for f in gj["features"]])
    g["geo_id"], g["kode_prov"] = _kode(g["geo_id"]), _kode(g["kode_prov"])
    return g


def geojson_dari(geo: pd.DataFrame) -> dict:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": r.geo_id, "properties": {"provinsi": r.provinsi, "geo_id": r.geo_id, "kode_prov": r.kode_prov},
         "geometry": json.loads(r.geometry_json)} for r in geo.itertuples()]}


# ----------------------------------------------------------------------------- susun tabel serving
def susun(dari_csv: bool, riwayat_mulai, tanpa_backtest: bool) -> list:
    M01, M02, M03, M04, M05 = ("etl/modelling_01_forecasting.py", "etl/modelling_02_ranking.py", "etl/modelling_03_clustering.py",
                              "etl/modelling_04_outlier_iqr.py", "etl/modelling_05_alert_status.py")
    FE = "etl/feature_engineering.py"
    mod = lambda n, asal: baca(n, dari_csv, cm.SKEMA_DB, asal)   # noqa: E731

    fitur = baca("fitur_harga", dari_csv, cm.SKEMA_FITUR, FE, KOLOM_HARGA_HARIAN)
    kalender = baca("fitur_kalender", dari_csv, cm.SKEMA_FITUR, FE)
    dim_kom = baca("dim_komoditas", dari_csv, "clean", "etl/transform.py")
    dim_prov = baca("dim_provinsi", dari_csv, "clean", "etl/transform.py")
    geo = baca_geo(dari_csv)

    for kol in ["is_imputed", "is_stale", "is_lonjakan"]:
        fitur[kol] = fitur[kol].astype(bool)
    if riwayat_mulai:
        fitur = fitur[fitur["tanggal"] >= pd.Timestamp(riwayat_mulai)]
    fitur = fitur.sort_values(KUNCI + ["tanggal"]).reset_index(drop=True)

    dim_prov = dim_prov.copy()
    dim_prov["geo_id"], dim_prov["kode_prov"] = _kode(dim_prov["geo_id"]), _kode(dim_prov["kode_prov"])

    rw = mod("ranking_wilayah_komoditas", M02)
    rk = mod("ranking_komoditas", M02)
    cp, cprof, cring = mod("cluster_provinsi", M03), mod("cluster_profil", M03), mod("cluster_ringkasan", M03)
    cev, cdend = mod("cluster_evaluasi", M03), mod("cluster_dendrogram", M03)
    oamb, oep, ohb, oring = (mod("outlier_ambang", M04), mod("outlier_episode", M04), mod("outlier_hari_besar", M04),
                             mod("outlier_ringkasan", M04))
    al, aring = mod("alert_status", M05), mod("alert_ringkasan", M05)
    fpred, fmet, fterp = mod("forecast_prediksi", M01), mod("forecast_metrik", M01), mod("forecast_model_terpilih", M01)
    fback = None if tanpa_backtest else mod("forecast_backtest", M01)
    for d, kol in [(fpred, "is_model_terpilih")] + [(al, k) for k in ("ada_lonjakan", "ada_kenaikan_prakiraan", "harga_diimputasi", "harga_beku")]:
        d[kol] = d[kol].astype(bool)

    # --- tabel turunan -----------------------------------------------------------------------------------------
    # peta dan tabel di halaman lain memakai k yang direkomendasikan; pilihan k oleh pengguna hanya di halaman klaster
    klaster = (cp[cp["k_direkomendasikan"]][["provinsi", "klaster_kmeans"]]
               .merge(cring[cring["k_direkomendasikan"]][["klaster", "label"]]
                      .rename(columns={"klaster": "klaster_kmeans", "label": "klaster_label"}),
                      on="klaster_kmeans", how="left"))
    status_ringkas = al[al["provinsi"] != NASIONAL][KUNCI + ["status", "alasan", "catatan_kualitas", "perubahan_prakiraan_h5_pct",
                                                              "perubahan_prakiraan_h10_pct"]]
    wilayah = (rw.merge(dim_prov[["provinsi", "geo_id", "kode_prov"]], on="provinsi", how="left", validate="many_to_one")
                 .merge(status_ringkas, on=KUNCI, how="left", validate="one_to_one")
                 .merge(klaster, on="provinsi", how="left", validate="many_to_one"))

    ar = aring[aring["komoditas_id"].notna()].drop(columns=["komoditas", "tanggal", "model"])
    kom = (rk.merge(ar, on="komoditas_id", how="left", validate="one_to_one")
             .merge(fterp.rename(columns={"model": "model_prakiraan"}), on="komoditas_id", how="left", validate="one_to_one")
             .merge(oamb[["komoditas_id", "batas_atas_tau_pct", "porsi_lonjakan_latih_pct", "porsi_lonjakan_uji_pct"]],
                    on="komoditas_id", how="left", validate="one_to_one")
             .merge(oring[["komoditas_id", "n_episode", "provinsi_paling_sering", "bulan_tersering",
                           "porsi_episode_menjelang_hari_besar_pct"]], on="komoditas_id", how="left", validate="one_to_one"))

    prakiraan = fpred.reset_index(drop=True)       # SEMUA model: pengguna memilih model di aplikasi
    katalog_model = pd.DataFrame([
        {"model": m, **MODEL_INFO.get(m, {"nama_tampil": m, "jenis": "kandidat", "urutan": 99,
                                          "deskripsi": "(belum ada penjelasan; tambahkan di MODEL_INFO)"})}
        for m in prakiraan["model"].unique()]).sort_values("urutan").reset_index(drop=True)
    harga_terakhir_tgl = fitur["tanggal"].max()

    T = [
        Tabel("dim_komoditas", dim_kom, ["komoditas_id"], "Daftar komoditas (nama, kategori, satuan)", "clean.dim_komoditas"),
        Tabel("dim_provinsi", dim_prov, ["provinsi"], "Daftar provinsi dengan geo_id dan kode_prov untuk menghubungkan ke peta", "clean.dim_provinsi"),
        Tabel("peta_provinsi", geo, ["geo_id"], "Batas provinsi (GeoJSON per baris); versi FeatureCollection ada di peta_provinsi.geojson", "raw.raw_geo_provinsi"),
        Tabel("kalender", kalender, ["tanggal"], "Kalender hari libur dan jendela menjelang hari besar per tanggal (termasuk beberapa hari ke depan)", "features.fitur_kalender"),
        Tabel("harga_harian", fitur[KOLOM_HARGA_HARIAN], ["komoditas_id", "provinsi", "tanggal"],
              "Deret harga hari kerja per komoditas x provinsi (+ Nasional) untuk grafik tren", "features.fitur_harga", indeks=["tanggal"]),
        Tabel("komoditas_terkini", kom, ["komoditas_id"], "Kartu ringkasan per komoditas pada tanggal data terakhir: harga nasional, perubahan % dan Rp + arah, peringkat naik/turun/bergejolak, status peringatan, model, batas lonjakan",
              "modelling: ranking_komoditas, alert_ringkasan, forecast_model_terpilih, outlier_ambang, outlier_ringkasan"),
        Tabel("wilayah_terkini", wilayah, KUNCI, "Satu baris per komoditas x provinsi: harga, kelas_harga 1-5 (warna peta), peringkat termahal/termurah/naik/turun/bergejolak, perubahan % dan Rp, status_data, status Normal/Waspada/Siaga, klaster, geo_id",
              "modelling: ranking_wilayah_komoditas, alert_status, cluster_provinsi, cluster_ringkasan + clean.dim_provinsi", indeks=["geo_id"]),
        Tabel("prakiraan", prakiraan, ["komoditas_id", "provinsi", "model", "horizon"],
              "Prakiraan 10 hari kerja semua model (rentang 80%); is_model_terpilih menandai model rekomendasi per komoditas", "modelling.forecast_prediksi"),
        Tabel("katalog_model", katalog_model, ["model"], "Daftar model prakiraan: nama tampilan, jenis, dan penjelasan singkat untuk pilihan di aplikasi",
              "(dibuat saat memuat; sesuai modelling_01_forecasting)"),
        Tabel("akurasi_model", fmet, ["komoditas_id", "provinsi", "model", "horizon"],
              "MAE, RMSE, MAPE dan skill terhadap Naive pada masa uji", "modelling.forecast_metrik"),
        Tabel("status_peringatan", al, KUNCI, "Status peringatan dini (Normal/Waspada/Siaga) per seri, dengan alasan dan bukti", "modelling.alert_status"),
        Tabel("ringkasan_peringatan", aring, ["komoditas"], "Jumlah provinsi Normal/Waspada/Siaga per komoditas (+ baris semua komoditas)", "modelling.alert_ringkasan"),
        Tabel("lonjakan_ambang", oamb, ["komoditas_id"], "Batas lonjakan IQR (tau) per komoditas dan perbandingan laju lonjakan latih vs uji", "modelling.outlier_ambang"),
        Tabel("lonjakan_episode", oep, KUNCI + ["tanggal_awal"], "Semua episode lonjakan historis per komoditas x provinsi", "modelling.outlier_episode",
              indeks=["tanggal_awal"]),
        Tabel("efek_hari_besar", ohb, ["komoditas_id", "hari_besar"], "Peluang awal lonjakan di dalam vs di luar jendela menjelang hari besar", "modelling.outlier_hari_besar"),
        Tabel("klaster_provinsi",
              cp.merge(cring[["k", "klaster", "label"]].rename(columns={"klaster": "klaster_kmeans", "label": "klaster_label"}),
                       on=["k", "klaster_kmeans"], how="left", validate="many_to_one"),
              ["k", "provinsi"],
              "Klaster K-Means (utama) dan hierarki tiap provinsi beserta fitur dan silhouette", "modelling.cluster_provinsi"),
        Tabel("klaster_profil", cprof, ["k", "klaster", "komoditas"], "Profil harga rata-rata tiap klaster per komoditas (pusat klaster)", "modelling.cluster_profil"),
        Tabel("klaster_ringkasan", cring, ["k", "klaster"], "Label, anggota, dan ciri pembeda tiap klaster", "modelling.cluster_ringkasan"),
        Tabel("klaster_evaluasi", cev, ["k"], "Silhouette dan Davies-Bouldin untuk tiap jumlah klaster yang dicoba", "modelling.cluster_evaluasi"),
        Tabel("klaster_dendrogram", cdend, ["langkah"], "Matriks linkage hierarki (Ward) untuk menggambar dendrogram", "modelling.cluster_dendrogram"),
    ]
    if fback is not None:
        T.append(Tabel("backtest", fback, ["komoditas_id", "provinsi", "horizon", "tanggal_asal"],
                       "Prediksi vs aktual pada masa uji, semua model dalam format lebar (kolom prediksi_<model>), horizon 5 dan 10",
                       "modelling.forecast_backtest"))

    asal_tanggal = prakiraan["tanggal_asal"].max()
    train_end = pd.to_datetime(oamb["train_end"]).max()
    T.insert(0, Tabel("info_pembaruan", pd.DataFrame([{
        "kunci": "terkini", "tanggal_data_terakhir": harga_terakhir_tgl, "tanggal_asal_prakiraan": asal_tanggal, "train_end": train_end,
        "dimuat_pada": datetime.now().replace(microsecond=0), "sumber_pembacaan": "csv" if dari_csv else "postgresql",
        "riwayat_mulai": fitur["tanggal"].min()}]), ["kunci"], "Satu baris: kapan data dan prakiraan terakhir, kapan dimuat (untuk label 'data per ...')",
        "(dihitung saat memuat)"))
    T.insert(1, Tabel("katalog_tabel", pd.DataFrame(), ["tabel"], "Kamus tabel serving: deskripsi, sumber, kunci, jumlah baris dan kolom", "(dihitung saat memuat)"))
    # katalog diisi sesudah semua tabel ada (termasuk dirinya sendiri)
    isi = [{"tabel": t.nama, "deskripsi": t.deskripsi, "sumber": t.sumber, "kunci": ", ".join(t.kunci),
            "jumlah_baris": len(t.df), "jumlah_kolom": t.df.shape[1]} for t in T if t.nama != "katalog_tabel"]
    isi.insert(1, {"tabel": "katalog_tabel", "deskripsi": T[1].deskripsi, "sumber": T[1].sumber, "kunci": "tabel",
                   "jumlah_baris": len(T), "jumlah_kolom": 6})
    T[1].df = pd.DataFrame(isi)
    return T


# ----------------------------------------------------------------------------- pemeriksaan sebelum muat
def periksa_sebelum(T: list, geo_ids: set, rep: dict) -> bool:
    tb = {t.nama: t.df for t in T}
    tgl_harga = tb["harga_harian"]["tanggal"].max()
    w, s = tb["wilayah_terkini"], tb["status_peringatan"]
    hh = tb["harga_harian"]
    n_kom = tb["dim_komoditas"]["komoditas_id"].nunique()
    n_prov = hh.loc[hh["provinsi"] != NASIONAL, "provinsi"].nunique()
    cek_status = w.merge(s[KUNCI + ["status"]], on=KUNCI, how="left", suffixes=("", "_s"))
    kom = tb["komoditas_terkini"]

    def kunci_ok(t: Tabel) -> bool:
        d = t.df[t.kunci]
        return bool(not d.isna().any().any() and not d.duplicated().any())

    kritis = {
        "semua tabel tidak kosong": all(len(t.df) > 0 for t in T),
        "kunci tiap tabel terisi dan unik (calon primary key)": all(kunci_ok(t) for t in T),
        "tanggal konsisten: harga terakhir = ranking = status lonjakan = peringatan = asal prakiraan": bool(
            w["tanggal"].nunique() == 1 and w["tanggal"].iloc[0] == tgl_harga == s["tanggal"].max()
            == tb["prakiraan"]["tanggal_asal"].max() == tb["info_pembaruan"]["tanggal_asal_prakiraan"].iloc[0]),
        "wilayah_terkini = komoditas x provinsi (tanpa Nasional)": bool(len(w) == n_kom * n_prov and not (w["provinsi"] == NASIONAL).any()),
        "wilayah_terkini: status, klaster, dan geo_id terisi untuk semua baris": bool(
            w[["status", "klaster_kmeans", "geo_id"]].notna().all().all()),
        "klaster: tiap k punya semua provinsi dan tepat k klaster": bool(
            tb["klaster_provinsi"].groupby("k").agg(n=("provinsi", "nunique"), kl=("klaster_kmeans", "nunique"))
            .pipe(lambda d: (d["n"] == n_prov).all() and (d.index == d["kl"]).all())),
        "klaster: tepat satu k direkomendasikan": bool(
            tb["klaster_ringkasan"].loc[tb["klaster_ringkasan"]["k_direkomendasikan"], "k"].nunique() == 1),
        "geo_id wilayah_terkini ada di peta_provinsi": bool(set(w["geo_id"].dropna()) <= geo_ids),
        "status hanya Normal / Waspada / Siaga": bool(set(s["status"]) <= STATUS_VALID and set(w["status"]) <= STATUS_VALID),
        "status di wilayah_terkini = status_peringatan": bool((cek_status["status"] == cek_status["status_s"]).all()),
        "komoditas_terkini: Normal + Waspada + Siaga = jumlah provinsi": bool(
            ((kom["n_normal"] + kom["n_waspada"] + kom["n_siaga"]) == kom["n_provinsi"]).all() and len(kom) == n_kom),
        "prakiraan memuat semua model untuk semua seri, dengan tepat satu model rekomendasi per seri": bool(
            tb["prakiraan"].groupby(KUNCI)["model"].nunique().eq(tb["prakiraan"]["model"].nunique()).all()
            and tb["prakiraan"].groupby(KUNCI)["is_model_terpilih"].sum().eq(tb["prakiraan"]["horizon"].nunique()).all()
            and "naive" in set(tb["prakiraan"]["model"])),
        "katalog_model memuat semua model pada prakiraan, akurasi_model, dan backtest": bool(
            set(tb["prakiraan"]["model"]) == set(tb["katalog_model"]["model"]) == set(tb["akurasi_model"]["model"])
            and (("backtest" not in tb)
                 or {c.replace("prediksi_", "") for c in tb["backtest"].columns if c.startswith("prediksi_")} == set(tb["katalog_model"]["model"]))),
        "peta_provinsi: geometri terisi": bool(tb["peta_provinsi"]["geometry_json"].notna().all()),
    }
    periode = ("harian", "mingguan", "bulanan")
    kolom_rank_w = (["kelas_harga", "status_data"]
                    + [f"{p}_{n}" for p in ("rank_naik", "rank_turun", "arah") for n in periode]
                    + [f"perubahan_{n}_{u}" for n in periode for u in ("pct", "rp")])
    kolom_rank_k = [f"{p}_{n}" for p in ("rank_naik", "rank_turun", "arah") for n in ("harian", "mingguan", "bulanan")]
    kritis["wilayah_terkini: kolom untuk peta dan top 5 ada (kelas_harga, status_data, rank_naik/turun, arah, perubahan)"] = bool(
        all(c in w.columns for c in kolom_rank_w)
        and w["kelas_harga"].between(1, 5).all() and w["status_data"].isin({"Update", "Tidak update"}).all())
    kritis["komoditas_terkini: kolom peringkat naik/turun dan arah ada"] = bool(all(c in kom.columns for c in kolom_rank_k))
    kritis["wilayah_terkini dan komoditas_terkini tanpa kolom bersufiks _x/_y (tabrakan nama kolom saat merge)"] = bool(
        not [c for d in (w, kom) for c in d.columns if c.endswith(("_x", "_y"))])
    ukuran_mb = {t.nama: t.df.memory_usage(deep=False).sum() / 1e6 for t in T}
    peringatan = {
        "provinsi pada peta tanpa data harga (bukan kesalahan: provinsi baru/tidak dipantau)": int(len(geo_ids - set(w["geo_id"].dropna()))),
        "tabel dengan kolom 100% kosong": int(sum(bool(t.df.shape[0] and t.df.isna().all().any()) for t in T)),
        "model prakiraan tidak mengalahkan Naive (komoditas)": int((~kom["model_mengalahkan_naive"].astype(bool)).sum()),
    }
    rep["pemeriksaan_kritis_sebelum"] = {k: bool(v) for k, v in kritis.items()}
    rep["peringatan"] = peringatan
    rep["baris_per_tabel"] = {t.nama: len(t.df) for t in T}
    for k, v in kritis.items():
        print(("  OK   " if v else "  GAGAL ") + k)
    for k, v in peringatan.items():
        if v:
            print(f"  ! peringatan: {k}: {v}")
    return all(kritis.values())


# ----------------------------------------------------------------------------- tulis
def _untuk_sql(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    for c in d.select_dtypes("datetime").columns:
        d[c] = d[c].dt.date if c.startswith("tanggal") or c in ("train_end", "riwayat_mulai") else d[c]
    return d


def _kutip(teks: str) -> str:
    return teks.replace("'", "''")


def tulis_db(T: list) -> dict:
    """Tulis ke schema sementara + PK + indeks + komentar; kembalikan jumlah baris hasil COUNT(*) per tabel."""
    from db import get_engine
    from sqlalchemy import text
    eng = get_engine()
    with eng.begin() as con:
        con.execute(text(f"DROP SCHEMA IF EXISTS {SKEMA_STG} CASCADE"))
        con.execute(text(f"CREATE SCHEMA {SKEMA_STG}"))
    for t in T:
        _untuk_sql(t.df).to_sql(t.nama, eng, schema=SKEMA_STG, if_exists="replace", index=False, chunksize=10000)
        with eng.begin() as con:
            kolom_pk = ", ".join(f'"{k}"' for k in t.kunci)
            con.execute(text(f'ALTER TABLE {SKEMA_STG}."{t.nama}" ADD PRIMARY KEY ({kolom_pk})'))
            for k in t.indeks:
                con.execute(text(f'CREATE INDEX "ix_{t.nama}_{k}" ON {SKEMA_STG}."{t.nama}" ("{k}")'))
            con.execute(text(f"COMMENT ON TABLE {SKEMA_STG}.\"{t.nama}\" IS '{_kutip(t.deskripsi)}'"))
        print(f"  {SKEMA_STG}.{t.nama:<22} {len(t.df):>8} baris x {t.df.shape[1]} kolom")
    with eng.connect() as con:
        hitung = {t.nama: int(con.execute(text(f'SELECT COUNT(*) FROM {SKEMA_STG}."{t.nama}"')).scalar()) for t in T}
    return {"engine": eng, "hitung": hitung}


def ganti_db(eng) -> None:
    from sqlalchemy import text
    with eng.begin() as con:     # satu transaksi: aplikasi melihat schema lama atau schema baru, tidak pernah setengah jadi
        con.execute(text(f"DROP SCHEMA IF EXISTS {SKEMA} CASCADE"))
        con.execute(text(f"ALTER SCHEMA {SKEMA_STG} RENAME TO {SKEMA}"))


def tulis_csv(T: list, geo: pd.DataFrame, rep: dict) -> dict:
    """Tulis paket CSV ke folder sementara; kembalikan jumlah baris hasil membaca ulang file."""
    if BUNDLE_TMP.exists():
        shutil.rmtree(BUNDLE_TMP)
    BUNDLE_TMP.mkdir(parents=True)
    hitung = {}
    for t in T:
        out = t.df.copy()
        for c in out.select_dtypes("datetime").columns:
            fmt = "%Y-%m-%d" if (c.startswith("tanggal") or c in ("train_end", "riwayat_mulai")) else "%Y-%m-%d %H:%M:%S"
            out[c] = out[c].dt.strftime(fmt)
        out.to_csv(BUNDLE_TMP / f"{t.nama}.csv", index=False, encoding="utf-8")
        hitung[t.nama] = int(sum(len(c) for c in pd.read_csv(BUNDLE_TMP / f"{t.nama}.csv", usecols=[0], chunksize=100000)))
    (BUNDLE_TMP / "peta_provinsi.geojson").write_text(json.dumps(geojson_dari(geo), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    ukuran = {t.nama: (BUNDLE_TMP / f"{t.nama}.csv").stat().st_size / 1e6 for t in T}
    rep["ukuran_csv_mb"] = {k: round(v, 2) for k, v in ukuran.items()}
    rep["ukuran_paket_mb"] = round(sum(ukuran.values()) + (BUNDLE_TMP / "peta_provinsi.geojson").stat().st_size / 1e6, 2)
    return hitung


def ganti_csv() -> None:
    if BUNDLE_OLD.exists():
        shutil.rmtree(BUNDLE_OLD)
    if BUNDLE_DIR.exists():
        BUNDLE_DIR.rename(BUNDLE_OLD)
    BUNDLE_TMP.rename(BUNDLE_DIR)
    if BUNDLE_OLD.exists():
        shutil.rmtree(BUNDLE_OLD)


def tulis_manifest(T: list, rep: dict, ke_db: bool) -> None:
    ukuran = rep["ukuran_csv_mb"]
    manifest = {
        "dimuat_pada": datetime.now().isoformat(timespec="seconds"),
        "sumber_pembacaan": rep["sumber_pembacaan"], "schema_database": SKEMA if ke_db else None,
        "tanggal_data_terakhir": str(T[0].df["tanggal_data_terakhir"].iloc[0].date()),
        "tanggal_asal_prakiraan": str(T[0].df["tanggal_asal_prakiraan"].iloc[0].date()),
        "ukuran_paket_mb": rep["ukuran_paket_mb"],
        "tabel": {t.nama: {"baris": len(t.df), "kolom": t.df.shape[1], "ukuran_csv_mb": ukuran[t.nama], "kunci": t.kunci,
                           "deskripsi": t.deskripsi, "sumber": t.sumber} for t in T},
        "berkas_lain": ["peta_provinsi.geojson", "load_manifest.json"],
    }
    (BUNDLE_TMP / "load_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis paket CSV, tidak ke PostgreSQL")
    ap.add_argument("--riwayat-mulai", default=None, help="batasi harga_harian mulai tanggal ini (YYYY-MM-DD) agar paket lebih kecil")
    ap.add_argument("--tanpa-backtest", action="store_true", help="jangan sertakan tabel backtest (±7 MB)")
    a = ap.parse_args()
    ke_db = not (a.dari_csv or a.tanpa_db)
    rep = {"sumber_pembacaan": "csv" if a.dari_csv else "postgresql", "ke_database": ke_db}

    print(f"Membaca {'CSV data/processed' if a.dari_csv else 'PostgreSQL (clean, features, modelling)'} ...")
    T = susun(a.dari_csv, a.riwayat_mulai, a.tanpa_backtest)
    geo = baca_geo(a.dari_csv)
    print(f"{len(T)} tabel serving disusun | data terakhir {T[0].df['tanggal_data_terakhir'].iloc[0].date()}")

    print("\nPemeriksaan sebelum muat:")
    if not periksa_sebelum(T, set(geo["geo_id"].dropna()), rep):
        (cm.CSV_DIR / "quality_report_load.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        sys.exit("\nPEMERIKSAAN SEBELUM MUAT GAGAL - data serving yang lama tidak diubah.")

    print("\nMenulis paket CSV (sementara) ...")
    hitung_csv = tulis_csv(T, geo, rep)
    tulis_manifest(T, rep, ke_db)
    kritis_sesudah = {"jumlah baris CSV = jumlah baris yang dibangun (semua tabel)": all(hitung_csv[t.nama] == len(t.df) for t in T)}
    eng = None
    if ke_db:
        print("\nMenulis schema serving_stg (sementara) ...")
        hasil_db = tulis_db(T)
        eng = hasil_db["engine"]
        kritis_sesudah["jumlah baris di database = jumlah baris yang dibangun (semua tabel)"] = all(hasil_db["hitung"][t.nama] == len(t.df) for t in T)
    peringatan_ukuran = {
        f"file CSV > {BATAS_FILE_MB} MB": [k for k, v in rep["ukuran_csv_mb"].items() if v > BATAS_FILE_MB],
        f"paket CSV > {BATAS_BUNDLE_MB} MB": int(rep["ukuran_paket_mb"] > BATAS_BUNDLE_MB),
    }
    rep["pemeriksaan_kritis_sesudah"] = {k: bool(v) for k, v in kritis_sesudah.items()}
    rep["peringatan_ukuran"] = peringatan_ukuran

    print("\nPemeriksaan sesudah menulis (sebelum diganti):")
    for k, v in kritis_sesudah.items():
        print(("  OK   " if v else "  GAGAL ") + k)
    for k, v in peringatan_ukuran.items():
        if v:
            print(f"  ! peringatan: {k}: {v}")
    if not all(kritis_sesudah.values()):
        (cm.CSV_DIR / "quality_report_load.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        sys.exit("\nREKONSILIASI MUAT GAGAL - data serving yang lama tidak diubah (sisa sementara akan dihapus pada muat berikutnya).")

    ganti_csv()
    if ke_db:
        ganti_db(eng)
    rep["selesai_pada"] = datetime.now().isoformat(timespec="seconds")
    (cm.CSV_DIR / "quality_report_load.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\nLoad selesai: {len(T)} tabel -> {BUNDLE_DIR.relative_to(config.ROOT)}/ ({rep['ukuran_paket_mb']} MB)"
          + (f" dan PostgreSQL schema {SKEMA}" if ke_db else " (tanpa database)"))


if __name__ == "__main__":
    main()
