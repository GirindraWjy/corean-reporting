"""Menjalankan seluruh pengecekan: baca daftar tabel, query paralel per koneksi, evaluasi."""
from __future__ import annotations

import threading
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Callable

import openpyxl

from .backends import ClickHouseBackend, PostgresBackend, conn_kind
from .engine import Outcome, SideResult, TableRow, evaluate, last_full_weeks, make_periods
from .log import log
from .settings import (BATCH_SIZE, WEEKLY_LOOKBACK, MAX_THREADS_PER_QUERY, PAUSE_BETWEEN_BATCHES, RATE_LIMIT_PER_MIN,
                       TARGET_ALIAS, TLS_NO_VERIFY, Settings)


def load_rows(path: Path | str, sheet_filter: str | None = None) -> list[TableRow]:
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True)["tabel"]
    rows = []
    for n, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not (r[2] or r[3]):
            continue
        clean = lambda v: str(v).strip() if v is not None and str(v).strip() else None  # noqa: E731
        sheet = clean(r[9])
        if not sheet or (sheet_filter and sheet_filter.lower() not in sheet.lower()):
            continue
        rows.append(TableRow(n, clean(r[0]) or "", clean(r[1]), clean(r[2]) or "", clean(r[3]) or "",
                             clean(r[4]), clean(r[5]), clean(r[6]), clean(r[7]), clean(r[8]), sheet))
    return rows


def target_ref(row: TableRow) -> str:
    t = row.target.split(".")
    return f"{t[0]}.{t[1]}" if len(t) == 2 else f"{row.db_target}.{row.target}"


def target_alias(row: TableRow) -> str:
    return TARGET_ALIAS["PH2" if row.sheet.upper().startswith("PH2") else "PH1"]


class _Task:
    def __init__(self, alias, ref, column, weekly):
        self.key = (alias, ref, column, weekly)
        self.alias, self.ref, self.column, self.weekly = alias, ref, column, weekly


def _plan(rows: list[TableRow]):
    """Kembalikan {row.idx: (src_task|None, tgt_task|None)}."""
    plan = {}
    for r in rows:
        src = tgt = None
        if not r.asset_no_date:
            if r.column_for("target") and not r.target_missing_flag:
                tgt = _Task(target_alias(r), target_ref(r), r.column_for("target"), r.is_weekly)
            if r.db_source and not r.source_missing_flag and r.column_for("source"):
                src = _Task(r.db_source, r.source, r.column_for("source"), r.is_weekly)
        plan[r.idx] = (src, tgt)
    return plan


def run_checks(rows: list[TableRow], start: date, end: date, settings: Settings,
               progress: Callable[[int, int], None] | None = None) -> dict[int, Outcome]:
    plan = _plan(rows)
    by_alias: dict[str, "OrderedDict[tuple, _Task]"] = defaultdict(OrderedDict)
    for s, t in plan.values():
        for task in (s, t):
            if task:
                by_alias[task.alias].setdefault(task.key, task)
    total = sum(len(v) for v in by_alias.values())
    done = [0]
    lock = threading.Lock()
    results: dict[tuple, SideResult] = {}
    periods_for = {False: make_periods(start, end, False), True: last_full_weeks(date.today(), WEEKLY_LOOKBACK)}
    log.info("Periode harian %s s/d %s | weekly W%s s/d W%s", start, end, periods_for[True][0], periods_for[True][-1])

    def worker(alias: str, tasks):
        backend = None
        err = None
        try:
            cfg = settings.conn[alias]
            log.info("[%s] menghubungkan (%d tabel)", alias, len(tasks))
            if conn_kind(cfg) == "pg":
                backend = PostgresBackend(alias, cfg)
            else:
                backend = ClickHouseBackend(
                    alias, cfg, RATE_LIMIT_PER_MIN.get(alias), verify=alias not in TLS_NO_VERIFY,
                    batch_size=BATCH_SIZE.get(alias, BATCH_SIZE["default"]),
                    pause=0.0 if alias in RATE_LIMIT_PER_MIN else PAUSE_BETWEEN_BATCHES,
                    max_threads=MAX_THREADS_PER_QUERY)
        except Exception as exc:  # noqa: BLE001
            err = SideResult("error", message=f"koneksi {alias} gagal: {type(exc).__name__}")
            log.info("[%s] %s", alias, err.message)

        def on_done(n):
            with lock:
                done[0] += n
                if progress:
                    progress(done[0], total)

        for weekly in (False, True):
            group = [t for t in tasks.values() if t.weekly == weekly]
            if not group:
                continue
            if err:
                res = {t.key: err for t in group}
                on_done(len(group))
            else:
                res = backend.counts_many(group, weekly, periods_for[weekly], on_done)
            with lock:
                results.update(res)
        if backend:
            backend.close()
        log.info("[%s] selesai", alias)

    if by_alias:
        with ThreadPoolExecutor(max_workers=len(by_alias)) as pool:
            for f in [pool.submit(worker, a, t) for a, t in by_alias.items()]:
                f.result()

    out = {}
    for r in rows:
        s_task, t_task = plan[r.idx]
        out[r.idx] = evaluate(r, periods_for[r.is_weekly], results.get(s_task.key) if s_task else None,
                              results.get(t_task.key) if t_task else None)
    return out
