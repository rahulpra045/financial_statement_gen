import tempfile
import unittest
import warnings
from pathlib import Path

from fsgen.detect import detect, read_trial_balance
from fsgen.grid import load_grids
from fsgen.profile import _city_from_address, prefill
from fsgen.readers import ClosingBalanceReader, DetailedMovementReader, GroupedHeaderReader
from fsgen.settings import DEFAULT_SETTINGS
from fsgen.validate import validate
from tests import fixtures

warnings.simplefilter("ignore")
codes = lambda issues: [i.code for i in issues]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def tb(self, **kw):
        return read_trial_balance(fixtures.make_grouped(self.dir / "g.xlsx", **kw))


class GroupedLayout(Base):
    def test_only_the_new_reader_claims_this_layout(self):
        f = fixtures.make_grouped(self.dir / "g.xlsx")
        grid = load_grids(f)[0]
        self.assertGreater(GroupedHeaderReader().score(grid).value, 0.8)
        self.assertEqual(ClosingBalanceReader().score(grid).value, 0)   # it must not read opening columns as closing
        self.assertEqual(DetailedMovementReader().score(grid).value, 0)
        self.assertEqual(detect(f).best.reader.name, "grouped_headers")

    def test_opening_and_closing_columns_are_not_mixed_up(self):
        tb = self.tb()
        by = {r.name: r for r in tb.rows}
        self.assertEqual((by["Cash"].open_dr, by["Cash"].close_dr), (500, 1000))
        self.assertEqual((by["Reserve & Surplus"].open_dr, by["Reserve & Surplus"].close_cr), (5000, 20000))
        self.assertEqual((tb.stated_totals.open_dr, tb.stated_totals.close_dr), (100000, 122040))
        self.assertTrue(tb.meta.has_opening and not tb.meta.has_movement)

    def test_clean_file_has_no_errors_or_warnings(self):
        issues = validate(self.tb())
        self.assertEqual([i for i in issues if i.severity in ("error", "warning")], [])
        self.assertIn("MOVEMENT_FROM_BALANCES", codes(issues))

    def test_groups_come_from_the_amounts_not_the_indentation(self):
        tb = self.tb()
        by = {r.name: r for r in tb.rows}
        names = lambda n: [tb.rows[i].name for i in by[n].children]
        self.assertEqual(names("Sundry Debtors"), ["Debtor A", "Debtor B", "Debtor Z"])   # incl. the trailing zero line
        self.assertEqual(names("Staff Advances"), ["Ravi", "Meena"])                       # unknown name, found by sums
        self.assertEqual(names("Cash-in-Hand"), ["Cash"])
        self.assertEqual(by["Debtor B"].path, ("Current Assets", "Sundry Debtors", "Debtor B"))
        self.assertEqual(by["Prepaid"].parent, by["Current Assets"].index)      # indent 2, still a direct child
        self.assertEqual(by["Reserve & Surplus"].parent, by["Capital Account"].index)
        self.assertFalse(by["Reserve & Surplus"].is_group)                      # known name but nothing under it

    def test_standalone_profit_line_is_top_level_and_in_the_totals(self):
        tb = self.tb()
        pl = next(r for r in tb.rows if r.name == "Profit & Loss A/c")
        self.assertEqual((pl.parent, pl.level, pl.is_group), (None, 0, False))
        self.assertIn(pl, tb.top_groups())
        self.assertIn("STANDALONE_LINES", codes(validate(tb)))
        leaves = tb.leaves()
        self.assertEqual((sum(r.close_dr for r in leaves), sum(r.close_cr for r in leaves)), (122040, 122040))

    def test_movement_is_closing_minus_opening(self):
        tb = self.tb()
        by = {r.name: r for r in tb.rows}
        self.assertEqual(by["Cash"].net_change, 500)
        self.assertEqual(sum((g.net_change for g in tb.top_groups()), 0), 0)   # movements of all main groups balance

    def test_company_period_and_address_are_read(self):
        tb = self.tb()
        self.assertEqual(tb.meta.company, "SAMPLE INFRA WORKS PRIVATE LIMITED")
        self.assertEqual((str(tb.meta.period_start), str(tb.meta.period_end)), ("2025-04-01", "2026-03-31"))
        self.assertEqual(tb.meta.address, ["12 Test Road, Ward 5(107),Kaithal", "Agondh, Haryana-136035, India"])
        self.assertEqual(prefill(tb, DEFAULT_SETTINGS).city, "Agondh")      # not the state, not the ward number

    def test_edited_closing_and_opening_balances_are_reported(self):
        issues = validate(self.tb(edit_close={"Rent": 999}))
        self.assertIn("GROUP_MISMATCH", codes(issues))
        self.assertIn("LEDGER_DETAIL_GAP", codes(issues))
        issues = validate(self.tb(edit_open={"Cash": 777}))
        self.assertIn("OPENING_DETAIL_GAP", codes(issues))
        self.assertIn("GROUP_MISMATCH_OPENING", codes(issues))
        self.assertEqual([i for i in issues if i.severity == "error"], [])     # the file's own totals still balance


class GroupedWithTransactions(Base):
    def test_three_groups_give_movement_and_roll_forward_checks(self):
        tb = self.tb(transactions=True)
        by = {r.name: r for r in tb.rows}
        self.assertTrue(tb.meta.has_opening and tb.meta.has_movement)
        self.assertEqual((by["Cash"].open_dr, by["Cash"].debit, by["Cash"].close_dr), (500, 500, 1000))
        self.assertEqual([i for i in validate(tb) if i.severity in ("error", "warning")], [])
        self.assertIn("LEDGER_ROLL_FORWARD", codes(validate(self.tb(transactions=True, edit_close={"Rent": 999}))))


class CityGuess(unittest.TestCase):
    def test_cases(self):
        cases = {
            ("331, Ward No-02, Agondh(107),Kaithal,", "Agondh, Haryana-136035, India"): "Agondh",
            ("Test Address", "Noida - 201301"): "Noida",
            ("Address", "(Gautam Buddha Nagar) - 201301"): "Gautam Buddha Nagar",
            ("12 MG Road, Pune 411001",): "Pune",
            ("Plot 5, Sector 62, New Delhi - 110001",): "New Delhi",
            ("Panaji, Goa - 403001",): "Panaji",
            ("No pin code here",): "",
        }
        for lines, city in cases.items():
            self.assertEqual(_city_from_address(list(lines)), city, lines)


import os
SAMPLES = os.environ.get("FSGEN_SAMPLES")


@unittest.skipUnless(SAMPLES and (Path(SAMPLES or ".") / "TRAIL_GRU.xlsx").exists(), "needs the real TRAIL_GRU.xlsx in FSGEN_SAMPLES")
class RealGroupedSample(unittest.TestCase):
    def test_trail_gru(self):
        tb = read_trial_balance(Path(SAMPLES) / "TRAIL_GRU.xlsx")
        self.assertEqual(tb.meta.source_format, "grouped_headers")
        self.assertEqual(len(tb.top_groups()), 11)                       # 10 bold groups + Profit & Loss A/c
        by = {r.name: r for r in tb.rows}
        self.assertEqual(len(by["Sundry Creditors"].children), 72)
        self.assertEqual(len(by["Duties & Taxes"].children), 8)
        self.assertEqual((float(tb.stated_totals.close_dr), float(tb.stated_totals.open_dr)), (18724455.04, 122000.0))
        issues = validate(tb)
        self.assertEqual([i for i in issues if i.severity in ("error", "warning")], [])


if __name__ == "__main__":
    unittest.main()
