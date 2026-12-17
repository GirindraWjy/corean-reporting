import unittest
from datetime import date

from sanity.engine import SideResult, TableRow, evaluate, last_full_weeks, make_periods

D = [date(2026, 1, 1), date(2026, 1, 2)]


def row(**kw):
    base = dict(idx=1, db_target="ancore", db_source="ndmsl", source="default.a", target="a", category="daily",
                column="date", date_type="Date", keterangan=None, pic="NDM", sheet="PH1")
    base.update(kw)
    return TableRow(**base)


def ok(a, b):
    return SideResult("ok", {D[0]: a, D[1]: b})


class T(unittest.TestCase):
    def test_equal(self):
        o = evaluate(row(), D, ok(10, 5), ok(10, 5))
        self.assertEqual((o.source_status, o.target_status), ("OK", "OK"))

    def test_diff_target_nok(self):
        for t in (999, 1001):
            o = evaluate(row(), D, ok(1000, 5), ok(t, 5))
            self.assertEqual((o.source_status, o.target_status), ("OK", "NOK"))

    def test_source_zero(self):
        o = evaluate(row(), D, ok(0, 5), ok(3, 5))
        self.assertEqual((o.source_status, o.target_status), ("NOK", "OK"))

    def test_target_zero(self):
        o = evaluate(row(), D, ok(4, 5), ok(0, 5))
        self.assertEqual((o.source_status, o.target_status), ("OK", "NOK"))

    def test_both_zero_source_nok(self):
        o = evaluate(row(), D, ok(0, 5), ok(0, 5))
        self.assertEqual((o.source_status, o.target_status), ("NOK", "OK"))

    def test_both_zero_and_diff(self):
        o = evaluate(row(), D, ok(0, 5), ok(0, 4))
        self.assertEqual((o.source_status, o.target_status), ("NOK", "NOK"))

    def test_asset(self):
        o = evaluate(row(category="asset", column=None, keterangan="gada tanggalnya"), D, None, None)
        self.assertEqual((o.source_status, o.target_status), ("OK", "OK"))

    def test_source_missing(self):
        o = evaluate(row(), D, SideResult("missing"), ok(1, 1))
        self.assertEqual((o.source_status, o.target_status), ("N/A", "OK"))
        o = evaluate(row(), D, SideResult("missing"), ok(1, 0))
        self.assertEqual((o.source_status, o.target_status), ("N/A", "NOK"))

    def test_target_missing(self):
        o = evaluate(row(), D, ok(1, 1), SideResult("missing"))
        self.assertEqual((o.source_status, o.target_status), ("OK", "N/A"))

    def test_file_source(self):
        r = row(db_source=None, source="/data/x/")
        self.assertEqual(evaluate(r, D, None, ok(2, 2)).source_status, "OK")
        o = evaluate(r, D, None, ok(2, 0))
        self.assertEqual((o.source_status, o.target_status), ("OK", "NOK"))
        o = evaluate(r, D, None, SideResult("missing"))
        self.assertEqual((o.source_status, o.target_status), ("OK", "N/A"))

    def test_target_ga_ketemu_flag(self):
        r = row(db_source=None, source="/data/x/", keterangan="target ga ketemu")
        o = evaluate(r, D, None, None)
        self.assertEqual((o.source_status, o.target_status), ("OK", "N/A"))

    def test_weekly(self):
        self.assertEqual(make_periods(date(2026, 1, 1), date(2026, 1, 14), True), [202601, 202602, 202603])

    def test_last_full_weeks_excludes_current(self):
        self.assertEqual(last_full_weeks(date(2026, 12, 17), 5), [202646, 202647, 202648, 202649, 202650])
        self.assertEqual(last_full_weeks(date(2026, 1, 7), 3), [202551, 202552, 202601])


if __name__ == "__main__":
    unittest.main()
