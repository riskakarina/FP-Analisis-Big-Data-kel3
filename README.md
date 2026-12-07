# ETL Batch Harga Pangan Indonesia

Pipeline batch untuk mengumpulkan, menyimpan, dan membersihkan data harga pangan harian
Indonesia, lalu menggabungkannya dengan kalender hari libur dan peta provinsi.

**Alur:** Extract (Python) → Raw data storage (PostgreSQL di Docker) → Transform (cleaning, deduplikasi,
standardisasi, handling missing value, normalisasi, join) → *(tahap lanjutan oleh anggota tim lain, lihat bagian "Status & pembagian tugas")*

*Terakhir diperbarui: 6 Desember 2026*

| | |
|---|---|
| Komoditas | Beras, Cabai Merah, Bawang Putih, Telur Ayam, Bawang Merah (kategori agregat PIHPS) |
| Cakupan | Pasar tradisional, harian, 34 provinsi + agregat nasional |
| Periode | 2 Januari 2023 – 4 Desember 2026 |
| Data mentah | 179.375 baris (hanya hari kerja) |
| Data akhir | 250.775 baris × 28 kolom (`mart_harga_pangan`, termasuk akhir pekan) |

## Status & pembagian tugas

> Anggota tim: silakan perbarui tabel ini dan tambahkan bagian baru di bawahnya sesuai pekerjaan kalian.

| Tahap | Status | Penanggung jawab | Keluaran |
|---|---|---|---|
| Extract (PIHPS, kalender, peta) | Selesai | Inessa | `data/raw/` |
| Raw data storage (PostgreSQL) | Selesai | Inessa | schema `raw` |
| Transform | Selesai | Inessa | schema `clean`, `data/processed/` |
| Feature engineering | Belum | Kiranna Indy | *(mis. schema `features`)* |
| Pemodelan| Belum | Kiranna Indy | *prediksi, clustering, peringkat wilayah dan komoditas, peringatan dini* |
| Load | Belum | Kiranna Indy | *(isi: tujuan penyimpanan akhir)* |
| Quality check | Belum | Kiranna Indy | *(mis. `quality_report_fe.json`)* |
| Dashboard Streamlit | Belum | Riska Karina | *(mis. folder `app/`)* |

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
│   ├── quality_gate.py      # pemeriksaan kualitas otomatis (tugas terakhir DAG)
│   └── run_pipeline.py      # menjalankan semua tahap berurutan
├── data/
│   ├── raw/                 # hasil extract (CSV harga ikut di repo; cache/ tidak)
│   └── processed/           # hasil transform dalam CSV
└── requirements.txt
```

## Cara menjalankan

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
lalu `quality_gate` memeriksa hasilnya. Tiap run bersifat *full refresh* (idempotent), jadi aman diulang.

```
hapus_cache_tahun_berjalan -> extract_harga ─┐
                              extract_kalender ─┼-> load_raw -> transform -> quality_gate
                              extract_geo ──────┘
```

```bash
# (setelah docker compose up -d db dan file .env siap)
docker compose --profile airflow up -d --build airflow     # build pertama ±5-10 menit
# buka UI: http://localhost:8080  (port diatur AIRFLOW_PORT di .env)
```
- Di UI, pilih DAG `pangan_batch_pipeline`, lalu tombol **Trigger** untuk menjalankan sekarang (tanpa menunggu jam 15:00).
- Jadwal hanya berjalan selama Docker Desktop menyala dan laptop tidak tidur.
- Log tiap tugas bisa dibaca di UI. Hasil pemeriksaan kualitas terakhir: `data/processed/quality_gate_last_run.json`.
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
9. Streamlit Community Cloud tidak bisa menjangkau PostgreSQL lokal; untuk deploy online, baca dari CSV di `data/processed/`.

## Tahap lanjutan (diisi oleh anggota tim)

> Tambahkan penjelasan pekerjaan kalian di bawah ini: apa yang dikerjakan, file/tabel keluaran, dan cara menjalankannya.
> Jika bagiannya panjang, taruh di file terpisah (mis. `docs/feature_engineering.md`) lalu tautkan dari sini.

### Feature engineering (Kiranna Indy)
*(belum diisi)*

Ide awal: lag harga (1/7/14/30 hari), rolling mean/std, selisih harga provinsi terhadap nasional,
perubahan mingguan/bulanan, fitur musiman, dan jarak ke hari besar (`hari_ke_libur_berikutnya`).

### Load (Kiranna Indy)
*(belum diisi)*

### Quality check (Kiranna Indy)
*(belum diisi)*

### Dashboard Streamlit (Riska Karina)
*(belum diisi)*

Ide awal: ringkasan harga terbaru, tren per komoditas/provinsi, peta harga per provinsi (kunci `geo_id`),
efek hari besar, dan hasil prediksi.

## Kontributor

- **Inessa**: Extract, Raw data storage, Transform
- **Kiranna Indy**: Feature engineering, Load, Quality check
- **Riska Karina**: Dashboard Streamlit

## Lisensi & atribusi

Data harga: Bank Indonesia (PIHPS Nasional). Kalender: IndonesiaKalender.com.
Peta: denyherianto, CC BY 4.0. Kode pada repo ini untuk keperluan tugas Big Data.
