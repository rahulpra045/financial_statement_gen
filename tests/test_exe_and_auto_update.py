import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fsgen import __version__, updater
from fsgen.gui import app_browser_candidates, find_app_browser
from fsgen.server import make_server
from tests.test_updater import FakeGitHub, REPO, make_overlay, make_zip, run_py

sys.path.insert(0, str(REPO / "tools"))
import build_exe  # noqa: E402


class RuntimeGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = str(Path(self.tmp.name) / "home")
        self.gh = FakeGitHub()

    def tearDown(self):
        self.gh.close(); self.tmp.cleanup()

    def stage(self, blob):
        self.gh.publish("9.9.9", blob=blob)
        rel = updater.fetch_latest("owner/repo", **self.gh.kw)
        return updater.download_and_stage(rel, self.home, **self.gh.stage_kw)

    def zip_requiring(self, level):
        return make_zip(extra={"fsgen/__init__.py": f'__version__ = "9.9.9"\nREQUIRES_RUNTIME = {level}\n'})

    def test_update_needing_a_newer_program_is_refused_with_a_clear_message(self):
        with mock.patch.dict(os.environ, {"FSGEN_RUNTIME": "1"}):
            with self.assertRaisesRegex(updater.UpdateError, "needs a new full installation"):
                self.stage(self.zip_requiring(2))
        self.assertIsNone(updater.pending_version(self.home))

    def test_update_for_this_program_or_without_a_requirement_is_accepted(self):
        with mock.patch.dict(os.environ, {"FSGEN_RUNTIME": "2"}):
            self.stage(self.zip_requiring(2))
        self.assertEqual(updater.pending_version(self.home), "9.9.9")
        with mock.patch.dict(os.environ, {"FSGEN_RUNTIME": "1"}):
            self.stage(make_zip())  # no REQUIRES_RUNTIME line at all
        self.assertEqual(updater.pending_version(self.home), "9.9.9")

    def test_launcher_ignores_an_installed_update_that_needs_a_newer_program(self):
        make_overlay(self.home, "9.9.9", requires=2)
        self.assertIn(f"fsgen {__version__}", run_py(self.home, "version").stdout)
        shutil_home = Path(self.home) / "app"
        for d in shutil_home.iterdir():
            (d / "fsgen" / "__init__.py").write_text('__version__ = "9.9.9"\nREQUIRES_RUNTIME = 1\n')
        self.assertIn("fsgen 9.9.9", run_py(self.home, "version").stdout)


class RateLimitFallback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gh = FakeGitHub()

    def tearDown(self):
        self.gh.close(); self.tmp.cleanup()

    def test_api_rate_limit_falls_back_to_the_release_redirect_and_still_installs(self):
        self.gh.publish("9.9.9")
        self.gh.status = 403  # the API says "slow down"
        res = updater.check("owner/repo", **self.gh.kw)
        self.assertTrue(res["available"])
        self.assertEqual(res["release"].version, "9.9.9")
        home = str(Path(self.tmp.name) / "home")
        updater.download_and_stage(res["release"], home, **self.gh.stage_kw)
        self.assertEqual(updater.pending_version(home), "9.9.9")

    def test_rate_limited_and_no_release_reports_the_rate_limit(self):
        self.gh.status = 403
        with self.assertRaisesRegex(updater.UpdateError, "limiting"):
            updater.fetch_latest("owner/repo", **self.gh.kw)


class AutoUpdateEndpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gh = FakeGitHub()
        self.httpd, self.url, self.session = make_server(home=str(Path(self.tmp.name) / "home"))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        self.session.update_kw = {**self.gh.kw}
        html = self.raw("GET", "/", token=None)[1].decode()
        self.token = html.split('const TOKEN = "')[1].split('"')[0]
        self.settings(repo="owner/repo", check_on_start=True, auto_install=True)

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close(); self.session.cleanup(); self.gh.close(); self.tmp.cleanup()

    def raw(self, method, path, body=None, token="auto"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = {}
        token = getattr(self, "token", None) if token == "auto" else token
        if token:
            h["X-Token"] = token
        if isinstance(body, dict):
            body = json.dumps(body).encode(); h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, data

    def post(self, path, body=None):
        return json.loads(self.raw("POST", path, body or {})[1])

    def settings(self, **kw):
        self.post("/api/update/settings", kw)

    def test_new_version_is_downloaded_and_installed_without_asking(self):
        self.gh.publish("9.9.9")
        r = self.post("/api/update/auto")
        self.assertTrue(r["ok"] and r["available"] and r["installed"])
        self.assertEqual(r["pending"], "9.9.9")
        # asking again must not fail or re-download
        r2 = self.post("/api/update/auto")
        self.assertTrue(r2["installed"])
        self.assertEqual(r2["pending"], "9.9.9")

    def test_with_auto_install_off_it_only_reports(self):
        self.settings(repo="owner/repo", check_on_start=True, auto_install=False)
        self.gh.publish("9.9.9")
        r = self.post("/api/update/auto")
        self.assertTrue(r["available"])
        self.assertFalse(r["installed"])
        self.assertIsNone(r["pending"])

    def test_check_on_start_off_does_nothing(self):
        self.settings(repo="owner/repo", check_on_start=False, auto_install=True)
        self.gh.publish("9.9.9")
        self.assertTrue(self.post("/api/update/auto")["skipped"])

    def test_up_to_date_and_offline_are_quiet(self):
        self.gh.publish(__version__)
        r = self.post("/api/update/auto")
        self.assertTrue(r["ok"] and not r["available"] and not r["installed"])
        self.gh.status = 500
        r = self.post("/api/update/auto")
        self.assertFalse(r["ok"])
        self.assertIn("error", r)

    def test_a_bad_download_is_not_installed(self):
        self.gh.publish("9.9.9", sha="bad")
        r = self.post("/api/update/auto")
        self.assertTrue(r["ok"] and r["available"] and not r["installed"])
        self.assertIn("checksum", r["install_error"])
        self.assertIsNone(r["pending"])

    def test_asking_first_is_the_default_and_the_choice_is_remembered(self):
        from fsgen import settings as st
        with tempfile.TemporaryDirectory() as d:
            u = st.load_settings(d)["updates"]
            self.assertEqual((u["check_on_start"], u["auto_install"], u["snooze_until"]), ("1", "0", ""))

    def test_remind_me_later_silences_only_that_version_for_a_while(self):
        from fsgen.settings import save_settings
        self.settings(repo="owner/repo", check_on_start=True, auto_install=False)
        self.gh.publish("9.9.9")
        self.assertFalse(self.post("/api/update/auto")["snoozed"])
        self.assertTrue(self.post("/api/update/snooze", {"version": "9.9.9"})["ok"])
        r = self.post("/api/update/auto")
        self.assertTrue(r["available"] and r["snoozed"])             # still reported, but quiet
        self.gh.publish("9.9.10")
        self.assertFalse(self.post("/api/update/auto")["snoozed"])   # a newer version asks again at once
        self.gh.publish("9.9.9")
        save_settings({"updates": {"snooze_until": "1", "snooze_version": "9.9.9"}}, self.session.home)
        self.assertFalse(self.post("/api/update/auto")["snoozed"])   # the pause has run out

    def test_snooze_rejects_a_made_up_version(self):
        s, _ = self.raw("POST", "/api/update/snooze", {"version": "soon"})
        self.assertEqual(s, 400)

    def test_manual_check_ignores_the_pause(self):
        self.settings(repo="owner/repo", check_on_start=True, auto_install=False)
        self.gh.publish("9.9.9")
        self.post("/api/update/snooze", {"version": "9.9.9"})
        r = self.post("/api/update/check")
        self.assertTrue(r["ok"] and r["available"])

    def test_settings_roundtrip_includes_auto_install(self):
        st = json.loads(self.raw("GET", "/api/update/status")[1])
        self.assertTrue(st["check_on_start"] and st["auto_install"])
        self.settings(repo="owner/repo", check_on_start=True, auto_install=False)
        self.assertFalse(json.loads(self.raw("GET", "/api/update/status")[1])["auto_install"])


class PackagedProgramLayout(unittest.TestCase):
    """The Windows program keeps fsgen/ as plain files under <bundle>/app and starts through run.py."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.bundle = self.t / "bundle"
        import shutil
        shutil.copytree(REPO / "fsgen", self.bundle / "app" / "fsgen", ignore=shutil.ignore_patterns("__pycache__"))
        (self.bundle / "app" / "fsgen" / "__init__.py").write_text('__version__ = "7.7.7"\nREQUIRES_RUNTIME = 1\n')

    def tearDown(self):
        self.tmp.cleanup()

    def run_frozen(self, *args, home=None):
        code = ("import sys, runpy; sys.frozen = True; sys._MEIPASS = %r; sys.argv = ['FSGenerator.exe'] + %r; "
                "runpy.run_path(%r, run_name='__main__')" % (str(self.bundle), list(args), str(REPO / "run.py")))
        env = {**os.environ, "FSGEN_HOME": home or str(self.t / "home"), "FSGEN_NO_DIALOG": "1"}
        return subprocess.run([sys.executable, "-c", code], env=env, cwd=self.t, capture_output=True, text=True, timeout=90)

    def test_code_is_loaded_from_the_bundle(self):
        r = self.run_frozen("version")
        self.assertIn("fsgen 7.7.7", r.stdout, r.stderr)
        shown = r.stdout.split("(", 1)[1].rsplit(")", 1)[0]
        # compare the folders themselves: Windows can spell one temp folder two ways (RAHUL~1.PRA vs rahul.prasad)
        self.assertTrue(os.path.samefile(shown, self.bundle / "app" / "fsgen"), shown)

    def test_installed_update_wins_over_the_bundle(self):
        make_overlay(str(self.t / "home"), "8.8.8")
        self.assertIn("fsgen 8.8.8", self.run_frozen("version").stdout)
        self.assertIn("fsgen 7.7.7", self.run_frozen("version", "--no-updates").stdout)

    def test_self_test_passes_in_the_packaged_layout(self):
        out = self.t / "result.txt"
        r = self.run_frozen("--self-test", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        text = out.read_text()
        self.assertIn("page served", text)
        self.assertIn("trial balance imported", text)
        self.assertIn("notes and balance sheet built", text)
        self.assertTrue(text.strip().endswith("OK"))

    def test_self_test_from_source(self):
        out = self.t / "r.txt"
        r = subprocess.run([sys.executable, str(REPO / "run.py"), "--self-test", str(out)],
                           env={**os.environ, "FSGEN_HOME": str(self.t / "h")}, capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(out.read_text().strip().endswith("OK"))

    def test_a_crash_in_the_packaged_program_is_logged_not_silent(self):
        (self.bundle / "app" / "fsgen" / "cli.py").write_text("def main(:\n")
        home = str(self.t / "home")
        r = self.run_frozen("version", home=home)
        self.assertEqual(r.returncode, 1)
        self.assertIn("SyntaxError", (Path(home) / "logs" / "error.log").read_text())


class BuildScript(unittest.TestCase):
    def test_every_library_the_app_uses_is_listed_for_the_build(self):
        mods = build_exe.imported_modules(REPO / "fsgen")
        for needed in ("openpyxl", "http.server", "zipfile", "urllib.request", "hashlib", "subprocess", "webbrowser"):
            self.assertIn(needed, mods)
        for never in ("fsgen", "webview", "__future__"):
            self.assertNotIn(never, mods)

    def test_dry_run_command(self):
        r = subprocess.run([sys.executable, str(REPO / "tools" / "build_exe.py"), "--dry-run"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for part in ("--noconsole", "--onedir", "--add-data", "app/fsgen", "--hidden-import=http.server",
                     "--hidden-import=openpyxl", "--collect-submodules", "run.py", "FSGenerator"):
            self.assertIn(part, r.stdout)

    def test_tag_must_match_version(self):
        r = subprocess.run([sys.executable, str(REPO / "tools" / "build_exe.py"), "--tag", "v99.0.0", "--dry-run"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not match", r.stdout)

    def test_workflows_build_and_test_the_windows_program(self):
        rel = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        for part in ("windows-exe:", "needs: release", "runs-on: windows-latest", "tools/build_exe.py",
                     "FSGenerator-windows-*.zip", "FSGenerator-windows-*.zip.sha256", "fsgen-app-*.zip"):
            self.assertIn(part, rel)
        chk = (REPO / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        for part in ("exe-check:", "windows-latest", "build_exe.py --check"):
            self.assertIn(part, chk)
        try:
            import yaml
        except ImportError:
            return
        for f in ("release.yml", "tests.yml"):
            doc = yaml.safe_load((REPO / ".github" / "workflows" / f).read_text(encoding="utf-8"))
            self.assertIn("jobs", doc)
        self.assertEqual(yaml.safe_load(rel)["jobs"]["windows-exe"]["needs"], "release")


class AppWindowLookup(unittest.TestCase):
    def test_edge_then_chrome_in_the_usual_places(self):
        env = {"PROGRAMFILES(X86)": r"C:\Program Files (x86)", "PROGRAMFILES": r"C:\Program Files",
               "LOCALAPPDATA": r"C:\Users\x\AppData\Local"}
        c = app_browser_candidates(env)
        self.assertEqual(c[0], r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
        self.assertIn(r"C:\Users\x\AppData\Local\Google\Chrome\Application\chrome.exe", c)
        chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        self.assertEqual(find_app_browser(env, exists=lambda p: p == chrome), chrome)
        self.assertIsNone(find_app_browser(env, exists=lambda p: False))
        self.assertEqual(app_browser_candidates({}), [])


if __name__ == "__main__":
    unittest.main()
