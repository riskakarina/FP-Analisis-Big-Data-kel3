-- Dijalankan otomatis sekali saat volume database pertama kali dibuat.
CREATE SCHEMA IF NOT EXISTS raw;     -- data mentah apa adanya
CREATE SCHEMA IF NOT EXISTS clean;   -- hasil transform
