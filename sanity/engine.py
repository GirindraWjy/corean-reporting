"""Logika status OK / NOK / N/A (murni, tanpa akses database)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Union

Period = Union[date, int]

OK, NOK, NA, ERROR = "OK", "NOK", "N/A", "ERROR"
NO_DATE_KET = ("gada tanggalnya", "gaada tanggalnya")
MAX_EVIDENCE_ITEMS = 8


@dataclass(frozen=True)
class TableRow:
    idx: int
    db_target: str
    db_source: str | None
    source: str
    target: str
    category: str | None
    column: str | None
    date_type: str | None
    keterangan: str | None
    pic: str | None
    sheet: str

    @property
    def ket(self) -> str:
        return (self.keterangan or "").lower()

    @property
    def cat(self) -> str:
        return (self.category or "").strip().lower()

    @property
    def is_weekly(self) -> bool:
        return self.cat == "weekly" or (self.column or "").strip().lower() == "week"

    @property
    def asset_no_date(self) -> bool:
        return self.cat == "asset" and any(k in self.ket for k in NO_DATE_KET)

    @property
    def source_is_file(self) -> bool:
        if self.db_source:
            return False
        s = (self.source or "").strip()
        return s.startswith("/") or "." not in s or s.lower().endswith((".csv", ".xlsx", ".txt"))

    @property
    def source_missing_flag(self) -> bool:
        return "source ga ketemu" in self.ket or (not self.db_source and not self.source_is_file)

    @property
    def target_missing_flag(self) -> bool:
        return "target ga ketemu" in self.ket

    def column_for(self, side: str) -> str | None:
        """Kolom tanggal; mendukung format 'source: x; target: y'."""
        col = (self.column or "").strip()
        if ";" in col or "source:" in col.lower():
            import re

            m = re.search(rf"{side}\s*:\s*([A-Za-z0-9_]+)", col, re.I)
            return m.group(1) if m else None
        return col or None


@dataclass
class SideResult:
    state: str  # ok | missing | error
    counts: dict = field(default_factory=dict)
    message: str = ""


@dataclass
class Outcome:
    source_status: str
    target_status: str
    evidence: str
    periods: list = field(default_factory=list)
    src_counts: dict | None = None  # None = sisi tidak punya data (file / tidak ada / error)
    tgt_counts: dict | None = None
    remark: str = ""


def make_periods(start: date, end: date, weekly: bool) -> list[Period]:
    days = [start + timedelta(n) for n in range((end - start).days + 1)]
    if not weekly:
        return days
    out: list[int] = []
    for d in days:
        iso = d.isocalendar()
        key = iso[0] * 100 + iso[1]
        if key not in out:
            out.append(key)
    return out


def last_full_weeks(today: date, count: int) -> list[int]:
    """`count` minggu ISO (yyyyww) sebelum minggu berjalan, urut dari yang terlama."""
    monday = today - timedelta(days=today.weekday())
    return make_periods(monday - timedelta(weeks=count), monday - timedelta(days=1), True)


def label(p: Period) -> str:
    return p.isoformat() if isinstance(p, date) else f"W{p}"


def _fmt(items: list[str]) -> str:
    shown = items[:MAX_EVIDENCE_ITEMS]
    extra = len(items) - len(shown)
    return "; ".join(shown) + (f"; (+{extra} lainnya)" if extra > 0 else "")


def _single(res: SideResult, periods: list[Period], name: str) -> tuple[str, str]:
    zeros = [label(p) for p in periods if res.counts.get(p, 0) == 0]
    if zeros:
        return NOK, f"{name}: data 0 pada {_fmt(zeros)}"
    return OK, f"{name}: update, {len(periods)} periode terisi (total={sum(res.counts.get(p, 0) for p in periods)})"


def _dates(items: list[Period]) -> str:
    """Ringkas daftar tanggal: berurutan jadi rentang, maksimal 3 kelompok."""
    if not items:
        return ""
    if not isinstance(items[0], date):  # weekly yyyyww
        names = [f"W{p % 100:02d}/{p // 100}" for p in items]
        return ", ".join(names[:3]) + (f" (+{len(names) - 3} minggu)" if len(names) > 3 else "")
    groups = [[items[0], items[0]]]
    for d in items[1:]:
        if (d - groups[-1][1]).days == 1:
            groups[-1][1] = d
        else:
            groups.append([d, d])
    fmt = lambda d: d.strftime("%d/%m/%Y")  # noqa: E731
    text = ", ".join(fmt(a) if a == b else f"{fmt(a)}-{fmt(b)}" for a, b in groups[:3])
    rest = sum((b - a).days + 1 for a, b in groups[3:])
    return text + (f" (+{rest} hari)" if rest else "")


def _error_remark(msg: str) -> str:
    low = msg.lower()
    if "kolom" in low:
        return "kolom tanggal tidak ada"
    if "privilege" in low or "permission" in low:
        return "akses ditolak"
    if "koneksi" in low:
        return "koneksi gagal"
    if "tidak dicek" in low:
        return "kolom tanggal belum diisi"
    return "query error"


def make_remark(periods, src_counts, tgt_counts, src_status, tgt_status, errors) -> str:
    """Keterangan sesingkat mungkin untuk kolom Remark."""
    parts = []
    if src_status == NA:
        parts.append("source tidak ditemukan")
    if tgt_status == NA:
        parts.append("target tidak ditemukan")
    parts += [f"{side}: {_error_remark(msg)}" for side, msg in errors]
    if src_counts is not None and tgt_counts is not None:
        pairs = [(p, src_counts.get(p, 0), tgt_counts.get(p, 0)) for p in periods]
        for text, days in (
            ("missing data", [p for p, s, t in pairs if s == 0 and t == 0]),
            ("missing data source", [p for p, s, t in pairs if s == 0 and t > 0]),
            ("missing data target", [p for p, s, t in pairs if t == 0 and s > 0]),
            ("beda data", [p for p, s, t in pairs if s > 0 and t > 0 and s != t]),
        ):
            if days:
                parts.append(f"{text} {_dates(days)}")
    else:
        counts = tgt_counts if tgt_counts is not None else src_counts
        if counts is not None:
            days = [p for p in periods if counts.get(p, 0) == 0]
            if days:
                parts.append(f"missing data {_dates(days)}")
    return "; ".join(parts) or "data sesuai"


def evaluate(row: TableRow, periods: list[Period], src: SideResult | None, tgt: SideResult | None) -> Outcome:
    if row.asset_no_date:
        return Outcome(OK, OK, "N/A", remark="-")

    notes: list[str] = []

    # ---- sisi source
    src_state = "file" if row.source_is_file else ("missing" if row.source_missing_flag else None)
    if src_state is None:
        src_state = src.state if src is not None else "error"
    src_msg = src.message if src is not None and src.message else "tidak dicek"
    # ---- sisi target
    tgt_state = "missing" if row.target_missing_flag else (tgt.state if tgt else "error")

    s_status = t_status = None
    if src_state == "error":
        s_status = ERROR
        notes.append(f"Source: {src_msg}")
    if tgt_state == "error":
        t_status = ERROR
        notes.append(f"Target: {tgt.message if tgt else 'tidak dicek'}")

    # file: source tidak dicek, selalu OK
    if src_state == "file":
        s_status = OK
        notes.append("Source berupa file (tidak dicek)")
    if src_state == "missing":
        s_status = NA
        notes.append("Source tidak ada")
    if tgt_state == "missing":
        t_status = NA
        notes.append("Target tidak ada")

    src_ok_data = src_state == "ok"
    tgt_ok_data = tgt_state == "ok"

    if src_ok_data and tgt_ok_data:
        diffs, src_bad, tgt_bad = [], False, False
        for p in periods:
            s, t = src.counts.get(p, 0), tgt.counts.get(p, 0)
            if s == t and s > 0:
                continue
            if s == 0 and t == 0:  # target ikut kosong karena source kosong
                src_bad = True
                diffs.append(f"{label(p)} src=0 tgt=0")
            elif s == 0:
                src_bad = True
                diffs.append(f"{label(p)} src=0 tgt={t}")
            elif t == 0:
                tgt_bad = True
                diffs.append(f"{label(p)} src={s} tgt=0")
            else:  # dua sisi ada data tapi beda: target harus mengikuti source
                tgt_bad = True
                diffs.append(f"{label(p)} src={s} tgt={t}")
        s_status = NOK if src_bad else OK
        t_status = NOK if tgt_bad else OK
        if diffs:
            notes.append(_fmt(diffs))
        else:
            notes.append(
                f"Sama di {len(periods)} periode (src={sum(src.counts.get(p, 0) for p in periods)}, "
                f"tgt={sum(tgt.counts.get(p, 0) for p in periods)})"
            )
    else:
        if src_ok_data:
            s_status, msg = _single(src, periods, "Source")
            notes.append(msg)
        if tgt_ok_data:
            t_status, msg = _single(tgt, periods, "Target")
            notes.append(msg)

    s_status, t_status = s_status or NA, t_status or NA
    src_counts = dict(src.counts) if src_ok_data else None
    tgt_counts = dict(tgt.counts) if tgt_ok_data else None
    errors = []
    if s_status == ERROR:
        errors.append(("source", src_msg))
    if t_status == ERROR:
        errors.append(("target", tgt.message if tgt and tgt.message else "tidak dicek"))
    remark = make_remark(periods, src_counts, tgt_counts, s_status, t_status, errors)
    return Outcome(s_status, t_status, " | ".join(notes), list(periods), src_counts, tgt_counts, remark)
