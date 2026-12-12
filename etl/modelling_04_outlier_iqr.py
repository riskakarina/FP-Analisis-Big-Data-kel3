"""MODELLING 04 - DETEKSI LONJAKAN HARGA DENGAN IQR  (menjawab pertanyaan analisis no. 3, bagian lonjakan)

    "Kapan terjadi lonjakan harga tidak wajar, dan apakah hari besar menjadi sinyal awal ...?"

Dijalankan sebagai tugas DAG Airflow SESUDAH `feature_engineering` (tidak bergantung pada modelling_01/02/03):
    feature_engineering -> modelling_04_outlier_iqr -> modelling_05_alert_status
    (modelling_05_alert_status menggabungkan hasil modelling_01 dan file ini menjadi Normal / Waspada / Siaga)

Masukan  : features.fitur_harga, features.fitur_kalender, features.ambang_lonjakan (PostgreSQL)
           atau CSV di data/processed/ (--dari-csv)
           clean.dim_komoditas  (nama komoditas)
Keluaran : schema `modelling` di PostgreSQL + CSV di data/processed/
           - outlier_ambang         satu baris per komoditas: Q1, Q3, IQR, batas atas (tau) dan batas bawah, pembanding
                                    mean + 3 simpangan baku, porsi hari lonjakan pada masa latih dan uji
           - outlier_episode        satu baris per episode lonjakan (komoditas x provinsi): awal, akhir, puncak, hari besar terdekat
           - outlier_status_terkini satu baris per (komoditas, provinsi) pada tanggal terakhir: status lonjakan hari ini
                                    (INI yang dibaca modelling_05_alert_status untuk status Waspada)
           - outlier_ringkasan      satu baris per komoditas: jumlah episode, provinsi paling sering, bulan tersering
           - outlier_hari_besar     satu baris per (komoditas, hari besar): apakah awal lonjakan lebih sering terjadi menjelang hari besar
           - quality_report_outlier.json

Metode (sesuai PPT: "IQR, memakai kuartil, jadi lonjakan besar di masa lalu tidak mengacaukan perhitungan batasnya;
batas dihitung dari data tiap komoditas sendiri")
  * Ukuran lonjakan : kenaikan harga 5 hari kerja (`ret_5_pct`, ~ 1 pekan). Persen dipakai agar komoditas berbeda satuan sebanding.
  * Batas per komoditas : tau = Q3 + 1,5 x IQR dari `ret_5_pct`, 34 provinsi digabung (tanpa "Nasional"), HANYA data latih
               (tanggal <= train_end) dan hanya hari yang harganya asli (bukan imputasi) pada hari ini maupun 5 hari lalu.
               Batas dihitung ulang di sini lalu DICOCOKKAN dengan features.ambang_lonjakan, supaya penanda `is_lonjakan`
               di feature engineering dan di file ini pasti memakai batas yang sama (pemeriksaan kritis).
               Jika IQR = 0 (harga sangat sering sama) dipakai persentil ke-90, sama seperti feature_engineering.
  * Batas bawah  : Q1 - 1,5 x IQR dicatat sebagai informasi (penurunan tajam). Peringatan dini hanya untuk KENAIKAN,
               jadi batas bawah tidak dipakai untuk status.
  * Lonjakan  : hari dengan ret_5_pct >= tau (kolom `is_lonjakan` dari feature engineering, dicek ulang di sini).
  * Episode   : lonjakan yang berjarak <= 5 hari kerja digabung menjadi satu episode, supaya satu kejadian tidak dihitung
               puluhan kali. Awal episode = lonjakan tanpa lonjakan lain dalam 5 hari kerja sebelumnya (sama dengan
               `is_awal_episode_lonjakan`).
  * Pembanding : batas mean + 3 simpangan baku dari data yang sama ditampilkan di `outlier_ambang`. Pada data harga pangan
               yang ekornya berat, batas itu ikut membesar karena lonjakan lama, sedangkan IQR tidak; ini alasan pemilihan IQR.
  * Hari besar : untuk tiap komoditas dan hari besar (Idulfitri, Iduladha, awal Ramadan, Natal, Tahun Baru), dibandingkan
               peluang sebuah (seri, hari) menjadi AWAL episode lonjakan saat `menjelang_<hari besar>` (H-14 s.d. H+7)
               dengan peluang di luar jendela itu. `lift` = rasio kedua peluang (> 1: lonjakan lebih sering muncul
               menjelang hari besar). Uji Fisher dilaporkan sebagai petunjuk, bukan bukti kausal.

Catatan
  * Metode ini deskriptif (tidak ada model yang dilatih), tetapi batas tau tetap hanya memakai data latih supaya tidak bocor
    dan tidak berubah-ubah tiap hari; masa uji (sesudah train_end) memperlihatkan seberapa stabil batas itu.
  * Hari yang dicurigai salah catat (`dq_dicurigai_salah_catat`, memakai informasi masa depan) TIDAK dibuang dari deteksi, supaya
    sama dengan feature engineering. Episode yang jendelanya memuat hari seperti itu diberi penanda `dicurigai_salah_catat`
    agar bisa disaring di aplikasi.
  * Harga beku (`is_stale`) tidak mungkin menjadi lonjakan, tetapi seri yang baru "mencair" setelah lama beku dapat tampak
    melonjak; penanda `harga_beku_sebelumnya` pada episode membantu menyaringnya.
  * Seri "Nasional" ikut di outlier_episode dan outlier_status_terkini (untuk tampilan nasional), tetapi tidak dihitung di
    outlier_ringkasan dan outlier_hari_besar karena merupakan agregat dari provinsi yang sama.
  * Satu hari dalam satu komoditas dilihat di 34 provinsi sekaligus, jadi observasi antar provinsi tidak independen. Nilai-p uji
    Fisher cenderung terlalu kecil; baca `lift` dan jumlah kejadian lebih dulu.

Cara menjalankan (dari root repo):
    python etl/modelling_04_outlier_iqr.py                    # baca PostgreSQL, tulis PostgreSQL + CSV
    python etl/modelling_04_outlier_iqr.py --dari-csv         # baca CSV, tulis CSV saja
    python etl/modelling_04_outlier_iqr.py --dari-csv --pengali 3    # batas "ekstrem" (Q3 + 3 x IQR), hanya untuk eksplorasi
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import fisher_exact

sys.path.insert(0, str(Path(__file__).parent))
import modelling_common as cm  # noqa: E402

# ----------------------------------------------------------------------------- parameter
NASIONAL = "Nasional"
IQR_PENGALI = 1.5                 # harus sama dengan IQR_PENGALI di feature_engineering.py
SIGMA_PEMBANDING = 3.0            # pembanding: mean + 3 simpangan baku
JEDA_EPISODE = 5                  # lonjakan berjarak <= segini hari kerja digabung menjadi satu episode
PERSENTIL_CADANGAN = 0.90         # dipakai jika IQR = 0 (sama dengan feature_engineering)
TOLERANSI_TAU = 1e-9              # selisih tau (hitung ulang vs features.ambang_lonjakan) yang masih dianggap sama
BATAS_STALE_HARI = 20             # sama dengan MIN_STALE_HARI di feature_engineering
MIN_KEJADIAN_HARI_BESAR = 10      # kurang dari ini awal episode dalam jendela -> hasil hari besar diberi catatan "data sedikit"
HARI_BESAR = ["idulfitri", "iduladha", "ramadan_awal", "natal", "tahun_baru"]
NAMA_HARI_BESAR = {"idulfitri": "Idulfitri", "iduladha": "Iduladha", "ramadan_awal": "Awal Ramadan (perkiraan)",
                   "natal": "Natal", "tahun_baru": "Tahun Baru"}
NAMA_BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
              "November", "Desember"]
KOLOM_FITUR_DB = (["tanggal", "komoditas_id", "provinsi", "harga", "ret_5_pct", "is_imputed", "is_stale",
                   "hari_harga_sama_berturut", "tau_pct", "is_lonjakan", "is_awal_episode_lonjakan",
                   "dq_dicurigai_salah_catat", "kalender_tersedia", "bulan"]
                  + [f"{p}_{h}" for h in HARI_BESAR for p in ("menjelang", "hari_ke")])
OUT = {"ambang": "outlier_ambang", "episode": "outlier_episode", "status": "outlier_status_terkini",
       "ringkasan": "outlier_ringkasan", "hari_besar": "outlier_hari_besar"}


# ----------------------------------------------------------------------------- batas IQR
def hitung_ambang(f: pd.DataFrame, train_end: pd.Timestamp, pengali: float) -> pd.DataFrame:
    """Batas IQR per komoditas dari data latih. f harus berurut per (komoditas, provinsi, tanggal)."""
    g = f.groupby(["komoditas_id", "provinsi"], sort=False)["is_imputed"]
    asli5 = (~f["is_imputed"]) & g.shift(5).eq(False)             # harga hari ini dan 5 hari lalu sama-sama asli
    layak = f["ret_5_pct"].notna() & asli5 & (f["provinsi"] != NASIONAL)
    latih = f[layak & (f["tanggal"] <= train_end)]
    uji = f[layak & (f["tanggal"] > train_end)]

    baris = []
    for kom, d in latih.groupby("komoditas_id"):
        x = d["ret_5_pct"]
        q1, q3 = x.quantile([0.25, 0.75])
        iqr = q3 - q1
        if iqr > 0:
            tau, metode = q3 + pengali * iqr, f"Q3 + {pengali:g} x IQR"
        else:
            tau, metode = x.quantile(PERSENTIL_CADANGAN), f"persentil ke-{int(PERSENTIL_CADANGAN * 100)} (IQR = 0)"
        batas_bawah = q1 - pengali * iqr
        sigma = x.mean() + SIGMA_PEMBANDING * x.std()
        xu = uji.loc[uji["komoditas_id"] == kom, "ret_5_pct"]
        baris.append({
            "komoditas_id": kom, "q1": q1, "q3": q3, "iqr": iqr, "pengali": pengali,
            "batas_atas_tau_pct": tau, "batas_bawah_pct": batas_bawah, "metode": metode,
            "batas_mean_3sd_pct": sigma, "tau_per_sigma_banding": tau / sigma if sigma else np.nan,
            "n_data_latih": int(len(x)), "n_data_uji": int(len(xu)), "train_end": str(train_end.date()),
            "porsi_lonjakan_latih_pct": float((x >= tau).mean() * 100),
            "porsi_lonjakan_uji_pct": float((xu >= tau).mean() * 100) if len(xu) else np.nan,
            "porsi_lonjakan_latih_mean3sd_pct": float((x >= sigma).mean() * 100),
        })
    return pd.DataFrame(baris)


# ----------------------------------------------------------------------------- penanda lonjakan dan episode
def tandai_lonjakan(f: pd.DataFrame, ambang: pd.DataFrame, train_end: pd.Timestamp) -> pd.DataFrame:
    """Pasang tau hasil hitung ulang, `lonjakan` (>= tau, harga asli), awal episode, nomor episode."""
    f = f.merge(ambang[["komoditas_id", "batas_atas_tau_pct"]], on="komoditas_id", how="left")
    f = f.sort_values(["komoditas_id", "provinsi", "tanggal"]).reset_index(drop=True)
    g = f.groupby(["komoditas_id", "provinsi"], sort=False)
    asli5 = (~f["is_imputed"]) & g["is_imputed"].shift(5).eq(False)
    f["lonjakan"] = (f["ret_5_pct"] >= f["batas_atas_tau_pct"]) & asli5
    f["_l"] = f["lonjakan"].astype(float)
    g = f.groupby(["komoditas_id", "provinsi"], sort=False)
    sebelum = g["_l"].transform(lambda s: s.shift(1).rolling(JEDA_EPISODE, min_periods=1).max()).fillna(0)
    f["awal_episode"] = f["lonjakan"] & (sebelum == 0)
    # nomor episode urut per seri; hari non-lonjakan di dalam episode (jeda <= 5 hari) ikut episode yang sama
    f["_no"] = f.groupby(["komoditas_id", "provinsi"], sort=False)["awal_episode"].cumsum()
    f["fase"] = np.where(f["tanggal"] <= train_end, "latih", "uji")
    return f.drop(columns=["_l"])


def bangun_episode(f: pd.DataFrame, nama: dict) -> pd.DataFrame:
    """Satu baris per episode lonjakan."""
    L = f[f["lonjakan"]].copy()
    if L.empty:
        return pd.DataFrame()
    # penanda salah catat: ada hari dicurigai pada 6 hari kerja terakhir (t-5 .. t) sebelum/di hari lonjakan
    g = f.groupby(["komoditas_id", "provinsi"], sort=False)["dq_dicurigai_salah_catat"]
    f["_dq6"] = g.transform(lambda s: s.astype(float).rolling(JEDA_EPISODE + 1, min_periods=1).max()).astype(bool)
    L["_dq6"] = f.loc[L.index, "_dq6"].values
    # harga beku sebelumnya: 5 hari kerja sebelum hari lonjakan, harga sudah sama >= BATAS_STALE_HARI hari berturut
    ke_stale = f.groupby(["komoditas_id", "provinsi"], sort=False)["hari_harga_sama_berturut"].shift(JEDA_EPISODE)
    L["_stale_sblm"] = ke_stale.loc[L.index].values >= BATAS_STALE_HARI
    L["_rasio"] = L["ret_5_pct"] / L["batas_atas_tau_pct"]

    kunci = ["komoditas_id", "provinsi", "_no"]
    agg = L.groupby(kunci).agg(
        tanggal_awal=("tanggal", "min"), tanggal_akhir=("tanggal", "max"), n_hari_lonjakan=("tanggal", "size"),
        puncak_ret_5_pct=("ret_5_pct", "max"), tau_pct=("batas_atas_tau_pct", "first"),
        fase=("fase", "first"), dicurigai_salah_catat=("_dq6", "max"), harga_beku_sebelumnya=("_stale_sblm", "max"),
    ).reset_index()
    idx_puncak = L.groupby(kunci)["ret_5_pct"].idxmax()
    agg = agg.merge(L.loc[idx_puncak, kunci + ["tanggal", "harga"]].rename(
        columns={"tanggal": "tanggal_puncak", "harga": "harga_saat_puncak"}), on=kunci, how="left")
    # harga 5 hari kerja sebelum awal episode tidak disimpan di L; ambil dari `harga / (1 + ret/100)` di hari puncak
    agg["harga_5_hari_sebelum_puncak"] = agg["harga_saat_puncak"] / (1 + agg["puncak_ret_5_pct"] / 100)
    agg["puncak_per_batas"] = agg["puncak_ret_5_pct"] / agg["tau_pct"]
    agg["durasi_hari_kalender"] = (agg["tanggal_akhir"] - agg["tanggal_awal"]).dt.days + 1

    # hari besar terdekat di tanggal awal: pilih yang |hari_ke_| terkecil di antara hari besar yang dalam jendela "menjelang"
    awal = f.set_index(["komoditas_id", "provinsi", "tanggal"])
    kunci_awal = list(zip(agg["komoditas_id"], agg["provinsi"], agg["tanggal_awal"]))
    sub = awal.loc[kunci_awal]
    terdekat, jarak = [], []
    for _, r in sub.iterrows():
        kand = [(abs(r[f"hari_ke_{h}"]), h, r[f"hari_ke_{h}"]) for h in HARI_BESAR
                if bool(r[f"menjelang_{h}"]) and pd.notna(r[f"hari_ke_{h}"])]
        if kand:
            _, h, d = min(kand)
            terdekat.append(NAMA_HARI_BESAR[h])
            jarak.append(float(d))
        else:
            terdekat.append(None)
            jarak.append(np.nan)
    agg["hari_besar_menjelang"] = terdekat
    agg["hari_ke_hari_besar"] = jarak          # negatif = sebelum hari besar
    agg["komoditas"] = agg["komoditas_id"].map(nama)
    agg["tahun"] = agg["tanggal_awal"].dt.year
    agg["bulan"] = agg["tanggal_awal"].dt.month
    kolom = ["komoditas_id", "komoditas", "provinsi", "tanggal_awal", "tanggal_akhir", "durasi_hari_kalender",
             "n_hari_lonjakan", "tanggal_puncak", "puncak_ret_5_pct", "tau_pct", "puncak_per_batas",
             "harga_5_hari_sebelum_puncak", "harga_saat_puncak", "hari_besar_menjelang", "hari_ke_hari_besar",
             "fase", "tahun", "bulan", "dicurigai_salah_catat", "harga_beku_sebelumnya"]
    return agg[kolom].sort_values(["komoditas_id", "tanggal_awal", "provinsi"]).reset_index(drop=True)


# ----------------------------------------------------------------------------- status terkini
def bangun_status(f: pd.DataFrame, nama: dict) -> pd.DataFrame:
    """Status lonjakan pada tanggal terakhir tiap (komoditas, provinsi). Dibaca modelling_05_alert_status."""
    g = f.groupby(["komoditas_id", "provinsi"], sort=False)
    f = f.assign(_l=f["lonjakan"].astype(int))
    f["_l5"] = g["lonjakan"].transform(lambda s: s.astype(float).rolling(JEDA_EPISODE, min_periods=1).max()).astype(bool)
    # lonjakan berturut-turut sampai hari ini
    kelompok = (~f["lonjakan"]).groupby([f["komoditas_id"], f["provinsi"]]).cumsum()
    f["_beruntun"] = f.groupby(["komoditas_id", "provinsi", kelompok]).cumcount()
    f["_beruntun"] = np.where(f["lonjakan"], f["_beruntun"] + 1, 0)
    akhir = f.sort_values("tanggal").groupby(["komoditas_id", "provinsi"], sort=False).tail(1)
    s = pd.DataFrame({
        "tanggal": akhir["tanggal"].values, "komoditas_id": akhir["komoditas_id"].values,
        "komoditas": akhir["komoditas_id"].map(nama).values, "provinsi": akhir["provinsi"].values,
        "harga": akhir["harga"].values, "ret_5_pct": akhir["ret_5_pct"].values,
        "tau_pct": akhir["batas_atas_tau_pct"].values,
        "ret_5_per_batas": (akhir["ret_5_pct"] / akhir["batas_atas_tau_pct"]).values,
        "is_lonjakan": akhir["lonjakan"].values,
        "lonjakan_5_hari_terakhir": akhir["_l5"].values,
        "hari_lonjakan_beruntun": akhir["_beruntun"].values.astype(int),
        "harga_diimputasi": akhir["is_imputed"].values, "harga_beku": akhir["is_stale"].values,
        "dicurigai_salah_catat": akhir["dq_dicurigai_salah_catat"].values,
    })
    s["status_lonjakan"] = np.where(s["is_lonjakan"], "Lonjakan",
                                    np.where(s["lonjakan_5_hari_terakhir"], "Baru melonjak", "Tidak ada lonjakan"))
    return s.sort_values(["komoditas_id", "ret_5_per_batas"], ascending=[True, False]).reset_index(drop=True)


# ----------------------------------------------------------------------------- ringkasan
def bangun_ringkasan(f: pd.DataFrame, ep: pd.DataFrame, ambang: pd.DataFrame, nama: dict) -> pd.DataFrame:
    baris = []
    for kom in ambang["komoditas_id"]:
        e = ep[(ep["komoditas_id"] == kom) & (ep["provinsi"] != NASIONAL)] if len(ep) else ep
        d = f[(f["komoditas_id"] == kom) & (f["provinsi"] != NASIONAL)]
        n_seri = d["provinsi"].nunique()
        if len(e):
            top = e["provinsi"].value_counts()
            bulan = e["bulan"].value_counts()
            puncak = e.loc[e["puncak_per_batas"].idxmax()]
            r = {"n_episode": len(e), "n_episode_latih": int((e["fase"] == "latih").sum()),
                 "n_episode_uji": int((e["fase"] == "uji").sum()),
                 "provinsi_paling_sering": top.index[0], "episode_provinsi_tersering": int(top.iloc[0]),
                 "bulan_tersering": NAMA_BULAN[int(bulan.index[0]) - 1], "episode_bulan_tersering": int(bulan.iloc[0]),
                 "episode_terbesar_provinsi": puncak["provinsi"], "episode_terbesar_tanggal": puncak["tanggal_puncak"],
                 "episode_terbesar_ret_5_pct": puncak["puncak_ret_5_pct"],
                 "porsi_episode_menjelang_hari_besar_pct": float(e["hari_besar_menjelang"].notna().mean() * 100),
                 "n_episode_dicurigai_salah_catat": int(e["dicurigai_salah_catat"].sum())}
        else:
            r = {"n_episode": 0}
        a = ambang.set_index("komoditas_id").loc[kom]
        baris.append({"komoditas_id": kom, "komoditas": nama.get(kom, kom), "n_seri_provinsi": int(n_seri),
                      "tau_pct": float(a["batas_atas_tau_pct"]),
                      "porsi_hari_lonjakan_pct": float(d["lonjakan"].mean() * 100), **r})
    return pd.DataFrame(baris)


# ----------------------------------------------------------------------------- hari besar
def bangun_hari_besar(f: pd.DataFrame, nama: dict) -> pd.DataFrame:
    """Peluang awal episode lonjakan di dalam vs di luar jendela menjelang hari besar (H-14 s.d. H+7)."""
    d = f[f["kalender_tersedia"] & f["ret_5_pct"].notna() & (f["provinsi"] != NASIONAL)].copy()
    baris = []
    for kom, dk in d.groupby("komoditas_id"):
        for h in HARI_BESAR:
            dalam = dk[f"menjelang_{h}"].astype(bool)
            a = dk["awal_episode"]
            n_in, n_out = int(dalam.sum()), int((~dalam).sum())
            k_in, k_out = int((a & dalam).sum()), int((a & ~dalam).sum())
            p_in = k_in / n_in if n_in else np.nan
            p_out = k_out / n_out if n_out else np.nan
            lift = p_in / p_out if p_out and p_out > 0 else np.nan
            try:
                _, pval = fisher_exact([[k_in, n_in - k_in], [k_out, n_out - k_out]], alternative="greater")
            except ValueError:
                pval = np.nan
            baris.append({
                "komoditas_id": kom, "komoditas": nama.get(kom, kom), "hari_besar": NAMA_HARI_BESAR[h],
                "n_seri_hari_dalam_jendela": n_in, "awal_episode_dalam_jendela": k_in,
                "n_seri_hari_luar_jendela": n_out, "awal_episode_luar_jendela": k_out,
                "peluang_dalam_pct": p_in * 100, "peluang_luar_pct": p_out * 100,
                "lift": lift, "p_value_fisher_satu_arah": pval,
                "kesimpulan": _kesimpulan(lift, pval, k_in),
            })
    return pd.DataFrame(baris).sort_values(["komoditas_id", "lift"], ascending=[True, False]).reset_index(drop=True)


def _kesimpulan(lift: float, pval: float, k_in: int) -> str:
    if k_in < MIN_KEJADIAN_HARI_BESAR or pd.isna(lift):
        return "data sedikit, belum bisa disimpulkan"
    if lift >= 1.5 and pval < 0.05:
        return "sinyal awal: lonjakan lebih sering menjelang hari besar"
    if lift <= 0.67:
        return "lonjakan justru lebih jarang menjelang hari besar"
    return "tidak ada pola yang jelas"


# ----------------------------------------------------------------------------- pemeriksaan kualitas
def periksa(f: pd.DataFrame, ambang: pd.DataFrame, ambang_fe: pd.DataFrame, ep: pd.DataFrame, status: pd.DataFrame,
            ring: pd.DataFrame, hb: pd.DataFrame, pengali: float, rep: dict) -> bool:
    ae = ambang_fe.set_index("komoditas_id")["tau_pct"]
    selisih = (ambang.set_index("komoditas_id")["batas_atas_tau_pct"] - ae.reindex(ambang["komoditas_id"].values)).abs()
    sama_fe = bool(selisih.max() <= TOLERANSI_TAU) if pengali == IQR_PENGALI else None
    lonj_fe = f["is_lonjakan"].astype(bool)
    kritis = {
        "setiap komoditas punya batas atas > 0": bool((ambang["batas_atas_tau_pct"] > 0).all()
                                                      and len(ambang) == f["komoditas_id"].nunique()),
        "batas atas > Q3 (batas tidak berada di dalam kotak IQR)": bool((ambang["batas_atas_tau_pct"] > ambang["q3"]).all()),
        "batas bawah < Q1": bool((ambang["batas_bawah_pct"] < ambang["q1"]).all()),
        "setiap seri (komoditas, provinsi) tepat satu baris status": bool(
            not status[["komoditas_id", "provinsi"]].duplicated().any()
            and len(status) == f[["komoditas_id", "provinsi"]].drop_duplicates().shape[0]),
        "tanggal status = tanggal data terakhir tiap seri": bool(
            (status["tanggal"].values == f.groupby(["komoditas_id", "provinsi"])["tanggal"].max()
             .reindex(pd.MultiIndex.from_frame(status[["komoditas_id", "provinsi"]])).values).all()),
        "jumlah awal episode = jumlah baris episode": bool(int(f["awal_episode"].sum()) == len(ep)),
        "tiap episode: tanggal awal <= puncak <= akhir": bool(((ep["tanggal_awal"] <= ep["tanggal_puncak"])
                                                              & (ep["tanggal_puncak"] <= ep["tanggal_akhir"])).all()) if len(ep) else True,
        "puncak tiap episode >= batas atas (puncak_per_batas >= 1)": bool((ep["puncak_per_batas"] >= 1 - 1e-9).all()) if len(ep) else True,
        "tidak ada lonjakan pada hari berharga diimputasi": bool(not (f["lonjakan"] & f["is_imputed"]).any()),
        "jumlah baris ringkasan = jumlah komoditas": bool(len(ring) == len(ambang)),
        "lift hari besar tidak negatif": bool((hb["lift"].dropna() >= 0).all()),
    }
    if sama_fe is not None:
        kritis["batas hitung ulang = features.ambang_lonjakan"] = sama_fe
        kritis["penanda lonjakan = features.is_lonjakan"] = bool((f["lonjakan"].values == lonj_fe.values).all())
    peringatan = {
        "komoditas dengan porsi lonjakan uji > 2x porsi latih (batas mungkin usang)": int(
            (ambang["porsi_lonjakan_uji_pct"] > 2 * ambang["porsi_lonjakan_latih_pct"]).sum()),
        "komoditas dengan porsi lonjakan uji < 0,5x porsi latih (batas mungkin terlalu longgar)": int(
            (ambang["porsi_lonjakan_uji_pct"] < 0.5 * ambang["porsi_lonjakan_latih_pct"]).sum()),
        "episode dicurigai salah catat": int(ep["dicurigai_salah_catat"].sum()) if len(ep) else 0,
        "episode setelah harga beku panjang (kemungkinan harga 'mencair')": int(ep["harga_beku_sebelumnya"].sum()) if len(ep) else 0,
        "seri yang sedang berlonjak pada tanggal terakhir": int(status["is_lonjakan"].sum()),
        "seri dengan harga terakhir diimputasi atau beku": int((status["harga_diimputasi"] | status["harga_beku"]).sum()),
    }
    rep["pemeriksaan_kritis"] = {a: bool(b) for a, b in kritis.items()}
    rep["peringatan"] = peringatan
    for a, b in kritis.items():
        print(("  OK   " if b else "  GAGAL ") + a)
    for a, b in peringatan.items():
        if b:
            print(f"  ! peringatan: {a}: {b}")
    return all(kritis.values())


def cetak_ringkasan(ambang: pd.DataFrame, ring: pd.DataFrame, hb: pd.DataFrame, status: pd.DataFrame, nama: dict) -> None:
    print("\nBatas lonjakan per komoditas (kenaikan 5 hari kerja, %):")
    t = ambang.assign(komoditas=ambang["komoditas_id"].map(nama))[
        ["komoditas", "q1", "q3", "iqr", "batas_atas_tau_pct", "batas_mean_3sd_pct", "porsi_lonjakan_latih_pct", "porsi_lonjakan_uji_pct"]]
    print(t.round(2).to_string(index=False))
    print("\nRingkasan episode:")
    kol = ["komoditas", "n_episode", "n_episode_latih", "n_episode_uji", "provinsi_paling_sering", "bulan_tersering",
           "porsi_episode_menjelang_hari_besar_pct"]
    print(ring[[c for c in kol if c in ring]].round(1).to_string(index=False))
    kuat = hb[hb["kesimpulan"].str.startswith("sinyal awal")]
    print(f"\nHari besar sebagai sinyal awal (lift >= 1,5 dan p < 0,05): {len(kuat)} dari {len(hb)} pasangan komoditas x hari besar")
    if len(kuat):
        print(kuat[["komoditas", "hari_besar", "awal_episode_dalam_jendela", "peluang_dalam_pct", "peluang_luar_pct", "lift"]]
              .round(2).to_string(index=False))
    sedang = status[status["is_lonjakan"] & (status["provinsi"] != NASIONAL)]
    print(f"\nSedang melonjak pada tanggal terakhir: {len(sedang)} seri (komoditas x provinsi)")
    if len(sedang):
        print(sedang.groupby("komoditas")["provinsi"].apply(lambda s: ", ".join(sorted(s))).to_string())


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    ap.add_argument("--pengali", type=float, default=IQR_PENGALI,
                    help=f"pengali IQR (bawaan {IQR_PENGALI:g}; selain itu batas tidak lagi sama dengan feature_engineering)")
    a = ap.parse_args()
    if a.pengali <= 0:
        sys.exit("--pengali harus > 0.")

    f = cm.baca_fitur_harga(KOLOM_FITUR_DB, a.dari_csv)
    dim = cm.baca_dim_komoditas(a.dari_csv)
    ambang_fe = cm.baca_ambang(a.dari_csv)
    train_end = pd.Timestamp(ambang_fe["train_end"].iloc[0])
    for kol in ("is_imputed", "is_stale", "is_lonjakan", "is_awal_episode_lonjakan", "dq_dicurigai_salah_catat",
                "kalender_tersedia") + tuple(f"menjelang_{h}" for h in HARI_BESAR):
        f[kol] = f[kol].astype(bool)
    nama = dict(zip(dim["komoditas_id"], dim["komoditas"]))
    print(f"Data: {f['tanggal'].min().date()} s.d. {f['tanggal'].max().date()} | {f['komoditas_id'].nunique()} komoditas x "
          f"{f['provinsi'].nunique()} seri wilayah | train_end = {train_end.date()}")

    ambang = hitung_ambang(f, train_end, a.pengali)
    ambang.insert(1, "komoditas", ambang["komoditas_id"].map(nama))
    f = tandai_lonjakan(f, ambang, train_end)
    ep = bangun_episode(f, nama)
    status = bangun_status(f, nama)
    ring = bangun_ringkasan(f, ep, ambang, nama)
    hb = bangun_hari_besar(f, nama)

    rep = {"train_end": str(train_end.date()), "tanggal_terakhir": str(f["tanggal"].max().date()), "pengali_iqr": a.pengali,
           "batas_atas_tau_pct": {r.komoditas_id: round(float(r.batas_atas_tau_pct), 3) for r in ambang.itertuples()},
           "jumlah_episode": int(len(ep)), "jumlah_hari_lonjakan": int(f["lonjakan"].sum()),
           "seri_melonjak_terakhir": int(status["is_lonjakan"].sum())}
    print("\nPemeriksaan kualitas deteksi lonjakan:")
    lolos = periksa(f, ambang, ambang_fe, ep, status, ring, hb, a.pengali, rep)
    cetak_ringkasan(ambang, ring, hb, status, nama)

    print()
    cm.simpan_tabel({OUT["ambang"]: ambang, OUT["episode"]: ep, OUT["status"]: status,
                     OUT["ringkasan"]: ring, OUT["hari_besar"]: hb}, ke_db=not (a.tanpa_db or a.dari_csv))
    (cm.CSV_DIR / "quality_report_outlier.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if not lolos:
        sys.exit("\nQUALITY CHECK DETEKSI LONJAKAN GAGAL - lihat daftar di atas.")
    print("\nDeteksi lonjakan (IQR) selesai.")


if __name__ == "__main__":
    main()
