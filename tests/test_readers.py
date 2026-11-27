import os
import tempfile
import unittest
import warnings
from pathlib import Path

from fsgen.detect import NoReaderMatched, detect, read_trial_balance
from fsgen.validate import validate
from tests import fixtures

warnings.simplefilter("ignore")


def codes(issues):
    return [i.code for i in issues]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name):
        return self.dir / name


class DetailedFormat(Base):
    def test_detects_detailed_reader_and_balances(self):
        f = fixtures.make_detailed(self.path("a.xlsx"), stray=False)
        det = detect(f)
        self.assertEqual(det.best.reader.name, "detailed_movement")
        tb = read_trial_balance(f)
        self.assertTrue(tb.meta.has_opening and tb.meta.has_movement)
        issues = validate(tb)
        self.assertEqual([i for i in issues if i.severity == "error"], [])
        self.assertEqual([i for i in issues if i.severity == "warning"], [])

    def test_hierarchy_by_indentation(self):
        tb = read_trial_balance(fixtures.make_detailed(self.path("a.xlsx")))
        bank = next(r for r in tb.rows if r.name == "Test Bank")
        self.assertEqual(bank.path, ("Current Assets", "Bank Accounts", "Test Bank"))
        self.assertFalse(bank.is_group)
        self.assertEqual([r.name for r in tb.top_groups()],
                         ["Capital Account", "Current Assets", "Current Liabilities", "Revenue Accounts"])

    def test_unindented_creditor_list_is_repaired(self):
        tb = read_trial_balance(fixtures.make_detailed(self.path("a.xlsx"), unindent_creditors=True))
        s1 = next(r for r in tb.rows if r.name == "Supplier One")
        self.assertEqual(s1.path, ("Current Liabilities", "Sundry Creditors", "Supplier One"))
        self.assertIn("INDENT_INFERRED", codes(validate(tb)))
        self.assertTrue(tb.party_detail()["Sundry Creditors"])

    def test_column_order_does_not_matter(self):
        order = ["name", "close_dr", "close_cr", "open_dr", "open_cr", "debit", "credit"]
        a = read_trial_balance(fixtures.make_detailed(self.path("a.xlsx"), stray=False))
        b = read_trial_balance(fixtures.make_detailed(self.path("b.xlsx"), column_order=order, stray=False))
        self.assertEqual([(r.name, r.close_dr, r.close_cr, r.open_cr, r.debit) for r in a.rows],
                         [(r.name, r.close_dr, r.close_cr, r.open_cr, r.debit) for r in b.rows])

    def test_stray_value_is_reported_not_imported(self):
        tb = read_trial_balance(fixtures.make_detailed(self.path("a.xlsx"), stray=True))
        self.assertIn("STRAY_VALUE", codes(tb.warnings))

    def test_edited_closing_balance_is_flagged(self):
        f = fixtures.make_detailed(self.path("a.xlsx"), edit_closing={"Rent": 4500})
        issues = validate(read_trial_balance(f))
        self.assertIn("LEDGER_ROLL_FORWARD", codes(issues))
        self.assertIn("GROUP_MISMATCH", codes(issues))
        # the file still balances at group level, so this is a ledger-detail gap, not an unbalanced file
        self.assertIn("LEDGER_DETAIL_GAP", codes(issues))
        self.assertNotIn("NOT_BALANCED", codes(issues))
        self.assertEqual([i for i in issues if i.severity == "error"], [])

    def test_duplicate_party_names_flagged(self):
        issues = validate(read_trial_balance(fixtures.make_detailed(self.path("a.xlsx"))))
        dup = [i for i in issues if i.code == "POSSIBLE_DUPLICATE"]
        self.assertEqual(len(dup), 1)
        self.assertIn("Alpha Traders", dup[0].message)

    def test_company_and_period_read_when_present(self):
        tb = read_trial_balance(fixtures.make_detailed(self.path("a.xlsx"), company_header=True))
        self.assertEqual(tb.meta.company, "SAMPLE TRADERS PRIVATE LIMITED")
        self.assertEqual(str(tb.meta.period_start), "2025-04-01")
        self.assertEqual(str(tb.meta.period_end), "2026-03-31")

    def test_period_missing_is_noted(self):
        tb = read_trial_balance(fixtures.make_detailed(self.path("a.xlsx")))
        self.assertIn("PERIOD_MISSING", codes(tb.warnings))


class ClosingFormat(Base):
    def test_detects_closing_reader_and_meta(self):
        f = fixtures.make_closing(self.path("c.xlsx"))
        self.assertEqual(detect(f).best.reader.name, "closing_balance")
        tb = read_trial_balance(f)
        self.assertEqual(tb.meta.company, "SAMPLE SERVICES PRIVATE LIMITED")
        self.assertEqual(tb.meta.address, ["Test Address", "Noida - 201301"])
        self.assertEqual((str(tb.meta.period_start), str(tb.meta.period_end)), ("2025-04-01", "2026-03-31"))
        self.assertFalse(tb.meta.has_opening)

    def test_bold_groups_and_sloppy_indent(self):
        tb = read_trial_balance(fixtures.make_closing(self.path("c.xlsx")))
        by = {r.name: r for r in tb.rows}
        self.assertEqual(by["Test Bank"].path, ("Current Assets", "Bank Accounts", "Test Bank"))
        # 'Rent' has the wrong indent; the rows after it must still sit under Indirect Expenses
        self.assertEqual(by["Office Exp"].parent, by["Indirect Expenses"].index)
        self.assertEqual(by["Rent"].parent, by["Indirect Expenses"].index)
        self.assertFalse(by["Rent"].is_group)

    def test_group_only_debtors_reported(self):
        tb = read_trial_balance(fixtures.make_closing(self.path("c.xlsx")))
        self.assertEqual(tb.party_detail(), {"Sundry Debtors": False})
        self.assertIn("NO_PARTY_DETAIL", codes(validate(tb)))

    def test_stray_ledger_beside_a_row(self):
        tb = read_trial_balance(fixtures.make_closing(self.path("c.xlsx")))
        stray = next(r for r in tb.rows if r.name == "Interest on TDS")
        self.assertEqual(stray.close_dr, 100)
        self.assertEqual(stray.parent, next(r for r in tb.rows if r.name == "Indirect Expenses").index)
        self.assertIn("STRAY_LEDGER", codes(tb.warnings))

    def test_clean_file_has_no_errors(self):
        issues = validate(read_trial_balance(fixtures.make_closing(self.path("c.xlsx"))))
        self.assertEqual([i for i in issues if i.severity == "error"], [])

    def test_group_header_mismatch_detected(self):
        issues = validate(read_trial_balance(fixtures.make_closing(self.path("c.xlsx"), group_mismatch=True)))
        mism = [i for i in issues if i.code == "GROUP_MISMATCH"]
        self.assertEqual(len(mism), 1)
        self.assertIn("Current Liabilities", mism[0].message)
        self.assertIn("NOT_BALANCED", codes(issues))  # the bumped group figure unbalances the file itself

    def test_grand_total_that_does_not_balance_is_an_error(self):
        import openpyxl
        f = fixtures.make_closing(self.path("c.xlsx"), stray_ledger=False)
        wb = openpyxl.load_workbook(f); ws = wb["Trial"]
        for row in ws.iter_rows():
            if row[0].value == "Grand Total":
                row[1].value = 999999
        wb.save(f)
        self.assertIn("NOT_BALANCED", codes(validate(read_trial_balance(f))))


class DetectionAndFiles(Base):
    def test_non_trial_balance_is_rejected(self):
        f = fixtures.make_not_a_trial_balance(self.path("n.xlsx"))
        self.assertIsNone(detect(f).best)
        with self.assertRaises(NoReaderMatched):
            read_trial_balance(f)

    def test_csv_is_supported(self):
        tb = read_trial_balance(fixtures.make_csv(self.path("t.csv")))
        bank = next(r for r in tb.rows if r.name == "Test Bank")
        self.assertEqual(bank.path, ("Current Assets", "Bank Accounts", "Test Bank"))
        self.assertEqual([i for i in validate(tb) if i.severity == "error"], [])

    def test_reader_can_be_forced(self):
        f = fixtures.make_closing(self.path("c.xlsx"))
        with self.assertRaises(NoReaderMatched):
            read_trial_balance(f, reader="detailed_movement")


SAMPLES = os.environ.get("FSGEN_SAMPLES")


@unittest.skipUnless(SAMPLES, "set FSGEN_SAMPLES to a folder holding the real client workbooks")
class RealSamples(unittest.TestCase):
    """Optional smoke tests on real files. They are never committed to the repo."""

    def test_company_1_detailed(self):
        tb = read_trial_balance(Path(SAMPLES) / "Company_FY_2025-26.xlsx")
        self.assertEqual(tb.meta.source_format, "detailed_movement")
        self.assertEqual(tb.meta.sheet_name, "TRAIL")
        self.assertEqual(len(tb.rows), 690)
        self.assertTrue(all(tb.party_detail().values()))

    def test_company_2_closing(self):
        tb = read_trial_balance(Path(SAMPLES) / "Company_2_FY_2025-26.xlsx")
        self.assertEqual(tb.meta.source_format, "closing_balance")
        self.assertEqual(str(tb.meta.period_end), "2026-03-31")
        self.assertIn("STRAY_LEDGER", codes(tb.warnings))


if __name__ == "__main__":
    unittest.main()
