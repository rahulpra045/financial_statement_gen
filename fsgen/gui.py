"""Opens the app window. Uses a native window if `pywebview` is installed, otherwise the default browser."""
from __future__ import annotations

import threading
import time
import webbrowser

from .server import make_server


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
            webbrowser.open(url)
            # Stop by itself a few minutes after the browser tab is closed.
            while thread.is_alive():
                time.sleep(2)
                if session.last_ping and time.time() - session.last_ping > 240:
                    break
            return 0
    except KeyboardInterrupt:
        return 0
    finally:
        httpd.shutdown()
        session.cleanup()
