"""Tulis hasil ke xlsx berdasarkan 'Report Sanity - template.xlsx' (1 sheet per sheet daftar).

Kolom Evidence berisi grafik garis source vs target per tanggal (data grafik ada di sheet
'breakdown'); rincian teks ada di komentar sel Target Status."""
from __future__ import annotations

import math
from collections import OrderedDict
from copy import copy
from datetime import date
from pathlib import Path

import openpyxl
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.chart.text import RichText, Text
from openpyxl.chart.title import Title
from openpyxl.comments import Comment
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties, RegularTextRun
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.units import pixels_to_EMU

from .engine import Outcome, TableRow, label, last_full_weeks
from .settings import WEEKLY_LOOKBACK

FILL = {"OK": "C6EFCE", "NOK": "FFC7CE", "N/A": "D9D9D9", "ERROR": "FFEB9C"}
FIRST_ROW = 6          # baris data pertama pada template
CHART_ROW_HEIGHT = 135  # poin
EVIDENCE_WIDTH = 52     # lebar kolom H (karakter)
REMARK_WIDTH = 30       # lebar kolom J (Remark)
TABLE_FONT_SIZE = 8
CHART_TITLE_SIZE, CHART_TEXT_SIZE = 700, 600  # seperseratus poin (7pt, 6pt)
CHART_MARGIN_PX = 8     # jarak grafik dari garis sel
MAX_X_LABELS = 8        # jumlah label tanggal maksimum di sumbu X grafik
SOURCE_COLOR, TARGET_COLOR = "4F81BD", "C0504D"  # biru / merah seperti contoh


def _small(cell):
    f = cell.font
    cell.font = Font(name=f.name, sz=TABLE_FONT_SIZE, b=f.b, i=f.i, color=f.color)


def _chart_text(size: int) -> RichText:
    cp = CharacterProperties(sz=size)
    return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=cp), endParaRPr=cp)])


def _chart_title(text: str) -> Title:
    cp = CharacterProperties(sz=CHART_TITLE_SIZE, b=True)
    para = Paragraph(pPr=ParagraphProperties(defRPr=cp), r=[RegularTextRun(rPr=cp, t=text)])
    return Title(tx=Text(rich=RichText(p=[para])), overlay=False)


def _cell_anchor(line: int) -> OneCellAnchor:
    """Grafik di kolom H baris `line`, diberi margin di keempat sisi."""
    width_px = EVIDENCE_WIDTH * 7 + 5
    height_px = int(CHART_ROW_HEIGHT * 96 / 72)
    m = CHART_MARGIN_PX
    start = AnchorMarker(col=7, colOff=pixels_to_EMU(m), row=line - 1, rowOff=pixels_to_EMU(m))
    size = XDRPositiveSize2D(pixels_to_EMU(width_px - 2 * m), pixels_to_EMU(height_px - 2 * m))
    return OneCellAnchor(_from=start, ext=size)


def _add_chart(ws, bd, bd_row: int, row: TableRow, o: Outcome, line: int, title: str) -> int:
    """Tulis tabel (date, source, target) ke sheet breakdown dan pasang grafik. Return baris berikutnya."""
    bd.cell(bd_row, 1, f"{row.sheet} | {title}")
    head = bd_row + 1
    for col, text in ((2, "date"), (3, "source"), (4, "target")):
        bd.cell(head, col, text)
    for n, p in enumerate(o.periods, start=1):
        bd.cell(head + n, 2, label(p))
        if o.src_counts is not None:
            bd.cell(head + n, 3, o.src_counts.get(p, 0))
        if o.tgt_counts is not None:
            bd.cell(head + n, 4, o.tgt_counts.get(p, 0))
    last = head + len(o.periods)

    ch = LineChart()
    ch.title = _chart_title(title)
    ch.legend.position = "b"
    ch.legend.txPr = _chart_text(CHART_TEXT_SIZE)
    ch.x_axis.txPr = _chart_text(CHART_TEXT_SIZE)
    ch.y_axis.txPr = _chart_text(CHART_TEXT_SIZE)
    ch.x_axis.delete = False
    ch.y_axis.delete = False

    for col, has, color in ((3, o.src_counts is not None, SOURCE_COLOR), (4, o.tgt_counts is not None, TARGET_COLOR)):
        if not has:
            continue
        ch.add_data(Reference(bd, min_col=col, min_row=head, max_row=last), titles_from_data=True)
        s = ch.series[-1]
        s.graphicalProperties = GraphicalProperties()
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.width = 28000
        s.smooth = False
        s.marker.symbol = "circle" if len(o.periods) == 1 else "none"
        s.marker.size = 6
    skip = max(1, math.ceil(len(o.periods) / MAX_X_LABELS))  # rentang panjang -> label tanggal dijarangkan
    ch.x_axis.tickLblSkip = skip
    ch.x_axis.tickMarkSkip = skip
    ch.set_categories(Reference(bd, min_col=2, min_row=head + 1, max_row=last))
    ch.anchor = _cell_anchor(line)
    ws.add_chart(ch)
    return last + 2


def write_report(rows: list[TableRow], outcomes: dict[int, Outcome], template: Path | str,
                 out_path: Path | str, start: date, end: date) -> Path:
    wb = openpyxl.load_workbook(template)
    tpl = wb["{sheet}"]
    styles = {c.column: copy(c._style) for c in tpl[FIRST_ROW] if c.column}
    by_sheet: "OrderedDict[str, list[TableRow]]" = OrderedDict()
    for r in rows:
        by_sheet.setdefault(r.sheet, []).append(r)

    bd = wb.create_sheet("breakdown")
    bd_row = 1

    for name, items in by_sheet.items():
        ws = wb.copy_worksheet(tpl)
        ws.title = name[:31]
        ws["B3"] = name
        ws["B2"] = f"Periode: {start.isoformat()} s/d {end.isoformat()}"
        if any(r.is_weekly for r in items):
            weeks = last_full_weeks(date.today(), WEEKLY_LOOKBACK)
            ws["B2"] = f"{ws['B2'].value} | Weekly: {label(weeks[0])} s/d {label(weeks[-1])}"
        ws.delete_rows(FIRST_ROW, ws.max_row - FIRST_ROW + 1)
        ws.column_dimensions["H"].width = EVIDENCE_WIDTH
        ws.column_dimensions["J"].width = REMARK_WIDTH
        for c in range(2, 11):  # header tabel
            _small(ws.cell(5, c))
        for n, r in enumerate(items, start=1):
            o = outcomes[r.idx]
            line = FIRST_ROW + n - 1
            has_chart = (o.src_counts is not None or o.tgt_counts is not None) and bool(o.periods)
            values = {2: n, 3: r.pic, 4: r.source, 5: f"{r.db_target}.{r.target.split('.')[-1]}",
                      6: o.source_status, 7: o.target_status, 8: None if has_chart else "N/A",
                      9: r.pic, 10: o.remark}
            for col, val in values.items():
                cell = ws.cell(row=line, column=col, value=val)
                cell._style = copy(styles[9] if col == 10 else styles.get(col, styles[9]))
                _small(cell)
                if col == 10:
                    cell.alignment = Alignment(wrap_text=True, horizontal="left", vertical="center")
            for col, status in ((6, o.source_status), (7, o.target_status)):
                ws.cell(row=line, column=col).fill = PatternFill("solid", fgColor=FILL.get(status, "FFFFFF"))
            if o.evidence != "N/A":  # rincian angka / pesan error tetap bisa dilihat
                cm = Comment(o.evidence, "sanity")
                cm.width, cm.height = 380, 120
                ws.cell(row=line, column=7).comment = cm
            if has_chart:
                ws.row_dimensions[line].height = CHART_ROW_HEIGHT
                bd_row = _add_chart(ws, bd, bd_row, r, o, line, r.target.split(".")[-1])
    del wb["{sheet}"]
    wb.move_sheet(bd, offset=len(wb.sheetnames) - 1 - wb.index(bd))  # breakdown di paling kanan
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path


def summarize(outcomes: dict[int, Outcome]) -> dict[str, int]:
    tally: dict[str, int] = {}
    for o in outcomes.values():
        for s in (o.source_status, o.target_status):
            tally[s] = tally.get(s, 0) + 1
    return tally
