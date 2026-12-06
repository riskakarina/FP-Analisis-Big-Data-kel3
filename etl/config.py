"""Konfigurasi terpusat untuk pipeline ETL batch harga pangan."""
import os
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# --- folder data ---
RAW_DIR = ROOT / "data" / "raw"
HARGA_DIR = RAW_DIR / "harga"
HARGA_CACHE = HARGA_DIR / "cache"
HARGA_CSV = HARGA_DIR / "pihps_5komoditas_raw.csv"
KALENDER_DIR = RAW_DIR / "kalender"
GEO_DIR = RAW_DIR / "geo"
GEO_FILE = GEO_DIR / "indonesia-38-provinces.geojson"
PROCESSED_DIR = ROOT / "data" / "processed"

# --- koneksi PostgreSQL (dibaca dari .env / environment; lihat .env.example) ---
def _load_dotenv(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()
PG = {
    "host": os.environ.get("POSTGRES_HOST", "localhost"),
    "port": os.environ.get("POSTGRES_PORT", "5432"),
    "user": os.environ.get("POSTGRES_USER", "pangan"),
    "password": os.environ.get("POSTGRES_PASSWORD", "pangan_pw"),
    "db": os.environ.get("POSTGRES_DB", "pangan"),
}

# --- parameter extract ---
START_DATE = "2023-01-01"
END_DATE = min(date.today(), date(2026, 12, 31)).isoformat()
YEARS = range(2023, 2027)

# Nama kategori (agregat) di PIHPS yang mau diambil. ID cat_N dicari otomatis dari nama.
KOMODITAS_TARGET = ["Beras", "Cabai Merah", "Bawang Putih", "Telur Ayam", "Bawang Merah"]

GEO_URL = (
    "https://raw.githubusercontent.com/denyherianto/"
    "indonesia-geojson-topojson-maps-with-38-provinces/main/GeoJSON/indonesia-38-provinces.geojson"
)
KALENDER_URL = "https://indonesiakalender.com/downloads/indonesia-holidays-{year}.csv"

# --- parameter transform ---
FFILL_LIMIT_HARI = 7  # isi harga kosong dgn harga terakhir, maksimal selama N hari berturut-turut
