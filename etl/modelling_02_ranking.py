"""MODELLING 02 - PERINGKAT WILAYAH DAN KOMODITAS  (menjawab pertanyaan analisis no. 2, bagian peringkat)

    "Wilayah dan komoditas mana yang paling mahal, paling murah, paling naik, dan paling bergejolak?"

Dijalankan sebagai tugas DAG Airflow SESUDAH `feature_engineering` (tidak bergantung pada modelling_01):
    feature_engineering -> modelling_02_ranking

Masukan  : features.fitur_harga (PostgreSQL) atau data/processed/fitur_harga.csv (--dari-csv)
           clean.dim_komoditas  (nama komoditas)
Keluaran : schema `modelling` di PostgreSQL + CSV di data/processed/
           - ranking_wilayah_komoditas  satu baris per (komoditas, provinsi) pada tanggal acuan, 34 provinsi
                                        (peta, top 5 termahal / termurah / naik / turun, kelas harga untuk warna peta)
           - ranking_komoditas          satu baris per komoditas (harga NASIONAL) + disparitas antarwilayah
                                        (kartu komoditas dan peringkat naik / turun / bergejolak antarkomoditas)
           - quality_report_ranking.json

Metode (sesuai PPT: "harga relatif terhadap rata-rata nasional, perubahan harga harian/mingguan/bulanan, volatilitas")
  * Termahal / termurah : indeks_relatif_nasional = harga provinsi / harga nasional x 100 (100 = sama dengan nasional).
                          Dibandingkan DI DALAM satu komoditas, karena harga antar komoditas tidak sebanding (Rp/kg).
  * Paling naik         : perubahan harga persen pada tiga jendela, dalam HARI KERJA:
                          harian = 1 hari, mingguan = 5 hari, bulanan = 20 hari (~1 bulan).
                          Persen dipakai (bukan Rupiah) agar komoditas berbeda bisa dibandingkan.
  * Paling bergejolak   : vol_20 = simpangan baku perubahan harian (%) selama 20 hari kerja terakhir.
  * Paling turun        : rank_turun_<periode>, peringkat 1 = perubahan paling kecil (paling negatif). Jendela sama dengan "naik".
  * Perubahan Rupiah    : perubahan_<periode>_rp = harga hari ini - harga 1 / 5 / 20 hari kerja lalu (untuk kartu "Rp 400").
  * Arah                : arah_<periode> = "naik" (> 0), "turun" (< 0), atau "tetap" (= 0).
  * Kelas harga         : kelas_harga = 1..5 dari rank_termurah (1 = paling murah, 5 = paling mahal), jumlah provinsi per kelas
                          hampir sama. Provinsi berharga sama selalu satu kelas. Ini hanya NOMOR kelas; warna ditentukan aplikasi.
  * status_data         : "Tidak update" jika harga diimputasi atau beku, selain itu "Update" (untuk warna abu-abu di peta).
  * Peringkat 1 = paling mahal / paling murah / paling naik / paling turun / paling bergejolak. Peringkat provinsi dihitung di
    antara 34 provinsi (tanpa "Nasional"); peringkat komoditas dihitung di antara 5 komoditas memakai harga nasional.
  * Ikatan nilai sama diberi peringkat terbaik yang sama (method="min").

Catatan penting untuk aplikasi (top 5)
  Banyak seri harga tidak berubah (perubahan tepat 0), dan peringkat memberi ikatan nilai peringkat yang sama. Jadi JANGAN
  menyaring dengan rank <= 5 (bisa menghasilkan lebih dari 5 baris). Urutkan lalu ambil 5 teratas:
      naik  : arah_<periode> == "naik"  -> urut perubahan_<periode>_pct menurun -> head(5)
      turun : arah_<periode> == "turun" -> urut perubahan_<periode>_pct menaik  -> head(5)
  Jika yang naik/turun kurang dari 5, tampilkan apa adanya (jangan diisi provinsi yang perubahannya 0).

Catatan kualitas data
  Harga yang diimputasi (`harga_diimputasi`) atau tidak berubah >= 20 hari kerja (`harga_beku`) tetap diperingkat, tetapi
  diberi penanda: seri seperti itu tampak "stabil" dan "tidak naik" padahal itu artefak data, bukan kondisi pasar.
  Aplikasi sebaiknya menandai atau meredupkan baris tersebut.

Cara menjalankan (dari root repo):
    python etl/modelling_02_ranking.py                       # baca PostgreSQL, tulis PostgreSQL + CSV
    python etl/modelling_02_ranking.py --dari-csv            # baca CSV, tulis CSV saja
    python etl/modelling_02_ranking.py --dari-csv --tanggal 2026-11-30   # peringkat pada tanggal tertentu
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import modelling_common as cm  # noqa: E402

# ----------------------------------------------------------------------------- parameter
NASIONAL = "Nasional"
PERIODE = {"harian": "ret_1_pct", "mingguan": "ret_5_pct", "bulanan": "ret_20_pct"}   # hari kerja: 1, 5, 20
PERIODE_LAG = {"harian": "lag_1", "mingguan": "lag_5", "bulanan": "lag_20"}            # kolom harga lampau untuk selisih Rupiah
N_KELAS = 5                      # jumlah kelas harga (warna peta)
BATAS_RELATIF_PCT = 5.0          # |indeks - 100| <= batas -> "Sekitar nasional"
KOLOM_FITUR = ["tanggal", "komoditas_id", "provinsi", "harga", "harga_nasional", "indeks_relatif_nasional",
               "ret_1_pct", "ret_5_pct", "ret_20_pct", "vol_20", "is_imputed", "is_stale", "hari_harga_sama_berturut",
               "lag_1", "lag_5", "lag_20"]
OUT = {"wilayah": "ranking_wilayah_komoditas", "komoditas": "ranking_komoditas"}


# ----------------------------------------------------------------------------- peringkat
def _peringkat(df: pd.DataFrame, kolom: str, naik_terbesar: bool = True, per=None) -> pd.Series:
    """Peringkat 1 = nilai terbesar (atau terkecil jika naik_terbesar=False). Ikatan -> peringkat terbaik yang sama."""
    g = df.groupby(per)[kolom] if per else df[kolom]
    return g.rank(method="min", ascending=not naik_terbesar).astype(int)


def _arah(pct: pd.Series) -> pd.Series:
    return pd.Series(np.select([pct > 0, pct < 0], ["naik", "turun"], default="tetap"), index=pct.index)


def peringkat_wilayah(snap: pd.DataFrame, dim: pd.DataFrame) -> pd.DataFrame:
    w = snap[snap["provinsi"] != NASIONAL].copy()
    w["selisih_vs_nasional_rp"] = w["harga"] - w["harga_nasional"]
    w["selisih_vs_nasional_pct"] = w["indeks_relatif_nasional"] - 100
    w["status_relatif"] = np.select(
        [w["selisih_vs_nasional_pct"] > BATAS_RELATIF_PCT, w["selisih_vs_nasional_pct"] < -BATAS_RELATIF_PCT],
        ["Di atas nasional", "Di bawah nasional"], default="Sekitar nasional")

    w["jumlah_wilayah"] = w.groupby("komoditas_id")["provinsi"].transform("size")
    w["rank_termahal"] = _peringkat(w, "indeks_relatif_nasional", True, "komoditas_id")
    w["rank_termurah"] = _peringkat(w, "indeks_relatif_nasional", False, "komoditas_id")
    for nama, kol in PERIODE.items():
        w[f"rank_naik_{nama}"] = _peringkat(w, kol, True, "komoditas_id")
        w[f"rank_turun_{nama}"] = _peringkat(w, kol, False, "komoditas_id")
        w[f"arah_{nama}"] = _arah(w[kol])
        w[f"perubahan_{nama}_rp"] = w["harga"] - w[PERIODE_LAG[nama]]
    w["rank_bergejolak"] = _peringkat(w, "vol_20", True, "komoditas_id")
    w["kelas_harga"] = np.ceil(w["rank_termurah"] * N_KELAS / w["jumlah_wilayah"]).astype(int)   # 1 = termurah ... N_KELAS = termahal
    w["status_data"] = np.where(w["is_imputed"] | w["is_stale"], "Tidak update", "Update")

    w = w.rename(columns={"ret_1_pct": "perubahan_harian_pct", "ret_5_pct": "perubahan_mingguan_pct",
                          "ret_20_pct": "perubahan_bulanan_pct", "vol_20": "volatilitas_20h_pct",
                          "is_imputed": "harga_diimputasi", "is_stale": "harga_beku"})
    w = w.merge(dim[["komoditas_id", "komoditas"]], on="komoditas_id", how="left")
    kolom = ["tanggal", "komoditas_id", "komoditas", "provinsi", "harga", "harga_nasional", "indeks_relatif_nasional",
             "selisih_vs_nasional_rp", "selisih_vs_nasional_pct", "status_relatif",
             "perubahan_harian_pct", "perubahan_mingguan_pct", "perubahan_bulanan_pct",
             "perubahan_harian_rp", "perubahan_mingguan_rp", "perubahan_bulanan_rp",
             "arah_harian", "arah_mingguan", "arah_bulanan", "volatilitas_20h_pct",
             "rank_termahal", "rank_termurah", "rank_naik_harian", "rank_naik_mingguan", "rank_naik_bulanan",
             "rank_turun_harian", "rank_turun_mingguan", "rank_turun_bulanan",
             "rank_bergejolak", "jumlah_wilayah", "kelas_harga", "status_data",
             "harga_diimputasi", "harga_beku", "hari_harga_sama_berturut"]
    return w[kolom].sort_values(["komoditas_id", "rank_termahal"]).reset_index(drop=True)


def peringkat_komoditas(snap: pd.DataFrame, wilayah: pd.DataFrame, dim: pd.DataFrame) -> pd.DataFrame:
    k = snap[snap["provinsi"] == NASIONAL].copy()
    k = k.rename(columns={"harga": "harga_nasional_rp", "ret_1_pct": "perubahan_harian_pct",
                          "ret_5_pct": "perubahan_mingguan_pct", "ret_20_pct": "perubahan_bulanan_pct",
                          "vol_20": "volatilitas_20h_pct", "is_imputed": "harga_diimputasi", "is_stale": "harga_beku"})
    for nama in PERIODE:
        k[f"rank_naik_{nama}"] = _peringkat(k, f"perubahan_{nama}_pct", True)
        k[f"rank_turun_{nama}"] = _peringkat(k, f"perubahan_{nama}_pct", False)
        k[f"arah_{nama}"] = _arah(k[f"perubahan_{nama}_pct"])
        k[f"perubahan_{nama}_rp"] = k["harga_nasional_rp"] - k[PERIODE_LAG[nama]]
    k["rank_bergejolak"] = _peringkat(k, "volatilitas_20h_pct", True)

    # disparitas harga antarwilayah (latar belakang PPT: "harga antar wilayah berbeda jauh")
    g = wilayah.groupby("komoditas_id")
    mx = wilayah.loc[g["harga"].idxmax(), ["komoditas_id", "provinsi", "harga"]].set_index("komoditas_id")
    mn = wilayah.loc[g["harga"].idxmin(), ["komoditas_id", "provinsi", "harga"]].set_index("komoditas_id")
    disp = pd.DataFrame({"provinsi_termahal": mx["provinsi"], "harga_tertinggi": mx["harga"],
                         "provinsi_termurah": mn["provinsi"], "harga_terendah": mn["harga"]}).reset_index()
    k = k.merge(disp, on="komoditas_id", how="left").merge(dim[["komoditas_id", "komoditas"]], on="komoditas_id", how="left")
    k["disparitas_pct"] = (k["harga_tertinggi"] - k["harga_terendah"]) / k["harga_nasional_rp"] * 100
    k["n_wilayah_di_atas_nasional"] = k["komoditas_id"].map(
        wilayah.groupby("komoditas_id")["status_relatif"].apply(lambda s: int((s == "Di atas nasional").sum())))
    kolom = ["tanggal", "komoditas_id", "komoditas", "harga_nasional_rp", "perubahan_harian_pct", "perubahan_mingguan_pct",
             "perubahan_bulanan_pct", "perubahan_harian_rp", "perubahan_mingguan_rp", "perubahan_bulanan_rp",
             "arah_harian", "arah_mingguan", "arah_bulanan", "volatilitas_20h_pct",
             "rank_naik_harian", "rank_naik_mingguan", "rank_naik_bulanan",
             "rank_turun_harian", "rank_turun_mingguan", "rank_turun_bulanan", "rank_bergejolak", "provinsi_termahal", "harga_tertinggi", "provinsi_termurah", "harga_terendah",
             "disparitas_pct", "n_wilayah_di_atas_nasional", "harga_diimputasi", "harga_beku"]
    return k[kolom].sort_values("rank_naik_mingguan").reset_index(drop=True)


# ----------------------------------------------------------------------------- pemeriksaan kualitas
def periksa(wilayah: pd.DataFrame, komoditas: pd.DataFrame, snap: pd.DataFrame, rep: dict) -> bool:
    n_kom = snap["komoditas_id"].nunique()
    n_prov = snap.loc[snap["provinsi"] != NASIONAL, "provinsi"].nunique()
    metrik = ["indeks_relatif_nasional", "perubahan_harian_pct", "perubahan_mingguan_pct", "perubahan_bulanan_pct",
              "volatilitas_20h_pct", "harga"]
    rank_w = [c for c in wilayah.columns if c.startswith("rank_")]
    kritis = {
        "jumlah baris wilayah = komoditas x provinsi": len(wilayah) == n_kom * n_prov,
        "jumlah baris komoditas = jumlah komoditas": len(komoditas) == n_kom,
        "tidak ada duplikat (komoditas, provinsi)": not wilayah.duplicated(["komoditas_id", "provinsi"]).any(),
        "metrik wilayah tidak ada yang kosong": bool(wilayah[metrik].notna().all().all()),
        "setiap komoditas punya peringkat 1 di semua jenis peringkat": bool(
            all((wilayah.groupby("komoditas_id")[c].min() == 1).all() for c in rank_w)),
        "peringkat tidak melebihi jumlah wilayah": bool((wilayah[rank_w].le(wilayah["jumlah_wilayah"], axis=0)).all().all()),
        "indeks relatif seri Nasional = 100": bool(np.allclose(snap.loc[snap.provinsi == NASIONAL, "indeks_relatif_nasional"], 100)),
        "nama komoditas ditemukan untuk semua baris": bool(wilayah["komoditas"].notna().all() and komoditas["komoditas"].notna().all()),
        "peringkat komoditas (naik, turun, bergejolak) punya peringkat 1 dan tidak melebihi jumlah komoditas": bool(
            all(komoditas[c].min() == 1 and komoditas[c].max() <= len(komoditas) for c in komoditas.columns if c.startswith("rank_"))),
        f"kelas_harga bernilai 1..{N_KELAS} dan tidak turun saat rank_termurah naik": bool(
            wilayah["kelas_harga"].between(1, N_KELAS).all()
            and wilayah.sort_values(["komoditas_id", "rank_termurah"]).groupby("komoditas_id")["kelas_harga"]
            .apply(lambda s: s.is_monotonic_increasing).all()),
        "kelas_harga: provinsi berharga sama dalam satu komoditas selalu satu kelas": bool(
            (wilayah.groupby(["komoditas_id", "harga"])["kelas_harga"].nunique() == 1).all()),
        "kelas_harga: kelas 1 memuat provinsi termurah dan kelas tertinggi memuat provinsi termahal": bool(
            (wilayah.loc[wilayah["rank_termurah"] == 1, "kelas_harga"] == 1).all()
            and (wilayah.loc[wilayah["rank_termahal"] == 1, "kelas_harga"] == N_KELAS).all()),
        "tanda perubahan Rupiah = tanda perubahan persen (semua jendela, wilayah dan komoditas)": bool(
            all((np.sign(df[f"perubahan_{n}_rp"]) == np.sign(df[f"perubahan_{n}_pct"])).all()
                for df in (wilayah, komoditas) for n in PERIODE)),
        "arah (naik/turun/tetap) sesuai tanda perubahan persen": bool(
            all(((df[f"arah_{n}"] == "naik") == (df[f"perubahan_{n}_pct"] > 0)).all()
                and ((df[f"arah_{n}"] == "turun") == (df[f"perubahan_{n}_pct"] < 0)).all()
                for df in (wilayah, komoditas) for n in PERIODE)),
        "peringkat turun: yang terendah bernilai paling negatif (bukan paling positif)": bool(
            all((wilayah.loc[wilayah[f"rank_turun_{n}"] == 1, f"perubahan_{n}_pct"].values
                 <= wilayah.groupby("komoditas_id")[f"perubahan_{n}_pct"].median().reindex(
                     wilayah.loc[wilayah[f"rank_turun_{n}"] == 1, "komoditas_id"]).values).all() for n in PERIODE)),
    }
    peringatan = {
        "seri wilayah dengan harga diimputasi pada tanggal acuan": int(wilayah["harga_diimputasi"].sum()),
        "seri wilayah dengan harga beku (>= 20 hari kerja sama)": int(wilayah["harga_beku"].sum()),
        "komoditas nasional dengan harga diimputasi/beku": int((komoditas["harga_diimputasi"] | komoditas["harga_beku"]).sum()),
        "kombinasi komoditas x periode dengan < 5 provinsi naik (top 5 naik tidak penuh)": int(
            sum((g[f"arah_{n}"] == "naik").sum() < 5 for _, g in wilayah.groupby("komoditas_id") for n in PERIODE)),
        "kombinasi komoditas x periode dengan < 5 provinsi turun (top 5 turun tidak penuh)": int(
            sum((g[f"arah_{n}"] == "turun").sum() < 5 for _, g in wilayah.groupby("komoditas_id") for n in PERIODE)),
    }
    rep["pemeriksaan_kritis"] = {k: bool(v) for k, v in kritis.items()}
    rep["peringatan"] = peringatan
    for k, v in kritis.items():
        print(("  OK   " if v else "  GAGAL ") + k)
    for k, v in peringatan.items():
        if v:
            print(f"  ! peringatan: {k}: {v}")
    return all(kritis.values())


def cetak_ringkasan(wilayah: pd.DataFrame, komoditas: pd.DataFrame) -> None:
    print("\nRingkasan peringkat (3 teratas per komoditas, provinsi):")
    for kom, g in wilayah.groupby("komoditas", sort=False):
        def top(kol, n=3):
            return ", ".join(g.nsmallest(n, kol, keep="first").sort_values(kol)["provinsi"])

        def top_arah(arah, n=3):    # hanya provinsi yang benar-benar naik / turun (perubahan tidak nol)
            d = g[g["arah_mingguan"] == arah].sort_values("perubahan_mingguan_pct", ascending=(arah == "turun"))
            return ", ".join(d["provinsi"].head(n)) or "(tidak ada)"
        print(f"  {kom}")
        print(f"    termahal      : {top('rank_termahal')}")
        print(f"    termurah      : {top('rank_termurah')}")
        print(f"    naik mingguan : {top_arah('naik')}")
        print(f"    turun mingguan: {top_arah('turun')}")
        print(f"    bergejolak    : {top('rank_bergejolak')}")
    print("\nKomoditas (harga nasional), urut paling naik mingguan:")
    print(komoditas[["komoditas", "harga_nasional_rp", "perubahan_harian_rp", "perubahan_mingguan_pct", "perubahan_bulanan_pct",
                     "volatilitas_20h_pct", "rank_bergejolak", "disparitas_pct"]].round(2).to_string(index=False))


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    ap.add_argument("--tanggal", default=None,
                    help="tanggal acuan YYYY-MM-DD (bawaan: tanggal terakhir). Jika bukan hari kerja, dipakai hari kerja sebelumnya.")
    a = ap.parse_args()

    fitur = cm.baca_fitur_harga(KOLOM_FITUR, a.dari_csv)
    dim = cm.baca_dim_komoditas(a.dari_csv)
    fitur["is_imputed"] = fitur["is_imputed"].astype(bool)
    fitur["is_stale"] = fitur["is_stale"].astype(bool)

    if a.tanggal:
        kandidat = fitur.loc[fitur["tanggal"] <= pd.Timestamp(a.tanggal), "tanggal"]
        if kandidat.empty:
            sys.exit(f"Tidak ada data pada atau sebelum {a.tanggal}.")
        acuan = kandidat.max()
    else:
        acuan = fitur["tanggal"].max()
    snap = fitur[fitur["tanggal"] == acuan].copy()
    print(f"Tanggal acuan: {acuan.date()} | {snap['komoditas_id'].nunique()} komoditas x "
          f"{snap.loc[snap.provinsi != NASIONAL, 'provinsi'].nunique()} provinsi")

    wilayah = peringkat_wilayah(snap, dim)
    komoditas = peringkat_komoditas(snap, wilayah, dim)
    rep = {"tanggal_acuan": str(acuan.date()), "jumlah_komoditas": int(len(komoditas)),
           "jumlah_provinsi": int(wilayah["jumlah_wilayah"].max())}

    print("\nPemeriksaan kualitas peringkat:")
    lolos = periksa(wilayah, komoditas, snap, rep)
    cetak_ringkasan(wilayah, komoditas)

    print()
    cm.simpan_tabel({OUT["wilayah"]: wilayah, OUT["komoditas"]: komoditas}, ke_db=not (a.tanpa_db or a.dari_csv))
    (cm.CSV_DIR / "quality_report_ranking.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if not lolos:
        sys.exit("\nQUALITY CHECK PERINGKAT GAGAL - lihat daftar di atas.")
    print("\nRanking selesai.")


if __name__ == "__main__":
    main()
