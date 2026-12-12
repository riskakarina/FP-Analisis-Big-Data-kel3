"""MODELLING 05 - STATUS PERINGATAN DINI: NORMAL / WASPADA / SIAGA  (menjawab pertanyaan analisis no. 3, bagian status)

    "Kapan terjadi lonjakan harga tidak wajar, dan apakah hari besar menjadi sinyal awal yang membuat suatu
     komoditas masuk status Waspada atau Siaga?"

Dijalankan sebagai tugas DAG Airflow SESUDAH modelling_01 dan modelling_04 (keduanya harus selesai dulu):
    modelling_01_forecasting --\\
                                +--> modelling_05_alert_status
    modelling_04_outlier_iqr  --/

Masukan  : schema `modelling` (PostgreSQL) atau CSV di data/processed/ (--dari-csv):
             forecast_prediksi, forecast_model_terpilih   dari modelling_01
             outlier_status_terkini, outlier_ambang, outlier_hari_besar   dari modelling_04
           features.fitur_kalender   (hari besar dalam horizon prakiraan)
           clean.dim_komoditas
Keluaran : schema `modelling` di PostgreSQL + CSV di data/processed/
           - alert_status      satu baris per (komoditas, provinsi + Nasional): status, alasan, bukti lonjakan dan prakiraan
           - alert_ringkasan   satu baris per komoditas (+ baris semua komoditas): jumlah provinsi Normal/Waspada/Siaga
           - quality_report_alert.json

Aturan status (sesuai PPT)
  Normal  : tidak ada lonjakan dan tidak ada kenaikan harga yang diprakirakan
  Waspada : ADA LONJAKAN, yaitu harga sudah naik melewati batas IQR (tau) menurut modelling_04
  Siaga   : ADA KENAIKAN HARGA, yaitu prakiraan harga melewati batas (tau) selama >= 3 hari kerja berturut-turut
  Jika keduanya terjadi sekaligus, statusnya Siaga (tingkat tertinggi); kedua penanda tetap dicatat terpisah.

Deteksi kenaikan harga yang diprakirakan
  * Model     : model terpilih tiap komoditas (forecast_model_terpilih), prakiraan titik (yhat) h = 1..10 hari kerja.
  * Batas     : tau yang SAMA dengan deteksi lonjakan (modelling_04), jadi kenaikan aktual dan kenaikan prakiraan diukur
                dengan penggaris yang sama. Perbandingan memakai >= seperti pada deteksi lonjakan.
  * Ukuran    : kenaikan prakiraan pada hari ke-h dihitung sebagai yhat_h / harga acuan - 1, dengan jendela MAKSIMAL 5 hari kerja
                (sama dengan jendela tau):
                  h <= 5 : harga acuan = harga terakhir yang nyata (tanggal asal prakiraan), jendela h hari
                  h >  5 : harga acuan = yhat_(h-5), jendela 5 hari, seluruhnya prakiraan
                Dengan begitu kenaikan yang SUDAH terjadi (dan sudah ditangkap sebagai Waspada) tidak terhitung lagi sebagai
                kenaikan prakiraan, dan jendela tidak pernah lebih panjang dari jendela tau (tidak menggelembungkan alarm).
  * Syarat    : melewati batas pada >= 3 hari kerja BERTURUT-TURUT di dalam horizon (mengurangi alarm palsu dari satu hari
                yang melenceng). Kolom `hari_beruntun_maks` mencatat run terpanjang.

Definisi lonjakan untuk Waspada
  Bawaan: lonjakan pada 5 hari kerja terakhir (kolom `lonjakan_5_hari_terakhir` dari modelling_04: hari ini melonjak atau
  baru melonjak), agar status tidak berkedip tiap hari ketika harga bertahan tinggi. Pakai `--jendela-lonjakan hari_ini`
  untuk hanya menghitung lonjakan pada tanggal terakhir.

Konteks hari besar (tidak mengubah status)
  Kolom `hari_besar_dalam_horizon` memuat hari besar yang jendela menjelangnya (H-14..H+7) beririsan dengan horizon prakiraan.
  `sinyal_hari_besar_historis` memuat hari besar tersebut jika modelling_04 menemukan lonjakan komoditas itu lebih sering muncul
  menjelang hari besar yang sama (lift >= 1,5 dan p < 0,05); `lift_hari_besar_maks` = lift terbesarnya. Ini petunjuk
  deskriptif, bukan bukti sebab-akibat.

Catatan
  * Status adalah aturan berbasis ambang, bukan model yang dilatih. Kualitasnya bergantung pada model prakiraan:
    komoditas yang model terpilihnya tidak mengalahkan Naive (skill MAE <= 0) ditandai `model_mengalahkan_naive` = False
    dan prakiraan kenaikannya (Siaga) perlu dibaca hati-hati. Status Waspada tidak bergantung pada model.
  * `catatan_kualitas` menandai harga terakhir hasil imputasi, harga beku, atau lonjakan yang dicurigai salah catat.
    Status tetap dihitung; penanda dipakai aplikasi untuk memberi peringatan pada pengguna.
  * Tanggal asal prakiraan (modelling_01) harus sama dengan tanggal status lonjakan (modelling_04); jika berbeda
    (salah satu belum dijalankan ulang) script berhenti (pemeriksaan kritis).

Cara menjalankan (dari root repo):
    python etl/modelling_05_alert_status.py                       # baca PostgreSQL, tulis PostgreSQL + CSV
    python etl/modelling_05_alert_status.py --dari-csv            # baca CSV, tulis CSV saja
    python etl/modelling_05_alert_status.py --dari-csv --hari-beruntun 2        # lebih sensitif (eksplorasi)
    python etl/modelling_05_alert_status.py --dari-csv --jendela-lonjakan hari_ini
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
HARI_BERTURUT = 3                 # prakiraan melewati batas selama >= segini hari kerja berturut-turut -> kenaikan harga
JENDELA_TAU = 5                   # jendela perubahan harga yang dipakai tau (hari kerja)
LIFT_SINYAL, P_SINYAL = 1.5, 0.05  # sama dengan kriteria "sinyal awal" di modelling_04
URUT_STATUS = {"Normal": 0, "Waspada": 1, "Siaga": 2}
HARI_BESAR = {"idulfitri": "Idulfitri", "iduladha": "Iduladha", "ramadan_awal": "Awal Ramadan (perkiraan)",
              "natal": "Natal", "tahun_baru": "Tahun Baru"}   # harus sama dengan NAMA_HARI_BESAR di modelling_04
SEMUA = "(semua komoditas)"
OUT = {"status": "alert_status", "ringkasan": "alert_ringkasan"}
KUNCI = ["komoditas_id", "provinsi"]


# ----------------------------------------------------------------------------- baca masukan
def baca_modelling(nama: str, dari_csv: bool, asal: str) -> pd.DataFrame:
    """Baca tabel hasil modelling lain; beri pesan yang menunjuk script penghasilnya jika belum ada."""
    if dari_csv and not (cm.CSV_DIR / f"{nama}.csv").exists():
        sys.exit(f"{cm.CSV_DIR / (nama + '.csv')} tidak ada. Jalankan etl/{asal} dulu.")
    return cm._baca(nama, dari_csv, skema=cm.SKEMA_DB)


# ----------------------------------------------------------------------------- kenaikan prakiraan
def _run_terpanjang(melewati: np.ndarray, k: int) -> tuple:
    """Dari matriks bool (n x H): panjang run True beruntun terpanjang, dan indeks (0-based) awal run PERTAMA berpanjang >= k (-1 jika tidak ada)."""
    n, H = melewati.shape
    terpanjang = np.zeros(n, dtype=int)
    berjalan = np.zeros(n, dtype=int)
    awal_pertama = np.full(n, -1, dtype=int)
    for h in range(H):
        berjalan = np.where(melewati[:, h], berjalan + 1, 0)
        terpanjang = np.maximum(terpanjang, berjalan)
        baru_cukup = (berjalan == k) & (awal_pertama < 0)
        awal_pertama = np.where(baru_cukup, h - k + 1, awal_pertama)
    return terpanjang, awal_pertama


def hitung_kenaikan_prakiraan(pred: pd.DataFrame, tau: pd.Series, hari_berturut: int) -> pd.DataFrame:
    """Per (komoditas, provinsi): apakah prakiraan model terpilih melewati tau selama >= hari_berturut hari kerja berturut-turut."""
    p = pred[pred["is_model_terpilih"]].copy()
    H = int(p["horizon"].max())
    y = p.pivot(index=KUNCI, columns="horizon", values="yhat").sort_index(axis=1)
    y0 = p.groupby(KUNCI)["harga_terakhir"].first().reindex(y.index)
    tgl = p.pivot(index=KUNCI, columns="horizon", values="tanggal_target").sort_index(axis=1).reindex(y.index)
    Y = np.column_stack([y0.to_numpy(float), y.to_numpy(float)])             # kolom 0 = harga terakhir, kolom h = yhat_h
    acuan = np.column_stack([Y[:, max(h - JENDELA_TAU, 0)] for h in range(1, H + 1)])
    kenaikan = (Y[:, 1:] / acuan - 1) * 100                                  # n x H, dalam persen
    tau_v = tau.reindex(y.index.get_level_values("komoditas_id")).to_numpy(float)[:, None]
    melewati = kenaikan >= tau_v
    terpanjang, h_awal = _run_terpanjang(melewati, hari_berturut)
    siaga = terpanjang >= hari_berturut
    out = pd.DataFrame({
        "kenaikan_prakiraan_maks_pct": kenaikan.max(axis=1),
        "kenaikan_per_batas_maks": (kenaikan / tau_v).max(axis=1),
        "hari_melewati_batas": melewati.sum(axis=1),
        "hari_beruntun_maks": terpanjang,
        "ada_kenaikan_prakiraan": siaga,
        "hari_ke_kenaikan_pertama": np.where(h_awal >= 0, h_awal + 1, np.nan),
        "tanggal_kenaikan_pertama": [(tgl.iloc[i, h_awal[i]] if h_awal[i] >= 0 else None) for i in range(len(y))],
        "harga_prakiraan_h5": Y[:, min(5, H)],
        "harga_prakiraan_h10": Y[:, min(10, H)],
        "perubahan_prakiraan_h5_pct": (Y[:, min(5, H)] / Y[:, 0] - 1) * 100,
        "perubahan_prakiraan_h10_pct": (Y[:, min(10, H)] / Y[:, 0] - 1) * 100,
        "harga_terakhir": Y[:, 0],
        "tanggal_asal_prakiraan": p.groupby(KUNCI)["tanggal_asal"].first().reindex(y.index).to_numpy(),
        "model": p.groupby(KUNCI)["model"].first().reindex(y.index).to_numpy(),
    }, index=y.index)
    return out.reset_index()


# ----------------------------------------------------------------------------- konteks hari besar
def konteks_hari_besar(kal: pd.DataFrame, asal: pd.Timestamp, akhir: pd.Timestamp, hb: pd.DataFrame) -> pd.DataFrame:
    """Per komoditas: hari besar yang jendela menjelangnya beririsan dengan horizon, dan apakah historisnya jadi sinyal awal."""
    jendela = kal[(kal["tanggal"] >= asal) & (kal["tanggal"] <= akhir)]
    dalam = [nama for kode, nama in HARI_BESAR.items() if f"menjelang_{kode}" in jendela and jendela[f"menjelang_{kode}"].astype(bool).any()]
    baris = []
    for kom, d in hb.groupby("komoditas_id"):
        d = d[d["hari_besar"].isin(dalam)]
        sinyal = d[(d["lift"] >= LIFT_SINYAL) & (d["p_value_fisher_satu_arah"] < P_SINYAL)
                   & d["kesimpulan"].str.startswith("sinyal awal")]
        baris.append({"komoditas_id": kom, "hari_besar_dalam_horizon": ", ".join(dalam),
                      "sinyal_hari_besar_historis": ", ".join(sinyal["hari_besar"]),
                      "lift_hari_besar_maks": float(sinyal["lift"].max()) if len(sinyal) else np.nan})
    return pd.DataFrame(baris)


# ----------------------------------------------------------------------------- status
def tentukan_status(s: pd.DataFrame) -> pd.DataFrame:
    s = s.copy()
    s["status"] = np.select([s["ada_kenaikan_prakiraan"], s["ada_lonjakan"]], ["Siaga", "Waspada"], default="Normal")
    s["tingkat"] = s["status"].map(URUT_STATUS)

    def _alasan(r) -> str:
        bagian = []
        if r["ada_kenaikan_prakiraan"]:
            bagian.append(f"prakiraan {r['model']} melewati batas {r['tau_pct']:.2f}% selama {int(r['hari_beruntun_maks'])} hari kerja berturut-turut "
                          f"(mulai {str(r['tanggal_kenaikan_pertama'])[:10]})")
        if r["ada_lonjakan"]:
            bagian.append("harga " + ("sedang melonjak" if r["lonjakan_hari_ini"] else "baru melonjak dalam 5 hari kerja terakhir")
                          + f" (kenaikan 5 hari {r['ret_5_pct']:.2f}% dari batas {r['tau_pct']:.2f}%)")
        return "; ".join(bagian) if bagian else "tidak ada lonjakan dan tidak ada kenaikan harga yang diprakirakan"

    s["alasan"] = s.apply(_alasan, axis=1)

    def _catatan(r) -> str:
        c = []
        if r["harga_diimputasi"]:
            c.append("harga terakhir hasil imputasi")
        if r["harga_beku"]:
            c.append("harga beku (sama berhari-hari)")
        if r["ada_lonjakan"] and r["dicurigai_salah_catat"]:
            c.append("lonjakan dicurigai salah catat")
        if r["ada_kenaikan_prakiraan"] and not r["model_mengalahkan_naive"]:
            c.append("model prakiraan tidak mengalahkan Naive")
        return "; ".join(c)

    s["catatan_kualitas"] = s.apply(_catatan, axis=1)
    return s


def bangun_ringkasan(s: pd.DataFrame) -> pd.DataFrame:
    def _satu(d: pd.DataFrame, kom_id, nama) -> dict:
        prov = d[d["provinsi"] != NASIONAL]
        nas = d[d["provinsi"] == NASIONAL]
        sg, wp = prov[prov["status"] == "Siaga"], prov[prov["status"] == "Waspada"]
        return {"komoditas_id": kom_id, "komoditas": nama, "tanggal": d["tanggal"].iloc[0],
                "n_provinsi": int(len(prov)),
                "n_normal": int((prov["status"] == "Normal").sum()), "n_waspada": int(len(wp)), "n_siaga": int(len(sg)),
                "porsi_waspada_siaga_pct": float((prov["status"] != "Normal").mean() * 100),
                "status_nasional": nas["status"].iloc[0] if len(nas) and kom_id else None,
                "provinsi_siaga": ", ".join(sorted(sg["provinsi"])), "provinsi_waspada": ", ".join(sorted(wp["provinsi"])),
                "model": d["model"].iloc[0] if kom_id else None,
                "model_mengalahkan_naive": bool(d["model_mengalahkan_naive"].iloc[0]) if kom_id else None,
                "hari_besar_dalam_horizon": d["hari_besar_dalam_horizon"].iloc[0] if kom_id else None,
                "sinyal_hari_besar_historis": d["sinyal_hari_besar_historis"].iloc[0] if kom_id else None}
    baris = [_satu(d, kid, d["komoditas"].iloc[0]) for kid, d in s.groupby("komoditas_id")]
    baris.append(_satu(s, None, SEMUA))
    return pd.DataFrame(baris)


# ----------------------------------------------------------------------------- pemeriksaan kualitas
def periksa(s: pd.DataFrame, ring: pd.DataFrame, pred: pd.DataFrame, status04: pd.DataFrame, ambang04: pd.DataFrame,
            terpilih: pd.DataFrame, hari_berturut: int, rep: dict) -> bool:
    n_seri = status04.groupby(KUNCI).ngroups
    H = int(pred["horizon"].max())
    pt = pred[pred["is_model_terpilih"]]
    tau_ref = ambang04.set_index("komoditas_id")["batas_atas_tau_pct"]
    model_ref = terpilih.set_index("komoditas_id")["model"]
    per_kom = ring[ring["komoditas_id"].notna()]
    kritis = {
        "satu baris per seri (komoditas x provinsi) dan tanpa duplikat": bool(len(s) == n_seri and not s.duplicated(KUNCI).any()),
        "seri sama dengan modelling_04 dan prakiraan modelling_01": bool(
            set(map(tuple, s[KUNCI].values)) == set(map(tuple, status04[KUNCI].values)) == set(map(tuple, pt[KUNCI].drop_duplicates().values))),
        "tanggal asal prakiraan = tanggal status lonjakan (01 dan 04 dari data yang sama)": bool(
            s["tanggal_asal_prakiraan"].nunique() == 1 and pd.Timestamp(s["tanggal_asal_prakiraan"].iloc[0]) == pd.Timestamp(status04["tanggal"].iloc[0])),
        "prakiraan model terpilih lengkap h=1..H dan > 0 untuk semua seri": bool(
            (pt.groupby(KUNCI)["horizon"].nunique() == H).all() and pt["yhat"].notna().all() and (pt["yhat"] > 0).all()),
        "batas tau sama dengan outlier_ambang (modelling_04)": bool(
            np.allclose(s["tau_pct"].to_numpy(float), tau_ref.reindex(s["komoditas_id"]).to_numpy(float), atol=1e-9, rtol=0)),
        "model di status = forecast_model_terpilih": bool((s["model"].to_numpy() == model_ref.reindex(s["komoditas_id"]).to_numpy()).all()),
        "status hanya Normal / Waspada / Siaga": bool(s["status"].isin(list(URUT_STATUS)).all()),
        "Siaga <=> prakiraan melewati batas >= hari berturut-turut": bool(
            ((s["status"] == "Siaga") == (s["hari_beruntun_maks"] >= hari_berturut)).all()),
        "Waspada hanya jika ada lonjakan dan tidak Siaga; Normal jika tidak ada keduanya": bool(
            (s.loc[s["status"] == "Waspada", "ada_lonjakan"].all()) and not s.loc[s["status"] == "Waspada", "ada_kenaikan_prakiraan"].any()
            and not (s.loc[s["status"] == "Normal", ["ada_lonjakan", "ada_kenaikan_prakiraan"]].any().any())),
        "ringkasan: Normal + Waspada + Siaga = jumlah provinsi (tanpa Nasional)": bool(
            ((per_kom["n_normal"] + per_kom["n_waspada"] + per_kom["n_siaga"]) == per_kom["n_provinsi"]).all()
            and per_kom["n_provinsi"].sum() == (s["provinsi"] != NASIONAL).sum()),
        "setiap komoditas punya status Nasional": bool((s["provinsi"] == NASIONAL).sum() == s["komoditas_id"].nunique()),
    }
    prov = s[s["provinsi"] != NASIONAL]
    peringatan = {
        "komoditas yang model terpilihnya tidak mengalahkan Naive (Siaga kurang dapat diandalkan)": int((~per_kom["model_mengalahkan_naive"].astype(bool)).sum()),
        "seri Siaga/Waspada dengan catatan kualitas data": int(((s["status"] != "Normal") & (s["catatan_kualitas"] != "")).sum()),
        "tidak ada seri Siaga sama sekali (prakiraan mungkin terlalu halus terhadap batas)": int(not (s["status"] == "Siaga").any()),
        "lebih dari separuh provinsi Waspada/Siaga pada satu komoditas": int((per_kom["porsi_waspada_siaga_pct"] > 50).sum()),
        "seri Waspada yang sudah >= 3 hari lonjakan beruntun": int(((s["status"] != "Normal") & (s["hari_lonjakan_beruntun"] >= 3)).sum()),
    }
    rep["pemeriksaan_kritis"] = {k: bool(v) for k, v in kritis.items()}
    rep["peringatan"] = peringatan
    for k, v in kritis.items():
        print(("  OK   " if v else "  GAGAL ") + k)
    for k, v in peringatan.items():
        if v:
            print(f"  ! peringatan: {k}: {v}")
    return all(kritis.values())


def cetak_ringkasan(ring: pd.DataFrame, s: pd.DataFrame) -> None:
    print("\nStatus per komoditas (34 provinsi):")
    print(ring[["komoditas", "n_normal", "n_waspada", "n_siaga", "status_nasional", "model", "model_mengalahkan_naive"]].to_string(index=False))
    print(f"\nHari besar dalam horizon prakiraan: {ring['hari_besar_dalam_horizon'].dropna().iloc[0] or '(tidak ada)'}")
    for r in ring[ring["komoditas_id"].notna()].itertuples():
        if r.sinyal_hari_besar_historis:
            print(f"  {r.komoditas}: historisnya lonjakan lebih sering menjelang {r.sinyal_hari_besar_historis}")
    top = s[s["status"] != "Normal"].sort_values(["tingkat", "ret_5_per_batas"], ascending=False).head(8)
    if len(top):
        print("\nSeri berstatus tertinggi:")
        print(top[["komoditas", "provinsi", "status", "ret_5_pct", "tau_pct", "kenaikan_prakiraan_maks_pct", "hari_beruntun_maks"]].round(2).to_string(index=False))


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    ap.add_argument("--hari-beruntun", type=int, default=HARI_BERTURUT,
                    help=f"prakiraan harus melewati batas sekian hari kerja berturut-turut untuk Siaga (bawaan {HARI_BERTURUT}, sesuai PPT)")
    ap.add_argument("--jendela-lonjakan", choices=["5_hari", "hari_ini"], default="5_hari",
                    help="Waspada jika lonjakan terjadi dalam 5 hari kerja terakhir (bawaan) atau hanya pada tanggal terakhir")
    a = ap.parse_args()
    if a.hari_beruntun < 1:
        sys.exit("--hari-beruntun minimal 1.")

    pred = baca_modelling("forecast_prediksi", a.dari_csv, "modelling_01_forecasting.py")
    terpilih = baca_modelling("forecast_model_terpilih", a.dari_csv, "modelling_01_forecasting.py")
    st04 = baca_modelling("outlier_status_terkini", a.dari_csv, "modelling_04_outlier_iqr.py")
    amb04 = baca_modelling("outlier_ambang", a.dari_csv, "modelling_04_outlier_iqr.py")
    hb = baca_modelling("outlier_hari_besar", a.dari_csv, "modelling_04_outlier_iqr.py")
    kal = cm.baca_kalender(a.dari_csv)
    dim = cm.baca_dim_komoditas(a.dari_csv)
    for kol in ["is_lonjakan", "lonjakan_5_hari_terakhir", "harga_diimputasi", "harga_beku", "dicurigai_salah_catat"]:
        st04[kol] = st04[kol].astype(bool)
    pred["is_model_terpilih"] = pred["is_model_terpilih"].astype(bool)
    pred["tanggal_target"] = pd.to_datetime(pred["tanggal_target"])
    st04["tanggal"] = pd.to_datetime(st04["tanggal"])

    tau = amb04.set_index("komoditas_id")["batas_atas_tau_pct"]
    kp = hitung_kenaikan_prakiraan(pred, tau, a.hari_beruntun)
    asal = pd.Timestamp(kp["tanggal_asal_prakiraan"].iloc[0])
    akhir = pred["tanggal_target"].max()
    print(f"Prakiraan dari {asal.date()} s.d. {akhir.date()} (h = 1..{int(pred['horizon'].max())} hari kerja) | status lonjakan: {st04['tanggal'].iloc[0].date()} | "
          f"Siaga = prakiraan >= batas selama {a.hari_beruntun} hari kerja berturut-turut | Waspada = lonjakan "
          f"{'pada 5 hari kerja terakhir' if a.jendela_lonjakan == '5_hari' else 'pada tanggal terakhir'}")

    lonj = st04[KUNCI + ["tanggal", "komoditas", "ret_5_pct", "tau_pct", "ret_5_per_batas", "is_lonjakan", "lonjakan_5_hari_terakhir",
                         "hari_lonjakan_beruntun", "status_lonjakan", "harga_diimputasi", "harga_beku", "dicurigai_salah_catat"]]
    s = lonj.merge(kp, on=KUNCI, how="inner", validate="one_to_one")
    s = s.rename(columns={"is_lonjakan": "lonjakan_hari_ini", "lonjakan_5_hari_terakhir": "lonjakan_5h"})
    s["ada_lonjakan"] = s["lonjakan_5h"] if a.jendela_lonjakan == "5_hari" else s["lonjakan_hari_ini"]

    mt = terpilih.set_index("komoditas_id")
    s["skill_mae_pct"] = s["komoditas_id"].map(mt["skill_mae_rata_pct"])
    s["model_mengalahkan_naive"] = s["skill_mae_pct"] > 0
    s = s.merge(konteks_hari_besar(kal, asal, akhir, hb), on="komoditas_id", how="left")
    for kol in ["hari_besar_dalam_horizon", "sinyal_hari_besar_historis"]:
        s[kol] = s[kol].fillna("")
    s = tentukan_status(s)
    s["tanggal"] = s["tanggal"].dt.normalize()
    s["tanggal_kenaikan_pertama"] = pd.to_datetime(s["tanggal_kenaikan_pertama"])

    kolom = ["tanggal", "komoditas_id", "komoditas", "provinsi", "status", "alasan", "ada_lonjakan", "ada_kenaikan_prakiraan",
             "harga_terakhir", "ret_5_pct", "tau_pct", "ret_5_per_batas", "lonjakan_hari_ini", "lonjakan_5h", "hari_lonjakan_beruntun",
             "status_lonjakan", "model", "model_mengalahkan_naive", "skill_mae_pct", "kenaikan_prakiraan_maks_pct", "kenaikan_per_batas_maks",
             "hari_melewati_batas", "hari_beruntun_maks", "hari_ke_kenaikan_pertama", "tanggal_kenaikan_pertama",
             "harga_prakiraan_h5", "perubahan_prakiraan_h5_pct", "harga_prakiraan_h10", "perubahan_prakiraan_h10_pct",
             "hari_besar_dalam_horizon", "sinyal_hari_besar_historis", "lift_hari_besar_maks",
             "harga_diimputasi", "harga_beku", "dicurigai_salah_catat", "catatan_kualitas", "tanggal_asal_prakiraan", "tingkat"]
    s = s[kolom].sort_values(["komoditas_id", "tingkat", "ret_5_per_batas"], ascending=[True, False, False]).reset_index(drop=True)
    ring = bangun_ringkasan(s)

    rep = {"tanggal_asal_prakiraan": str(asal.date()), "tanggal_status_lonjakan": str(st04["tanggal"].iloc[0].date()),
           "hari_beruntun": a.hari_beruntun, "jendela_lonjakan": a.jendela_lonjakan, "jumlah_seri": int(len(s)),
           "jumlah_status": {k: int((s["status"] == k).sum()) for k in URUT_STATUS},
           "status_per_komoditas": {r.komoditas_id: {"normal": int(r.n_normal), "waspada": int(r.n_waspada), "siaga": int(r.n_siaga)}
                                    for r in ring[ring["komoditas_id"].notna()].itertuples()}}
    print("\nPemeriksaan kualitas status peringatan:")
    lolos = periksa(s, ring, pred, st04, amb04, terpilih, a.hari_beruntun, rep)
    cetak_ringkasan(ring, s)

    print()
    cm.simpan_tabel({OUT["status"]: s, OUT["ringkasan"]: ring}, ke_db=not (a.tanpa_db or a.dari_csv))
    (cm.CSV_DIR / "quality_report_alert.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if not lolos:
        sys.exit("\nQUALITY CHECK STATUS PERINGATAN GAGAL - lihat daftar di atas.")
    print("\nStatus peringatan selesai.")


if __name__ == "__main__":
    main()
