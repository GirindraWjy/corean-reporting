# CoreAN Sanity Report

Membandingkan jumlah data per tanggal (atau per minggu ISO `yyyyww` untuk kategori weekly)
antara source dan target untuk semua tabel di `Daftar table ancore sanity .xlsx`
(sheet `tabel`), lalu menulis hasilnya ke xlsx berdasarkan `Report Sanity - template.xlsx`
(1 sheet per nama sheet di daftar). Semua query hanya `SELECT`.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_sanity.py --start 01012026 --end 01072026 [--sheet UC3]
.\.venv\Scripts\python.exe run_sanity.py --bot          # bot Telegram: /sanity 01012026-01302026
```

Tanggal berformat MMDDYYYY (jika tidak valid dicoba DDMMYYYY). Output: `output/Report Sanity_DDMMYYYY.xlsx`
(DDMMYYYY = tanggal pembuatan). `.env` perlu `CONN = {...}` dan `telegram_token`;
opsional `telegram_allowed_chat_ids: "123,456"` untuk membatasi pengguna bot.

Aturan status ada di `sanity/engine.py` (diuji di `tests/test_engine.py`,
jalankan `python -m unittest tests.test_engine`). Proxy ndmsl dibatasi 10 query/menit
(`RATE_LIMIT_PER_MIN` di `sanity/settings.py`), jadi report penuh butuh belasan menit.

## Batch, log, dan beban server
- Query digabung per batch (`UNION ALL`, 5 tabel per request; ndmsl 8) dan dipecah otomatis bila ada tabel bermasalah.
  Batas ada di `sanity/settings.py`: `BATCH_SIZE`, `PAUSE_BETWEEN_BATCHES`, `MAX_THREADS_PER_QUERY`, `RATE_LIMIT_PER_MIN`.
  Query Postgres dibatasi `statement_timeout` 3 menit.
- Log tabel yang sedang dieksekusi: konsol dan `output/logs/sanity_*.log`.

## Kategori weekly
Tidak mengikuti rentang perintah: selalu 5 minggu ISO penuh terakhir sebelum minggu berjalan
(`WEEKLY_LOOKBACK` di `sanity/settings.py`).
