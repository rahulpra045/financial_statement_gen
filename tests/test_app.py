import http.client
import json
import tempfile
import threading
import unittest
import warnings
from pathlib import Path

from fsgen import settings as st
from fsgen.detect import read_trial_balance
from fsgen.profile import ClientProfile, Person, prefill, validate_profile
from fsgen.server import make_server
from tests import fixtures

warnings.simplefilter("ignore")


def good_profile(**over) -> ClientProfile:
    p = ClientProfile(company="Sample Pvt Ltd", address="1 Test Road, Noida - 201301", city="Noida",
                      cin="U12345DL2024PTC123456", fy_start="2025-04-01", fy_end="2026-03-31",
                      ca_name="A CA", frn="012345N", m_no="123456", udin="26123456ABCDEFGHIJ",
                      sign_place="Noida", sign_date="2026-06-30",
                      directors=[Person("Dir One", "01234567"), Person("Dir Two", "07654321")],
                      shareholders=["Holder One", "Holder Two"])
    for k, v in over.items():
        setattr(p, k, v)
    return p


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_when_missing_and_when_damaged(self):
        self.assertEqual(st.load_settings(self.home)["signatory"]["ca_name"], "")
        (Path(self.home) / "settings.json").write_text("{not json")
        self.assertEqual(st.load_settings(self.home)["signatory"]["frn"], "")

    def test_save_merges_and_trims(self):
        st.save_settings({"signatory": {"ca_name": "  A CA  ", "frn": "012345N"}}, self.home)
        st.save_settings({"last": {"sign_place": "Noida"}}, self.home)
        s = st.load_settings(self.home)
        self.assertEqual((s["signatory"]["ca_name"], s["signatory"]["frn"], s["last"]["sign_place"]),
                         ("A CA", "012345N", "Noida"))

    def test_client_roundtrip_and_path_safety(self):
        name = st.save_client(good_profile().to_dict(), self.home)
        self.assertEqual(st.load_client(name, self.home)["company"], "Sample Pvt Ltd")
        self.assertEqual(st.list_clients(self.home)[0]["file"], name)
        for bad in ("../settings.json", "..\\x.json", "a/b.json", "x.txt", ""):
            with self.assertRaises(ValueError):
                st.load_client(bad, self.home)


class ProfileTests(unittest.TestCase):
    def test_complete_profile_has_no_errors(self):
        self.assertEqual([i for i in validate_profile(good_profile()) if i["level"] == "error"], [])

    def test_blank_profile_needs_udin_and_the_rest(self):
        fields = {i["field"] for i in validate_profile(ClientProfile()) if i["level"] == "error"}
        for f in ("company", "cin", "udin", "ca_name", "frn", "m_no", "sign_place", "directors", "shareholders"):
            self.assertIn(f, fields)

    def test_format_checks(self):
        def errs(**o):
            return {i["field"] for i in validate_profile(good_profile(**o)) if i["level"] == "error"}
        self.assertIn("cin", errs(cin="BAD"))
        self.assertIn("udin", errs(udin="SHORT"))
        self.assertIn("directors.1", errs(directors=[Person("X", "123"), Person("Y", "07654321")]))
        self.assertIn("fy_end", errs(fy_end="2025-01-01"))

    def test_non_april_year_and_single_director_only_warn(self):
        w = validate_profile(good_profile(fy_start="2025-01-01", fy_end="2025-12-31", directors=[Person("X", "01234567")]))
        self.assertEqual([i for i in w if i["level"] == "error"], [])
        self.assertTrue(any(i["field"] == "fy_end" and i["level"] == "warning" for i in w))
        self.assertTrue(any(i["field"] == "directors" and i["level"] == "warning" for i in w))

    def test_prefill_from_trial_balance_and_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            tb = read_trial_balance(fixtures.make_closing(Path(d) / "c.xlsx"))
        p = prefill(tb, {"signatory": {"ca_name": "A CA", "frn": "1", "m_no": "2"}, "last": {"sign_place": "Noida"}})
        self.assertEqual((p.company, p.city, p.fy_start, p.fy_end),
                         ("SAMPLE SERVICES PRIVATE LIMITED", "Noida", "2025-04-01", "2026-03-31"))
        self.assertEqual((p.ca_name, p.sign_place), ("A CA", "Noida"))
        self.assertEqual(p.udin, "")  # never carried over

    def test_prefill_shareholders_from_capital_ledgers(self):
        with tempfile.TemporaryDirectory() as d:
            tb = read_trial_balance(fixtures.make_detailed(Path(d) / "d.xlsx"))
        p = prefill(tb, st.DEFAULT_SETTINGS)
        self.assertEqual(p.shareholders, ["Partner A"])

    def test_from_dict_is_tolerant(self):
        p = ClientProfile.from_dict({"company": "X", "directors": [{"name": "A"}, "junk"], "overrides": {"frn": 1}})
        self.assertEqual((p.company, p.directors[0].name, p.overrides), ("X", "A", {"frn": True}))


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.httpd, self.url, self.session = make_server(home=str(Path(self.tmp.name) / "home"))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        html = self.req("GET", "/", token=None)[2].decode()
        self.token = html.split('const TOKEN = "')[1].split('"')[0]
        self.closing = fixtures.make_closing(Path(self.tmp.name) / "c.xlsx")
        self.detailed = fixtures.make_detailed(Path(self.tmp.name) / "d.xlsx")

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.session.cleanup()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, token="auto", host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if token == "auto":
            token = getattr(self, "token", None)
        if token:
            h["X-Token"] = token
        if host:
            h["Host"] = host
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def j(self, *a, **k):
        s, _, d = self.req(*a, **k)
        return s, json.loads(d)

    def upload(self, path):
        return self.j("POST", "/api/import", Path(path).read_bytes(), {"X-Filename": Path(path).name})

    # --- security
    def test_api_needs_token_and_local_host(self):
        self.assertEqual(self.req("GET", "/api/state", token=None)[0], 403)
        self.assertEqual(self.req("GET", "/api/state", token="wrong")[0], 403)
        self.assertEqual(self.req("GET", "/api/state", host="evil.example.com")[0], 403)
        self.assertEqual(self.req("GET", "/api/state")[0], 200)

    def test_download_links_accept_token_in_query(self):
        self.upload(self.closing)
        s, h, d = self.req("GET", "/api/export/issues.csv?t=" + self.token, token=None)
        self.assertEqual(s, 200)
        self.assertTrue(d.startswith(b"\xef\xbb\xbfSeverity"))

    # --- import flow
    def test_import_reports_format_meta_and_tree(self):
        s, p = self.upload(self.closing)
        self.assertTrue(p["ok"])
        self.assertEqual(p["chosen"]["reader"], "closing_balance")
        self.assertEqual(p["meta"]["company"], "SAMPLE SERVICES PRIVATE LIMITED")
        self.assertEqual(p["counts"]["error"], 0)
        self.assertEqual(len(p["tree"]), p["meta"]["rows"])
        self.assertEqual(p["sheets"], ["Trial"])

    def test_unknown_file_type_and_non_trial_balance(self):
        s, p = self.j("POST", "/api/import", b"x", {"X-Filename": "a.pdf"})
        self.assertFalse(p["ok"])
        s, p = self.upload(fixtures.make_not_a_trial_balance(Path(self.tmp.name) / "n.xlsx"))
        self.assertFalse(p["ok"])
        self.assertEqual(p["sheets"], ["Notes", "List"])

    def test_reread_with_wrong_reader_is_refused(self):
        self.upload(self.closing)
        s, p = self.j("POST", "/api/reread", {"sheet": "Trial", "reader": "detailed_movement"})
        self.assertFalse(p["ok"])
        s, p = self.j("POST", "/api/reread", {"sheet": "Trial", "reader": "closing_balance"})
        self.assertTrue(p["ok"])

    def test_reread_before_any_file(self):
        self.assertEqual(self.j("POST", "/api/reread", {})[0], 400)

    # --- profile rules
    def test_new_client_starts_from_defaults_with_blank_udin(self):
        self.j("POST", "/api/settings", {"signatory": {"ca_name": "A CA", "frn": "012345N", "m_no": "123456"}})
        self.upload(self.closing)
        s, r = self.j("GET", "/api/profile")
        self.assertEqual((r["profile"]["ca_name"], r["profile"]["frn"]), ("A CA", "012345N"))
        self.assertEqual(r["profile"]["udin"], "")
        self.assertEqual(r["fy_label"], "2025-26")
        self.assertTrue(any(i["field"] == "udin" for i in r["issues"]))

    def test_saved_client_keeps_its_ca_when_default_changes(self):
        self.j("POST", "/api/settings", {"signatory": {"ca_name": "Old CA", "frn": "1", "m_no": "123456"}})
        self.upload(self.closing)
        prof = self.j("GET", "/api/profile")[1]["profile"]
        s, saved = self.j("POST", "/api/profile/save", {"profile": prof})
        self.j("POST", "/api/settings", {"signatory": {"ca_name": "New CA"}})
        s, loaded = self.j("POST", "/api/clients/load", {"file": saved["saved"]})
        self.assertEqual(loaded["profile"]["ca_name"], "Old CA")
        self.assertEqual(loaded["defaults"]["ca_name"], "New CA")

    def test_override_is_stored_per_client(self):
        self.upload(self.closing)
        prof = self.j("GET", "/api/profile")[1]["profile"]
        prof.update(ca_name="Other CA", overrides={"ca_name": True})
        s, saved = self.j("POST", "/api/profile/save", {"profile": prof})
        loaded = self.j("POST", "/api/clients/load", {"file": saved["saved"]})[1]["profile"]
        self.assertEqual((loaded["ca_name"], loaded["overrides"]), ("Other CA", {"ca_name": True}))

    def test_complete_profile_validates_clean(self):
        s, r = self.j("POST", "/api/profile/validate", {"profile": good_profile().to_dict()})
        self.assertEqual([i for i in r["issues"] if i["level"] == "error"], [])

    def test_load_rejects_path_traversal(self):
        s, r = self.j("POST", "/api/clients/load", {"file": "../settings.json"})
        self.assertEqual(s, 400)

    def test_last_place_is_remembered_for_next_client(self):
        self.upload(self.closing)
        prof = self.j("GET", "/api/profile")[1]["profile"]
        prof["sign_place"] = "Jaipur"
        self.j("POST", "/api/profile/save", {"profile": prof})
        self.upload(self.detailed)
        self.assertEqual(self.j("GET", "/api/profile")[1]["profile"]["sign_place"], "Jaipur")


if __name__ == "__main__":
    unittest.main()
