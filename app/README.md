# Dashboard Streamlit · PanganNusa

Membaca **paket serving** (`data/serving/`, hasil `etl/load_serving.py`), satu-satunya sumber data aplikasi.

```bash
pip install -r requirements.txt
streamlit run app/main.py                     # baca CSV di data/serving/ (cocok untuk Streamlit Cloud)
PANGAN_SOURCE=db streamlit run app/main.py    # baca PostgreSQL schema serving (koneksi dari .env)
```

Yang dibutuhkan di `data/serving/`: seluruh CSV tabel serving, `peta_provinsi.geojson`, dan `load_manifest.json`.
Setelah pipeline Airflow selesai, paket ini diperbarui otomatis; cukup commit folder `data/serving/` lalu deploy.

| File | Isi |
|---|---|
| `main.py` | Navigasi atas 7 halaman |
| `core.py` | Pembaca tabel serving + helper (prakiraan, akurasi, klaster, peringatan) |
| `views.py` | Isi tiap halaman |
| `ui.py` | CSS, format Rupiah, grafik Plotly (peta tanpa CDN, tetap tampil offline) |

Tabel yang dipakai per halaman: Beranda (`wilayah_terkini`, `komoditas_terkini`, `peta_provinsi`), Komoditas (`harga_harian`),
Prediksi (`prakiraan`, `akurasi_model`, `katalog_model`, `backtest`), Peta & Wilayah (`wilayah_terkini`, `klaster_provinsi`, `klaster_evaluasi`, `klaster_dendrogram`, `klaster_ringkasan`), Lonjakan (`status_peringatan`,
`lonjakan_episode`, `efek_hari_besar`), Dapur Data (`kualitas_data`, `info_pembaruan`, `load_manifest.json`).
