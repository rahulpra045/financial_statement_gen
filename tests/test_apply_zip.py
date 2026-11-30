import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT_SRC = REPO / "tools" / "apply_zip.py"


def sh(*cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, (cmd, r.stdout, r.stderr)
    return r.stdout.strip()


class ApplyZip(unittest.TestCase):
    """Uses a throwaway git repository with a local 'GitHub' (a bare repository)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.remote, self.repo = t / "remote.git", t / "repo"
        sh("git", "init", "--bare", "-q", "-b", "main", str(self.remote), cwd=t)
        sh("git", "init", "-q", "-b", "main", str(self.repo), cwd=t)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com")):
            sh("git", "config", k, v, cwd=self.repo)
        sh("git", "remote", "add", "origin", str(self.remote), cwd=self.repo)
        (self.repo / "tools").mkdir()
        shutil.copy(SCRIPT_SRC, self.repo / "tools" / "apply_zip.py")
        self.write(self.repo, "fsgen/__init__.py", '__version__ = "0.0.1"\n')
        self.write(self.repo, "tests/test_ok.py", "import unittest\nclass T(unittest.TestCase):\n    def test(self): pass\n")
        sh("git", "add", ".", cwd=self.repo)
        sh("git", "commit", "-q", "-m", "start", cwd=self.repo)
        sh("git", "push", "-q", "-u", "origin", "main", cwd=self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def write(root, rel, text):
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def make_zip(self, version="0.0.2", failing=False, wrapper="fsgen_project", extra=None):
        z = Path(self.tmp.name) / "pkg.zip"
        files = {"fsgen/__init__.py": f'__version__ = "{version}"\n', "docs/new.txt": "hello",
                 "tests/test_ok.py": "import unittest\nclass T(unittest.TestCase):\n    def test(self): %s\n" %
                 ("self.fail('boom')" if failing else "pass"),
                 "fsgen/__pycache__/junk.pyc": "x", ".git/config": "must never be copied"}
        files.update(extra or {})
        with zipfile.ZipFile(z, "w") as zf:
            for n, c in files.items():
                zf.writestr(f"{wrapper}/{n}" if wrapper else n, c)
        return z

    def run_script(self, zip_path, *args):
        return subprocess.run([sys.executable, str(self.repo / "tools" / "apply_zip.py"), str(zip_path), *args],
                              cwd=self.tmp.name, capture_output=True, text=True, timeout=120)

    def remote_log(self):
        return sh("git", "log", "--oneline", "main", cwd=self.remote)

    def test_copies_files_runs_tests_and_commits_nothing_by_default(self):
        r = self.run_script(self.make_zip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.repo / "docs" / "new.txt").read_text(), "hello")
        self.assertIn("0.0.2", (self.repo / "fsgen" / "__init__.py").read_text())
        self.assertFalse((self.repo / "fsgen" / "__pycache__").exists())
        self.assertNotIn("must never", (self.repo / ".git" / "config").read_text())
        self.assertIn("Nothing was committed", r.stdout)
        self.assertEqual(self.remote_log().count("\n"), 0)  # still only the first commit
        self.assertIn("docs/", sh("git", "status", "--short", cwd=self.repo))  # new, waiting to be committed

    def test_publish_commits_pushes_and_tags(self):
        r = self.run_script(self.make_zip(), "--publish", "Add things (0.0.2)", "--tag")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Add things (0.0.2)", self.remote_log())
        self.assertIn("v0.0.2", sh("git", "tag", "-l", cwd=self.remote))
        self.assertEqual(sh("git", "status", "--short", cwd=self.repo), "")

    def test_wrapper_folder_is_optional(self):
        r = self.run_script(self.make_zip(wrapper=""), "--publish", "flat zip")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("flat zip", self.remote_log())

    def test_failing_tests_stop_before_any_commit(self):
        r = self.run_script(self.make_zip(failing=True), "--publish", "bad", "--tag")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("tests failed", r.stdout)
        self.assertNotIn("bad", self.remote_log())
        self.assertEqual(sh("git", "tag", "-l", cwd=self.remote), "")

    def test_existing_tag_is_refused_before_anything_is_changed(self):
        sh("git", "tag", "v0.0.2", cwd=self.repo)
        sh("git", "push", "-q", "origin", "v0.0.2", cwd=self.repo)
        r = self.run_script(self.make_zip(), "--publish", "again", "--tag")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already exists", r.stdout)
        self.assertFalse((self.repo / "docs" / "new.txt").exists())

    def test_tag_without_publish_is_refused(self):
        self.assertNotEqual(self.run_script(self.make_zip(), "--tag").returncode, 0)

    def test_wrong_zip_and_unsafe_zip_change_nothing(self):
        bad = Path(self.tmp.name) / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("readme.txt", "not a package")
        r = self.run_script(bad)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("does not look like", r.stdout + r.stderr)
        evil = Path(self.tmp.name) / "evil.zip"
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../evil.txt", "x")
        r = self.run_script(evil)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((Path(self.tmp.name) / "evil.txt").exists())

    def test_missing_zip(self):
        self.assertNotEqual(self.run_script(Path(self.tmp.name) / "nope.zip").returncode, 0)

    def test_pulls_first_so_a_change_made_elsewhere_is_not_lost(self):
        other = Path(self.tmp.name) / "other"
        sh("git", "clone", "-q", "-b", "main", str(self.remote), str(other), cwd=self.tmp.name)
        for k, v in (("user.name", "T"), ("user.email", "t@example.com")):
            sh("git", "config", k, v, cwd=other)
        self.write(other, "elsewhere.txt", "made on another PC")
        sh("git", "add", ".", cwd=other)
        sh("git", "commit", "-q", "-m", "other pc", cwd=other)
        sh("git", "push", "-q", cwd=other)
        r = self.run_script(self.make_zip(), "--publish", "mine")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.repo / "elsewhere.txt").read_text(), "made on another PC")
        self.assertIn("other pc", self.remote_log())
        self.assertIn("mine", self.remote_log())


if __name__ == "__main__":
    unittest.main()
