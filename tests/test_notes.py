import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
import warnings
from decimal import Decimal as D
from pathlib import Path

from fsgen.detect import read_trial_balance
from fsgen.mapping import load_rules, resolve
from fsgen.model import TBMeta, TBRow, TrialBalance
from fsgen.server import make_server
from fsgen.statements import build_statements
from tests import fixtures

warnings.simplefilter("ignore")
REPO = Path(__file__).resolve().parent.parent


def tb_of(spec, has_opening=True):
    """spec: [(path tuple, opening net, closing net)], debit positive. Every row is a ledger."""
    rows = []
    for i, (path, op, cl) in enumerate(spec):
        r = TBRow(index=i, source_row=i + 1, name=path[-1], path=path, level=len(path) - 1)
        r.open_dr, r.open_cr = (D(op), D(0)) if op >= 0 else (D(0), D(-op))
        r.close_dr, r.close_cr = (D(cl), D(0)) if cl >= 0 else (D(0), D(-cl))
        rows.append(r)
    return TrialBalance(rows, TBMeta(has_opening=has_opening)).finalize()


def note(st, no):
    return next(n for n in st["notes"] if n["no"] == no)


def line(st, no, label_part):
    return next((l for l in note(st, no)["lines"] if label_part.lower() in l["label"].lower()), None)


def run(spec, **kw):
    tb = tb_of(spec, **kw.pop("tb", {}))
    return build_statements(tb, resolve(tb, **kw)), tb


# a small balanced company: closing and opening both balance without the profit (it is already in the reserve)
BASE = [
    (("Capital Account", "Partner A"), -100, -100),
    (("Capital Account", "Reserve & Surplus"), 0, -30),
    (("Current Assets", "Bank Accounts", "HDFC"), 100, 130),
    (("Sales Accounts", "Sales"), 0, -50),
    (("Indirect Expenses", "Rent"), 0, 20),
    (("Profit & Loss A/c",), 0, 30),
]


class Rules(unittest.TestCase):
    def test_rules_file_is_consistent(self):
        rules = load_rules()
        for r in rules["rules"]:
            self.assertIn(r["debit"], rules["targets"], r)
            self.assertIn(r["credit"], rules["targets"], r)
        in_notes = {i for n in rules["notes"] for i in n["lines"]}
        for tid, t in rules["targets"].items():
            if t["note"] and 3 <= t["note"] <= 15:
                self.assertIn(tid, in_notes, tid)
            if t["side"] == "net":
                self.assertIn(t["liability"], rules["targets"])
                self.assertIn(t["asset"], rules["targets"])
        sys.path.insert(0, str(REPO / "tools"))
        import make_rules
        import importlib
        importlib.reload(make_rules)
        fresh = {"notes": [{"no": n, "title": t, "lines": l} for n, t, l in make_rules.NOTES]}
        self.assertEqual(fresh["notes"], rules["notes"])  # the json was regenerated after the last edit of the script

    def test_balance_side_decides_the_line(self):
        st, _ = run(BASE + [
            (("Current Assets", "Sundry Debtors", "Customer A"), 0, 40),
            (("Current Assets", "Sundry Debtors", "Customer B"), 0, -15),
            (("Current Liabilities", "Sundry Creditors", "Supplier A"), 0, -25),
            (("Current Liabilities", "Sundry Creditors", "Supplier B"), 0, 5),
        ])
        self.assertEqual(note(st, 13)["cy"], 40)
        self.assertEqual(line(st, 9, "advances from customers")["cy"], 15)     # debtor with a credit balance
        self.assertEqual(note(st, 8)["cy"], 25)
        self.assertEqual(line(st, 15, "advances to suppliers")["cy"], 5)        # creditor with a debit balance

    def test_each_year_is_classified_on_its_own(self):
        st, _ = run(BASE + [(("Current Assets", "Sundry Debtors", "Customer A"), -10, 40)])
        self.assertEqual(note(st, 13)["cy"], 40)
        self.assertEqual(note(st, 13)["py"], 0)
        self.assertEqual(line(st, 9, "advances from customers")["py"], 10)

    def test_gst_is_netted_to_one_figure(self):
        gst = [(("Current Liabilities", "Duties & Taxes", "Output CGST"), 0, -60),
               (("Current Liabilities", "Duties & Taxes", "Input CGST"), 0, 25),
               (("Current Liabilities", "Duties & Taxes", "TDS Payable"), 0, -7)]
        st, _ = run(BASE + gst)
        self.assertEqual(line(st, 9, "statutory")["cy"], 35 + 7)               # net GST payable plus TDS, gross
        st, _ = run(BASE + [gst[0], (("Current Liabilities", "Duties & Taxes", "Input IGST"), 0, 90)])
        self.assertIsNone(line(st, 9, "statutory"))
        self.assertEqual(line(st, 15, "government")["cy"], 30)                 # input exceeds output: a receivable

    def test_common_groups(self):
        st, _ = run(BASE + [
            (("Current Liabilities", "Provision for Tax"), 0, -12),
            (("Loans (Liability)", "HDB Financial"), 0, -80),
            (("Loans (Liability)", "Unsecured Loans", "Loan from X"), 0, -9),
            (("Current Assets", "Bank Accounts", "Overdrawn bank"), 0, -3),
            (("Current Assets", "Deffered Tax Asset"), 0, 6),
            (("Current Assets", "Stock-in-hand", "Stock"), 0, 11),
            (("Fixed Assets", "Machine"), 0, 70),
        ])
        self.assertEqual(note(st, 10)["cy"], 12)
        self.assertEqual(note(st, 5)["cy"], 80)
        self.assertEqual(line(st, 7, "unsecured")["cy"], 9)
        self.assertEqual(line(st, 7, "overdraft")["cy"], 3)
        self.assertEqual(note(st, 6)["cy"], 6)
        self.assertEqual(note(st, 12)["cy"], 11)
        self.assertEqual(note(st, 11)["cy"], 70)
        self.assertEqual(note(st, 3)["cy"], 100)
        bs = st["balance_sheet"]
        self.assertEqual(next(r for r in bs["assets"] if r["label"].startswith("Deferred tax"))["cy"], 6)
        self.assertEqual(next(r for r in bs["liabilities"] if r["label"].startswith("Deferred tax"))["cy"], 0)

    def test_deferred_tax_liability_goes_to_the_liability_side(self):
        st, _ = run(BASE + [(("Current Liabilities", "Deferred Tax Liability"), 0, -4)])
        bs = st["balance_sheet"]
        self.assertEqual(next(r for r in bs["liabilities"] if r["label"].startswith("Deferred tax"))["cy"], 4)

    def test_profit_and_loss_ledgers_stay_out_of_the_balance_sheet(self):
        st, _ = run(BASE)
        self.assertEqual(st["result_before_tax"], 30)           # 50 income - 20 expense
        self.assertEqual(st["balance_sheet"]["total_assets"]["cy"], 130)
        self.assertEqual(note(st, 4)["cy"], 30)


class ReserveAndBalance(unittest.TestCase):
    def test_result_already_in_the_reserve(self):
        st, _ = run(BASE)
        self.assertEqual(st["reserve_case"], "included")
        self.assertTrue(st["ready"])
        self.assertEqual(st["balance_sheet"]["difference"]["cy"], 0)

    def test_result_not_yet_in_the_reserve_is_added_once(self):
        spec = [x for x in BASE if x[0][-1] not in ("Profit & Loss A/c",)]
        spec[1] = (("Capital Account", "Reserve & Surplus"), 0, 0)
        spec[2] = (("Current Assets", "Bank Accounts", "HDFC"), 100, 130)   # 100 capital + 30 profit
        st, _ = run(spec)
        self.assertEqual(st["reserve_case"], "added")
        self.assertEqual(note(st, 4)["cy"], 30)
        self.assertTrue(st["ready"])
        self.assertTrue(any(c["code"] == "RESULT_ADDED_TO_RESERVE" for c in st["checks"]))

    def test_unexplained_gap_is_an_error_not_hidden(self):
        spec = list(BASE)
        spec[2] = (("Current Assets", "Bank Accounts", "HDFC"), 100, 137)
        st, _ = run(spec)
        self.assertEqual(st["reserve_case"], "unresolved")
        self.assertFalse(st["ready"])
        self.assertEqual(st["balance_sheet"]["difference"]["cy"], 7)
        self.assertTrue(any(c["code"] == "BS_NOT_BALANCED_CY" for c in st["checks"]))

    def test_previous_year_comes_from_opening_balances(self):
        st, _ = run(BASE)
        self.assertTrue(st["has_previous_year"])
        self.assertEqual(st["balance_sheet"]["total_assets"]["py"], 100)
        self.assertEqual(st["balance_sheet"]["difference"]["py"], 0)
        st, _ = run(BASE, tb={"has_opening": False})
        self.assertFalse(st["has_previous_year"])
        self.assertTrue(any(c["code"] == "NO_PREVIOUS_YEAR" for c in st["checks"]))

    def test_unmapped_ledger_blocks_and_is_named(self):
        st, _ = run(BASE + [(("Suspense A/c", "Mystery"), 0, 5), (("Capital Account", "X"), 0, -5)])
        self.assertFalse(st["ready"])
        msg = next(c["message"] for c in st["checks"] if c["code"] == "UNMAPPED")
        self.assertIn("Mystery", msg)

    def test_profit_line_that_disagrees_is_a_warning(self):
        spec = list(BASE)
        spec[-1] = (("Profit & Loss A/c",), 0, 31)
        st, _ = run(spec)
        self.assertTrue(any(c["code"] == "PL_LINE_DIFFERS" for c in st["checks"]))

    def test_opposite_balance_is_warned(self):
        st, _ = run(BASE + [(("Fixed Assets", "Machine"), 0, -4), (("Capital Account", "Y"), 0, 4)])
        self.assertTrue(any(c["code"] == "OPPOSITE_BALANCE" for c in st["checks"]))


class ChoicesAndMemory(unittest.TestCase):
    def test_your_choice_beats_memory_beats_rules(self):
        tb = tb_of(BASE + [(("Current Assets", "Prepaid"), 0, 3), (("Capital Account", "Z"), 0, -3)])
        key = "Current Assets / Prepaid"
        by = lambda es: next(e for e in es if e.key == key)
        self.assertEqual((by(resolve(tb)).source, by(resolve(tb)).debit), ("rule", "n15.prepaid"))
        mem = {"prepaid": {"debit": "n15.other", "credit": "n15.other"}}
        self.assertEqual((by(resolve(tb, memory=mem)).source, by(resolve(tb, memory=mem)).debit), ("memory", "n15.other"))
        own = {key: {"debit": "n15.deposits", "credit": "n15.deposits"}}
        e = by(resolve(tb, overrides=own, memory=mem))
        self.assertEqual((e.source, e.debit), ("client", "n15.deposits"))

    def test_a_made_up_line_is_ignored(self):
        tb = tb_of(BASE)
        key = "Current Assets / Bank Accounts / HDFC"
        e = next(x for x in resolve(tb, overrides={key: {"debit": "nope", "credit": "nope"}}) if x.key == key)
        self.assertEqual(e.source, "rule")


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.httpd, self.url, self.session = make_server(home=str(Path(self.tmp.name) / "home"))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        html = self.raw("GET", "/", token=None)[1].decode()
        self.token = html.split('const TOKEN = "')[1].split('"')[0]
        self.file = fixtures.make_grouped(Path(self.tmp.name) / "g.xlsx")
        self.upload()

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close(); self.session.cleanup(); self.tmp.cleanup()

    def raw(self, method, path, body=None, token="auto", headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = dict(headers or {})
        token = getattr(self, "token", None) if token == "auto" else token
        if token:
            h["X-Token"] = token
        if isinstance(body, dict):
            body = json.dumps(body).encode(); h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, data

    def j(self, *a, **k):
        s, d = self.raw(*a, **k)
        return s, json.loads(d)

    def upload(self):
        return self.j("POST", "/api/import", Path(self.file).read_bytes(), headers={"X-Filename": "g.xlsx"})

    def test_mapping_and_statements_for_the_sample(self):
        s, m = self.j("GET", "/api/mapping")
        self.assertTrue(m["ok"])
        self.assertEqual(m["summary"]["unmapped"], 0)
        self.assertTrue(any(t["id"] == "n13.receivables" for t in m["targets"]))
        s, st = self.j("GET", "/api/statements")
        self.assertTrue(st["ok"] and st["ready"])
        self.assertEqual(st["reserve_case"], "included")
        self.assertEqual(st["cy_label"], "31-Mar-2026")
        self.assertEqual(st["py_label"], "31-Mar-2025")
        self.assertEqual(note(st, 13)["cy"], 300)
        self.assertEqual(line(st, 9, "advances from customers")["cy"], 40)

    def test_choosing_a_line_changes_the_notes_and_reset_undoes_it(self):
        key = "Current Assets / Prepaid"
        self.assertTrue(self.j("POST", "/api/mapping/set", {"keys": [key], "target": "n15.deposits"})[1]["ok"])
        leaf = next(x for x in self.j("GET", "/api/mapping")[1]["leaves"] if x["key"] == key)
        self.assertEqual((leaf["source"], leaf["debit"]), ("client", "n15.deposits"))
        st = self.j("GET", "/api/statements")[1]
        self.assertEqual(line(st, 15, "security")["cy"], 200)
        self.assertIsNone(line(st, 15, "prepaid"))
        self.j("POST", "/api/mapping/set", {"keys": [key], "target": None})
        st = self.j("GET", "/api/statements")[1]
        self.assertEqual(line(st, 15, "prepaid")["cy"], 200)

    def test_unknown_line_and_no_file(self):
        self.assertEqual(self.j("POST", "/api/mapping/set", {"keys": ["x"], "target": "made.up"})[0], 400)
        with tempfile.TemporaryDirectory() as d:
            httpd, url, session = make_server(home=d)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                port = httpd.server_address[1]
                html = http.client.HTTPConnection("127.0.0.1", port)
                html.request("GET", "/"); tok = html.getresponse().read().decode().split('const TOKEN = "')[1].split('"')[0]
                c = http.client.HTTPConnection("127.0.0.1", port); c.request("GET", "/api/statements", headers={"X-Token": tok})
                self.assertEqual(c.getresponse().status, 400)
            finally:
                httpd.shutdown(); httpd.server_close(); session.cleanup()

    def test_choices_travel_with_the_saved_client_and_are_remembered_for_the_next_one(self):
        key = "Current Assets / Prepaid"
        self.j("POST", "/api/mapping/set", {"keys": [key], "target": "n15.deposits"})
        prof = self.j("GET", "/api/profile")[1]["profile"]
        saved = self.j("POST", "/api/profile/save", {"profile": prof})[1]["saved"]
        self.upload()                                         # a fresh import starts from the rules ...
        leaf = next(x for x in self.j("GET", "/api/mapping")[1]["leaves"] if x["key"] == key)
        self.assertEqual(leaf["source"], "memory")            # ... plus what you chose before for that ledger name
        self.j("POST", "/api/clients/load", {"file": saved})
        leaf = next(x for x in self.j("GET", "/api/mapping")[1]["leaves"] if x["key"] == key)
        self.assertEqual(leaf["source"], "client")            # loading the client brings its own choices back

    def test_bulk_choice(self):
        keys = [x["key"] for x in self.j("GET", "/api/mapping")[1]["leaves"] if x["name"] in ("Ravi", "Meena")]
        self.assertEqual(self.j("POST", "/api/mapping/set", {"keys": keys, "target": "n15.loans_advances"})[1]["changed"], 2)
        st = self.j("GET", "/api/statements")[1]
        self.assertEqual(line(st, 15, "loans and advances")["cy"], 120)


SAMPLES = os.environ.get("FSGEN_SAMPLES")
have = lambda n: bool(SAMPLES) and (Path(SAMPLES) / n).exists()


class RealFiles(unittest.TestCase):
    def build(self, name):
        tb = read_trial_balance(Path(SAMPLES) / name)
        return build_statements(tb, resolve(tb))

    @unittest.skipUnless(have("TRAIL_GRU.xlsx"), "needs TRAIL_GRU.xlsx in FSGEN_SAMPLES")
    def test_trail_gru_notes_and_balance_sheet(self):
        st = self.build("TRAIL_GRU.xlsx")
        want = {3: 100000, 4: 183598.59, 5: 2862298, 6: 60978, 7: 250000, 8: 589039.60, 9: 5927080.93,
                10: 122727, 11: 5912732.29, 12: 0, 13: 2499866.71, 14: 471138.94, 15: 1090028.18}
        for no, amount in want.items():
            self.assertAlmostEqual(float(note(st, no)["cy"]), amount, places=2, msg=f"Note {no}")
        b = st["balance_sheet"]
        self.assertAlmostEqual(float(b["total_assets"]["cy"]), float(b["total_liabilities"]["cy"]), places=2)
        self.assertAlmostEqual(float(b["total_assets"]["py"]), float(b["total_liabilities"]["py"]), places=2)
        self.assertEqual(st["reserve_case"], "included")
        self.assertTrue(st["ready"])

    @unittest.skipUnless(have("Company_FY_2025-26.xlsx"), "needs the larger workbook")
    def test_larger_workbook_matches_its_own_notes(self):
        st = self.build("Company_FY_2025-26.xlsx")
        self.assertAlmostEqual(float(note(st, 15)["cy"]), 6708967.60, places=2)          # as in the workbook's Note 15
        self.assertAlmostEqual(float(line(st, 9, "statutory")["cy"]), 1485288.15, places=2)  # GST payable + TDS payable
        self.assertAlmostEqual(float(line(st, 15, "advances to suppliers")["cy"]), 281594.58, places=2)

    @unittest.skipUnless(have("Company_2_FY_2025-26.xlsx"), "needs the smaller workbook")
    def test_smaller_workbook_gst(self):
        st = self.build("Company_2_FY_2025-26.xlsx")
        self.assertAlmostEqual(float(line(st, 9, "statutory")["cy"]), 400344.80, places=2)
        self.assertFalse(st["has_previous_year"])


if __name__ == "__main__":
    unittest.main()
