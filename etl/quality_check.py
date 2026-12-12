"""QUALITY CHECK - audit akhir data serving sebelum dipakai aplikasi Streamlit.

Tahap terakhir batch pipeline (PPT: Load -> Quality Check -> Web Streamlit). Dijalankan SESUDAH load_serving:
    feature_engineering -> modelling_01..05 (run_modelling.py) -> load_serving -> quality_check -> Streamlit

Beda dengan pemeriksaan di tahap lain (semuanya tetap dipakai, tidak diganti):
    quality_gate.py              data hasil transform (schema clean)
    feature_engineering.py       fitur (quality_report_fe.json)
    modelling_0X                 tiap keluaran pemodelan (quality_report_<nama>.json)
    load_serving.py              rekonsiliasi saat memuat (baris dan kunci)
  Di sini yang diperiksa adalah HASIL AKHIR yang dibaca aplikasi, secara independen: nilai dihitung ulang dari tabel serving
  sendiri, dicocokkan dengan hulu (clean.fact_harga_harian), dan dicoba lewat simulasi tampilan aplikasi. Jadi kesalahan yang
  lolos dari tahap sebelumnya (atau muncul saat memuat) tertangkap sebelum pengguna melihatnya.

Masukan  : paket serving: PostgreSQL schema `serving` atau data/serving/*.csv (--dari-csv)
           pembanding hulu: clean.fact_harga_harian, modelling.alert_status, modelling.forecast_prediksi
           (PostgreSQL atau CSV di data/processed/); jika tidak ada, rekonsiliasi hulu dilewati dengan peringatan.
Keluaran : data/processed/quality_check_last_run.json   hasil lengkap + metrik + riwayat 30 run terakhir
           data/processed/quality_check_hasil.csv       satu baris per pemeriksaan (+ PostgreSQL schema `quality` bila tanpa --dari-csv)
           data/serving/kualitas_data.csv               salinan hasil agar aplikasi bisa menampilkan "kualitas data" (--tanpa-salin-serving: tidak)
Kode keluar: 1 jika ada pemeriksaan KRITIS yang gagal (data jangan dipakai / jangan di-deploy), selain itu 0.

Tingkat
  kritis      : gagal -> kode keluar 1. Data salah atau tidak lengkap sehingga aplikasi bisa menampilkan hal keliru.
  peringatan  : gagal -> dicatat dan ditampilkan, kode keluar tetap 0. Perlu dilihat manusia (data usang, banyak harga diimputasi, dst.).
  info        : angka untuk dibaca (mis. berapa provinsi yang naik), tidak dinilai.

Tujuh kelompok pemeriksaan
  KLP kelengkapan      tabel, kolom yang dipakai aplikasi, jumlah baris vs manifest dan katalog, kunci unik, kolom kosong
  VAL validitas        rentang nilai (harga > 0, kelas 1-5, persen 0-100), nilai kategori, prakiraan masuk akal, tanggal terbaca
  SGR kesegaran        data terakhir tidak usang (hari kerja efektif, memperhitungkan hari libur), semua tabel satu tanggal
  KON konsistensi      angka dihitung ulang dari harga_harian: harga, perubahan % dan Rp, peringkat, kelas harga, jumlah status,
                       aturan status Normal/Waspada/Siaga, batas lonjakan, klaster, model terpilih
  REK rekonsiliasi     serving = clean.fact_harga_harian (baris dan harga hari kerja sama persis); alert dan prakiraan = hulu
  KWJ kewajaran        lonjakan harian ekstrem, porsi harga diimputasi/beku, perbandingan dengan run sebelumnya, kualitas model
  APP kontrak aplikasi simulasi peta, top 5 termahal/termurah/naik/turun, kartu komoditas, ranking komoditas, prakiraan

Cara menjalankan (dari root repo):
    python etl/quality_check.py                  # baca PostgreSQL (schema serving), tulis JSON/CSV + schema quality
    python etl/quality_check.py --dari-csv       # baca data/serving/*.csv, tulis JSON/CSV saja
    python etl/quality_check.py --dari-csv --tanpa-hulu               # lewati rekonsiliasi hulu (mis. hanya ada paket serving)
    python etl/quality_check.py --dari-csv --serving-dir path/ke/paket --tanpa-simpan   # uji paket lain tanpa menulis laporan
"""
import argparse
import json
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import config  # noqa: E402
import modelling_common as cm  # noqa: E402

# ----------------------------------------------------------------------------- parameter
SERVING_DIR = config.ROOT / "data" / "serving"
LAPORAN_JSON = config.PROCESSED_DIR / "quality_check_last_run.json"
LAPORAN_CSV = "quality_check_hasil"
SKEMA_SERVING, SKEMA_QC = "serving", "quality"
NASIONAL = "Nasional"
RIWAYAT_MAKS = 30
N_KELAS = 5                     # harus sama dengan N_KELAS di modelling_02_ranking.py
HORIZON = 10                    # harus sama dengan HORIZON di modelling_01_forecasting.py
TOP_N = 5
RTOL, ATOL = 1e-9, 1e-6         # toleransi pencocokan angka desimal (hasil baca-tulis CSV)
STATUS = {"Normal", "Waspada", "Siaga"}
ARAH = {"naik", "turun", "tetap"}
STATUS_RELATIF = {"Di atas nasional", "Di bawah nasional", "Sekitar nasional"}
STATUS_DATA = {"Update", "Tidak update"}
INDEKS_RELATIF_WAJAR = (20, 300)
LONJAKAN_HARIAN_EKSTREM_PCT = 30.0    # |perubahan harian| di atas ini pada hari terakhir -> peringatan
BATAS_IMPUTASI_BEKU_PERINGATAN = 25.0  # % seri hari terakhir berharga diimputasi/beku
BATAS_IMPUTASI_BEKU_KRITIS = 50.0
BATAS_WASPADA_SIAGA_PERINGATAN = 50.0  # % seri berstatus Waspada/Siaga (terlalu banyak = curiga ambang/data)
HARI_KERJA_USANG_PERINGATAN = 1        # selisih hari kerja efektif (tanpa libur) > ini -> peringatan
HARI_KERJA_USANG_KRITIS = 7
UMUR_PAKET_HARI_PERINGATAN = 3         # paket serving dimuat lebih dari ini hari lalu -> peringatan
TURUN_BARIS_PERINGATAN, TURUN_BARIS_KRITIS = 0.0, 0.05   # penurunan jumlah baris harga_harian vs run sebelumnya
GESER_HARGA_NASIONAL_PERINGATAN = 0.25
PROGNOSIS_EKSTREM_PCT = 50.0           # |perubahan prakiraan h10| model terpilih di atas ini -> peringatan
SILHOUETTE_LEMAH = 0.25

P3 = ("harian", "mingguan", "bulanan")
LAG = {"harian": 1, "mingguan": 5, "bulanan": 20}

TABEL_WAJIB = ["info_pembaruan", "katalog_tabel", "dim_komoditas", "dim_provinsi", "peta_provinsi", "kalender", "harga_harian",
               "komoditas_terkini", "wilayah_terkini", "prakiraan", "katalog_model", "akurasi_model", "status_peringatan",
               "ringkasan_peringatan", "lonjakan_ambang", "lonjakan_episode", "efek_hari_besar", "klaster_provinsi",
               "klaster_profil", "klaster_ringkasan", "klaster_evaluasi", "klaster_dendrogram"]
TABEL_OPSIONAL = ["backtest"]            # tidak ada jika load_serving dijalankan dengan --tanpa-backtest

_PER = lambda *aw: [f"{a}_{p}" for a in aw for p in P3]  # noqa: E731
# kolom yang dipakai aplikasi (kontrak antara pipeline dan Streamlit)
KONTRAK = {
    "info_pembaruan": ["tanggal_data_terakhir", "tanggal_asal_prakiraan", "dimuat_pada"],
    "dim_komoditas": ["komoditas_id", "komoditas", "satuan"],
    "dim_provinsi": ["provinsi", "geo_id"],
    "peta_provinsi": ["geo_id", "provinsi", "geometry_json"],
    "harga_harian": ["tanggal", "komoditas_id", "provinsi", "harga", "ma_20", "ret_1_pct", "ret_5_pct",
                     "indeks_relatif_nasional", "is_imputed", "is_stale", "is_lonjakan", "tau_pct"],
    "komoditas_terkini": (["tanggal", "komoditas_id", "komoditas", "harga_nasional_rp", "volatilitas_20h_pct", "rank_bergejolak",
                           "n_provinsi", "n_normal", "n_waspada", "n_siaga", "status_nasional", "model_prakiraan",
                           "batas_atas_tau_pct", "harga_diimputasi", "harga_beku"]
                          + [f"perubahan_{p}_{u}" for p in P3 for u in ("pct", "rp")] + _PER("arah", "rank_naik", "rank_turun")),
    "wilayah_terkini": (["tanggal", "komoditas_id", "komoditas", "provinsi", "harga", "harga_nasional", "indeks_relatif_nasional",
                         "status_relatif", "volatilitas_20h_pct", "rank_termahal", "rank_termurah", "rank_bergejolak",
                         "jumlah_wilayah", "kelas_harga", "status_data", "harga_diimputasi", "harga_beku", "geo_id", "status",
                         "alasan", "klaster_kmeans", "klaster_label"]
                        + [f"perubahan_{p}_{u}" for p in P3 for u in ("pct", "rp")] + _PER("arah", "rank_naik", "rank_turun")),
    "prakiraan": ["komoditas_id", "provinsi", "model", "horizon", "tanggal_asal", "tanggal_target", "harga_terakhir", "yhat",
                  "yhat_bawah", "yhat_atas", "is_model_terpilih"],
    "akurasi_model": ["komoditas_id", "provinsi", "model", "horizon", "mae", "rmse", "mape_pct", "skill_mae_pct"],
    "status_peringatan": ["tanggal", "komoditas_id", "provinsi", "status", "ada_lonjakan", "ada_kenaikan_prakiraan",
                          "harga_terakhir", "tau_pct", "harga_diimputasi", "harga_beku"],
    "ringkasan_peringatan": ["komoditas_id", "n_provinsi", "n_normal", "n_waspada", "n_siaga", "porsi_waspada_siaga_pct"],
    "lonjakan_ambang": ["komoditas_id", "q1", "q3", "iqr", "batas_atas_tau_pct", "porsi_lonjakan_latih_pct", "porsi_lonjakan_uji_pct"],
    "lonjakan_episode": ["komoditas_id", "provinsi", "tanggal_awal", "tanggal_akhir", "puncak_ret_5_pct"],
    "klaster_provinsi": ["k", "provinsi", "klaster_kmeans", "silhouette", "k_direkomendasikan", "klaster_label"],
    "kalender": ["tanggal", "is_hari_libur"],
}


# ----------------------------------------------------------------------------- pencatat hasil
class Pemeriksa:
    def __init__(self):
        self.hasil = []
        self._dimensi = None

    def mulai(self, kode: str, judul: str) -> None:
        self._dimensi = (kode, judul)
        print(f"\n[{kode}] {judul}")

    def _tambah(self, kode, nama, tingkat, status, detail):
        d, _ = self._dimensi
        self.hasil.append({"kode": kode, "dimensi": d, "pemeriksaan": nama, "tingkat": tingkat, "status": status, "detail": detail})
        tanda = {"OK": "OK        ", "GAGAL": "GAGAL     ", "PERINGATAN": "PERINGATAN", "INFO": "info      "}[status]
        print(f"  {tanda} {kode} {nama}" + (f"\n             -> {detail}" if detail and status != "OK" else ""))

    def cek(self, kode: str, nama: str, ok, detail: str = "", tingkat: str = "kritis") -> None:
        ok = bool(ok)
        self._tambah(kode, nama, tingkat, "OK" if ok else ("GAGAL" if tingkat == "kritis" else "PERINGATAN"), detail)

    def info(self, kode: str, nama: str, detail: str) -> None:
        self._tambah(kode, nama, "info", "INFO", detail)

    def gagal_teknis(self, kode: str, nama: str, alasan: str) -> None:
        self._tambah(kode, nama, "kritis", "GAGAL", alasan)

    def hitung(self) -> dict:
        s = pd.Series([h["status"] for h in self.hasil])
        return {"ok": int((s == "OK").sum()), "gagal_kritis": int((s == "GAGAL").sum()),
                "peringatan": int((s == "PERINGATAN").sum()), "info": int((s == "INFO").sum())}


def _mirip(a, b) -> bool:
    """Semua pasangan angka sama dalam toleransi (NaN dianggap sama dengan NaN)."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return bool(a.shape == b.shape and np.allclose(a, b, rtol=RTOL, atol=ATOL, equal_nan=True))


def _bool(s: pd.Series) -> pd.Series:
    if s.dtype == bool:
        return s
    return s.map({True: True, False: False, "True": True, "False": False, "true": True, "false": False}).fillna(False).astype(bool)


def _contoh(items, n: int = 5) -> str:
    items = list(items)
    return ", ".join(map(str, items[:n])) + (f" ... (+{len(items) - n} lagi)" if len(items) > n else "")


# ----------------------------------------------------------------------------- baca masukan
def baca_serving(nama: str, dari_csv: bool, serving_dir: Path):
    """Baca satu tabel serving; kembalikan None jika tidak ada."""
    try:
        if dari_csv:
            path = serving_dir / f"{nama}.csv"
            if not path.exists():
                return None
            d = pd.read_csv(path)
        else:
            d = cm._baca(nama, False, None, skema=SKEMA_SERVING)
    except Exception:
        return None
    for c in d.columns:
        if c.startswith("tanggal") or c in ("train_end", "riwayat_mulai", "dimuat_pada"):
            d[c] = pd.to_datetime(d[c], errors="coerce")
    return d


def baca_hulu(nama: str, dari_csv: bool, skema: str, kolom=None):
    """Baca tabel hulu (clean / modelling); None jika tidak ada."""
    try:
        if dari_csv:
            path = cm.CSV_DIR / f"{nama}.csv"
            if not path.exists():
                return None
            return pd.read_csv(path, usecols=kolom)
        return cm._baca(nama, False, kolom, skema=skema)
    except (Exception, SystemExit):
        return None


# ----------------------------------------------------------------------------- KLP kelengkapan
def periksa_kelengkapan(p: Pemeriksa, S: dict, ctx: dict) -> None:
    hilang = [t for t in TABEL_WAJIB if t not in S]
    p.cek("KLP-01", "semua tabel serving wajib ada", not hilang, f"tidak ada: {_contoh(hilang)}")
    p.cek("KLP-02", "tidak ada tabel kosong", all(len(d) > 0 for d in S.values()),
          f"kosong: {_contoh(t for t, d in S.items() if len(d) == 0)}")
    kurang = {t: [c for c in kol if c not in S[t].columns] for t, kol in KONTRAK.items() if t in S}
    kurang = {t: v for t, v in kurang.items() if v}
    p.cek("KLP-03", "semua kolom yang dipakai aplikasi ada", not kurang,
          "; ".join(f"{t}: {_contoh(v, 4)}" for t, v in kurang.items()))
    ctx["kolom_lengkap"] = not kurang and not hilang

    manifest = ctx.get("manifest")
    kat = S.get("katalog_tabel")
    salah = []
    if manifest is not None:
        salah += [f"{t} (manifest {m['baris']} != {len(S[t])})" for t, m in manifest["tabel"].items()
                  if t in S and m["baris"] != len(S[t])]
        salah += [f"{t} (ada di manifest, tidak di serving)" for t in manifest["tabel"] if t not in S]
    if kat is not None:
        salah += [f"{r.tabel} (katalog {r.jumlah_baris} != {len(S[r.tabel])})" for r in kat.itertuples()
                  if r.tabel in S and int(r.jumlah_baris) != len(S[r.tabel])]
    if manifest is None:
        p.cek("KLP-04", "jumlah baris tiap tabel = manifest dan katalog", not salah and kat is not None,
              "load_manifest.json tidak ditemukan; hanya katalog yang dibandingkan" + (f"; {_contoh(salah)}" if salah else ""),
              tingkat="peringatan")
    else:
        p.cek("KLP-04", "jumlah baris tiap tabel = manifest dan katalog", not salah and kat is not None, _contoh(salah))

    masalah = []
    if kat is not None:
        for r in kat.itertuples():
            if r.tabel not in S:
                continue
            kunci = [k.strip() for k in str(r.kunci).split(",")]
            d = S[r.tabel]
            if not all(k in d.columns for k in kunci):
                masalah.append(f"{r.tabel} (kolom kunci tidak ada)")
            elif d[kunci].isna().any().any() or d.duplicated(kunci).any():
                masalah.append(f"{r.tabel} (kunci kosong atau ganda)")
    p.cek("KLP-05", "kunci tiap tabel (sesuai katalog_tabel) terisi dan unik", kat is not None and not masalah, _contoh(masalah))

    gj_path = ctx["serving_dir"] / "peta_provinsi.geojson"
    if gj_path.exists() and "peta_provinsi" in S:
        gj = json.loads(gj_path.read_text(encoding="utf-8"))
        ids = {str(f.get("id")) for f in gj.get("features", [])}
        ok = len(gj.get("features", [])) == len(S["peta_provinsi"]) and ids == {str(x).removesuffix(".0") for x in S["peta_provinsi"]["geo_id"]}
        p.cek("KLP-06", "peta_provinsi.geojson valid: jumlah fitur dan id = tabel peta_provinsi", ok)
    else:
        p.cek("KLP-06", "peta_provinsi.geojson valid: jumlah fitur dan id = tabel peta_provinsi", False,
              "peta_provinsi.geojson tidak ditemukan di folder paket (peta tidak bisa digambar)", tingkat="peringatan")

    kosong = [f"{t}.{c}" for t, d in S.items() if len(d) for c in d.columns if d[c].isna().all()]
    p.cek("KLP-07", "tidak ada kolom yang seluruhnya kosong", not kosong, _contoh(kosong, 6), tingkat="peringatan")

    hh = S["harga_harian"]
    akhir = hh[hh["tanggal"] == ctx["tgl_akhir"]]
    seri_semua = set(map(tuple, hh[["komoditas_id", "provinsi"]].drop_duplicates().values))
    seri_akhir = set(map(tuple, akhir[["komoditas_id", "provinsi"]].values))
    p.cek("KLP-08", "semua seri (komoditas x provinsi + Nasional) punya harga pada tanggal terakhir", seri_semua == seri_akhir,
          f"hilang pada {ctx['tgl_akhir'].date()}: {_contoh(sorted(seri_semua - seri_akhir))}")
    p.cek("KLP-09", "jumlah komoditas di harga_harian = dim_komoditas",
          set(hh["komoditas_id"]) == set(S["dim_komoditas"]["komoditas_id"]))


# ----------------------------------------------------------------------------- VAL validitas
def periksa_validitas(p: Pemeriksa, S: dict, ctx: dict) -> None:
    hh, w, k = S["harga_harian"], S["wilayah_terkini"], S["komoditas_terkini"]
    harga_ok = all(d[c].notna().all() and (d[c] > 0).all() for d, c in ((hh, "harga"), (w, "harga"), (k, "harga_nasional_rp")))
    p.cek("VAL-01", "harga terisi dan > 0 (harga_harian, wilayah_terkini, komoditas_terkini)", harga_ok)

    lo, hi = INDEKS_RELATIF_WAJAR
    luar = int((~hh["indeks_relatif_nasional"].between(lo, hi)).sum()) + int((~w["indeks_relatif_nasional"].between(lo, hi)).sum())
    p.cek("VAL-02", f"indeks relatif nasional wajar ({lo}-{hi})", luar == 0, f"{luar} nilai di luar rentang", tingkat="peringatan")

    sp = S["status_peringatan"]
    kat_salah = []
    for nama, s, valid in [("status_peringatan.status", sp["status"], STATUS), ("wilayah_terkini.status", w["status"], STATUS),
                           ("wilayah_terkini.status_relatif", w["status_relatif"], STATUS_RELATIF),
                           ("wilayah_terkini.status_data", w["status_data"], STATUS_DATA)] \
            + [(f"{t}.arah_{n}", d[f"arah_{n}"], ARAH) for t, d in (("wilayah_terkini", w), ("komoditas_terkini", k)) for n in P3]:
        if not set(s.dropna().unique()) <= valid or s.isna().any():
            kat_salah.append(nama)
    p.cek("VAL-03", "nilai kategori valid (status, arah, status_relatif, status_data)", not kat_salah, _contoh(kat_salah))

    rank_w = [c for c in w.columns if c.startswith("rank_")]
    rank_k = [c for c in k.columns if c.startswith("rank_")]
    salah = [c for c in rank_w if not (w[c].between(1, w["jumlah_wilayah"]).all())]
    salah += [f"komoditas_terkini.{c}" for c in rank_k if not k[c].between(1, len(k)).all()]
    salah += ["kelas_harga"] if not w["kelas_harga"].between(1, N_KELAS).all() else []
    p.cek("VAL-04", f"peringkat dalam 1..jumlah wilayah/komoditas dan kelas_harga 1..{N_KELAS}", not salah, _contoh(salah))

    pr = S["prakiraan"]
    eps = 1e-6
    ok = (pr["yhat"].notna().all() and (pr["yhat"] > 0).all()
          and (pr["yhat_bawah"] <= pr["yhat"] + eps).all() and (pr["yhat"] <= pr["yhat_atas"] + eps).all()
          and pr["horizon"].between(1, HORIZON).all() and (pr["tanggal_target"] > pr["tanggal_asal"]).all())
    p.cek("VAL-05", f"prakiraan: yhat > 0, bawah <= yhat <= atas, horizon 1..{HORIZON}, target setelah asal", ok)

    ak = S["akurasi_model"].dropna(subset=["mae", "rmse", "mape_pct"])
    p.cek("VAL-06", "akurasi model: MAE >= 0, RMSE >= MAE, MAPE >= 0",
          bool((ak["mae"] >= 0).all() and (ak["rmse"] >= ak["mae"] * (1 - 1e-9)).all() and (ak["mape_pct"] >= 0).all()))

    persen = [("lonjakan_ambang", "porsi_lonjakan_latih_pct"), ("lonjakan_ambang", "porsi_lonjakan_uji_pct"),
              ("komoditas_terkini", "porsi_waspada_siaga_pct"), ("ringkasan_peringatan", "porsi_waspada_siaga_pct"),
              ("klaster_provinsi", "porsi_imputasi_pct"), ("komoditas_terkini", "porsi_episode_menjelang_hari_besar_pct")]
    luar = [f"{t}.{c}" for t, c in persen if t in S and c in S[t].columns and not S[t][c].dropna().between(0, 100).all()]
    p.cek("VAL-07", "kolom persen berada di 0-100", not luar, _contoh(luar))

    tgl_cols = [f"{t}.{c}" for t, d in S.items() for c in d.columns
                if (c.startswith("tanggal") or c in ("train_end", "riwayat_mulai", "dimuat_pada")) and d[c].isna().any()
                and c not in ("tanggal_kenaikan_pertama",)]
    p.cek("VAL-08", "kolom tanggal terbaca dan terisi", not tgl_cols, _contoh(tgl_cols))
    p.cek("VAL-09", "tanggal data terakhir tidak di masa depan", ctx["tgl_akhir"].date() <= ctx["hari_ini"],
          f"tanggal data terakhir {ctx['tgl_akhir'].date()} > hari ini {ctx['hari_ini']}")


# ----------------------------------------------------------------------------- SGR kesegaran
def periksa_kesegaran(p: Pemeriksa, S: dict, ctx: dict) -> None:
    info, hh = S["info_pembaruan"].iloc[0], S["harga_harian"]
    akhir, hari_ini = ctx["tgl_akhir"], ctx["hari_ini"]
    tgl = {"info_pembaruan.tanggal_data_terakhir": info["tanggal_data_terakhir"], "harga_harian": hh["tanggal"].max(),
           "wilayah_terkini": S["wilayah_terkini"]["tanggal"].max(), "komoditas_terkini": S["komoditas_terkini"]["tanggal"].max(),
           "status_peringatan": S["status_peringatan"]["tanggal"].max(), "prakiraan.tanggal_asal": S["prakiraan"]["tanggal_asal"].max(),
           "info_pembaruan.tanggal_asal_prakiraan": info["tanggal_asal_prakiraan"]}
    beda = {k: str(v.date()) for k, v in tgl.items() if v != akhir}
    p.cek("SGR-01", "semua tabel memakai tanggal data terakhir yang sama", not beda,
          f"tanggal data terakhir {akhir.date()}; berbeda: {beda}")
    nunik = [t for t, c in (("wilayah_terkini", "tanggal"), ("komoditas_terkini", "tanggal"), ("status_peringatan", "tanggal"))
             if S[t][c].nunique() != 1]
    p.cek("SGR-02", "tabel 'terkini' hanya berisi satu tanggal", not nunik, _contoh(nunik))

    libur = []
    if "is_hari_libur" in S["kalender"].columns:
        kal = S["kalender"]
        libur = [d.date() for d in kal.loc[_bool(kal["is_hari_libur"]), "tanggal"]]
    akhir_proyek = date(max(config.YEARS), 12, 31)
    if (hari_ini - akhir_proyek).days <= 10:
        gap = int(np.busday_count((akhir + pd.Timedelta(days=1)).date(), (pd.Timestamp(hari_ini) + pd.Timedelta(days=1)).date(),
                                  holidays=libur))
        ctx["gap_hari_kerja"] = gap
        p.cek("SGR-03", f"data tidak usang (selisih hari kerja efektif <= {HARI_KERJA_USANG_KRITIS})", gap <= HARI_KERJA_USANG_KRITIS,
              f"data terakhir {akhir.date()}, hari ini {hari_ini}: {gap} hari kerja tanpa data (scraping gagal / BI belum update?)")
        p.cek("SGR-04", f"data cukup baru (selisih hari kerja efektif <= {HARI_KERJA_USANG_PERINGATAN})", gap <= HARI_KERJA_USANG_PERINGATAN,
              f"data terakhir {akhir.date()}: {gap} hari kerja tertinggal dari {hari_ini}", tingkat="peringatan")
    else:
        p.info("SGR-03", "kesegaran data", f"dilewati: periode proyek ({akhir_proyek}) sudah lewat lebih dari 10 hari")

    muat = info["dimuat_pada"]
    p.cek("SGR-05", "paket serving dimuat sesudah tanggal data terakhir", pd.notna(muat) and muat.normalize() >= akhir,
          f"dimuat {muat}, data terakhir {akhir.date()}")
    umur = (pd.Timestamp(hari_ini) - muat.normalize()).days if pd.notna(muat) else 999
    p.cek("SGR-06", f"paket serving dimuat dalam {UMUR_PAKET_HARI_PERINGATAN} hari terakhir", umur <= UMUR_PAKET_HARI_PERINGATAN,
          f"dimuat {umur} hari lalu; jalankan load_serving ulang", tingkat="peringatan")
    maks_target = S["prakiraan"]["tanggal_target"].max()
    p.cek("SGR-07", "kalender mencakup seluruh horizon prakiraan", S["kalender"]["tanggal"].max() >= maks_target,
          f"kalender sampai {S['kalender']['tanggal'].max().date()}, prakiraan sampai {maks_target.date()}", tingkat="peringatan")


# ----------------------------------------------------------------------------- KON konsistensi
def _seri_terakhir(hh: pd.DataFrame, tgl: pd.Timestamp) -> pd.DataFrame:
    """Harga hari terakhir + harga 1/5/20 hari kerja sebelumnya per seri, dihitung ulang dari harga_harian."""
    h = hh.sort_values(["komoditas_id", "provinsi", "tanggal"])
    g = h.groupby(["komoditas_id", "provinsi"], sort=False)["harga"]
    for n, lag in LAG.items():
        h[f"lag_{n}"] = g.shift(lag)
        h[f"pct_{n}"] = (h["harga"] / h[f"lag_{n}"] - 1) * 100
        h[f"rp_{n}"] = h["harga"] - h[f"lag_{n}"]
    return h[h["tanggal"] == tgl].reset_index(drop=True)


def periksa_konsistensi(p: Pemeriksa, S: dict, ctx: dict) -> None:
    hh, w, k = S["harga_harian"], S["wilayah_terkini"], S["komoditas_terkini"]
    sp, pr, kl = S["status_peringatan"], S["prakiraan"], S["klaster_provinsi"]
    A = _seri_terakhir(hh, ctx["tgl_akhir"])
    ctx["A"] = A
    kunci = ["komoditas_id", "provinsi"]
    m = w.merge(A, on=kunci, how="left", suffixes=("", "_hh"), validate="one_to_one")
    nas = k.merge(A[A["provinsi"] == NASIONAL].drop(columns="provinsi"), on="komoditas_id", how="left", suffixes=("", "_hh"),
                  validate="one_to_one")

    p.cek("KON-01", "harga di wilayah_terkini = harga_harian pada tanggal terakhir", m["harga_hh"].notna().all() and _mirip(m["harga"], m["harga_hh"]))
    p.cek("KON-02", "harga_nasional_rp di komoditas_terkini = harga Nasional di harga_harian",
          nas["harga"].notna().all() and _mirip(nas["harga_nasional_rp"], nas["harga"]))
    p.cek("KON-03", "harga_nasional di wilayah_terkini = harga Nasional hari itu",
          _mirip(m["harga_nasional"], m["komoditas_id"].map(nas.set_index("komoditas_id")["harga"])))

    salah = []
    for n in P3:
        for nama, df in (("wilayah_terkini", m), ("komoditas_terkini", nas)):
            if not _mirip(df[f"perubahan_{n}_pct"], df[f"pct_{n}"]):
                salah.append(f"{nama}.perubahan_{n}_pct")
            if not _mirip(df[f"perubahan_{n}_rp"], df[f"rp_{n}"]):
                salah.append(f"{nama}.perubahan_{n}_rp")
    p.cek("KON-04", "perubahan % dan Rp (harian, mingguan, bulanan) = hitung ulang dari harga_harian", not salah, _contoh(salah))

    r = w.copy()
    g = r.groupby("komoditas_id")
    hitung = {"rank_termahal": g["indeks_relatif_nasional"].rank(method="min", ascending=False),
              "rank_termurah": g["indeks_relatif_nasional"].rank(method="min", ascending=True),
              "rank_bergejolak": g["volatilitas_20h_pct"].rank(method="min", ascending=False)}
    for n in P3:
        hitung[f"rank_naik_{n}"] = g[f"perubahan_{n}_pct"].rank(method="min", ascending=False)
        hitung[f"rank_turun_{n}"] = g[f"perubahan_{n}_pct"].rank(method="min", ascending=True)
    salah = [c for c, v in hitung.items() if not _mirip(r[c], v)]
    ik = k.copy()
    hk = {"rank_bergejolak": ik["volatilitas_20h_pct"].rank(method="min", ascending=False)}
    for n in P3:
        hk[f"rank_naik_{n}"] = ik[f"perubahan_{n}_pct"].rank(method="min", ascending=False)
        hk[f"rank_turun_{n}"] = ik[f"perubahan_{n}_pct"].rank(method="min", ascending=True)
    salah += [f"komoditas_terkini.{c}" for c, v in hk.items() if not _mirip(ik[c], v)]
    p.cek("KON-05", "semua peringkat (termahal, termurah, naik, turun, bergejolak) = hitung ulang dari nilainya", not salah, _contoh(salah))

    kelas = np.ceil(hitung["rank_termurah"] * N_KELAS / w["jumlah_wilayah"])
    p.cek("KON-06", "kelas_harga = hitung ulang dari rank_termurah", _mirip(w["kelas_harga"], kelas))
    p.cek("KON-07", "arah (naik/turun/tetap) sesuai tanda perubahan %",
          all(_mirip((w[f"arah_{n}"] == "naik"), (w[f"perubahan_{n}_pct"] > 0)) and _mirip((w[f"arah_{n}"] == "turun"), (w[f"perubahan_{n}_pct"] < 0))
              for n in P3))

    sw = sp[sp["provinsi"] != NASIONAL]
    cnt = sw.groupby("komoditas_id")["status"].value_counts().unstack(fill_value=0).reindex(columns=["Normal", "Waspada", "Siaga"], fill_value=0)
    kk = k.set_index("komoditas_id")
    ok = (_mirip(kk.loc[cnt.index, "n_normal"], cnt["Normal"]) and _mirip(kk.loc[cnt.index, "n_waspada"], cnt["Waspada"])
          and _mirip(kk.loc[cnt.index, "n_siaga"], cnt["Siaga"]) and _mirip(kk["n_provinsi"], cnt.sum(axis=1).reindex(kk.index)))
    rs = S["ringkasan_peringatan"]
    rs = rs[rs["komoditas_id"].notna()].set_index("komoditas_id")
    ok = ok and _mirip(rs.loc[cnt.index, "n_siaga"], cnt["Siaga"]) and _mirip(rs.loc[cnt.index, "n_waspada"], cnt["Waspada"])
    p.cek("KON-08", "jumlah Normal/Waspada/Siaga di komoditas_terkini dan ringkasan_peringatan = hitung dari status_peringatan", ok)

    siaga, lonj = _bool(sp["ada_kenaikan_prakiraan"]), _bool(sp["ada_lonjakan"])
    harapan = np.where(siaga, "Siaga", np.where(lonj, "Waspada", "Normal"))
    p.cek("KON-09", "aturan status: Siaga bila ada kenaikan prakiraan, Waspada bila ada lonjakan, selain itu Normal",
          (sp["status"].values == harapan).all(), f"{int((sp['status'].values != harapan).sum())} seri tidak sesuai")
    sm = w.merge(sp[kunci + ["status"]], on=kunci, how="left", suffixes=("", "_sp"))
    p.cek("KON-10", "status di wilayah_terkini = status_peringatan", (sm["status"] == sm["status_sp"]).all())

    pa = pr.merge(A[kunci + ["harga"]], on=kunci, how="left")
    sa = sp.merge(A[kunci + ["harga"]], on=kunci, how="left")
    p.cek("KON-11", "harga_terakhir pada prakiraan dan status_peringatan = harga_harian tanggal terakhir",
          pa["harga"].notna().all() and _mirip(pa["harga_terakhir"], pa["harga"]) and _mirip(sa["harga_terakhir"], sa["harga"]))

    tau = hh.groupby("komoditas_id")["tau_pct"].agg(["min", "max"])
    amb = S["lonjakan_ambang"].set_index("komoditas_id")["batas_atas_tau_pct"]
    ok = (_mirip(tau["min"], tau["max"]) and _mirip(tau["min"], amb.reindex(tau.index))
          and _mirip(sp["tau_pct"], sp["komoditas_id"].map(amb)))
    p.cek("KON-12", "batas lonjakan (tau) sama di harga_harian, status_peringatan, dan lonjakan_ambang", ok)

    geo = set(S["peta_provinsi"]["geo_id"].astype(str).str.removesuffix(".0"))
    dp = S["dim_provinsi"].dropna(subset=["geo_id"])
    pg = dict(zip(dp["provinsi"], dp["geo_id"].astype(str).str.removesuffix(".0")))
    wg = w["geo_id"].astype(str).str.removesuffix(".0")
    ok = set(wg) <= geo and (wg.values == w["provinsi"].map(pg).values).all() and S["peta_provinsi"]["geo_id"].is_unique
    p.cek("KON-13", "geo_id wilayah_terkini ada di peta_provinsi dan sesuai dim_provinsi", ok)

    terpilih = pr[_bool(pr["is_model_terpilih"])].groupby("komoditas_id")["model"].agg(["nunique", "first"])
    p.cek("KON-14", "model prakiraan terpilih: satu per komoditas dan sama dengan komoditas_terkini",
          (terpilih["nunique"] == 1).all() and (kk["model_prakiraan"].reindex(terpilih.index) == terpilih["first"]).all())

    rek = kl[_bool(kl["k_direkomendasikan"])][["provinsi", "klaster_kmeans"]]
    cl = w[["provinsi", "klaster_kmeans"]].drop_duplicates().merge(rek, on="provinsi", how="left", suffixes=("", "_rek"))
    p.cek("KON-15", "klaster di wilayah_terkini = klaster K-Means pada k yang direkomendasikan",
          cl["klaster_kmeans_rek"].notna().all() and _mirip(cl["klaster_kmeans"], cl["klaster_kmeans_rek"]))

    ep = S["lonjakan_episode"]
    p.cek("KON-16", "episode lonjakan: awal <= akhir dan tidak melewati tanggal data terakhir",
          bool((ep["tanggal_awal"] <= ep["tanggal_akhir"]).all() and (ep["tanggal_akhir"] <= ctx["tgl_akhir"]).all()))


# ----------------------------------------------------------------------------- REK rekonsiliasi hulu
def periksa_hulu(p: Pemeriksa, S: dict, ctx: dict, dari_csv: bool) -> None:
    hh, info = S["harga_harian"], S["info_pembaruan"].iloc[0]
    fact = baca_hulu("fact_harga_harian", dari_csv, "clean", ["tanggal", "komoditas_id", "provinsi", "harga"])
    if fact is None:
        p.cek("REK-01", "serving = clean.fact_harga_harian", False,
              "clean.fact_harga_harian tidak dapat dibaca; rekonsiliasi hulu dilewati", tingkat="peringatan")
    else:
        fact["tanggal"] = pd.to_datetime(fact["tanggal"])
        fact = fact[(fact["tanggal"].dt.dayofweek < 5) & (fact["tanggal"] >= info["riwayat_mulai"])]
        mg = fact.merge(hh[["tanggal", "komoditas_id", "provinsi", "harga"]], on=["tanggal", "komoditas_id", "provinsi"], how="outer",
                        suffixes=("_fakta", "_serving"), indicator=True, validate="one_to_one")
        hanya_f, hanya_s = int((mg["_merge"] == "left_only").sum()), int((mg["_merge"] == "right_only").sum())
        p.cek("REK-01", "harga_harian memuat tepat seluruh baris hari kerja clean.fact_harga_harian", hanya_f == 0 and hanya_s == 0,
              f"{hanya_f} baris ada di hulu tapi tidak di serving, {hanya_s} baris sebaliknya")
        ada = mg[mg["_merge"] == "both"]
        p.cek("REK-02", "harga di harga_harian sama dengan clean.fact_harga_harian", _mirip(ada["harga_fakta"], ada["harga_serving"]),
              f"{int((~np.isclose(ada['harga_fakta'], ada['harga_serving'], rtol=RTOL, atol=ATOL)).sum())} harga berbeda")
        p.cek("REK-03", "tanggal data terakhir serving = tanggal terakhir hari kerja di clean", fact["tanggal"].max() == ctx["tgl_akhir"],
              f"clean sampai {fact['tanggal'].max().date()}, serving sampai {ctx['tgl_akhir'].date()}; muat ulang serving")

    al = baca_hulu("alert_status", dari_csv, "modelling")
    fp = baca_hulu("forecast_prediksi", dari_csv, "modelling")
    if al is None or fp is None:
        p.cek("REK-04", "status_peringatan dan prakiraan = keluaran pemodelan", False,
              "modelling.alert_status / forecast_prediksi tidak dapat dibaca; dilewati", tingkat="peringatan")
    else:
        sp = S["status_peringatan"]
        a = sp.merge(al[["komoditas_id", "provinsi", "status"]], on=["komoditas_id", "provinsi"], how="outer", suffixes=("", "_hulu"), indicator=True)
        p.cek("REK-04", "status_peringatan identik dengan modelling.alert_status (baris dan status)",
              (a["_merge"] == "both").all() and (a["status"] == a["status_hulu"]).all())
        pr = S["prakiraan"]
        kk = ["komoditas_id", "provinsi", "model", "horizon"]
        f = pr.merge(fp[kk + ["yhat"]], on=kk, how="outer", suffixes=("", "_hulu"), indicator=True)
        p.cek("REK-05", "prakiraan identik dengan modelling.forecast_prediksi (baris dan yhat)",
              (f["_merge"] == "both").all() and _mirip(f["yhat"], f["yhat_hulu"]))


# ----------------------------------------------------------------------------- KWJ kewajaran dan tren
def periksa_kewajaran(p: Pemeriksa, S: dict, ctx: dict, sebelumnya) -> dict:
    A, w, k = ctx["A"], S["wilayah_terkini"], S["komoditas_terkini"]
    sp, hh = S["status_peringatan"], S["harga_harian"]
    ekstrem = A[A["pct_harian"].abs() > LONJAKAN_HARIAN_EKSTREM_PCT]
    p.cek("KWJ-01", f"tidak ada perubahan harian ekstrem (> {LONJAKAN_HARIAN_EKSTREM_PCT:.0f}%) pada tanggal terakhir", ekstrem.empty,
          _contoh(f"{r.komoditas_id}/{r.provinsi} {r.pct_harian:+.1f}%" for r in ekstrem.itertuples()), tingkat="peringatan")

    tidak_update = (_bool(A["is_imputed"]) | _bool(A["is_stale"])).mean() * 100
    p.cek("KWJ-02", f"porsi seri berharga diimputasi/beku pada tanggal terakhir <= {BATAS_IMPUTASI_BEKU_PERINGATAN:.0f}%",
          tidak_update <= BATAS_IMPUTASI_BEKU_PERINGATAN, f"{tidak_update:.1f}% seri tidak update", tingkat="peringatan")
    p.cek("KWJ-03", f"porsi seri berharga diimputasi/beku tidak melebihi {BATAS_IMPUTASI_BEKU_KRITIS:.0f}% (sumber data rusak?)",
          tidak_update <= BATAS_IMPUTASI_BEKU_KRITIS, f"{tidak_update:.1f}% seri tidak update")

    ws = (sp["status"] != "Normal").mean() * 100
    p.cek("KWJ-04", f"porsi seri berstatus Waspada/Siaga <= {BATAS_WASPADA_SIAGA_PERINGATAN:.0f}%", ws <= BATAS_WASPADA_SIAGA_PERINGATAN,
          f"{ws:.1f}% seri Waspada/Siaga; periksa batas lonjakan dan data", tingkat="peringatan")

    pr = S["prakiraan"]
    t = pr[_bool(pr["is_model_terpilih"]) & (pr["horizon"] == pr["horizon"].max())]
    liar = t[t["perubahan_pct"].abs() > PROGNOSIS_EKSTREM_PCT]
    p.cek("KWJ-05", f"prakiraan model terpilih pada h{HORIZON} tidak ekstrem (|perubahan| <= {PROGNOSIS_EKSTREM_PCT:.0f}%)", liar.empty,
          _contoh(f"{r.komoditas_id}/{r.provinsi} {r.perubahan_pct:+.0f}%" for r in liar.itertuples()), tingkat="peringatan")

    kalah = k.loc[~_bool(k["model_mengalahkan_naive"]), "komoditas"].tolist() if "model_mengalahkan_naive" in k.columns else []
    p.cek("KWJ-06", "model prakiraan terpilih mengalahkan Naive di semua komoditas", not kalah,
          f"tidak mengalahkan Naive: {_contoh(kalah)}; prakiraan kenaikan (Siaga) komoditas ini dibaca hati-hati", tingkat="peringatan")

    kl = S["klaster_provinsi"]
    kl = kl[_bool(kl["k_direkomendasikan"])]
    sil = float(kl["silhouette"].mean())
    p.cek("KWJ-07", f"klaster: silhouette rata-rata >= {SILHOUETTE_LEMAH}", sil >= SILHOUETTE_LEMAH,
          f"silhouette {sil:.3f} (struktur klaster lemah; hati-hati menafsirkan peta klaster)", tingkat="peringatan")

    metrik = {"tanggal_data_terakhir": str(ctx["tgl_akhir"].date()), "baris_harga_harian": int(len(hh)),
              "jumlah_seri": int(hh[["komoditas_id", "provinsi"]].drop_duplicates().shape[0]),
              "porsi_tidak_update_pct": round(float(tidak_update), 2),
              "harga_nasional": {r.komoditas_id: float(r.harga_nasional_rp) for r in k.itertuples()},
              "status": {s: int((sp["status"] == s).sum()) for s in ("Normal", "Waspada", "Siaga")},
              "silhouette_klaster": round(sil, 3)}
    if sebelumnya is None:
        p.info("KWJ-08", "perbandingan dengan run sebelumnya", "belum ada run sebelumnya (run pertama); riwayat mulai dicatat")
        return metrik
    m0 = sebelumnya["metrik"]
    p.info("KWJ-08", "perbandingan dengan run sebelumnya", f"run sebelumnya {sebelumnya['waktu_run']}, data terakhir {m0['tanggal_data_terakhir']}")
    p.cek("KWJ-09", "tanggal data terakhir tidak mundur dibanding run sebelumnya", metrik["tanggal_data_terakhir"] >= m0["tanggal_data_terakhir"],
          f"{metrik['tanggal_data_terakhir']} < {m0['tanggal_data_terakhir']}")
    turun = 1 - metrik["baris_harga_harian"] / m0["baris_harga_harian"] if m0["baris_harga_harian"] else 0
    p.cek("KWJ-10", f"jumlah baris harga_harian tidak turun > {TURUN_BARIS_KRITIS:.0%} dibanding run sebelumnya", turun <= TURUN_BARIS_KRITIS,
          f"turun {turun:.1%} ({m0['baris_harga_harian']} -> {metrik['baris_harga_harian']})")
    p.cek("KWJ-11", "jumlah baris harga_harian tidak turun dibanding run sebelumnya", turun <= TURUN_BARIS_PERINGATAN,
          f"turun {turun:.1%} ({m0['baris_harga_harian']} -> {metrik['baris_harga_harian']})", tingkat="peringatan")
    p.cek("KWJ-12", "jumlah seri sama dengan run sebelumnya", metrik["jumlah_seri"] == m0["jumlah_seri"],
          f"{m0['jumlah_seri']} -> {metrik['jumlah_seri']}", tingkat="peringatan")
    geser = {kom: v / m0["harga_nasional"][kom] - 1 for kom, v in metrik["harga_nasional"].items()
             if kom in m0["harga_nasional"] and m0["harga_nasional"][kom]}
    besar = {kom: f"{g:+.0%}" for kom, g in geser.items() if abs(g) > GESER_HARGA_NASIONAL_PERINGATAN}
    p.cek("KWJ-13", f"harga nasional tidak bergeser > {GESER_HARGA_NASIONAL_PERINGATAN:.0%} dibanding run sebelumnya", not besar, str(besar),
          tingkat="peringatan")
    return metrik


# ----------------------------------------------------------------------------- APP kontrak aplikasi
def periksa_aplikasi(p: Pemeriksa, S: dict, ctx: dict) -> None:
    """Simulasi tampilan Streamlit dengan cara membaca yang disarankan di docstring load_serving / modelling_02."""
    w, k, hh, pr = S["wilayah_terkini"], S["komoditas_terkini"], S["harga_harian"], S["prakiraan"]
    geo = set(S["peta_provinsi"]["geo_id"].astype(str).str.removesuffix(".0"))
    kom = k["komoditas_id"].tolist()

    masalah, info_peta = [], []
    for kid in kom:
        d = w[w["komoditas_id"] == kid]
        if not set(d["geo_id"].astype(str).str.removesuffix(".0")) <= geo or d["kelas_harga"].nunique() < 2:
            masalah.append(kid)
        info_peta.append(f"{kid}: {d['kelas_harga'].nunique()} kelas, {int((d['status_data'] == 'Tidak update').sum())} abu-abu, "
                         f"{len(geo) - d['geo_id'].nunique()} putih")
    p.cek("APP-01", "peta: tiap komoditas punya kelas warna (>= 2 kelas) dan seluruh provinsinya ada di GeoJSON", not masalah, _contoh(masalah))
    p.info("APP-02", "peta: ringkasan kelas, abu-abu (tidak update), putih (tidak ada data)", "; ".join(info_peta))

    masalah = []
    for kid in kom:
        d = w[w["komoditas_id"] == kid]
        mahal, murah = d.nlargest(TOP_N, "harga"), d.nsmallest(TOP_N, "harga")
        if len(mahal) != TOP_N or len(murah) != TOP_N or mahal["harga"].min() < murah["harga"].max():
            masalah.append(kid)
    p.cek("APP-03", f"top {TOP_N} termahal dan termurah: tepat {TOP_N} provinsi per komoditas dan tidak tumpang tindih", not masalah, _contoh(masalah))

    masalah, kurang = [], []
    for kid in kom:
        d = w[w["komoditas_id"] == kid]
        for n in P3:
            naik = d[d[f"arah_{n}"] == "naik"].nlargest(TOP_N, f"perubahan_{n}_pct")
            turun = d[d[f"arah_{n}"] == "turun"].nsmallest(TOP_N, f"perubahan_{n}_pct")
            if (naik[f"perubahan_{n}_pct"] <= 0).any() or (turun[f"perubahan_{n}_pct"] >= 0).any():
                masalah.append(f"{kid}/{n}")
            if len(naik) < TOP_N or len(turun) < TOP_N:
                kurang.append(f"{kid}/{n}: {len(naik)} naik, {len(turun)} turun")
    p.cek("APP-04", f"top {TOP_N} naik dan turun: hanya berisi provinsi yang benar-benar naik/turun", not masalah, _contoh(masalah))
    p.info("APP-05", f"top {TOP_N} naik/turun yang kurang dari {TOP_N} baris (aplikasi perlu menampilkan apa adanya)",
           f"{len(kurang)} dari {len(kom) * len(P3)} kombinasi komoditas x periode: {_contoh(kurang, 4)}" if kurang else "tidak ada")

    nas = hh[hh["provinsi"] == NASIONAL].groupby("komoditas_id").size()
    pendek = [kid for kid in kom if nas.get(kid, 0) < 20]
    kartu_ok = all(k[c].notna().all() for c in ("harga_nasional_rp", "perubahan_harian_pct", "perubahan_harian_rp", "arah_harian"))
    p.cek("APP-06", "kartu komoditas: harga, perubahan, arah terisi dan riwayat Nasional >= 20 hari untuk sparkline", kartu_ok and not pendek,
          f"riwayat terlalu pendek: {_contoh(pendek)}" if pendek else "kolom kartu ada yang kosong")

    r_ok = all(sorted(k[c].tolist())[0] == 1 for c in ("rank_bergejolak",) + tuple(_PER("rank_naik", "rank_turun"))) and len(k) == len(kom)
    p.cek("APP-07", "ranking komoditas: peringkat 1 ada untuk naik, turun, bergejolak dan semua komoditas muncul", r_ok)

    nas_pr = pr[(pr["provinsi"] == NASIONAL) & _bool(pr["is_model_terpilih"])].groupby("komoditas_id")["horizon"].nunique()
    kurang_h = [kid for kid in kom if nas_pr.get(kid, 0) != HORIZON]
    p.cek("APP-08", f"grafik prakiraan: model terpilih punya {HORIZON} horizon untuk Nasional di semua komoditas", not kurang_h, _contoh(kurang_h))

    sp = S["status_peringatan"]
    ring = {kid: dict(sp[(sp["komoditas_id"] == kid) & (sp["provinsi"] != NASIONAL)]["status"].value_counts()) for kid in kom}
    p.info("APP-09", "peringatan dini per komoditas (provinsi)", "; ".join(f"{kid}: " + ", ".join(f"{s} {v}" for s, v in d.items()) for kid, d in ring.items()))


# ----------------------------------------------------------------------------- laporan
def baca_laporan_lama():
    try:
        return json.loads(LAPORAN_JSON.read_text(encoding="utf-8"))
    except Exception:
        return None


def simpan_laporan(p: Pemeriksa, metrik, lama, ctx: dict, a) -> None:
    tabel = pd.DataFrame(p.hasil)
    tabel.insert(0, "waktu_run", ctx["waktu_run"])
    tabel.insert(1, "tanggal_data_terakhir", str(ctx["tgl_akhir"].date()))
    hit = p.hitung()
    ringkas = {"waktu_run": ctx["waktu_run"], "lolos": hit["gagal_kritis"] == 0, **hit, "tanggal_data_terakhir": str(ctx["tgl_akhir"].date())}
    riwayat = ((lama or {}).get("riwayat") or [])[-(RIWAYAT_MAKS - 1):] + [ringkas]
    laporan = {"waktu_run": ctx["waktu_run"], "sumber_pembacaan": "csv" if a.dari_csv else "postgresql", "lolos": ringkas["lolos"],
               "hitung": hit, "tanggal_data_terakhir": str(ctx["tgl_akhir"].date()), "metrik": metrik,
               "pemeriksaan": p.hasil, "riwayat": riwayat}
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    LAPORAN_JSON.write_text(json.dumps(laporan, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print()
    cm.simpan_tabel({LAPORAN_CSV: tabel}, ke_db=not (a.dari_csv or a.tanpa_db), skema=SKEMA_QC)
    if not a.tanpa_salin_serving and ctx["serving_dir"].exists():
        tabel.to_csv(ctx["serving_dir"] / "kualitas_data.csv", index=False, encoding="utf-8")
        print(f"salinan hasil -> {ctx['serving_dir'] / 'kualitas_data.csv'}")


# ----------------------------------------------------------------------------- main
KELOMPOK = [
    ("KLP", "KELENGKAPAN", periksa_kelengkapan, ("harga_harian", "dim_komoditas", "info_pembaruan")),
    ("VAL", "VALIDITAS", periksa_validitas,
     ("harga_harian", "wilayah_terkini", "komoditas_terkini", "status_peringatan", "prakiraan", "akurasi_model", "info_pembaruan")),
    ("SGR", "KESEGARAN", periksa_kesegaran, ("info_pembaruan", "harga_harian", "wilayah_terkini", "komoditas_terkini",
                                             "status_peringatan", "prakiraan", "kalender")),
    ("KON", "KONSISTENSI ANTAR TABEL", periksa_konsistensi,
     ("harga_harian", "wilayah_terkini", "komoditas_terkini", "status_peringatan", "prakiraan", "ringkasan_peringatan",
      "lonjakan_ambang", "lonjakan_episode", "klaster_provinsi", "peta_provinsi", "dim_provinsi")),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca paket serving dari CSV (bukan PostgreSQL); hanya tulis CSV/JSON")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV/JSON, tidak ke PostgreSQL")
    ap.add_argument("--serving-dir", default=str(SERVING_DIR), help="folder paket serving (bawaan data/serving)")
    ap.add_argument("--tanpa-hulu", action="store_true", help="lewati rekonsiliasi dengan clean / modelling")
    ap.add_argument("--tanpa-simpan", action="store_true", help="jangan menulis laporan dan riwayat (untuk uji coba)")
    ap.add_argument("--tanpa-salin-serving", action="store_true", help="jangan menyalin hasil ke folder serving")
    ap.add_argument("--hari-ini", default=None, help="YYYY-MM-DD, menggantikan tanggal hari ini (untuk uji kesegaran)")
    a = ap.parse_args()

    ctx = {"serving_dir": Path(a.serving_dir), "waktu_run": datetime.now().isoformat(timespec="seconds"),
           "hari_ini": date.fromisoformat(a.hari_ini) if a.hari_ini else date.today()}
    manifest_path = ctx["serving_dir"] / "load_manifest.json"
    ctx["manifest"] = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else None

    print(f"QUALITY CHECK serving | sumber: {'CSV ' + str(ctx['serving_dir']) if a.dari_csv else 'PostgreSQL schema ' + SKEMA_SERVING} "
          f"| hari ini {ctx['hari_ini']}")
    S = {t: d for t in TABEL_WAJIB + TABEL_OPSIONAL if (d := baca_serving(t, a.dari_csv, ctx["serving_dir"])) is not None}
    if "harga_harian" not in S or "info_pembaruan" not in S:
        sys.exit("Tabel serving tidak ditemukan (harga_harian / info_pembaruan). Jalankan etl/load_serving.py dulu.")
    ctx["tgl_akhir"] = S["harga_harian"]["tanggal"].max()
    p = Pemeriksa()
    lama = None if a.tanpa_simpan else baca_laporan_lama()

    def jalankan(kode, judul, fn, butuh, *args):
        p.mulai(kode, judul)
        tidak_ada = [t for t in butuh if t not in S]
        if tidak_ada and kode != "KLP":
            p.gagal_teknis(f"{kode}-00", "pemeriksaan tidak bisa dijalankan", f"tabel tidak ada: {_contoh(tidak_ada)}")
            return None
        try:
            return fn(p, S, ctx, *args)
        except Exception as e:   # kolom hilang dsb.: catat sebagai kegagalan kritis, jangan hentikan seluruh pemeriksaan
            p.gagal_teknis(f"{kode}-00", "pemeriksaan terhenti karena kesalahan", f"{type(e).__name__}: {e}")
            return None

    for kode, judul, fn, butuh in KELOMPOK:
        jalankan(kode, judul, fn, butuh)
    konsisten_ok = "A" in ctx
    if a.tanpa_hulu:
        p.mulai("REK", "REKONSILIASI DENGAN HULU")
        p.info("REK-00", "rekonsiliasi hulu", "dilewati (--tanpa-hulu)")
    else:
        jalankan("REK", "REKONSILIASI DENGAN HULU", lambda p_, S_, c_: periksa_hulu(p_, S_, c_, a.dari_csv),
                 ("harga_harian", "info_pembaruan", "status_peringatan", "prakiraan"))
    metrik = None
    if konsisten_ok:
        metrik = jalankan("KWJ", "KEWAJARAN DAN TREN", lambda p_, S_, c_: periksa_kewajaran(p_, S_, c_, lama),
                          ("wilayah_terkini", "komoditas_terkini", "status_peringatan", "harga_harian", "prakiraan", "klaster_provinsi"))
        jalankan("APP", "KONTRAK APLIKASI (simulasi tampilan Streamlit)", periksa_aplikasi,
                 ("wilayah_terkini", "komoditas_terkini", "harga_harian", "prakiraan", "peta_provinsi", "status_peringatan"))
    else:
        p.mulai("KWJ", "KEWAJARAN DAN TREN")
        p.gagal_teknis("KWJ-00", "dilewati", "bergantung pada kelompok KON yang tidak selesai")

    hit = p.hitung()
    print(f"\n=== RINGKASAN: {hit['ok']} OK | {hit['gagal_kritis']} GAGAL (kritis) | {hit['peringatan']} peringatan | {hit['info']} info ===")
    if not a.tanpa_simpan:
        simpan_laporan(p, metrik or {}, lama, ctx, a)
    if hit["gagal_kritis"]:
        gagal = [h for h in p.hasil if h["status"] == "GAGAL"]
        print("\nPemeriksaan kritis yang gagal:")
        for h in gagal:
            print(f"  - {h['kode']} {h['pemeriksaan']}: {h['detail']}")
        sys.exit("\nQUALITY CHECK GAGAL - data serving jangan dipakai aplikasi sebelum diperbaiki.")
    print("\nQuality check LOLOS" + (f" (dengan {hit['peringatan']} peringatan)." if hit["peringatan"] else "."))


if __name__ == "__main__":
    main()
