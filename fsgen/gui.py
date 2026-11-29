"""Opens the app window: a native window if `pywebview` is installed, else a chromeless Edge/Chrome app window
on Windows, else the default browser."""
from __future__ import annotations

import ntpath
import os
import subprocess
import sys
import threading
import time
import webbrowser

from .server import make_server
from .settings import app_dir


def app_browser_candidates(env=None) -> list:
    """Where Edge (always on Windows 10/11) or Chrome usually live."""
    env = os.environ if env is None else env
    roots = [env.get("PROGRAMFILES(X86)"), env.get("PROGRAMFILES"), env.get("LOCALAPPDATA")]
    rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
    return [ntpath.join(root, r) for r in rel for root in roots if root]


def find_app_browser(env=None, exists=os.path.exists):
    return next((c for c in app_browser_candidates(env) if exists(c)), None)


def open_app_window(url: str, home=None) -> bool:
    """A window with no tabs or address bar, so it feels like a program. Returns False if not possible."""
    if not sys.platform.startswith("win"):
        return False
    exe = find_app_browser()
    if not exe:
        return False
    try:
        profile = app_dir(home) / "browser"  # its own profile: no first-run screens, no clash with your browsing
        subprocess.Popen([exe, f"--app={url}", "--window-size=1320,860", f"--user-data-dir={profile}",
                          "--no-first-run", "--no-default-browser-check"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def main(port: int = 0, home=None, open_window: bool = True) -> int:
    httpd, url, session = make_server(home=home, port=port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    print(f"FS Generator is running at {url}  (this computer only). Close this window to stop it.")
    try:
        if not open_window:
            thread.join()
            return 0
        try:
            import webview  # optional: pip install pywebview

            webview.create_window("FS Generator", url, width=1320, height=860, min_size=(1000, 650))
            webview.start()
            return 0
        except ImportError:
            pass
        if open_app_window(url, home):
            quiet_after = 150
        else:
            webbrowser.open(url)
            quiet_after = 240  # background browser tabs ping less often
        # With no window left, the page stops pinging and the program ends by itself.
        while thread.is_alive():
            time.sleep(2)
            if session.last_ping and time.time() - session.last_ping > quiet_after:
                break
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        httpd.shutdown()
        session.cleanup()
