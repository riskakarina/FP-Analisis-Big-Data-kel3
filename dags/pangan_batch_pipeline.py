"""DAG Airflow: ETL batch harga pangan (jadwal hari kerja 15:00 WIB).

Alur:  hapus_cache_tahun_berjalan -> extract_harga ─┐
                                     extract_kalender ─┼-> load_raw -> transform -> quality_gate
                                     extract_geo ──────┘

Tiap run = satu batch: data PIHPS tahun berjalan ditarik ulang, raw storage (PostgreSQL schema `raw`)
di-refresh penuh, lalu transform membangun ulang schema `clean`. Aman dijalankan berulang (idempotent).
"""
from __future__ import annotations

import os
from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = os.environ.get("PANGAN_PROJECT_DIR", "/opt/airflow/project")
PY = os.environ.get("PANGAN_PYTHON", "python")
TZ = pendulum.timezone("Asia/Jakarta")


def run(task_id: str, command: str, **kwargs) -> BashOperator:
    return BashOperator(task_id=task_id, bash_command=f"cd {PROJECT} && {command}", **kwargs)


with DAG(
    dag_id="pangan_batch_pipeline",
    description="ETL batch harga pangan PIHPS: extract -> raw storage -> transform -> quality gate",
    start_date=pendulum.datetime(2026, 12, 1, tz=TZ),
    # PIHPS memperbarui data sekali sehari ±13:00 WIB dan hanya mencatat hari kerja (Sen-Jum),
    # jadi dijalankan 15:00 WIB (jeda 2 jam) pada hari kerja saja.
    schedule="0 15 * * 1-5",
    catchup=False,                  # tidak mengejar run yang terlewat; data diambil lengkap tiap run
    max_active_runs=1,
    default_args={"owner": "inessa", "retries": 2, "retry_delay": timedelta(minutes=10)},
    tags=["big-data", "harga-pangan", "batch"],
) as dag:

    # Scraper melewati chunk yang sudah di-cache, jadi cache tahun berjalan dihapus agar data terbaru ikut.
    hapus_cache = run(
        "hapus_cache_tahun_berjalan",
        'rm -f data/raw/harga/cache/*_$(date +%Y)0101.csv && echo "cache tahun berjalan dihapus"',
    )
    extract_harga = run(
        "extract_harga", f"{PY} etl/extract_harga.py", execution_timeout=timedelta(hours=1)
    )
    extract_kalender = run("extract_kalender", f"{PY} etl/extract_kalender.py")
    extract_geo = run("extract_geo", f"{PY} etl/extract_geo.py")
    load_raw = run("load_raw", f"{PY} etl/load_raw.py")
    transform = run("transform", f"{PY} etl/transform.py", execution_timeout=timedelta(minutes=30))
    quality_gate = run("quality_gate", f"{PY} etl/quality_gate.py", retries=0)

    hapus_cache >> extract_harga
    [extract_harga, extract_kalender, extract_geo] >> load_raw >> transform >> quality_gate
