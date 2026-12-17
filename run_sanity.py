"""Pemakaian:
  py run_sanity.py                      # jalankan bot Telegram; user mengetik /sanity DDMMYYYY
  py run_sanity.py --start 01012026 [--end 07012026] [--sheet UC3]   # tanpa Telegram (uji lokal)
Tanggal format DDMMYYYY."""
import argparse
import sys

from sanity.bot import TelegramBot, generate, parse_range
from sanity.log import setup_logging
from sanity.settings import load_settings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", help="DDMMYYYY; bila kosong, bot Telegram dijalankan")
    ap.add_argument("--end", help="DDMMYYYY (opsional)")
    ap.add_argument("--sheet", help="filter nama sheet (substring), untuk uji coba")
    ap.add_argument("--env", default=None)
    a = ap.parse_args()
    print("Log:", setup_logging())
    settings = load_settings(a.env) if a.env else load_settings()
    if not a.start:
        TelegramBot(settings).run_forever()
        return 0
    start, end = parse_range(f"{a.start}-{a.end or a.start}")
    path, tally = generate(start, end, settings, None, sheet_filter=a.sheet)
    print(f"\n{path}\n{tally}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
