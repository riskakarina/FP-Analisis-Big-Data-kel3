# PanganNusa: Pipeline Batch Harga Pangan Indonesia

Pipeline batch untuk mengumpulkan, menyimpan, membersihkan, dan menganalisis data harga pangan harian Indonesia,
lalu menampilkannya di dashboard Streamlit **PanganNusa**.

**Alur:** Extract (Python) → Raw data storage (PostgreSQL di Docker) → Transform (cleaning, deduplikasi,
standardisasi, handling missing value, normalisasi, join) → Quality gate → Feature engineering → Modelling →
Load (serving layer) → Quality check → Dashboard Streamlit

| | |
|---|---|
| Komoditas | Beras, Cabai Merah, Bawang Putih, Telur Ayam, Bawang Merah (kategori agregat PIHPS) |
| Cakupan | Pasar tradisional, harian, 34 provinsi + agregat nasional |
| Periode | Mulai 2 Januari 2023 sampai data terbaru saat pipeline dijalankan (batas di `etl/config.py`) |
| Dashboard online | https://harga-pangan-big-data-kel3.streamlit.app |

## Status & pembagian tugas

| Tahap | Penanggung jawab | Keluaran |
|---|---|---|
| Extract (PIHPS, kalender, peta) | Inessa Regina | `data/raw/` |
| Raw data storage (PostgreSQL) | Inessa Regina | schema `raw` |
| Transform | Inessa Regina | schema `clean`, `data/processed/` |
| Feature engineering | Kiranna Indy | schema `features` (`etl/feature_engineering.py`) |
| Pemodelan | Kiranna Indy | schema `modelling` (`etl/modelling_01` s.d. `05`): prakiraan, peringkat, klaster, lonjakan, peringatan dini |
| Load | Kiranna Indy | schema `serving` + paket CSV `data/serving/` (`etl/load_serving.py`) |
| Quality check | Kiranna Indy | pemeriksaan kualitas data serving (`etl/quality_check.py`, tabel `quality.quality_check_hasil` + `data/serving/kualitas_data.csv`) |
| Dashboard Streamlit | Riska Karina | folder `app/` |

> Catatan penamaan: `etl/load_raw.py` memuat data mentah ke *raw storage*. "Load" pada tabel di atas
> adalah tahap lanjutan sesudah pemodelan, jadi keduanya berbeda.

## Sumber data

| Sumber | Isi | Tautan |
|---|---|---|
| PIHPS Nasional, Bank Indonesia | Harga pangan harian | https://www.bi.go.id/hargapangan/TabelHarga/PasarTradisionalKomoditas |
| IndonesiaKalender | Hari libur nasional & cuti bersama 2023–2026 | https://indonesiakalender.com/download |
| denyherianto (GitHub) | GeoJSON 38 provinsi (CC BY 4.0) | https://github.com/denyherianto/indonesia-geojson-topojson-maps-with-38-provinces |

## Struktur folder

```
(root repo)/
├── docker-compose.yml       # PostgreSQL (db), container ETL (etl), dan Airflow (airflow)
├── Dockerfile               # image untuk container ETL
├── .env.example             # contoh konfigurasi database (salin jadi .env)
├── db/init.sql              # membuat schema raw & clean saat database pertama dibuat
├── dags/
│   └── pangan_batch_pipeline.py   # DAG Airflow: jadwal otomatis harian (batch)
├── docker/airflow/Dockerfile      # image Airflow + virtualenv untuk kode ETL
├── etl/
│   ├── config.py            # parameter terpusat (periode, komoditas, path, koneksi DB)
│   ├── db.py                # koneksi PostgreSQL
│   ├── pihps_scraper.py     # scraper PIHPS milik tim (tidak diubah)
│   ├── extract_harga.py     # EXTRACT: harga PIHPS (cari ID kategori otomatis dari nama)
│   ├── extract_kalender.py  # EXTRACT: kalender libur
│   ├── extract_geo.py       # EXTRACT: GeoJSON provinsi
│   ├── load_raw.py          # LOAD: semua data mentah -> PostgreSQL schema raw
│   ├── transform.py         # TRANSFORM: raw.* -> clean.*
│   ├── quality_gate.py      # pemeriksaan kualitas hasil transform (clean)
│   ├── run_pipeline.py      # menjalankan extract sampai transform berurutan
│   ├── feature_engineering.py        # FEATURES: clean.* -> features.*
│   ├── modelling_common.py           # utilitas bersama modul pemodelan
│   ├── modelling_01_forecasting.py   # prakiraan harga (6 model)
│   ├── modelling_02_ranking.py       # peringkat wilayah dan komoditas
│   ├── modelling_03_clustering.py    # klaster provinsi (K-Means dan AHC)
│   ├── modelling_04_outlier_iqr.py   # deteksi lonjakan (IQR) dan efek hari besar
│   ├── modelling_05_alert_status.py  # status peringatan Normal/Waspada/Siaga
│   ├── run_modelling.py     # menjalankan modelling 01-05 berurutan
│   ├── load_serving.py      # LOAD: schema serving + paket CSV data/serving/
│   └── quality_check.py     # pemeriksaan kualitas data serving
├── app/                     # dashboard Streamlit (main.py, core.py, views.py, ui.py)
├── .streamlit/config.toml   # tema dashboard
├── data/
│   ├── raw/                 # hasil extract (CSV harga ikut di repo; cache/ tidak)
│   ├── processed/           # hasil transform, fitur, dan pemodelan dalam CSV
│   └── serving/             # paket CSV siap pakai untuk dashboard (hasil load_serving.py)
└── requirements.txt
```

## Cara menjalankan dari extract sampai dashboard

Semua langkah di bawah dijalankan berurutan dari root repo. Setiap tahap membaca hasil tahap sebelumnya, jadi
**jangan melompati langkah**, terutama setelah data harga diperbarui.

Prasyarat: **Docker Desktop** (dalam keadaan terbuka), **Python 3.10+**, dan Git.

- **Mac / Linux:** gunakan Terminal. Cek Python dengan `python3 --version`.
- **Windows:** gunakan **PowerShell** (termasuk terminal PowerShell di VS Code). Cek Python dengan `python --version`;
  jika `python` tidak dikenali, ganti dengan `py`.

Ketik atau tempel perintah **satu baris per perintah**, lalu tekan Enter. Baris yang diawali `#` hanya keterangan.
Perintah yang sama di kedua sistem ditulis sekali; yang berbeda ditulis terpisah.

### Langkah 1. Clone repo dan siapkan konfigurasi (sekali saja)

Mac / Linux:
```bash
git clone https://github.com/riskakarina/FP-Analisis-Big-Data-kel3.git
cd FP-Analisis-Big-Data-kel3
cp .env.example .env
```

Windows (PowerShell):
```powershell
git clone https://github.com/riskakarina/FP-Analisis-Big-Data-kel3.git
cd FP-Analisis-Big-Data-kel3
Copy-Item .env.example .env
```

### Langkah 2. Nyalakan PostgreSQL (sama di Mac dan Windows)

```bash
docker compose up -d db
docker compose ps                 # tunggu STATUS menjadi "healthy" (±10-20 detik)
```

### Langkah 3. Buat virtual environment dan pasang library (sekali saja)

Mac / Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Jika Windows menolak dengan pesan *"running scripts is disabled on this system"*, izinkan skrip untuk sesi ini saja,
lalu aktifkan ulang:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\Activate.ps1
```

Jika berhasil, prompt terminal diawali `(.venv)`. Setiap membuka terminal baru, aktifkan lagi environment-nya
(`source .venv/bin/activate` di Mac/Linux, `.venv\Scripts\Activate.ps1` di Windows).

### Langkah 4. Extract

CSV harga PIHPS sudah ada di repo. Kalender dan peta diunduh ulang (sama di Mac dan Windows):

```bash
python etl/extract_kalender.py
python etl/extract_geo.py
```

Untuk mengambil harga terbaru dari PIHPS (±15 menit), hapus dulu cache tahun berjalan, lalu scraping ulang.

Mac / Linux:
```bash
rm -f data/raw/harga/cache/*_20260101.csv
python etl/extract_harga.py
```

Windows (PowerShell):
```powershell
Remove-Item data\raw\harga\cache\*_20260101.csv -ErrorAction SilentlyContinue
python etl/extract_harga.py
```

Langkah 5 sampai 7 sama di Mac dan Windows (dengan virtual environment aktif).

### Langkah 5. Load ke raw storage, transform, dan quality gate

```bash
python etl/load_raw.py
python etl/transform.py           # ±2 menit
python etl/quality_gate.py        # berhenti dengan error jika hasil transform rusak
```

### Langkah 6. Feature engineering dan pemodelan

```bash
python etl/feature_engineering.py
python etl/run_modelling.py       # modelling 01 -> 05 berurutan
```

### Langkah 7. Load serving layer dan quality check

```bash
python etl/load_serving.py
python etl/quality_check.py       # berhenti dengan error jika ada pemeriksaan kritis yang gagal
```

### Langkah 8. Jalankan dashboard Streamlit

Membaca langsung dari PostgreSQL (schema `serving`):

Mac / Linux:
```bash
PANGAN_SOURCE=db python -m streamlit run app/main.py
```

Windows (PowerShell):
```powershell
$env:PANGAN_SOURCE="db"; python -m streamlit run app/main.py
```

Atau membaca paket CSV di `data/serving/` (mode yang sama dengan dashboard online). Di Windows, jika sebelumnya sudah
menjalankan mode database di terminal yang sama, kosongkan dulu variabelnya dengan `Remove-Item Env:PANGAN_SOURCE`.

```bash
python -m streamlit run app/main.py
```

Untuk menghentikan dashboard, tekan `Ctrl + C` di terminal.

Buka alamat yang diberikan Streamlit, biasanya http://localhost:8501. Mode database membutuhkan schema `serving`
yang sudah terisi (langkah 7); jika belum, dashboard akan menampilkan error koneksi atau tabel tidak ditemukan.

### Ringkasan semua perintah

Setelah langkah 1 dan 3 pernah dilakukan.

Mac / Linux:
```bash
cd FP-Analisis-Big-Data-kel3
source .venv/bin/activate
docker compose up -d db

python etl/extract_kalender.py
python etl/extract_geo.py
# opsional, harga terbaru:
# rm -f data/raw/harga/cache/*_20260101.csv
# python etl/extract_harga.py

python etl/load_raw.py
python etl/transform.py
python etl/quality_gate.py

python etl/feature_engineering.py
python etl/run_modelling.py

python etl/load_serving.py
python etl/quality_check.py

PANGAN_SOURCE=db python -m streamlit run app/main.py
```

Windows (PowerShell):
```powershell
cd FP-Analisis-Big-Data-kel3
.venv\Scripts\Activate.ps1
docker compose up -d db

python etl/extract_kalender.py
python etl/extract_geo.py
# opsional, harga terbaru:
# Remove-Item data\raw\harga\cache\*_20260101.csv -ErrorAction SilentlyContinue
# python etl/extract_harga.py

python etl/load_raw.py
python etl/transform.py
python etl/quality_gate.py

python etl/feature_engineering.py
python etl/run_modelling.py

python etl/load_serving.py
python etl/quality_check.py

$env:PANGAN_SOURCE="db"; python -m streamlit run app/main.py
```

Alternatif untuk langkah 4–5: `python etl/run_pipeline.py --skip-harga` menjalankan extract kalender dan peta, load raw,
dan transform sekaligus (tanpa `--skip-harga` juga melakukan scraping harga). Bisa juga di dalam container:
`docker compose run --rm etl python etl/run_pipeline.py --skip-harga`.

### Memperbarui dashboard online

Streamlit Community Cloud tidak bisa menjangkau PostgreSQL lokal, jadi dashboard online membaca paket CSV di
`data/serving/`. Setelah langkah 7 selesai tanpa error, commit dan push folder `data/serving/` agar dashboard online ikut
terbarui.

### Perintah berguna
- Buka database: `docker exec -it pangan_db psql -U pangan -d pangan` (contoh: `SELECT * FROM clean.fact_harga_harian LIMIT 5;`)
- Hentikan database: `docker compose down` (data tetap tersimpan). Hapus total termasuk data: `docker compose down -v`.
- `python etl/extract_harga.py --dry-run` menampilkan pemetaan nama komoditas → ID PIHPS tanpa scraping.
- Jika scraping timeout, pakai `python etl/extract_harga.py --chunk month`. Hasil per chunk di-cache di `data/raw/harga/cache/`.
- `data/processed/mart_harga_pangan.csv` berukuran besar dan **tidak ikut di repo**. Buat dengan `python etl/transform.py`.

### Membaca data dari Python
```python
import pandas as pd
from sqlalchemy import create_engine

# port & password sesuai .env
engine = create_engine("postgresql+psycopg2://pangan:pangan_pw@localhost:5432/pangan")
df = pd.read_sql("SELECT * FROM clean.mart_harga_pangan", engine, parse_dates=["tanggal"])
```
Tanpa Docker, bisa membaca CSV di `data/processed/` (lihat catatan nomor 5 di bagian "Catatan penting").

## Penjadwalan otomatis (Airflow)

Langkah 4–7 di atas juga bisa dijalankan otomatis oleh Apache Airflow (DAG `pangan_batch_pipeline`) pada **hari kerja pukul
15:00 WIB** (PIHPS memperbarui data sekali sehari sekitar 13:00 WIB). Tiap run bersifat *full refresh* (idempotent), jadi
aman diulang.

```
hapus_cache_tahun_berjalan -> extract_harga ─┐
                              extract_kalender ─┼-> load_raw -> transform -> quality_gate
                              extract_geo ──────┘                              │
          quality_check <- load_serving <- modelling <- feature_engineering <──┘
```

```bash
# (setelah docker compose up -d db dan file .env siap)
docker compose --profile airflow up -d --build airflow     # build pertama ±5-10 menit
# buka UI: http://localhost:8080  (port diatur AIRFLOW_PORT di .env)
```
- Di UI, pilih DAG `pangan_batch_pipeline`, lalu tombol **Trigger** untuk menjalankan sekarang (tanpa menunggu jam 15:00).
- Jadwal hanya berjalan selama Docker Desktop menyala dan laptop tidak tidur.
- Log tiap tugas bisa dibaca di UI. Hasil quality gate terakhir: `data/processed/quality_gate_last_run.json`.
- `quality_gate` membuat run **gagal** jika ada duplikat, harga kosong/≤0, kolom kunci kosong, atau jumlah komoditas tidak sesuai.
- `quality_check` membuat run **gagal** jika ada pemeriksaan kritis atas data serving yang tidak lolos (`retries=0`).
- Setelah run Airflow berhasil, jalankan dashboard dengan langkah 8.
- Hentikan: `docker compose --profile airflow down`.
- Mode UI tanpa login (`SIMPLE_AUTH_MANAGER_ALL_ADMINS`) hanya untuk penggunaan lokal; hapus baris itu di `docker-compose.yml` jika dibuka ke jaringan.
- Batas periode di `etl/config.py` (`END_DATE`, `YEARS`) masih sampai akhir 2026; perpanjang jika proyek berlanjut ke 2027.

## Raw data storage (PostgreSQL, schema `raw`)

| Tabel | Isi |
|---|---|
| `raw.raw_harga_pangan` | CSV PIHPS apa adanya (semua kolom teks) + `_source_file`, `_ingested_at` |
| `raw.raw_hari_besar` | Kalender libur 2023–2026 |
| `raw.raw_geo_provinsi` | Provinsi dan geometri (JSON) |

## Hasil transform (PostgreSQL, schema `clean`, dan CSV di `data/processed/`)

| Tabel | Isi |
|---|---|
| `clean.fact_harga_harian` | Harga per tanggal × komoditas × provinsi |
| `clean.dim_komoditas` | Komoditas, kategori, satuan |
| `clean.dim_provinsi` | Provinsi + `geo_id`, penanda ada/tidaknya data harga & geometri |
| `clean.dim_tanggal` | Kalender lengkap + hari libur + jarak ke libur |
| `clean.mart_harga_pangan` | Join semua tabel di atas |
| `quality_report.json` | Ringkasan kualitas data (hanya file, di `data/processed/`) |

### Tahapan transform

| Tahap | Yang dilakukan |
|---|---|
| Cleaning | Rapikan teks, ubah tipe data, harga ≤ 0 dijadikan kosong |
| Deduplikasi | Kunci `tanggal + komoditas + provinsi` |
| Standardisasi | Nama provinsi disamakan dengan GeoJSON (mis. `DI Yogyakarta` → `Daerah Istimewa Yogyakarta`), `Semua Provinsi` → `Nasional` |
| Missing value | Kalender dilengkapi sampai akhir pekan; harga kosong diisi harga terakhir maksimal 7 hari (forward-fill), ditandai di `jenis_data` |
| Normalisasi | `harga_minmax` dan `harga_zscore` per komoditas × provinsi |
| Join | Fakta + komoditas + kalender (hari libur) + provinsi (`geo_id`) |

### Kamus kolom `mart_harga_pangan`

| Kolom | Keterangan |
|---|---|
| `tanggal`, `tahun`, `bulan`, `hari_dalam_bulan`, `minggu_ke`, `nama_hari` | Atribut tanggal |
| `komoditas_id`, `komoditas`, `kategori`, `satuan` | Komoditas (`cat_1` Beras, `cat_4` Telur Ayam, `cat_5` Bawang Merah, `cat_6` Bawang Putih, `cat_7` Cabai Merah) |
| `provinsi` | Nama provinsi, atau `Nasional` untuk agregat |
| `harga` | Harga setelah imputasi (Rp/kg) |
| `harga_asli` | Harga dari BI (kosong jika tidak tercatat) |
| `jenis_data` | `asli`, `imputasi_akhir_pekan`, atau `imputasi_hari_kerja` |
| `is_imputed` | `True` jika harga hasil imputasi |
| `harga_minmax`, `harga_zscore` | Hasil normalisasi |
| `perubahan_harian_pct` | % perubahan dari hari sebelumnya (kosong di hari imputasi) |
| `is_weekend`, `is_libur_nasional`, `is_cuti_bersama`, `is_hari_libur`, `is_hari_non_kerja`, `nama_libur` | Informasi kalender |
| `hari_ke_libur_berikutnya`, `hari_sejak_libur_terakhir` | Jarak ke libur nasional terdekat (hari) |
| `geo_id`, `kode_prov` | Kunci join ke GeoJSON (kosong untuk `Nasional`) |

## Kualitas data

Pemeriksaan kualitas dijalankan di dua titik, dan hasilnya dihitung ulang setiap kali pipeline dijalankan:

| Pemeriksaan | Kapan | Hasil disimpan di |
|---|---|---|
| `quality_report.json` | Akhir `transform.py` | `data/processed/quality_report.json` (porsi data asli, imputasi, kosong, duplikat) |
| Quality gate | Sesudah transform | `data/processed/quality_gate_last_run.json` |
| Quality check | Sesudah load serving | tabel `quality.quality_check_hasil` dan `data/serving/kualitas_data.csv`, tampil di halaman **Dapur Data** |

Quality check memeriksa tujuh dimensi: kelengkapan, validitas, kesegaran, konsistensi, rekonsiliasi hulu, kewajaran, dan
kontrak aplikasi. Status tiap pemeriksaan: OK, INFO, PERINGATAN, atau GAGAL.

### Verifikasi terhadap sumber
- **Sampel awal:** Beras 2 Jan 2023, Aceh 11.400 dan Bali 11.900, sama dengan CSV hasil scraping awal.
- **Cek langsung ke situs PIHPS (Beras, 30 Nov – 4 Des 2026):** 20 angka (Semua Provinsi, Aceh, Sumatera Utara, Kepulauan Riau) cocok persis dengan tabel BI. Tanda `-` di situs BI muncul sebagai kosong (`NaN`) di data, jadi kosongnya berasal dari sumber.
- **Satuan:** halaman PIHPS menampilkan harga dalam Rupiah per kg (terverifikasi untuk Beras).
- Komoditas lain memakai mekanisme scraping yang sama, tetapi belum dibandingkan satu per satu ke situs BI.

### Asal data kosong
Sebagian besar hari kerja yang kosong jatuh di hari libur nasional atau cuti bersama. Sisanya menumpuk di beberapa
provinsi yang tidak melapor di hari yang sama untuk kelima komoditas sekaligus (antara lain Kepulauan Riau, Sumatera Barat,
Kalimantan Utara, Kalimantan Barat, dan Maluku).

### Pencilan yang sudah diperiksa
Cabai Merah di **Maluku Utara** mencapai **Rp160.000/kg** (16–17 Nov 2026), sekitar dua kali harga nasional.
Nilainya konsisten selama beberapa hari berturut-turut (bukan satu angka aneh), jadi kemungkinan lonjakan harga
yang nyata, bukan salah input. Tidak dihapus; hati-hati pada analisis yang sensitif terhadap pencilan.

## Catatan penting untuk pengguna data

1. **Akhir pekan bukan data asli.** PIHPS hanya mencatat hari kerja. Untuk analisis murni, filter `jenis_data == 'asli'`.
2. **Jangan campur `Nasional` dengan provinsi.** Saat menjumlah/merata-rata antar provinsi, filter `provinsi != 'Nasional'`.
3. **Empat provinsi tidak punya data harga:** Papua Tengah, Papua Selatan, Papua Pegunungan, Papua Barat Daya
   (PIHPS hanya memuat 34 provinsi, GeoJSON 38). Data "Papua" dan "Papua Barat" di PIHPS kemungkinan masih mengikuti
   pembagian wilayah lama (dugaan, belum dicek ke dokumentasi BI), sehingga tidak persis sama dengan batas pada peta.
4. **`KODE_PROV` di GeoJSON tidak unik** untuk Papua (91, 92). Gunakan `geo_id` (mis. `91-A`) sebagai kunci join.
5. **Baca `geo_id` dan `kode_prov` sebagai teks:**
   ```python
   import pandas as pd
   df = pd.read_csv("data/processed/mart_harga_pangan.csv",
                    dtype={"geo_id": str, "kode_prov": str}, parse_dates=["tanggal"])
   ```
6. **Normalisasi memakai seluruh periode data.** Untuk model prediksi, hitung ulang hanya dari data latih agar
   tidak terjadi kebocoran data dari masa depan. Bagi data latih/uji berdasarkan **waktu**, bukan acak.
7. **Komoditas berupa kategori agregat** (mis. Beras = gabungan semua kualitas beras), bukan per jenis.
8. Provinsi yang sering tidak melapor (lihat "Asal data kosong") sebaiknya dibaca lebih hati-hati.
9. **Hari libur dan cuti bersama.** Jika tanggal data terakhir jatuh di hari libur atau cuti bersama, sebagian besar
   provinsi tidak melapor sehingga harganya ditandai "tidak update". Untuk hasil yang representatif, jalankan pipeline
   ketika hari kerja terakhir adalah hari kerja biasa.

## Tahap lanjutan

### Feature engineering 
Membangun schema `features` dari `clean.*` (`python etl/feature_engineering.py`). Deret dibatasi hari kerja. Fitur:
perubahan harga 1, 5, 10, dan 20 hari kerja; rata-rata bergerak dan volatilitas 20 hari; indeks harga relatif terhadap
nasional; dan jarak ke hari besar. Data ditandai bila harganya beku (sama ≥ 20 hari kerja), diimputasi, atau dicurigai
salah catat (naik > 40% lalu kembali dalam 3 hari). Data latih = sampai 31 Desember 2025.

### Pemodelan 
Lima modul menulis schema `modelling` (`python etl/run_modelling.py` untuk semuanya, atau satu per satu):

| Modul | Isi |
|---|---|
| `modelling_01_forecasting` | prakiraan harga dengan 6 model (Naive, Seasonal Naive, SES, Damped Trend, Dynamic Regression, Ensemble), rentang 80%, dan uji mundur |
| `modelling_02_ranking` | peringkat wilayah dan komoditas (termahal, termurah, naik, turun, bergejolak) |
| `modelling_03_clustering` | klaster provinsi dengan K-Means (utama) dan Agglomerative Hierarchical Clustering (pembanding, dendrogram) |
| `modelling_04_outlier_iqr` | deteksi lonjakan harga (batas Q3 + 1,5 × IQR) dan efek hari besar |
| `modelling_05_alert_status` | status peringatan: **Waspada** bila ada lonjakan, **Siaga** bila prakiraan melewati batas selama ≥ 3 hari kerja berturut-turut, selain itu **Normal** |

Modul 05 membaca hasil modul 01 dan 04 dari data yang sama, jadi jalankan kelima modul bersama lewat `run_modelling.py`
setiap kali data diperbarui.

### Load
`python etl/load_serving.py` menulis tabel siap pakai ke schema `serving` dan mengekspornya sebagai paket CSV di
`data/serving/`. Tabel dibangun di schema sementara lalu ditukar dalam satu transaksi, jadi aplikasi tidak pernah membaca
data setengah jadi.

### Quality check
`python etl/quality_check.py` memeriksa data serving di tujuh dimensi (lihat bagian "Kualitas data"). Pemeriksaan kritis
yang gagal membuat run Airflow gagal. Hasilnya tersimpan di tabel `quality.quality_check_hasil` (PostgreSQL) dan `data/serving/kualitas_data.csv`, lalu tampil di halaman Dapur Data.

### Dashboard Streamlit
Dashboard PanganNusa (folder `app/`) membaca schema `serving` di PostgreSQL (`PANGAN_SOURCE=db`) atau paket `data/serving/`.
Enam halaman: **Beranda** (ringkasan nasional dan peringatan aktif), **Jelajah Komoditas** (tren dan perbandingan komoditas),
**Prediksi Harga** (6 model dan uji mundur), **Peta & Wilayah** (peta harga, peringkat provinsi, klaster K-Means dan AHC,
dendrogram), **Pantau Lonjakan** (status peringatan, episode, efek hari besar), dan **Dapur Data** (status pipeline dan
kualitas data). Cara menjalankan: lihat langkah 8.

## Jika ada masalah

| Gejala | Penyebab dan solusi |
|---|---|
| Windows: `source : The term 'source' is not recognized` | `source` hanya ada di Mac/Linux. Di PowerShell, aktifkan dengan `.venv\Scripts\Activate.ps1` (langkah 3). |
| Windows: `running scripts is disabled on this system` | Jalankan `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`, lalu `.venv\Scripts\Activate.ps1` lagi. |
| Windows: `python` tidak dikenali | Ganti `python` dengan `py`, atau pasang Python dari python.org dan centang "Add python.exe to PATH". |
| `pip: no such option: -m` atau perintah aneh lainnya | Dua perintah tergabung dalam satu baris saat ditempel. Jalankan satu perintah per baris. |
| Mac: `python: command not found` sebelum venv aktif | Gunakan `python3`. Setelah `.venv` aktif, `python` sudah tersedia. |
| `No module named 'psycopg2'` (atau paket lain) | Library belum terpasang di environment yang aktif. Aktifkan `.venv`, lalu `pip install -r requirements.txt`. |
| `address already in use` saat `docker compose up -d db` | Port 5432 dipakai PostgreSQL lain. Ubah `POSTGRES_PORT=55432` **di file `.env`** (bukan diketik di terminal), lalu `docker compose down` dan `docker compose up -d db`. Script Python membaca port dari `.env` otomatis. |
| `password authentication failed` | Python terhubung ke PostgreSQL lain (port bentrok) atau password di `.env` berbeda dari saat database dibuat. Cek `POSTGRES_PORT` dan `POSTGRES_PASSWORD`. |
| `relation "..." does not exist` | Tahap sebelumnya belum dijalankan. Ulangi dari langkah 5 sesuai urutan. |
| `pyarrow requires NumPy 2.0 or newer` | Bentrok versi paket di Anaconda. Pakai virtual environment bersih (langkah 3) atau `python -m pip install "pyarrow<19"`. |
| Dashboard masih menampilkan tanggal lama | Pipeline belum dijalankan penuh sampai `load_serving.py`, atau cache harga tahun berjalan belum dihapus sebelum scraping ulang (langkah 4). Setelah selesai, refresh browser. |
| `read-only file system` saat build image Docker | Masalah penyimpanan Docker Desktop (biasanya disk penuh). Kosongkan disk, Quit Docker Desktop, jalankan `wsl --shutdown` (Windows), buka lagi Docker. Sementara itu, jalankan ETL dengan Python lokal (langkah 3–7). |
| Halaman Dapur Data error `relation "serving.kualitas_data" does not exist` (mode database) | Hasil quality check disimpan di schema `quality`, bukan `serving`. Pakai versi `app/core.py` yang fungsi `kualitas()`-nya membaca `quality.quality_check_hasil`, atau sementara jalankan Streamlit dalam mode CSV. |
| Peta hampir seluruhnya abu-abu ("tidak update") | Tanggal data terakhir jatuh di hari libur atau cuti bersama (lihat catatan nomor 9). |
| `quality_check.py` berhenti dengan GAGAL | Lihat detailnya di halaman Dapur Data atau `data/serving/kualitas_data.csv`. Jangan commit `data/serving/` sebelum penyebabnya diperbaiki. |

## Lisensi & atribusi

Data harga: Bank Indonesia (PIHPS Nasional). Kalender: IndonesiaKalender.com.
Peta: denyherianto, CC BY 4.0. Kode pada repo ini untuk keperluan tugas Big Data.
