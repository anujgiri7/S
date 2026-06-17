"""
broker/kite_connector.py
─────────────────────────
Manages the Zerodha KiteConnect session.
All other modules use this to get a live kite instance.
"""

import os
import sys
import logging
from datetime import date
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from kiteconnect import KiteConnect
import config

log = logging.getLogger(__name__)

_kite_instance = None   # singleton KiteConnect object
_active_token  = None   # token currently set on the singleton


def get_kite() -> KiteConnect:
    """
    Returns an authenticated KiteConnect instance.

    On every call:
      1. Reads access_token.txt — if it exists and was written today, use it.
      2. Falls back to KITE_ACCESS_TOKEN in .env.
      3. First call: creates the singleton and verifies via kite.profile().
      4. Subsequent calls: if the best token differs from what is currently set,
         calls set_access_token() on the existing singleton so all modules that
         hold a reference (nse_fetcher, candle_builder, order_mgr) pick up the
         new token automatically without a restart.
    """
    global _kite_instance, _active_token

    # Resolve the best available token
    file_token = _load_token_from_file()          # today's token from login
    best_token = file_token or config.KITE_ACCESS_TOKEN

    if not best_token:
        raise RuntimeError(
            "❌ No access token found.\n"
            "   Log in at https://bot.brainboostai.in/login\n"
            "   or run: python broker/zerodha_login.py"
        )

    if _kite_instance is None:
        # First call — create the singleton and verify the connection
        kite = KiteConnect(api_key=config.KITE_API_KEY)
        kite.set_access_token(best_token)
        try:
            profile = kite.profile()
            print(f"✅ Zerodha connected: {profile['user_name']} ({profile['user_id']})")
        except Exception as e:
            raise RuntimeError(f"❌ Zerodha connection failed: {e}\n   Log in again.")
        _kite_instance = kite
        _active_token  = best_token

    elif best_token != _active_token:
        # Token rotated (new morning login) — update in-place, no re-verify needed
        _kite_instance.set_access_token(best_token)
        _active_token = best_token
        log.info("🔑 Kite token refreshed from access_token.txt — new login detected")

    return _kite_instance


def _load_token_from_file() -> str:
    """
    Load today's access token from broker/access_token.txt.
    Returns empty string if the file does not exist or was not written today
    (stale yesterday's token should not be used).
    """
    try:
        if config.TOKEN_FILE.exists():
            mtime = date.fromtimestamp(config.TOKEN_FILE.stat().st_mtime)
            if mtime == date.today():
                token = config.TOKEN_FILE.read_text().strip()
                if token:
                    return token
    except Exception:
        pass
    return ""


def refresh_kite(access_token: str) -> KiteConnect:
    """
    Reset the singleton with a fresh access token.
    Called automatically after the OAuth callback — no restart needed.
    Also patches order_mgr and candle_builder in main.py so the live bot
    starts using the new token immediately without a restart.
    """
    global _kite_instance, _active_token
    _kite_instance = None
    _active_token  = None
    kite = KiteConnect(api_key=config.KITE_API_KEY)
    kite.set_access_token(access_token)
    try:
        profile = kite.profile()
        print(f"Zerodha reconnected: {profile['user_name']} ({profile['user_id']})")
    except Exception as e:
        raise RuntimeError(f"Reconnect failed: {e}")
    _kite_instance = kite
    _active_token  = access_token

    try:
        import main as m
        if hasattr(m, 'order_mgr') and m.order_mgr:
            m.order_mgr.kite = kite
        if hasattr(m, 'candle_builder') and m.candle_builder:
            m.candle_builder.kite = kite
    except Exception:
        pass  # main not yet fully initialised — token file is enough

    return kite


def get_account_info() -> dict:
    """Fetch margins and account details from Zerodha."""
    kite = get_kite()
    try:
        margins = kite.margins()
        equity = margins.get("equity", {})
        return {
            "available_cash": equity.get("available", {}).get("cash", 0),
            "used_margin":    equity.get("utilised", {}).get("debits", 0),
            "total_balance":  equity.get("net", 0),
        }
    except Exception as e:
        print(f"⚠️  Could not fetch account info: {e}")
        return {}