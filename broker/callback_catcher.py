"""
broker/callback_catcher.py
───────────────────────────
Minimal HTTP server on port 80.
Zerodha always redirects to http://127.0.0.1/?request_token=... (port 80).
This catcher grabs the token, exchanges it, saves it, refreshes the live
bot connection, then sends the browser to the dashboard success page.

No manual copy-paste ever needed.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import threading
import logging
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

log = logging.getLogger(__name__)

_reconnect_callback = None   # registered by main.py after startup


def set_reconnect_callback(fn):
    global _reconnect_callback
    _reconnect_callback = fn


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # silence default access log

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        request_token = params.get("request_token", [None])[0]
        status        = params.get("status", [""])[0]

        if request_token and status == "success":
            try:
                _exchange_and_save(request_token)
                import config as _cfg
                self._redirect(f"{_cfg.DASHBOARD_BASE_URL}/login_success")
            except Exception as e:
                log.error(f"Zerodha callback exchange failed: {e}")
                import config as _cfg
                self._html(
                    f"<h2 style='color:red;font-family:monospace;padding:40px'>"
                    f"Login failed: {e}<br><br>"
                    f"<a href='{_cfg.DASHBOARD_BASE_URL}/login'>Try again</a></h2>"
                )
        else:
            # Not a callback — redirect to main app
            import config as _cfg
            self._redirect(f"{_cfg.DASHBOARD_BASE_URL}/")

    def _redirect(self, url):
        self.send_response(302)
        self.send_header("Location", url)
        self.end_headers()

    def _html(self, body):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _exchange_and_save(request_token: str):
    import config
    from kiteconnect import KiteConnect

    kite = KiteConnect(api_key=config.KITE_API_KEY)
    data = kite.generate_session(request_token, api_secret=config.KITE_API_SECRET)
    access_token = data["access_token"]

    # Save to broker/access_token.txt
    config.TOKEN_FILE.parent.mkdir(exist_ok=True)
    config.TOKEN_FILE.write_text(access_token, encoding="utf-8")

    # Update KITE_ACCESS_TOKEN in .env (no BOM)
    env_path = config.BASE_DIR / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines(keepends=True) if env_path.exists() else []
    updated = False
    for i, line in enumerate(lines):
        if line.startswith("KITE_ACCESS_TOKEN="):
            lines[i] = f"KITE_ACCESS_TOKEN={access_token}\n"
            updated = True
            break
    if not updated:
        lines.append(f"KITE_ACCESS_TOKEN={access_token}\n")
    env_path.write_text("".join(lines), encoding="utf-8")

    # Reconnect live bot
    if _reconnect_callback:
        try:
            _reconnect_callback(access_token)
        except Exception as e:
            log.warning(f"Bot reconnect after login failed: {e}")

    log.info(f"Zerodha auto-login complete (token: {access_token[:8]}...)")


def start(port: int = 80) -> bool:
    """
    Start the Zerodha callback catcher in a daemon thread.
    Returns True if successfully bound to the port, False otherwise.
    On Windows, port 80 requires admin or a prior netsh urlacl grant.
    """
    try:
        server = HTTPServer(("0.0.0.0", port), _Handler)
        t = threading.Thread(target=server.serve_forever,
                             daemon=True, name="zerodha-catcher-80")
        t.start()
        return True
    except OSError:
        return False
