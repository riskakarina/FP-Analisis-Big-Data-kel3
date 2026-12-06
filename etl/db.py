"""Koneksi PostgreSQL (dipakai load_raw.py dan transform.py)."""
import sys
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

import config


def get_engine(retries=15, wait=2):
    url = URL.create(
        "postgresql+psycopg2",
        username=config.PG["user"], password=config.PG["password"],
        host=config.PG["host"], port=int(config.PG["port"]), database=config.PG["db"],
    )
    engine = create_engine(url, pool_pre_ping=True)
    for i in range(1, retries + 1):
        try:
            with engine.begin() as con:
                con.execute(text("CREATE SCHEMA IF NOT EXISTS raw"))
                con.execute(text("CREATE SCHEMA IF NOT EXISTS clean"))
            return engine
        except OperationalError as e:
            if i == retries:
                sys.exit(
                    f"\nTidak bisa terhubung ke PostgreSQL di {config.PG['host']}:{config.PG['port']}.\n"
                    "Pastikan Docker Desktop terbuka lalu jalankan:  docker compose up -d db\n"
                    f"Detail: {str(e).splitlines()[0]}"
                )
            print(f"  menunggu PostgreSQL... ({i}/{retries})")
            time.sleep(wait)
