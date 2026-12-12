"""MODELLING 01 - PRAKIRAAN HARGA 7-14 HARI KE DEPAN  (menjawab pertanyaan analisis no. 1)

    "Seberapa akurat harga komoditas dapat diperkirakan 7-14 hari ke depan dibanding baseline sederhana?"

Dijalankan sebagai tugas DAG Airflow SESUDAH `feature_engineering`:
    feature_engineering -> modelling_01_forecasting -> (modelling_05_alert_status)

Masukan  : features.fitur_harga, features.fitur_kalender, features.ambang_lonjakan  (PostgreSQL)
           atau CSV di data/processed/ (--dari-csv)
Keluaran : schema `modelling` di PostgreSQL + CSV di data/processed/
           - forecast_metrik          MAE/RMSE/MAPE + skill terhadap Naive, per komoditas x provinsi x model x horizon
           - forecast_prediksi        prakiraan 10 hari kerja ke depan dari data terakhir, semua model + rentang 80%
           - forecast_model_terpilih  model REKOMENDASI per komoditas = MAE terkecil (bawaan aplikasi dan dasar status Siaga di
                                    modelling_05_alert_status). Pengguna aplikasi boleh memilih model lain: forecast_prediksi,
                                    forecast_metrik, dan forecast_backtest memuat SEMUA model (termasuk Naive dan Seasonal Naive)
           - forecast_backtest        prediksi vs aktual pada masa uji, SEMUA model (format lebar: kolom prediksi_<model>),
                                    horizon 5 dan 10
           - quality_report_forecast.json

Horizon
  Deret berupa HARI KERJA, jadi horizon dihitung dalam hari kerja: h = 5 ~ 7 hari kalender, h = 10 ~ 14 hari
  kalender. Model dilatih untuk h = 1..10, dan ringkasan akurasi dilaporkan pada h = 5 dan h = 10.

Model (sesuai PPT)
  naive                     baseline: harga terakhir
  seasonal_naive            harga pada pekan yang sama tahun lalu (musim = 260 hari kerja = 52 pekan). Versi
                            mingguan (musim 5 hari kerja) sengaja TIDAK dipakai: pada h = 5 dan h = 10 ia identik
                            dengan Naive secara matematis, jadi tidak menambah informasi.
  ses                       Simple Exponential Smoothing (bobot lebih besar ke data baru)
  damped_trend              Holt trend teredam (tren dilandaikan agar tidak melenceng jauh)
  dynamic_regression        regresi langsung per horizon: perubahan harga ke depan dijelaskan oleh kondisi harga
                            saat ini (return, jarak ke rata-rata, indeks relatif nasional) dan kalender hari besar
                            pada tanggal asal DAN tanggal target. Satu model per komoditas per horizon, dilatih
                            gabungan seluruh provinsi. Dilatih dengan loss absolut (LAD, lewat IRLS + penalti Ridge),
                            bukan kuadrat: metrik evaluasi adalah MAE, dan harga pangan sering "lengket" (banyak
                            perubahan persis nol) sehingga regresi kuadrat cenderung memprediksi gerakan yang tidak ada.
  ensemble                  rata-rata damped_trend dan dynamic_regression

Evaluasi (tanpa kebocoran data)
  * Parameter SES/Damped dan koefisien regresi hanya dilatih dari data <= TRAIN_END (target dynamic regression
    juga <= TRAIN_END). Setelah itu model "difilter" melewati data uji tanpa dilatih ulang.
  * Setiap hari kerja sesudah TRAIN_END menjadi titik asal (rolling origin); prakiraan dibandingkan dengan harga
    aktual h hari kerja kemudian.
  * Skill = (1 - MAE_model / MAE_naive) x 100. Positif berarti lebih baik dari baseline.
  * Prakiraan terbaru (forecast_prediksi) memakai model yang dilatih ulang dengan SEMUA data sampai hari ini.
  * Model terpilih dipilih dari model non-baseline (ses, damped_trend, dynamic_regression, ensemble) dengan rata-rata
    MAE terkecil pada h = 1..10. Baseline hanya pembanding, bukan produk.

Cara menjalankan (dari root repo):
    python etl/modelling_01_forecasting.py                      # baca PostgreSQL, tulis PostgreSQL + CSV
    python etl/modelling_01_forecasting.py --dari-csv           # baca CSV, tulis CSV saja
    python etl/modelling_01_forecasting.py --dari-csv --komoditas cat_1   # uji cepat satu komoditas
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize, minimize_scalar
from scipy.signal import lfilter

sys.path.insert(0, str(Path(__file__).parent))
import modelling_common as cm  # noqa: E402

# ----------------------------------------------------------------------------- parameter
HORIZON = 10                      # prakiraan 1..HORIZON hari kerja ke depan
HORIZON_RINGKAS = (5, 10)         # ~7 dan ~14 hari kalender; dipakai untuk ringkasan dan backtest
MUSIM_TAHUNAN = 260               # 52 pekan x 5 hari kerja
PHI_RENTANG = (0.80, 0.98)        # redaman tren
RIDGE_LAMBDA = 10.0               # penalti Ridge pada koefisien (fitur sudah distandarkan; intercept tidak dipenalti)
IRLS_ITERASI = 15                 # iterasi IRLS untuk regresi LAD
IRLS_EPS = 0.05                   # lantai |galat| (poin persen) agar bobot IRLS tidak meledak
POTONG_TARGET_PCT = (1, 99)       # target latih regresi dipotong di persentil ini (tahan outlier)
ENSEMBLE = ("damped_trend", "dynamic_regression")
BASELINE = "naive"
MODEL_KANDIDAT = ("ses", "damped_trend", "dynamic_regression", "ensemble")
RENTANG_PCT = (10, 90)            # rentang prakiraan 80% dari kuantil galat relatif pada masa uji
SEMUA = "(semua)"                 # nilai kolom provinsi untuk baris gabungan semua provinsi

KOLOM_FITUR = ["tanggal", "komoditas_id", "provinsi", "harga", "ret_1_pct", "ret_5_pct", "ret_20_pct",
               "ma_20", "vol_20", "indeks_relatif_nasional"]
KALENDER_BINER = ["menjelang_idulfitri", "menjelang_iduladha", "menjelang_ramadan_awal", "menjelang_natal",
                  "menjelang_tahun_baru", "selama_ramadan", "is_hari_libur"]
OUT = {"metrik": "forecast_metrik", "prediksi": "forecast_prediksi", "terpilih": "forecast_model_terpilih",
       "backtest": "forecast_backtest"}


# ----------------------------------------------------------------------------- penyusunan data
def susun_matriks(fitur_k: pd.DataFrame):
    """Satu komoditas -> Y (T x P harga), A (T x P x 6 fitur pada tanggal asal), tanggal, provinsi."""
    def piv(kol):
        return fitur_k.pivot(index="tanggal", columns="provinsi", values=kol).sort_index()

    harga = piv("harga")
    if harga.isna().any().any():                    # tanggal yang tidak lengkap di satu provinsi (seharusnya tidak ada)
        harga = harga.ffill().bfill()
    tanggal, provinsi = harga.index, list(harga.columns)
    Y = harga.to_numpy(float)
    gap_ma20 = (Y / piv("ma_20").reindex(tanggal).to_numpy(float) - 1) * 100
    A = np.stack([
        piv("ret_1_pct").to_numpy(float), piv("ret_5_pct").to_numpy(float), piv("ret_20_pct").to_numpy(float),
        gap_ma20, piv("indeks_relatif_nasional").to_numpy(float) - 100, piv("vol_20").to_numpy(float),
    ], axis=2)
    return Y, A, tanggal, provinsi


def susun_kalender(kal: pd.DataFrame, tanggal: pd.DatetimeIndex, h_max: int):
    """Matriks kalender biner untuk seluruh tanggal data + h_max hari kerja ke depan."""
    depan = pd.bdate_range(tanggal[-1] + pd.Timedelta(days=1), periods=h_max)
    semua = tanggal.append(depan)
    k = kal.set_index("tanggal").reindex(semua)[KALENDER_BINER]
    if k.isna().any().any():
        kosong = k.index[k.isna().any(axis=1)]
        sys.exit(f"fitur_kalender tidak mencakup {len(kosong)} tanggal prakiraan (mis. {kosong[0].date()}). "
                 "Perpanjang HARI_KE_DEPAN di feature_engineering.py lalu jalankan ulang.")
    return k.astype(float).to_numpy(), depan


# ----------------------------------------------------------------------------- SES
def _ses_filter(y: np.ndarray, a: float) -> np.ndarray:
    """Level SES l_t = a*y_t + (1-a)*l_{t-1}, l_0 = y_0 (rekursi linear -> lfilter, cepat)."""
    lv = lfilter([a], [1.0, -(1.0 - a)], y[1:], zi=[(1.0 - a) * y[0]])[0]
    return np.concatenate([[y[0]], lv])


def fit_ses(y: np.ndarray) -> float:
    if np.ptp(y) == 0:
        return 1.0

    def sse(a):
        lv = _ses_filter(y, a)
        return float(np.sum((y[1:] - lv[:-1]) ** 2))

    return float(minimize_scalar(sse, bounds=(0.01, 1.0), method="bounded").x)


# ----------------------------------------------------------------------------- Damped trend (Holt)
def _damped_filter(y: np.ndarray, a: float, bs: float, phi: float, simpan: bool = False):
    """Bentuk koreksi-galat: e_t = y_t - (l_{t-1} + phi*b_{t-1});  l_t = l_{t-1} + phi*b_{t-1} + a*e_t;
    b_t = phi*b_{t-1} + (a*bs)*e_t.  Mengembalikan SSE galat satu langkah (dan level/tren tiap waktu)."""
    ys = y.tolist()
    n = len(ys)
    lv, b, sse = ys[0], 0.0, 0.0
    L, B = ([lv], [b]) if simpan else (None, None)
    ab = a * bs
    for t in range(1, n):
        pred = lv + phi * b
        e = ys[t] - pred
        sse += e * e
        lv = pred + a * e
        b = phi * b + ab * e
        if simpan:
            L.append(lv)
            B.append(b)
    return (sse, np.array(L), np.array(B)) if simpan else sse


def fit_damped(y: np.ndarray):
    if np.ptp(y) == 0:
        return 1.0, 0.0, PHI_RENTANG[0]
    hasil = minimize(lambda p: _damped_filter(y, *p), x0=[0.3, 0.1, 0.9], method="L-BFGS-B",
                     bounds=[(0.01, 1.0), (0.0, 1.0), PHI_RENTANG])
    return tuple(float(v) for v in hasil.x)


# ----------------------------------------------------------------------------- Dynamic regression (Ridge)
def _desain(A: np.ndarray, C: np.ndarray, idx: np.ndarray, h: int) -> np.ndarray:
    """Baris = (titik asal, provinsi). Kolom = fitur harga di asal + kalender di asal + kalender di tanggal target."""
    n, p = len(idx), A.shape[1]
    k = C.shape[1]
    asal = np.broadcast_to(C[idx][:, None, :], (n, p, k))
    target = np.broadcast_to(C[idx + h][:, None, :], (n, p, k))
    return np.concatenate([A[idx], asal, target], axis=2).reshape(n * p, -1)


def dynamic_regression(Y: np.ndarray, A: np.ndarray, C: np.ndarray, n_fit: int, h_max: int) -> np.ndarray:
    """Prakiraan F[h-1, i, p] untuk semua titik asal i. Latih hanya dari sampel dengan target < n_fit."""
    T, P = Y.shape
    F = np.full((h_max, T, P), np.nan)
    semua = np.arange(T)
    for h in range(1, h_max + 1):
        latih = np.arange(0, n_fit - h)
        if len(latih) == 0:
            continue
        X = _desain(A, C, latih, h)
        y = (100 * (Y[latih + h] / Y[latih] - 1)).reshape(-1)
        ok = np.isfinite(X).all(axis=1) & np.isfinite(y)
        X, y = X[ok], y[ok]
        if len(y) < 100:
            continue
        lo, hi = np.percentile(y, POTONG_TARGET_PCT)
        y = np.clip(y, lo, hi)
        mu, sd = X.mean(axis=0), X.std(axis=0)
        sd[sd == 0] = 1.0
        Z = np.hstack([np.ones((len(y), 1)), (X - mu) / sd])         # kolom pertama = intercept
        penalti = RIDGE_LAMBDA * np.eye(Z.shape[1])
        penalti[0, 0] = 0.0
        bobot = np.ones(len(y))
        for _ in range(IRLS_ITERASI):                                # LAD = kuadrat terboboti 1/|galat|
            Zw = Z * bobot[:, None]
            beta = np.linalg.solve(Z.T @ Zw + penalti, Zw.T @ y)
            bobot = 1.0 / np.maximum(np.abs(y - Z @ beta), IRLS_EPS)
        Xa = _desain(A, C, semua, h)                      # prediksi untuk SEMUA titik asal (fitur hanya info <= asal)
        pred = (np.hstack([np.ones((len(Xa), 1)), (Xa - mu) / sd]) @ beta).reshape(T, P)
        pred[~np.isfinite(Xa).all(axis=1).reshape(T, P)] = np.nan
        F[h - 1] = Y * (1 + pred / 100)
    return F


# ----------------------------------------------------------------------------- semua model
def prakirakan_semua(Y: np.ndarray, A: np.ndarray, C: np.ndarray, n_fit: int, h_max: int) -> dict:
    """{model: F} dengan F[h-1, i, p] = prakiraan harga h hari kerja setelah titik asal i.
    Parameter hanya dilatih dari n_fit observasi pertama; model lalu difilter sepanjang seluruh deret."""
    T, P = Y.shape
    F = {BASELINE: np.repeat(Y[None], h_max, axis=0)}

    arr = np.full((h_max, T, P), np.nan)
    for h in range(1, h_max + 1):
        sumber = np.arange(T) + h - MUSIM_TAHUNAN                    # hari yang sama pada musim (tahun) lalu
        ok = sumber >= 0
        arr[h - 1, ok] = Y[sumber[ok]]
    F["seasonal_naive"] = arr

    ses = np.empty((h_max, T, P))
    damped = np.empty((h_max, T, P))
    for p in range(P):
        y_latih, y_penuh = Y[:n_fit, p], Y[:, p]
        ses[:, :, p] = _ses_filter(y_penuh, fit_ses(y_latih))[None, :]
        a, bs, phi = fit_damped(y_latih)
        _, L, B = _damped_filter(y_penuh, a, bs, phi, simpan=True)
        kum_phi = np.cumsum(phi ** np.arange(1, h_max + 1))          # phi + phi^2 + ... + phi^h
        damped[:, :, p] = L[None, :] + kum_phi[:, None] * B[None, :]
    F["ses"], F["damped_trend"] = ses, damped

    F["dynamic_regression"] = dynamic_regression(Y, A, C, n_fit, h_max)
    F["ensemble"] = np.mean([F[m] for m in ENSEMBLE], axis=0)
    return F


# ----------------------------------------------------------------------------- evaluasi
def evaluasi(Y, F, i0, provinsi, kom, h_max):
    """Metrik per (provinsi, model, h) + baris gabungan, dan kuantil galat relatif untuk rentang prakiraan."""
    T = Y.shape[0]
    baris, kuantil = [], {}
    for m, arr in F.items():
        for h in range(1, h_max + 1):
            idx = np.arange(i0, T - h)
            if len(idx) == 0:
                continue
            aktual, pred = Y[idx + h], arr[h - 1, idx]
            ada = np.isfinite(pred)
            if not ada.any():
                continue
            rel = (aktual / pred - 1)[ada]
            kuantil[(m, h)] = np.percentile(rel, RENTANG_PCT)
            for p, prov in enumerate(provinsi + [SEMUA]):
                a_, f_ = (aktual, pred) if prov == SEMUA else (aktual[:, p], pred[:, p])
                baris.append(dict(
                    komoditas_id=kom, provinsi=prov, model=m, horizon=h, n=int(np.isfinite(f_).sum()),
                    mae=cm.mae(a_, f_), rmse=cm.rmse(a_, f_), mape_pct=cm.mape(a_, f_)))
    d = pd.DataFrame(baris)
    base = d.loc[d.model == BASELINE, ["provinsi", "horizon", "mae"]].rename(columns={"mae": "mae_naive"})
    d = d.merge(base, on=["provinsi", "horizon"], how="left")
    d["skill_mae_pct"] = (1 - d["mae"] / d["mae_naive"]) * 100
    d["hari_kalender_kira2"] = (d["horizon"] * 7 / 5).round().astype(int)
    return d, kuantil


def pilih_model(metrik_k: pd.DataFrame) -> dict:
    g = metrik_k[(metrik_k.provinsi == SEMUA) & metrik_k.model.isin(MODEL_KANDIDAT)]
    rata = g.groupby("model")["mae"].mean()
    terbaik = rata.idxmin()
    naive = metrik_k[(metrik_k.provinsi == SEMUA) & (metrik_k.model == BASELINE)]["mae"].mean()
    return dict(komoditas_id=g["komoditas_id"].iloc[0], model=terbaik, mae_rata_h=float(rata[terbaik]),
                mae_naive_rata_h=float(naive), skill_mae_rata_pct=float((1 - rata[terbaik] / naive) * 100))


# ----------------------------------------------------------------------------- tabel keluaran
def tabel_prediksi(kom, F_prod, kuantil, Y, tanggal, depan, provinsi, terpilih, h_max):
    T, last = Y.shape[0], Y.shape[0] - 1
    bagian = []
    for m, arr in F_prod.items():
        for h in range(1, h_max + 1):
            yhat = arr[h - 1, last]
            q = kuantil.get((m, h), (np.nan, np.nan))
            bagian.append(pd.DataFrame(dict(
                komoditas_id=kom, provinsi=provinsi, model=m, horizon=h,
                tanggal_asal=tanggal[last], tanggal_target=depan[h - 1],
                harga_terakhir=Y[last], yhat=yhat, yhat_bawah=yhat * (1 + q[0]), yhat_atas=yhat * (1 + q[1]),
                perubahan_pct=(yhat / Y[last] - 1) * 100, is_model_terpilih=(m == terpilih))))
    d = pd.concat(bagian, ignore_index=True)
    d["hari_kalender"] = (d["tanggal_target"] - d["tanggal_asal"]).dt.days
    return d


def tabel_backtest(kom, F_eval, Y, tanggal, provinsi, i0):
    """Prediksi vs aktual pada masa uji untuk SEMUA model, format lebar (satu baris per seri x tanggal asal x horizon).
    Kolom `prediksi_<model>` berisi prediksi tiap model, sehingga aplikasi bisa menampilkan model pilihan pengguna
    tanpa menggandakan baris (format panjang akan ~6x lebih besar)."""
    T, bagian = Y.shape[0], []
    for h in HORIZON_RINGKAS:
        idx = np.arange(i0, T - h)
        if len(idx) == 0:
            continue
        n, P = len(idx), len(provinsi)
        d = dict(komoditas_id=kom, provinsi=np.tile(provinsi, n), horizon=h,
                 tanggal_asal=np.repeat(tanggal[idx].to_numpy(), P), tanggal_target=np.repeat(tanggal[idx + h].to_numpy(), P),
                 harga_aktual=Y[idx + h].reshape(-1))
        for m, arr in F_eval.items():
            d[f"prediksi_{m}"] = arr[h - 1, idx].reshape(-1)
        bagian.append(pd.DataFrame(d))
    return pd.concat(bagian, ignore_index=True)


# ----------------------------------------------------------------------------- pemeriksaan kualitas
def periksa(prediksi, terpilih, metrik, n_seri, n_model, rep) -> bool:
    kritis = {
        "jumlah baris prakiraan = seri x horizon x model": len(prediksi) == n_seri * HORIZON * n_model,
        "tidak ada duplikat (komoditas, provinsi, model, horizon)":
            not prediksi.duplicated(["komoditas_id", "provinsi", "model", "horizon"]).any(),
        "semua prakiraan terbaru terisi dan > 0": bool(np.isfinite(prediksi["yhat"]).all() and (prediksi["yhat"] > 0).all()),
        "ada model terpilih untuk setiap komoditas": len(terpilih) == prediksi["komoditas_id"].nunique(),
        "metrik evaluasi tersedia untuk semua horizon": bool(
            metrik[metrik.provinsi == SEMUA].groupby(["komoditas_id", "model"])["horizon"].nunique().eq(HORIZON).all()),
    }
    g = metrik[(metrik.provinsi == SEMUA) & metrik.horizon.isin(HORIZON_RINGKAS) & metrik.model.isin(MODEL_KANDIDAT)]
    kalah = g[g.skill_mae_pct < 0]
    peringatan = {
        "kombinasi (komoditas, model, horizon 5/10) yang LEBIH BURUK dari Naive": int(len(kalah)),
        "komoditas yang model terpilihnya tidak mengalahkan Naive": int((terpilih["skill_mae_rata_pct"] <= 0).sum()),
    }
    rep["pemeriksaan_kritis"] = {k: bool(v) for k, v in kritis.items()}
    rep["peringatan"] = peringatan
    for k, v in kritis.items():
        print(("  OK   " if v else "  GAGAL ") + k)
    for k, v in peringatan.items():
        if v:
            print(f"  ! peringatan: {k}: {v}")
    return all(kritis.values())


# ----------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dari-csv", action="store_true", help="baca CSV data/processed (bukan PostgreSQL); tidak menulis ke DB")
    ap.add_argument("--tanpa-db", action="store_true", help="hanya tulis CSV, tidak ke PostgreSQL")
    ap.add_argument("--train-end", default=None, help="akhir data latih (YYYY-MM-DD); bawaan: dari features.ambang_lonjakan")
    ap.add_argument("--komoditas", nargs="*", default=None, help="batasi ke komoditas_id tertentu (mis. cat_1), untuk uji cepat")
    a = ap.parse_args()

    train_end = pd.Timestamp(a.train_end) if a.train_end else cm.baca_train_end(a.dari_csv)
    fitur = cm.baca_fitur_harga(KOLOM_FITUR, a.dari_csv)
    kal = cm.baca_kalender(a.dari_csv)
    daftar_kom = sorted(fitur["komoditas_id"].unique())
    if a.komoditas:
        daftar_kom = [k for k in daftar_kom if k in a.komoditas]
    print(f"Data {fitur.tanggal.min().date()} s/d {fitur.tanggal.max().date()} | train_end {train_end.date()} | "
          f"horizon 1..{HORIZON} hari kerja | komoditas: {', '.join(daftar_kom)}")

    metrik_l, prediksi_l, terpilih_l, backtest_l = [], [], [], []
    n_seri = 0
    for kom in daftar_kom:
        t0 = time.time()
        Y, A, tanggal, provinsi = susun_matriks(fitur[fitur.komoditas_id == kom])
        C, depan = susun_kalender(kal, tanggal, HORIZON)
        n_train = int((tanggal <= train_end).sum())
        if n_train >= len(tanggal):
            sys.exit("Data uji kosong: TRAIN_END >= tanggal terakhir.")
        n_seri += len(provinsi)

        F_eval = prakirakan_semua(Y, A, C, n_train, HORIZON)                 # dilatih <= TRAIN_END
        metrik, kuantil = evaluasi(Y, F_eval, n_train, provinsi, kom, HORIZON)
        pilih = pilih_model(metrik)
        F_prod = prakirakan_semua(Y, A, C, len(tanggal), HORIZON)            # dilatih ulang pakai semua data

        metrik_l.append(metrik)
        terpilih_l.append(pilih)
        prediksi_l.append(tabel_prediksi(kom, {m: v for m, v in F_prod.items()}, kuantil, Y, tanggal, depan,
                                         provinsi, pilih["model"], HORIZON))
        backtest_l.append(tabel_backtest(kom, F_eval, Y, tanggal, provinsi, n_train))
        print(f"  {kom}: {len(provinsi)} seri, {n_train} hari latih / {len(tanggal) - n_train} hari uji | "
              f"model terpilih = {pilih['model']} (skill MAE {pilih['skill_mae_rata_pct']:+.1f}% vs Naive) | {time.time() - t0:.0f} dtk")

    metrik = pd.concat(metrik_l, ignore_index=True)
    prediksi = pd.concat(prediksi_l, ignore_index=True)
    terpilih = pd.DataFrame(terpilih_l)
    backtest = pd.concat(backtest_l, ignore_index=True)

    # ---- ringkasan akurasi (jawaban pertanyaan no. 1)
    rep = {"train_end": str(train_end.date()), "tanggal_asal_prakiraan": str(prediksi["tanggal_asal"].max().date()),
           "horizon_hari_kerja": HORIZON, "jumlah_seri": n_seri, "model_terpilih": {r.komoditas_id: r.model for r in terpilih.itertuples()}}
    ring = metrik[(metrik.provinsi == SEMUA) & metrik.horizon.isin(HORIZON_RINGKAS)]
    print("\nSkill MAE terhadap Naive (%, positif = lebih baik dari baseline) | semua provinsi digabung")
    pv = ring.pivot_table(index=["komoditas_id", "model"], columns="horizon", values="skill_mae_pct")
    print(pv.round(1).unstack("model").to_string())
    rep["skill_mae_pct"] = {f"{k}|{m}|h{h}": round(float(v), 2) for (k, m), r in pv.iterrows() for h, v in r.items()}
    prov_ring = metrik[(metrik.provinsi != SEMUA) & metrik.horizon.isin(HORIZON_RINGKAS)].merge(
        terpilih[["komoditas_id", "model"]], on=["komoditas_id", "model"])
    rep["persen_seri_mengalahkan_naive"] = {
        f"h{h}": round(float((g["skill_mae_pct"] > 0).mean() * 100), 1) for h, g in prov_ring.groupby("horizon")}
    print("Persen seri (komoditas x provinsi) yang dikalahkan Naive oleh model terpilih:", rep["persen_seri_mengalahkan_naive"])

    print("\nPemeriksaan kualitas prakiraan:")
    lolos = periksa(prediksi, terpilih, metrik, n_seri, prediksi["model"].nunique(), rep)

    print()
    cm.simpan_tabel({OUT["metrik"]: metrik, OUT["prediksi"]: prediksi, OUT["terpilih"]: terpilih,
                     OUT["backtest"]: backtest}, ke_db=not (a.tanpa_db or a.dari_csv))
    (cm.CSV_DIR / "quality_report_forecast.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    if not lolos:
        sys.exit("\nQUALITY CHECK PRAKIRAAN GAGAL - lihat daftar di atas.")
    print("\nForecasting selesai.")


if __name__ == "__main__":
    main()
