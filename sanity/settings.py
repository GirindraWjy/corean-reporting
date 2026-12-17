"""Baca konfigurasi dari .env (dictionary CONN + telegram_token)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV = ROOT / ".env"
DEFAULT_LIST = ROOT / "Daftar table ancore sanity .xlsx"
DEFAULT_TEMPLATE = ROOT / "Report Sanity - template.xlsx"
OUTPUT_DIR = ROOT / "output"

# Alias koneksi target per fase (nama sheet diawali "PH1"/"PH2").
TARGET_ALIAS = {"PH1": "ch_phase1", "PH2": "ch_phase2"}

# Batas request per menit untuk alias tertentu (proxy ndmsl: 10 request/menit).
RATE_LIMIT_PER_MIN = {"ndmsl": 9}

# Query digabung per batch (UNION ALL) agar jumlah request turun. Batas agar server tidak terbebani:
BATCH_SIZE = {"default": 5, "ndmsl": 8}   # jumlah tabel per request
PAUSE_BETWEEN_BATCHES = 1.0               # detik jeda antar request (alias tanpa rate limit)
MAX_THREADS_PER_QUERY = 2                 # setting ClickHouse max_threads per request

# Kategori weekly tidak mengikuti rentang perintah: dicek N minggu ISO penuh terakhir
# (minggu berjalan tidak dihitung), dihitung dari tanggal report dijalankan.
WEEKLY_LOOKBACK = 5

# Alias HTTPS ClickHouse yang sertifikatnya tidak diverifikasi (disetujui sebelumnya).
TLS_NO_VERIFY = {"ndmsl", "ndmsl_236", "ndmal_44", "kafka_inap"}


class Settings:
    def __init__(self, conn: dict, telegram_token: str | None, allowed_chats: set[int]):
        self.conn = conn
        self.telegram_token = telegram_token
        self.allowed_chats = allowed_chats


def load_settings(path: Path | str = DEFAULT_ENV) -> Settings:
    text = Path(path).read_text(encoding="utf-8")
    start = text.index("CONN")
    brace = text.index("{", start)
    end = re.search(r"^\}\s*$", text[brace:], re.M)
    if not end:
        raise ValueError("Penutup '}' untuk CONN tidak ditemukan di .env")
    conn = ast.literal_eval(text[brace : brace + end.end()].strip())
    tok = re.search(r"^\s*telegram_token\s*[:=]\s*[\"']?([^\"'\s]+)", text, re.M)
    allowed = re.search(r"^\s*telegram_allowed_chat_ids\s*[:=]\s*[\"']?([\d,\s-]+)", text, re.M)
    chats = {int(x) for x in re.findall(r"-?\d+", allowed.group(1))} if allowed else set()
    return Settings(conn, tok.group(1) if tok else None, chats)
