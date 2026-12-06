# Airflow + virtualenv terpisah untuk kode ETL (menghindari bentrok versi pandas/SQLAlchemy dengan Airflow)
FROM apache/airflow:3.1.8-python3.12
USER root
RUN mkdir -p /opt/airflow/db && chown airflow /opt/airflow/db
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/etl-venv \
    && /opt/etl-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && chown -R airflow /opt/etl-venv
USER airflow
