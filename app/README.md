# Dashboard Streamlit · PanganNusa

Dashboard membaca **paket serving** hasil pipeline: paket CSV di `data/serving/` (hasil `etl/load_serving.py` dan
`etl/quality_check.py`), atau schema `serving` di PostgreSQL bila dijalankan dengan `PANGAN_SOURCE=db`.

Jalankan dari root repo, dengan virtual environment aktif (lihat README utama, langkah 3 dan 8).

Mac / Linux:
```bash
python -m streamlit run app/main.py                    # baca CSV di data/serving/ (sama dengan Streamlit Cloud)
PANGAN_SOURCE=db python -m streamlit run app/main.py   # baca PostgreSQL (koneksi dari .env)
```

Windows (PowerShell):
```powershell
python -m streamlit run app/main.py                           # baca CSV di data/serving/
$env:PANGAN_SOURCE="db"; python -m streamlit run app/main.py  # baca PostgreSQL (koneksi dari .env)
```

Untuk kembali ke mode CSV di terminal PowerShell yang sama: `Remove-Item Env:PANGAN_SOURCE`.

## Sumber data per mode

| | Mode CSV (bawaan) | Mode database (`PANGAN_SOURCE=db`) |
|---|---|---|
| Tabel serving | `data/serving/<tabel>.csv` | schema `serving` |
| Hasil quality check | `data/serving/kualitas_data.csv` | tabel `quality.quality_check_hasil` |
| Peta dan manifest | `data/serving/peta_provinsi.geojson`, `data/serving/load_manifest.json` | sama (selalu dari file) |

Mode database membutuhkan pipeline yang sudah dijalankan sampai `etl/quality_check.py`.

## Memperbarui dashboard online

Streamlit Community Cloud tidak bisa menjangkau PostgreSQL lokal, jadi versi online selalu memakai mode CSV. Setelah
pipeline (manual atau Airflow) selesai tanpa pemeriksaan kritis yang gagal, commit dan push folder `data/serving/`.
Yang dibutuhkan di folder itu: seluruh CSV tabel serving, `kualitas_data.csv`, `peta_provinsi.geojson`, dan
`load_manifest.json`.

## Isi folder

| File | Isi |
|---|---|
| `main.py` | Navigasi atas 6 halaman |
| `core.py` | Pembaca tabel serving + helper (prakiraan, akurasi, klaster, peringatan, kualitas data) |
| `views.py` | Isi tiap halaman |
| `ui.py` | CSS, format Rupiah, grafik Plotly (peta tanpa CDN, tetap tampil offline) |

## Tabel yang dipakai per halaman

| Halaman | Tabel |
|---|---|
| Beranda | `wilayah_terkini`, `komoditas_terkini`, `harga_harian`, `prakiraan`, `peta_provinsi` |
| Jelajah Komoditas | `harga_harian`, `komoditas_terkini`, `wilayah_terkini` |
| Prediksi Harga | `prakiraan`, `akurasi_model`, `katalog_model`, `backtest` |
| Peta & Wilayah | `wilayah_terkini`, `klaster_provinsi`, `klaster_evaluasi`, `klaster_dendrogram`, `klaster_ringkasan` |
| Pantau Lonjakan | `status_peringatan`, `lonjakan_ambang`, `lonjakan_episode`, `efek_hari_besar` |
| Dapur Data | `kualitas_data` (CSV) atau `quality.quality_check_hasil` (database), `info_pembaruan`, `load_manifest.json` |
