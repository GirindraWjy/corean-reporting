"""Bot Telegram: /sanity DDMMYYYY[-DDMMYYYY] -> kirim file 'Report Sanity_DDMMYYYY.xlsx'."""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

from .report import summarize, write_report
from .runner import load_rows, run_checks
from .settings import DEFAULT_LIST, DEFAULT_TEMPLATE, OUTPUT_DIR, Settings

API = "https://api.telegram.org"
MAX_DAYS = 366
USAGE = ("Format: /sanity DDMMYYYY\nContoh: /sanity 01012026\n"
         "Rentang juga boleh: /sanity 01012026-07012026")


def parse_range(text: str) -> tuple[date, date]:
    nums = re.findall(r"\d{8}", text)
    if not nums or len(nums) > 2 or not re.fullmatch(r"\s*\d{8}(\s*[-–]\s*\d{8})?\s*", text):
        raise ValueError(USAGE)
    nums = nums * 2 if len(nums) == 1 else nums
    last_err = None
    for fmt in ("%d%m%Y", "%m%d%Y"):  # DDMMYYYY dulu, cadangan MMDDYYYY (mis. 01302025)
        try:
            a, b = (datetime.strptime(n, fmt).date() for n in nums)
            break
        except ValueError as exc:
            last_err = exc
    else:
        raise ValueError(f"Tanggal tidak valid: {last_err}\n{USAGE}")
    if a > b:
        raise ValueError("Tanggal awal harus <= tanggal akhir")
    if (b - a).days + 1 > MAX_DAYS:
        raise ValueError(f"Rentang maksimal {MAX_DAYS} hari")
    return a, b


def generate(start: date, end: date, settings: Settings, progress=None,
             list_path=DEFAULT_LIST, sheet_filter=None, out_dir=OUTPUT_DIR) -> tuple[Path, dict]:
    rows = load_rows(list_path, sheet_filter)
    outcomes = run_checks(rows, start, end, settings, progress)
    tag = start.strftime("%d%m%Y") + ("" if start == end else "-" + end.strftime("%d%m%Y"))
    name = f"Report Sanity_{tag}.xlsx"
    path = write_report(rows, outcomes, DEFAULT_TEMPLATE, Path(out_dir) / name, start, end)
    return path, summarize(outcomes)


class TelegramBot:
    def __init__(self, settings: Settings):
        if not settings.telegram_token:
            raise ValueError("telegram_token tidak ada di .env")
        self.s = settings
        self.base = f"{API}/bot{settings.telegram_token}"
        self.busy = threading.Lock()

    # --- HTTP helpers (token tidak pernah dicetak)
    def _call(self, method: str, payload: dict, timeout: int = 70):
        req = urllib.request.Request(f"{self.base}/{method}", json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)

    def send(self, chat: int, text: str) -> int | None:
        try:
            return self._call("sendMessage", {"chat_id": chat, "text": text})["result"]["message_id"]
        except Exception:  # noqa: BLE001
            return None

    def edit(self, chat: int, msg: int | None, text: str):
        if msg:
            try:
                self._call("editMessageText", {"chat_id": chat, "message_id": msg, "text": text})
            except Exception:  # noqa: BLE001
                pass

    def send_file(self, chat: int, path: Path, caption: str):
        boundary = uuid.uuid4().hex
        body = b""
        for k, v in (("chat_id", str(chat)), ("caption", caption)):
            body += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{path.name}"\r\n'
                 "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n").encode()
        body += path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(f"{self.base}/sendDocument", body,
                                     {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        urllib.request.urlopen(req, timeout=120).read()

    # --- perintah
    def handle(self, chat: int, text: str):
        if self.s.allowed_chats and chat not in self.s.allowed_chats:
            self.send(chat, "Anda tidak punya akses ke bot ini.")
            return
        cmd, _, arg = text.strip().partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd in ("/start", "/help"):
            self.send(chat, "Bot Report Sanity CoreAN.\n" + USAGE)
        elif cmd == "/sanity":
            try:
                start, end = parse_range(arg)
            except ValueError as exc:
                self.send(chat, str(exc))
                return
            if not self.busy.acquire(blocking=False):
                self.send(chat, "Masih ada report yang berjalan, coba lagi setelah selesai.")
                return
            threading.Thread(target=self._job, args=(chat, start, end), daemon=True).start()

    def _job(self, chat: int, start: date, end: date):
        try:
            msg = self.send(chat, f"Mulai sanity {start} s/d {end}. Proses bisa belasan menit "
                                  "(ndmsl dibatasi 10 query/menit).")
            last = [0.0]

            def progress(done, total):
                if time.monotonic() - last[0] > 60:
                    last[0] = time.monotonic()
                    self.edit(chat, msg, f"Sanity {start} s/d {end}: {done}/{total} query selesai")

            path, tally = generate(start, end, self.s, progress)
            self.send_file(chat, path, f"Sanity {start} s/d {end} | " +
                           ", ".join(f"{k}={v}" for k, v in sorted(tally.items())))
        except Exception as exc:  # noqa: BLE001
            self.send(chat, f"Gagal membuat report: {type(exc).__name__}: {str(exc)[:300]}")
        finally:
            self.busy.release()

    def run_forever(self):
        offset = None
        print("Bot berjalan. Ctrl+C untuk berhenti.")
        while True:
            try:
                payload = {"timeout": 50, "allowed_updates": ["message"]}
                if offset:
                    payload["offset"] = offset
                for upd in self._call("getUpdates", payload, timeout=70)["result"]:
                    offset = upd["update_id"] + 1
                    m = upd.get("message") or {}
                    if m.get("text", "").startswith("/"):
                        self.handle(m["chat"]["id"], m["text"])
            except KeyboardInterrupt:
                return
            except Exception as exc:  # noqa: BLE001
                print("poll error:", type(exc).__name__)
                time.sleep(5)
