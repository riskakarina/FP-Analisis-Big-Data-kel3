"""MODELLING 03 - KLASTERISASI PROVINSI  (menjawab pertanyaan analisis no. 2, bagian klaster)

    "Apakah ada klaster wilayah dengan pola harga mirip?"

Dijalankan sebagai tugas DAG Airflow SESUDAH `feature_engineering` (tidak bergantung pada modelling_01/02):
    feature_engineering -> modelling_03_clustering

Masukan  : features.fitur_harga (PostgreSQL) atau data/processed/fitur_harga.csv (--dari-csv)
           clean.dim_komoditas  (nama komoditas)
Keluaran : schema `modelling` di PostgreSQL + CSV di data/processed/
           - cluster_provinsi      satu baris per provinsi: klaster K-Means (utama), klaster hierarki, silhouette, fitur
           - cluster_profil        satu baris per (klaster, komoditas): profil harga rata-rata klaster (pusat klaster)
           - cluster_ringkasan     satu baris per klaster: label, jumlah dan daftar anggota, ciri pembeda
           - cluster_evaluasi      silhouette, Davies-Bouldin, inertia untuk tiap k yang dicoba (k terpilih ditandai)
           - cluster_dendrogram    matriks linkage hierarki (untuk menggambar dendrogram di Streamlit)
           - quality_report_clustering.json

Metode (sesuai PPT: "hierarchical clustering dan K-Means" antar provinsi)
  * Objek    : 34 provinsi (tanpa "Nasional").
  * Fitur    : untuk tiap komoditas, dua ukuran yang dihitung pada jendela waktu terakhir (bawaan 260 hari kerja ~ 1 tahun):
                 level_<komoditas> = rata-rata indeks relatif nasional (harga provinsi / harga nasional x 100)
                 vol_<komoditas>   = simpangan baku perubahan harian (%), tanpa hari berharga diimputasi/beku/dicurigai salah catat
               Indeks relatif (bukan Rupiah) dipakai agar komoditas berbeda satuan harga tetap sebanding. Total 5 x 2 = 10 fitur.
               Seluruh fitur DIBAKUKAN (z-score) sebelum dihitung jaraknya supaya level (~100) dan volatilitas (~1) setara bobotnya.
  * Hierarchical : Ward linkage, jarak Euclid pada fitur terbakukan. Jumlah klaster tidak perlu ditentukan di awal; pohon
               dipotong pada k terpilih. Kualitas pohon diukur dengan korelasi kofenetik.
  * K-Means  : n_init banyak + random_state tetap, supaya hasil sama setiap dijalankan. Pusat klaster (dalam satuan asli)
               adalah "profil harga rata-rata tiap kelompok" -> cluster_profil.
  * Pemilihan k : K-Means dicoba untuk k = 2..6 dan SEMUA hasilnya disimpan (kolom `k`) supaya pengguna bisa memilih k sendiri.
               k yang DIREKOMENDASIKAN (kolom `k_direkomendasikan`, bawaan aplikasi) = K_REKOMENDASI (3), selama tidak
               punya klaster kecil (< MIN_ANGGOTA provinsi); jika tidak, dipilih k dengan silhouette tertinggi di antara k
               tanpa klaster kecil. Bisa dipaksa lewat --k.
  * Penomoran: klaster diurutkan dari rata-rata level harga TERTINGGI (klaster 1 = paling mahal) supaya nomor stabil dan
               mudah dibaca. Nomor klaster hierarki dan K-Means tidak otomatis sama; kolom `hierarki_selaras_kmeans`
               menandai provinsi yang dikelompokkan sama oleh kedua metode.
  * Hasil K-Means adalah klaster UTAMA yang dipakai aplikasi; hierarki dipakai sebagai pembanding dan dendrogram.

Catatan
  * Klasterisasi ini deskriptif (profil kondisi terkini), bukan model prediksi, jadi tidak ada pembagian latih/uji.
  * Kolom `dq_dicurigai_salah_catat` hanya dipakai untuk MEMBUANG hari bermasalah saat menghitung volatilitas, bukan sebagai fitur.
  * Harga diimputasi / beku (`is_imputed`, `is_stale`) membuat volatilitas tampak kecil padahal itu artefak data; karena itu
    dikeluarkan dari perhitungan volatilitas dan porsi imputasi dilaporkan per provinsi (`porsi_imputasi_pct`).

Cara menjalankan (dari root repo):
    python etl/modelling_03_clustering.py                    # baca PostgreSQL, tulis PostgreSQL + CSV
    python etl/modelling_03_clustering.py --dari-csv         # baca CSV, tulis CSV saja
    python etl/modelling_03_clustering.py --dari-csv --k 3   # paksa jumlah klaster
    python etl/modelling_03_clustering.py --dari-csv --jendela 520   # jendela 2 tahun (hari kerja)
    python etl/modelling_03_clustering.py --dari-csv --semua         # seluruh riwayat data
"""
import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import cophenet, fcluster, leaves_list, linkage
from scipy.spatial.distance import pdist
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, davies_bouldin_score, silhouette_samples, silhouette_score
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).parent))
import modelling_common as cm  # noqa: E402

# ----------------------------------------------------------------------------- parameter
NASIONAL = "Nasional"
JENDELA_HARI_KERJA = 260         # ~ 1 tahun hari kerja
K_MIN, K_MAX = 2, 6
K_REKOMENDASI = 3                # k yang direkomendasikan (bawaan aplikasi); k lain (K_MIN..K_MAX) tetap dihitung dan bisa dipilih pengguna
MIN_ANGGOTA = 3                  # klaster dengan anggota < MIN_ANGGOTA dianggap klaster pencilan saat memilih k
SEED = 42
N_INIT = 50
SEED_UJI_KONSISTENSI = range(5)  # K-Means diulang dengan seed lain untuk menguji kestabilan
BATAS_LEVEL_PCT = 3.0            # |rata-rata indeks - 100| <= batas -> "sekitar nasional" pada label klaster
BATAS_Z_VOL = 0.5                # rata-rata z volatilitas klaster > batas -> "bergejolak"; < -batas -> "stabil"
BATAS_IMPUTASI_PCT = 20.0        # porsi hari berharga diimputasi di atas ini -> peringatan
KOLOM_FITUR_DB = ["tanggal", "komoditas_id", "provinsi", "indeks_relatif_nasional", "ret_1_pct",
                  "is_imputed", "is_stale", "dq_dicurigai_salah_catat"]
OUT = {"provinsi": "cluster_provinsi", "profil": "cluster_profil", "ringkasan": "cluster_ringkasan",
       "evaluasi": "cluster_evaluasi", "dendrogram": "cluster_dendrogram"}


# ----------------------------------------------------------------------------- fitur
def _slug(teks: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", teks.lower()).strip("_")


def bangun_fitur(fitur: pd.DataFrame, dim: pd.DataFrame, jendela) -> tuple:
    """Kembalikan (X: DataFrame provinsi x fitur, info_jendela: dict, porsi_imputasi: Series per provinsi)."""
    tanggal = np.sort(fitur["tanggal"].unique())
    if jendela and jendela < len(tanggal):
        mulai = pd.Timestamp(tanggal[-jendela])
    else:
        mulai = pd.Timestamp(tanggal[0])
    w = fitur[(fitur["tanggal"] >= mulai) & (fitur["provinsi"] != NASIONAL)].copy()
    nama = dim.set_index("komoditas_id")["komoditas"].map(_slug)

    level = w.pivot_table(index="provinsi", columns="komoditas_id", values="indeks_relatif_nasional", aggfunc="mean")
    bersih = w[~w["is_imputed"] & ~w["is_stale"] & ~w["dq_dicurigai_salah_catat"]]
    vol = bersih.groupby(["provinsi", "komoditas_id"])["ret_1_pct"].std().unstack()
    vol = vol.reindex(index=level.index, columns=level.columns)

    level.columns = [f"level_{nama[c]}" for c in level.columns]
    vol.columns = [f"vol_{nama[c]}" for c in vol.columns]
    X = pd.concat([level, vol], axis=1)
    porsi_imp = w.groupby("provinsi")["is_imputed"].mean() * 100
    info = {"tanggal_awal": str(mulai.date()), "tanggal_akhir": str(pd.Timestamp(tanggal[-1]).date()),
            "hari_kerja_dalam_jendela": int(w["tanggal"].nunique())}
    return X, info, porsi_imp


# ----------------------------------------------------------------------------- penomoran & label
def _urutkan_klaster(X: pd.DataFrame, label: np.ndarray) -> np.ndarray:
    """Beri nomor ulang 1..k: klaster 1 = rata-rata level harga (semua komoditas) tertinggi."""
    level_rata = X.filter(like="level_").mean(axis=1).groupby(label).mean().sort_values(ascending=False)
    peta = {lama: baru for baru, lama in enumerate(level_rata.index, start=1)}
    return np.array([peta[x] for x in label])


def _ukuran_min(label: np.ndarray) -> int:
    return int(np.bincount(label)[np.bincount(label) > 0].min())


def evaluasi_k(Z_X: np.ndarray, Zlink: np.ndarray, daftar_k) -> pd.DataFrame:
    baris = []
    for k in daftar_k:
        km = KMeans(n_clusters=k, n_init=N_INIT, random_state=SEED).fit(Z_X)
        hc = fcluster(Zlink, k, criterion="maxclust")
        baris.append({
            "k": k,
            "silhouette_kmeans": float(silhouette_score(Z_X, km.labels_)),
            "davies_bouldin_kmeans": float(davies_bouldin_score(Z_X, km.labels_)),
            "inertia_kmeans": float(km.inertia_),
            "silhouette_hierarki": float(silhouette_score(Z_X, hc)) if len(set(hc)) > 1 else np.nan,
            "ukuran_klaster_min_kmeans": _ukuran_min(km.labels_),
            "ukuran_klaster_min_hierarki": _ukuran_min(hc),
            "ari_hierarki_vs_kmeans": float(adjusted_rand_score(km.labels_, hc)),
        })
    return pd.DataFrame(baris)


def pilih_k(ev: pd.DataFrame, k_paksa=None) -> tuple:
    """Kembalikan (k, alasan)."""
    if k_paksa is not None:
        return int(k_paksa), "dipaksa lewat --k"
    rek = ev[ev["k"] == K_REKOMENDASI]
    if not rek.empty and int(rek["ukuran_klaster_min_kmeans"].iloc[0]) >= MIN_ANGGOTA:
        return int(K_REKOMENDASI), (f"k rekomendasi tetap (K_REKOMENDASI = {K_REKOMENDASI}): memisahkan kelompok provinsi bergejolak; "
                                    f"k = {K_MIN}..{K_MAX} tetap dihitung dan dapat dipilih pengguna")
    # cadangan jika k rekomendasi tidak dievaluasi atau punya klaster pencilan: pilih lewat silhouette
    layak = ev[ev["ukuran_klaster_min_kmeans"] >= MIN_ANGGOTA]
    if layak.empty:
        k = int(ev.loc[ev["silhouette_kmeans"].idxmax(), "k"])
        return k, f"silhouette tertinggi (semua k punya klaster < {MIN_ANGGOTA} provinsi)"
    k = int(layak.loc[layak["silhouette_kmeans"].idxmax(), "k"])
    return k, f"silhouette K-Means tertinggi di antara k tanpa klaster < {MIN_ANGGOTA} provinsi"


def _label_klaster(rata_level: float, z_vol: float) -> str:
    if rata_level > 100 + BATAS_LEVEL_PCT:
        harga = "harga di atas nasional"
    elif rata_level < 100 - BATAS_LEVEL_PCT:
        harga = "harga di bawah nasional"
    else:
        harga = "harga sekitar nasional"
    if z_vol > BATAS_Z_VOL:
        gejolak = "bergejolak"
    elif z_vol < -BATAS_Z_VOL:
        gejolak = "stabil"
    else:
        gejolak = "volatilitas sedang"
    return f"{harga}, {gejolak}"


# ----------------------------------------------------------------------------- klasterisasi
def klasterkan(X: pd.DataFrame, nama_kom: dict, k_paksa=None) -> dict:
    """Jalankan hierarki + K-Means. Kembalikan semua tabel keluaran dan bahan laporan."""
    skala = StandardScaler()
    Zx = skala.fit_transform(X.values)
    Zdf = pd.DataFrame(Zx, index=X.index, columns=X.columns)

    # hierarki (Ward, Euclid)
    Zlink = linkage(Zx, method="ward", metric="euclidean")
    koef_kofenetik = float(cophenet(Zlink, pdist(Zx))[0])
    urut_daun = leaves_list(Zlink)

    # pilih k
    maks_k = min(K_MAX, len(X) - 1)
    ev = evaluasi_k(Zx, Zlink, range(K_MIN, maks_k + 1))
    k, alasan = pilih_k(ev, k_paksa)
    if k not in set(ev["k"]):   # k paksa di luar rentang evaluasi
        ev = pd.concat([ev, evaluasi_k(Zx, Zlink, [k])], ignore_index=True).sort_values("k").reset_index(drop=True)
    ev["dipilih"] = ev["k"] == k

    # K-Means utama + hierarki dipotong di k yang sama
    km = KMeans(n_clusters=k, n_init=N_INIT, random_state=SEED).fit(Zx)
    lab_km = _urutkan_klaster(X, km.labels_)
    lab_hc = _urutkan_klaster(X, fcluster(Zlink, k, criterion="maxclust"))

    # kestabilan K-Means antar seed
    ari_seed = [adjusted_rand_score(lab_km, KMeans(n_clusters=k, n_init=N_INIT, random_state=s).fit_predict(Zx))
                for s in SEED_UJI_KONSISTENSI]

    # provinsi yang dikelompokkan sama oleh dua metode: klaster hierarki -> klaster K-Means dominan
    dominan = pd.crosstab(lab_hc, lab_km).idxmax(axis=1)
    selaras = np.array([dominan[h] == m for h, m in zip(lab_hc, lab_km)])

    sil = silhouette_samples(Zx, lab_km)
    pusat_z = pd.DataFrame(km.cluster_centers_, columns=X.columns)
    # K-Means dinomori ulang -> petakan pusat ke nomor baru
    peta_pusat = {}
    for lama in range(k):
        anggota = np.where(km.labels_ == lama)[0]
        peta_pusat[int(np.unique(lab_km[anggota])[0])] = pusat_z.iloc[lama].values
    pusat_z = pd.DataFrame(peta_pusat, index=X.columns).T.sort_index()
    jarak_pusat = np.array([np.linalg.norm(Zx[i] - pusat_z.loc[lab_km[i]].values) for i in range(len(X))])

    return {"X": X, "Zdf": Zdf, "Zx": Zx, "Zlink": Zlink, "koef_kofenetik": koef_kofenetik, "urut_daun": urut_daun,
            "evaluasi": ev, "k": k, "alasan_k": alasan, "lab_km": lab_km, "lab_hc": lab_hc, "selaras": selaras,
            "sil": sil, "pusat_z": pusat_z, "jarak_pusat": jarak_pusat, "ari_seed": ari_seed,
            "ari_metode": float(adjusted_rand_score(lab_km, lab_hc)), "nama_kom": nama_kom}


# ----------------------------------------------------------------------------- tabel keluaran
def tabel_provinsi(h: dict, porsi_imp: pd.Series) -> pd.DataFrame:
    X = h["X"]
    urut_dendro = pd.Series(np.arange(1, len(X) + 1), index=X.index[h["urut_daun"]])
    t = pd.DataFrame({
        "provinsi": X.index,
        "klaster_kmeans": h["lab_km"],
        "klaster_hierarki": h["lab_hc"],
        "hierarki_selaras_kmeans": h["selaras"],
        "silhouette": h["sil"],
        "jarak_ke_pusat": h["jarak_pusat"],
        "urutan_dendrogram": urut_dendro.reindex(X.index).values,
        "porsi_imputasi_pct": porsi_imp.reindex(X.index).values,
    })
    t = t.merge(X.reset_index(names="provinsi"), on="provinsi")
    return t.sort_values(["klaster_kmeans", "silhouette"], ascending=[True, False]).reset_index(drop=True)


def tabel_profil(h: dict, nama_kom: dict) -> pd.DataFrame:
    """Profil rata-rata tiap klaster per komoditas (pusat K-Means dalam satuan asli = rata-rata anggota)."""
    X = h["X"].copy()
    X["klaster"] = h["lab_km"]
    rata = X.groupby("klaster").mean()
    n = X.groupby("klaster").size()
    z = h["pusat_z"]
    baris = []
    for kl in rata.index:
        for slug, nama in nama_kom.items():
            baris.append({"klaster": int(kl), "komoditas": nama, "n_provinsi": int(n[kl]),
                          "indeks_relatif_rata2": float(rata.loc[kl, f"level_{slug}"]),
                          "volatilitas_harian_rata2_pct": float(rata.loc[kl, f"vol_{slug}"]),
                          "level_z": float(z.loc[kl, f"level_{slug}"]),
                          "vol_z": float(z.loc[kl, f"vol_{slug}"])})
    return pd.DataFrame(baris)


def tabel_ringkasan(h: dict, nama_kom: dict) -> pd.DataFrame:
    X = h["X"]
    z = h["pusat_z"]
    baris = []
    for kl in sorted(set(h["lab_km"])):
        anggota = list(X.index[h["lab_km"] == kl])
        level_rata = float(X.loc[anggota].filter(like="level_").mean(axis=1).mean())
        z_vol = float(z.loc[kl].filter(like="vol_").mean())
        # komoditas pembeda: level terjauh dari rata-rata semua provinsi (nilai |z| terbesar), maksimum dua
        zl = z.loc[kl].filter(like="level_")
        zl.index = [nama_kom[i.replace("level_", "")] for i in zl.index]
        pembeda = [f"{kom} {'lebih mahal' if v > 0 else 'lebih murah'}" for kom, v in
                   zl.reindex(zl.abs().sort_values(ascending=False).index).head(2).items() if abs(v) >= 0.5]
        zv = z.loc[kl].filter(like="vol_")
        zv.index = [nama_kom[i.replace("vol_", "")] for i in zv.index]
        kom_goyang = zv.idxmax() if zv.max() >= 0.5 else None
        baris.append({"klaster": int(kl), "label": _label_klaster(level_rata, z_vol),
                      "n_provinsi": len(anggota), "provinsi": ", ".join(sorted(anggota)),
                      "indeks_relatif_rata2": level_rata, "vol_z_rata2": z_vol,
                      "komoditas_pembeda": "; ".join(pembeda) if pembeda else "tidak ada yang menonjol",
                      "komoditas_paling_bergejolak": kom_goyang,
                      "silhouette_rata2": float(h["sil"][h["lab_km"] == kl].mean())})
    return pd.DataFrame(baris)


def tabel_dendrogram(h: dict) -> pd.DataFrame:
    """Matriks linkage dengan nama simpul yang terbaca. Simpul < n adalah provinsi, >= n adalah gabungan (n + baris)."""
    nama = list(h["X"].index)
    n = len(nama)

    def _nm(i: int) -> str:
        return nama[i] if i < n else f"gabungan_{i - n + 1}"

    L = h["Zlink"]
    return pd.DataFrame({
        "langkah": np.arange(1, len(L) + 1),
        "simpul_kiri": L[:, 0].astype(int), "simpul_kanan": L[:, 1].astype(int),
        "nama_kiri": [_nm(int(i)) for i in L[:, 0]], "nama_kanan": [_nm(int(i)) for i in L[:, 1]],
        "jarak": L[:, 2], "ukuran": L[:, 3].astype(int),
        "simpul_baru": n + np.arange(len(L)),
    })


# ----------------------------------------------------------------------------- pemeriksaan kualitas
def periksa(h: dict, prov: pd.DataFrame, ring: pd.DataFrame, X: pd.DataFrame, porsi_imp: pd.Series, rep: dict) -> bool:
    k = h["k"]
    kritis = {
        "fitur tidak ada yang kosong atau tak hingga": bool(np.isfinite(X.values).all()),
        "setiap provinsi muncul tepat satu kali": bool(not prov["provinsi"].duplicated().any() and len(prov) == len(X)),
        "tidak ada seri 'Nasional' di antara objek": bool(NASIONAL not in set(prov["provinsi"])),
        "jumlah klaster K-Means = k terpilih dan tidak ada klaster kosong": bool(prov["klaster_kmeans"].nunique() == k),
        "jumlah klaster hierarki = k terpilih": bool(prov["klaster_hierarki"].nunique() == k),
        "nomor klaster K-Means berurutan 1..k": bool(sorted(prov["klaster_kmeans"].unique()) == list(range(1, k + 1))),
        "klaster 1 memiliki rata-rata level tertinggi": bool(ring.sort_values("klaster")["indeks_relatif_rata2"].is_monotonic_decreasing),
        "jumlah anggota ringkasan = jumlah provinsi": bool(ring["n_provinsi"].sum() == len(prov)),
        "urutan dendrogram adalah permutasi 1..n": bool(sorted(prov["urutan_dendrogram"]) == list(range(1, len(prov) + 1))),
        "matriks linkage memiliki n-1 langkah": bool(len(h["Zlink"]) == len(X) - 1),
    }
    ukuran_min = int(prov["klaster_kmeans"].value_counts().min())
    peringatan = {
        f"klaster K-Means dengan anggota < {MIN_ANGGOTA} provinsi": int((prov["klaster_kmeans"].value_counts() < MIN_ANGGOTA).sum()),
        "silhouette rata-rata K-Means < 0,25 (struktur klaster lemah)": int(float(h["sil"].mean()) < 0.25),
        "provinsi bersilhouette negatif (kemungkinan salah klaster)": int((prov["silhouette"] < 0).sum()),
        "K-Means tidak konsisten antar seed (ARI < 0,99)": int(min(h["ari_seed"]) < 0.99),
        f"provinsi dengan porsi harga diimputasi > {BATAS_IMPUTASI_PCT:.0f}% pada jendela": int((porsi_imp > BATAS_IMPUTASI_PCT).sum()),
        "provinsi yang dikelompokkan beda oleh hierarki dan K-Means": int((~prov["hierarki_selaras_kmeans"]).sum()),
    }
    rep["pemeriksaan_kritis"] = {a: bool(b) for a, b in kritis.items()}
    rep["peringatan"] = peringatan
    for a, b in kritis.items():
        print(("  OK   " if b else "  GAGAL ") + a)
    for a, b in peringatan.items():
        if b:
            print(f"  ! peringatan: {a}: {b}")
    rep["ukuran_klaster_terkecil"] = ukuran_min
    return all(kritis.values())


def cetak_ringkasan(h: dict, ring: pd.DataFrame, prov: pd.DataFrame) -> None:
    ev = h["evaluasi"]
    print("\nEvaluasi jumlah klaster (silhouette makin tinggi makin baik, Davies-Bouldin makin rendah makin baik):")
    print(ev[["k", "silhouette_kmeans", "davies_bouldin_kmeans", "silhouette_hierarki", "ukuran_klaster_min_kmeans",
              "ari_hierarki_vs_kmeans", "dipilih"]].round(3).to_string(index=False))
    print(f"\nk terpilih = {h['k']} ({h['alasan_k']})")
    print(f"Korelasi kofenetik (hierarki Ward) = {h['koef_kofenetik']:.3f} | ARI hierarki vs K-Means = {h['ari_metode']:.3f} | "
          f"silhouette rata-rata K-Means = {h['sil'].mean():.3f}")
    print("\nKlaster K-Means:")
    for _, r in ring.iterrows():
        print(f"  Klaster {r['klaster']} ({r['n_provinsi']} provinsi): {r['label']}")
        print(f"    indeks relatif rata-rata {r['indeks_relatif_rata2']:.1f} | pembeda: {r['komoditas_pembeda']}")
        print(f"    anggota: {r['provinsi']}")
    tepi = prov[~prov["hierarki_selaras_kmeans"]]
    if len(tepi):
        print("\nProvinsi di batas klaster (beda hasil antar metode): " + ", ".join(tepi["provinsi"]))


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    ap.add_argument("--k", type=int, default=None, help="paksa jumlah klaster (bawaan: dipilih otomatis lewat silhouette)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--jendela", type=int, default=JENDELA_HARI_KERJA,
                   help=f"jendela waktu terakhir dalam hari kerja (bawaan {JENDELA_HARI_KERJA})")
    g.add_argument("--semua", action="store_true", help="pakai seluruh riwayat data, bukan hanya jendela terakhir")
    a = ap.parse_args()
    if a.k is not None and a.k < 2:
        sys.exit("--k minimal 2.")

    fitur = cm.baca_fitur_harga(KOLOM_FITUR_DB, a.dari_csv)
    dim = cm.baca_dim_komoditas(a.dari_csv)
    for kol in ("is_imputed", "is_stale", "dq_dicurigai_salah_catat"):
        fitur[kol] = fitur[kol].astype(bool)

    X, info, porsi_imp = bangun_fitur(fitur, dim, None if a.semua else a.jendela)
    nama_kom = {_slug(r.komoditas): r.komoditas for r in dim.itertuples() if r.komoditas_id in set(fitur["komoditas_id"])}
    if a.k is not None and a.k >= len(X):
        sys.exit(f"--k harus lebih kecil dari jumlah provinsi ({len(X)}).")
    print(f"Jendela: {info['tanggal_awal']} s.d. {info['tanggal_akhir']} ({info['hari_kerja_dalam_jendela']} hari kerja) | "
          f"{len(X)} provinsi x {X.shape[1]} fitur ({len(nama_kom)} komoditas x level+volatilitas)")
    if X.isna().any().any():
        kosong = X.isna().sum()
        kosong = kosong[kosong > 0]
        print(f"  ! fitur kosong (diisi median antar provinsi): {dict(kosong)}")
        X = X.fillna(X.median())

    h = klasterkan(X, nama_kom, a.k)              # k yang direkomendasikan (atau dipaksa); dipakai untuk laporan dan pemeriksaan
    k_rek = h["k"]
    prov = tabel_provinsi(h, porsi_imp)
    profil = tabel_profil(h, nama_kom)
    ring = tabel_ringkasan(h, nama_kom)
    dendro = tabel_dendrogram(h)                  # pohon hierarki sama untuk semua k, tidak perlu diulang
    ev = h["evaluasi"]                            # sudah memuat semua k

    rep = {"jendela": info, "jumlah_provinsi": int(len(X)), "jumlah_fitur": int(X.shape[1]), "k_terpilih": int(h["k"]),
           "alasan_k": h["alasan_k"], "silhouette_rata2_kmeans": float(h["sil"].mean()),
           "davies_bouldin_kmeans": float(ev.loc[ev["dipilih"], "davies_bouldin_kmeans"].iloc[0]),
           "korelasi_kofenetik": h["koef_kofenetik"], "ari_hierarki_vs_kmeans": h["ari_metode"],
           "ari_antar_seed_min": float(min(h["ari_seed"])),
           "ukuran_klaster": {int(k): int(v) for k, v in prov["klaster_kmeans"].value_counts().sort_index().items()}}

    print("\nPemeriksaan kualitas klasterisasi:")
    lolos = periksa(h, prov, ring, X, porsi_imp, rep)
    cetak_ringkasan(h, ring, prov)

    # ---- semua k yang dicoba: agar pengguna dapat memilih k sendiri di aplikasi (kolom `k`; k rekomendasi ditandai) ----
    daftar_k = sorted(set(range(K_MIN, min(K_MAX, len(X) - 1) + 1)) | {k_rek})
    semua = {"provinsi": [], "profil": [], "ringkasan": []}
    k_gagal = []
    for kk in daftar_k:
        hk = h if kk == k_rek else klasterkan(X, nama_kom, k_paksa=kk)
        tabel_k = {"provinsi": prov if kk == k_rek else tabel_provinsi(hk, porsi_imp),
                   "profil": profil if kk == k_rek else tabel_profil(hk, nama_kom),
                   "ringkasan": ring if kk == k_rek else tabel_ringkasan(hk, nama_kom)}
        if kk != k_rek:     # pemeriksaan kritis yang sama untuk tiap k (k rekomendasi sudah diperiksa di atas)
            with contextlib.redirect_stdout(io.StringIO()):
                ok_k = periksa(hk, tabel_k["provinsi"], tabel_k["ringkasan"], X, porsi_imp, {})
            if not ok_k:
                k_gagal.append(kk)
        for nama, t in tabel_k.items():
            t = t.copy()
            t.insert(0, "k", kk)
            t["k_direkomendasikan"] = (kk == k_rek)
            semua[nama].append(t)
    if k_gagal:
        print(f"  GAGAL pemeriksaan kritis untuk k = {k_gagal}")
        lolos = False
    rep["k_dihitung"] = daftar_k
    prov = pd.concat(semua["provinsi"], ignore_index=True)
    profil = pd.concat(semua["profil"], ignore_index=True)
    ring = pd.concat(semua["ringkasan"], ignore_index=True)

    print()
    cm.simpan_tabel({OUT["provinsi"]: prov, OUT["profil"]: profil, OUT["ringkasan"]: ring,
                     OUT["evaluasi"]: ev, OUT["dendrogram"]: dendro}, ke_db=not (a.tanpa_db or a.dari_csv))
    (cm.CSV_DIR / "quality_report_clustering.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if not lolos:
        sys.exit("\nQUALITY CHECK KLASTERISASI GAGAL - lihat daftar di atas.")
    print("\nClustering selesai.")


if __name__ == "__main__":
    main()
