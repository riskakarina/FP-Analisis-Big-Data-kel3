# ETL Batch Harga Pangan Indonesia

Pipeline batch untuk mengumpulkan, menyimpan, dan membersihkan data harga pangan harian
Indonesia, lalu menggabungkannya dengan kalender hari libur dan peta provinsi.

**Alur:** Extract (Python) → Raw data storage (PostgreSQL di Docker) → Transform (cleaning, deduplikasi,
standardisasi, handling missing value, normalisasi, join) → Feature engineering → Modelling → Load (serving layer) →
Quality check → Dashboard Streamlit *(lihat bagian "Status & pembagian tugas")*

*Terakhir diperbarui: 25 Desember 2026 (angka pada bagian ETL per 6 Desember 2026)*

| | |
|---|---|
| Komoditas | Beras, Cabai Merah, Bawang Putih, Telur Ayam, Bawang Merah (kategori agregat PIHPS) |
| Cakupan | Pasar tradisional, harian, 34 provinsi + agregat nasional |
| Periode | 2 Januari 2023 – 4 Desember 2026 |
| Data mentah | 179.375 baris (hanya hari kerja) |
| Data akhir | 250.775 baris × 28 kolom (`mart_harga_pangan`, termasuk akhir pekan) |

## Status & pembagian tugas

| Tahap | Status | Penanggung jawab | Keluaran |
|---|---|---|---|
| Extract (PIHPS, kalender, peta) | Selesai | Inessa | `data/raw/` |
| Raw data storage (PostgreSQL) | Selesai | Inessa | schema `raw` |
| Transform | Selesai | Inessa | schema `clean`, `data/processed/` |
| Feature engineering | Selesai | Kiranna Indy | schema `features` (`etl/feature_engineering.py`) |
| Pemodelan | Selesai | Kiranna Indy | schema `modelling` (`etl/modelling_01` s.d. `05`): prakiraan, peringkat, klaster, lonjakan, peringatan dini |
| Load | Selesai | Kiranna Indy | schema `serving` + paket CSV `data/serving/` (`etl/load_serving.py`) |
| Quality check | Selesai | Kiranna Indy | 63 pemeriksaan atas data serving (`etl/quality_check.py`, tabel `kualitas_data`) |
| Dashboard Streamlit | Selesai | Riska Karina | folder `app/` |

> Catatan penamaan: `etl/load_raw.py` memuat data mentah ke *raw storage* (bagian Inessa). "Load" pada tabel di atas
> adalah tahap lanjutan sesudah feature engineering, jadi keduanya berbeda.

## Sumber data

| Sumber | Isi | Tautan |
|---|---|---|
| PIHPS Nasional, Bank Indonesia | Harga pangan harian | https://www.bi.go.id/hargapangan/TabelHarga/PasarTradisionalKomoditas |
| IndonesiaKalender | Hari libur nasional & cuti bersama 2023–2026 | https://indonesiakalender.com/download |
| denyherianto (GitHub) | GeoJSON 38 provinsi (CC BY 4.0) | https://github.com/denyherianto/indonesia-geojson-topojson-maps-with-38-provinces |

## Struktur folder

```
(root repo)/
├── docker-compose.yml       # PostgreSQL (db) + container ETL (etl)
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
│   ├── feature_engineering.py        # FEATURES: clean.* -> features.*
│   ├── modelling_common.py           # utilitas bersama modul pemodelan
│   ├── modelling_01_forecasting.py   # prakiraan harga (6 model)
│   ├── modelling_02_ranking.py       # peringkat wilayah dan komoditas
│   ├── modelling_03_clustering.py    # klaster provinsi (K-Means dan AHC)
│   ├── modelling_04_outlier_iqr.py   # deteksi lonjakan (IQR)
│   ├── modelling_05_alert_status.py  # status peringatan Normal/Waspada/Siaga
│   ├── run_modelling.py     # menjalankan modelling 01-05 berurutan
│   ├── load_serving.py      # LOAD: schema serving + paket CSV data/serving/
│   ├── quality_check.py     # 63 pemeriksaan kualitas data serving
│   └── run_pipeline.py      # menjalankan tahap extract sampai transform berurutan
├── app/                     # dashboard Streamlit (main.py, core.py, views.py, ui.py)
├── .streamlit/config.toml   # tema dashboard
├── data/
│   ├── raw/                 # hasil extract (CSV harga ikut di repo; cache/ tidak)
│   ├── processed/           # hasil transform dalam CSV
│   └── serving/             # paket CSV siap pakai untuk dashboard (hasil load_serving.py)
└── requirements.txt
```

## Cara menjalankan (extract sampai transform)

Prasyarat: **Docker Desktop** (dalam keadaan terbuka) dan Python 3.10+.

```bash
# 1. Konfigurasi database (sekali saja)
cp .env.example .env

# 2. Nyalakan PostgreSQL
docker compose up -d db
docker compose ps                 # tunggu STATUS menjadi "healthy" (±10-20 detik)

# 3. Pasang library Python
pip install -r requirements.txt

# 4. Extract (CSV harga sudah ada di repo; scraping ulang hanya jika perlu: python etl/extract_harga.py)
python etl/extract_kalender.py
python etl/extract_geo.py

# 5. Load ke raw storage lalu transform
python etl/load_raw.py
python etl/transform.py          # ±2 menit
```

Alternatif: seluruh tahap load + transform di dalam container Docker:
```bash
docker compose run --rm etl python etl/run_pipeline.py --skip-harga
```

Perintah berguna:
- Buka database: `docker exec -it pangan_db psql -U pangan -d pangan` (contoh: `SELECT * FROM clean.fact_harga_harian LIMIT 5;`)
- Hentikan database: `docker compose down` (data tetap tersimpan). Hapus total termasuk data: `docker compose down -v`.
- **Port bentrok** (`address already in use`)? Ubah `POSTGRES_PORT` di `.env` ke port bebas (mis. `55432`), lalu `docker compose down` dan `docker compose up -d db`. Script Python membaca port dari `.env` otomatis.
- `python etl/extract_harga.py --dry-run` menampilkan pemetaan nama komoditas → ID PIHPS tanpa scraping.
- Scraping ulang memakan ±15 menit. Jika timeout, pakai `--chunk month`. Hasil per chunk di-cache di `data/raw/harga/cache/`.
- Untuk memperbarui data hingga tanggal terbaru, hapus cache file tahun berjalan (`*_20260101.csv`) lalu jalankan ulang `extract_harga.py`.
- `data/processed/mart_harga_pangan.csv` (±50 MB) **tidak ikut di repo**. Buat dengan `python etl/transform.py`.
- Untuk menjalankan modelling, serving, dan dashboard, lihat bagian **Menjalankan Dashboard Streamlit (Lokal)** di paling bawah.

### Membaca data dari Python
```python
import pandas as pd
from sqlalchemy import create_engine

# port & password sesuai .env
engine = create_engine("postgresql+psycopg2://pangan:pangan_pw@localhost:5432/pangan")
df = pd.read_sql("SELECT * FROM clean.mart_harga_pangan", engine, parse_dates=["tanggal"])
```
Tanpa Docker, bisa membaca CSV di `data/processed/` (lihat catatan nomor 5 di bawah).

## Penjadwalan otomatis (Airflow)

Pipeline tetap **batch**, tetapi dijalankan otomatis oleh Apache Airflow (DAG `pangan_batch_pipeline`):
pada **hari kerja pukul 15:00 WIB** (PIHPS memperbarui data sekali sehari sekitar 13:00 WIB) data PIHPS tahun berjalan ditarik ulang, raw storage di-refresh, transform dijalankan,
`quality_gate` memeriksa hasil transform, lalu feature engineering, modelling, load serving, dan `quality_check` dijalankan berurutan. Tiap run bersifat *full refresh* (idempotent), jadi aman diulang.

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
- Log tiap tugas bisa dibaca di UI. Hasil pemeriksaan kualitas terakhir: `data/processed/quality_gate_last_run.json`.
- `quality_check` membuat run **gagal** jika ada pemeriksaan kritis atas data serving yang tidak lolos (`retries=0`).
- `quality_gate` membuat run **gagal** jika ada duplikat, harga kosong/≤0, kolom kunci kosong, atau jumlah komoditas tidak sesuai.
- Hentikan: `docker compose --profile airflow down`.
- Mode UI tanpa login (`SIMPLE_AUTH_MANAGER_ALL_ADMINS`) hanya untuk penggunaan lokal; hapus baris itu di `docker-compose.yml` jika dibuka ke jaringan.
- Batas periode di `etl/config.py` (`END_DATE`, `YEARS`) masih sampai akhir 2026; perpanjang jika proyek berlanjut ke 2027.

## Raw data storage (PostgreSQL, schema `raw`)

| Tabel | Isi | Baris |
|---|---|---|
| `raw.raw_harga_pangan` | CSV PIHPS apa adanya (semua kolom teks) + `_source_file`, `_ingested_at` | 179.375 |
| `raw.raw_hari_besar` | Kalender libur 2023–2026 | 106 |
| `raw.raw_geo_provinsi` | Provinsi dan geometri (JSON) | 38 |

## Hasil transform (PostgreSQL, schema `clean`, dan CSV di `data/processed/`)

| Tabel | Isi | Baris |
|---|---|---|
| `clean.fact_harga_harian` | Harga per tanggal × komoditas × provinsi | 250.775 |
| `clean.dim_komoditas` | Komoditas, kategori, satuan | 5 |
| `clean.dim_provinsi` | Provinsi + `geo_id`, penanda ada/tidaknya data harga & geometri | 38 |
| `clean.dim_tanggal` | Kalender lengkap + hari libur + jarak ke libur | 1.433 |
| `clean.mart_harga_pangan` | Join semua tabel di atas (50.155 baris per komoditas) | 250.775 |
| `quality_report.json` | Ringkasan kualitas data (hanya file, di `data/processed/`) | – |

### Tahapan transform

| Tahap | Yang dilakukan |
|---|---|
| Cleaning | Rapikan teks, ubah tipe data, harga ≤ 0 dijadikan kosong |
| Deduplikasi | Kunci `tanggal + komoditas + provinsi` (hasil: 0 duplikat) |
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

Hasil pipeline per 6 Desember 2026 (angka bisa bergeser sedikit jika BI memperbarui data lama):

| Pemeriksaan | Hasil |
|---|---|
| Data asli dari BI | 177.740 baris (±70,9%) |
| Akhir pekan diisi harga Jumat | 71.400 baris (±28,5%) |
| Hari kerja kosong yang diimputasi | 1.635 baris (±0,65%) |
| Hari kerja kosong sebelum imputasi | 0,91% |
| Harga yang masih kosong setelah imputasi | 0 |
| Duplikat / harga tidak valid | 0 / 0 |

### Verifikasi terhadap sumber
- **Sampel awal:** Beras 2 Jan 2023, Aceh 11.400 dan Bali 11.900, sama dengan CSV hasil scraping awal.
- **Cek langsung ke situs PIHPS (Beras, 30 Nov – 4 Des 2026):** 20 angka (Semua Provinsi, Aceh, Sumatera Utara, Kepulauan Riau) cocok persis dengan tabel BI. Tanda `-` di situs BI muncul sebagai kosong (`NaN`) di data, jadi kosongnya berasal dari sumber.
- **Satuan:** halaman PIHPS menampilkan harga dalam Rupiah per kg (terverifikasi untuk Beras).
- Komoditas lain memakai mekanisme scraping yang sama, tetapi belum dibandingkan satu per satu ke situs BI.

### Asal data kosong
Pada pemeriksaan awal (1.640 hari kerja kosong), ±61% jatuh di hari libur nasional/cuti bersama. Sisanya
menumpuk di beberapa provinsi: Kepulauan Riau (105 baris), Sumatera Barat (85), Kalimantan Utara (75),
Kalimantan Barat (70), Maluku (60), Bengkulu (50), Kalimantan Selatan (30), dan Maluku Utara (30).
Angkanya kelipatan 5, artinya provinsi tersebut tidak melapor di hari yang sama untuk kelima komoditas.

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
6. **Normalisasi memakai seluruh periode 2023–2026.** Untuk model prediksi, hitung ulang hanya dari data latih agar
   tidak terjadi kebocoran data dari masa depan. Bagi data latih/uji berdasarkan **waktu**, bukan acak.
7. **Komoditas berupa kategori agregat** (mis. Beras = gabungan semua kualitas beras), bukan per jenis.
8. Provinsi dengan banyak data imputasi (daftar di atas) sebaiknya dibaca lebih hati-hati.
9. Streamlit Community Cloud tidak bisa menjangkau PostgreSQL lokal; untuk deploy online, dashboard membaca paket CSV di `data/serving/`.
   Data baru muncul di dashboard online setelah folder `data/serving/` di-commit dan di-push.

## Tahap lanjutan (diisi oleh anggota tim)

### Feature engineering (Kiranna Indy)
Membangun schema `features` dari `clean.*` (`python etl/feature_engineering.py`). Fitur: perubahan harga 1, 5, 10, dan 20 hari kerja;
rata-rata bergerak dan volatilitas 20 hari; indeks harga relatif terhadap nasional; dan jarak ke hari besar. Data ditandai bila
harganya beku (sama ≥ 20 hari kerja), diimputasi, atau dicurigai salah catat (naik > 40% lalu kembali dalam 3 hari).

### Pemodelan (Kiranna Indy)
Lima modul menulis schema `modelling` (`python etl/run_modelling.py` untuk semuanya, atau satu per satu):

| Modul | Isi |
|---|---|
| `modelling_01_forecasting` | prakiraan harga dengan 6 model (Naive, Seasonal Naive, SES, Damped Trend, Dynamic Regression, Ensemble), rentang 80%, dan uji mundur |
| `modelling_02_ranking` | peringkat wilayah dan komoditas (termahal, termurah, naik, turun) |
| `modelling_03_clustering` | klaster provinsi dengan K-Means dan Agglomerative Hierarchical Clustering (dendrogram) |
| `modelling_04_outlier_iqr` | deteksi lonjakan harga (batas Q3 + 1,5 × IQR) dan efek hari besar |
| `modelling_05_alert_status` | status peringatan: **Waspada** bila ada lonjakan, **Siaga** bila prakiraan melewati batas selama ≥ 3 hari kerja berturut-turut, selain itu **Normal** |

Urutan 03 → 04 → 05 harus dijaga, karena modul 05 membaca hasil modul sebelumnya.

### Load (Kiranna Indy)
`python etl/load_serving.py` menulis tabel siap pakai ke schema `serving` (23 tabel) dan mengekspornya sebagai paket CSV di `data/serving/`
(±38 MB). Tabel dibangun di schema sementara lalu ditukar dalam satu transaksi, jadi aplikasi tidak pernah membaca data setengah jadi.

### Quality check (Kiranna Indy)
`python etl/quality_check.py` menjalankan 63 pemeriksaan di tujuh dimensi (kelengkapan, validitas, kesegaran, konsistensi,
rekonsiliasi hulu, kewajaran, kontrak aplikasi). Status tiap pemeriksaan: OK, INFO, PERINGATAN, atau GAGAL. Pemeriksaan kritis yang
gagal membuat run Airflow gagal. Hasilnya tersimpan di tabel `serving.kualitas_data` dan tampil di halaman Dapur Data.

### Dashboard Streamlit (Riska Karina)
Dashboard PanganNusa (folder `app/`) membaca paket `data/serving/` atau, dengan `PANGAN_SOURCE=db`, schema `serving` di PostgreSQL.
Enam halaman: **Beranda** (ringkasan nasional dan peringatan aktif), **Jelajah Komoditas** (tren dan peringkat), **Prediksi Harga**
(6 model dan uji mundur), **Peta & Wilayah** (peta harga, klaster K-Means dan AHC, dendrogram), **Pantau Lonjakan** (status peringatan,
episode, efek hari besar), dan **Dapur Data** (status pipeline dan kualitas data). Cara menjalankan: lihat bagian paling bawah.

## Kontributor

- **Inessa**: Extract, Raw data storage, Transform
- **Kiranna Indy**: Feature engineering, Load, Quality check
- **Riska Karina**: Dashboard Streamlit

## Lisensi & atribusi

Data harga: Bank Indonesia (PIHPS Nasional). Kalender: IndonesiaKalender.com.
Peta: denyherianto, CC BY 4.0. Kode pada repo ini untuk keperluan tugas Big Data.

## Menjalankan Dashboard Streamlit (Lokal)

Prasyarat: Python 3.10+ (cek dengan `python3 --version`), Docker Desktop dalam keadaan terbuka, dan file `.env`
(salin dari `.env.example`). Nyalakan database lebih dulu dengan `docker compose up -d db`.

### 1. Clone repository dan buka folder project

Buka Terminal VS Code, lalu masuk ke folder project:

```bash
cd FP-Analisis-Big-Data-kel3
```

### 2. Buat virtual environment

Bagian ini cukup dilakukan satu kali:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install library

Cukup dilakukan saat pertama kali menyiapkan environment atau ketika ada perubahan `requirements.txt`.

```bash
pip install -r requirements.txt
```

### 4. Jalankan proses modelling dan pipeline

Jika data hasil proses sebelumnya sudah tersedia (schema `raw`, `clean`, `features`, serta hasil `modelling_01` dan `modelling_02`), jalankan:

```bash
python etl/modelling_03_clustering.py && python etl/modelling_04_outlier_iqr.py && python etl/modelling_05_alert_status.py
```

Kemudian jalankan:

```bash
python etl/load_serving.py
python etl/quality_check.py
```

Kalau schema di atas belum ada (database baru atau kosong), jalankan pipeline dari awal sesuai bagian
**Cara menjalankan** (extract sampai transform), lalu `python etl/feature_engineering.py` dan `python etl/run_modelling.py`.

### 5. Jalankan Streamlit

```bash
python -m streamlit run app/main.py
```

Dashboard siap dibuka. Streamlit akan memberikan alamat lokal, biasanya:

```
http://localhost:8501
```

Secara default dashboard membaca paket CSV di `data/serving/` (hasil `load_serving.py`). Untuk membaca langsung dari
PostgreSQL (schema `serving`), jalankan dengan satu baris, tanpa tanda titik koma:

```bash
PANGAN_SOURCE=db python -m streamlit run app/main.py
```

Jika mode database dipilih tetapi tabel `serving` belum terisi, dashboard menampilkan banner kuning dan sementara memakai CSV.

### Ringkasan perintah untuk dijalankan

Kalau environment dan library sudah disiapkan, urutan perintahnya:

```bash
cd FP-Analisis-Big-Data-kel3

source .venv/bin/activate

python etl/modelling_03_clustering.py && python etl/modelling_04_outlier_iqr.py && python etl/modelling_05_alert_status.py

python etl/load_serving.py

python etl/quality_check.py

python -m streamlit run app/main.py
```

### Jika ada masalah

| Gejala | Penyebab dan solusi |
|---|---|
| `No module named 'psycopg2'` (atau paket lain) | Library belum terpasang di environment yang aktif. Aktifkan `.venv`, lalu `pip install -r requirements.txt`. |
| `address already in use` saat `docker compose up -d db` | Port 5432 dipakai PostgreSQL lain. Ubah `POSTGRES_PORT=55432` **di file `.env`** (bukan diketik di terminal), lalu `docker compose up -d db`. |
| `password authentication failed` | Python terhubung ke PostgreSQL lain (port bentrok) atau password di `.env` berbeda dari saat database dibuat. Cek `POSTGRES_PORT` dan `POSTGRES_PASSWORD`. |
| `relation "serving..." does not exist` atau `tidak bisa dibaca` | Database belum berisi tahap sebelumnya. Jalankan pipeline sesuai urutan sampai `load_serving.py`. |
| `pyarrow requires NumPy 2.0 or newer` | Bentrok versi paket di Anaconda. Pakai virtual environment bersih (langkah 2) atau `python -m pip install "pyarrow<19"`. |
| Dashboard masih menampilkan tanggal lama | Pipeline belum dijalankan penuh sampai `load_serving.py`. BI memperbarui data ±13:00 WIB pada hari kerja; hapus cache `data/raw/harga/cache/*_20260101.csv` sebelum scraping ulang. Setelah selesai, refresh browser. |