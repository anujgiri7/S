"""
data/nse_fetcher.py
────────────────────
All market data fetched from Zerodha Kite API.
NSE website scraping completely replaced.

Provides:
  - Nifty spot price + India VIX
  - Full Nifty options chain (OI, volume, LTP, expiry dates)
"""

import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from datetime import datetime, date
import pytz

IST = pytz.timezone("Asia/Kolkata")

# Nifty 50 index token on NSE
NIFTY_TOKEN = 256265


class NiftyDataFetcher:

    def __init__(self):
        self._kite            = None
        self._instruments_cache = []       # cached NFO instrument list
        self._instruments_date  = None     # date when cache was built

    def set_kite(self, kite):
        self._kite = kite

    # ── PUBLIC API (same interface as before) ─────────────────────────

    def fetch_vix_and_spot(self) -> dict:
        if not self._kite:
            return {}
        try:
            quotes = self._kite.quote(["NSE:NIFTY 50", "NSE:INDIA VIX"])
            nifty  = quotes.get("NSE:NIFTY 50", {})
            vix_q  = quotes.get("NSE:INDIA VIX", {})
            result = {
                "spot":         nifty.get("last_price", 0),
                "spot_change":  nifty.get("net_change", 0),
                "spot_pChange": nifty.get("change_percent", 0),
                "open":         nifty.get("ohlc", {}).get("open", 0),
                "high":         nifty.get("ohlc", {}).get("high", 0),
                "low":          nifty.get("ohlc", {}).get("low", 0),
                "vix":          vix_q.get("last_price", 15.0),
                "vix_change":   vix_q.get("net_change", 0),
                "vix_pChange":  0,
            }
            print(f"[INFO] Spot={result['spot']:,.0f}  VIX={result['vix']:.2f}")
            return result
        except Exception as e:
            print(f"[ERROR] Kite spot/VIX fetch failed: {e}")
            return {}

    def fetch_option_chain(self) -> dict:
        """
        Build Nifty option chain from Kite instruments + quotes.
        Returns same format as NSE option chain API so OptionChainProcessor
        works without any changes.
        """
        if not self._kite:
            return {}
        try:
            spot = self._get_spot()
            if not spot:
                return {}

            instruments = self._get_nfo_instruments()
            nifty_opts  = [i for i in instruments
                           if i.get("name") == "NIFTY"
                           and i.get("instrument_type") in ("CE", "PE")]

            if not nifty_opts:
                print("[WARN] No NIFTY options found in instruments")
                return {}

            # Get sorted expiry dates (next 3)
            today      = datetime.now(IST).date()
            expiry_dates = sorted(set(
                i["expiry"] for i in nifty_opts
                if isinstance(i["expiry"], date) and i["expiry"] >= today
            ))[:3]

            if not expiry_dates:
                return {}

            # ATM ± 15 strikes (750 points either side)
            atm           = round(spot / 50) * 50
            valid_strikes = set(atm + i * 50 for i in range(-15, 16))

            # Collect instrument tokens for relevant options
            token_map = {}   # token → instrument info
            for inst in nifty_opts:
                if (inst.get("expiry") in expiry_dates and
                        int(inst.get("strike", 0)) in valid_strikes):
                    tok = inst["instrument_token"]
                    token_map[tok] = inst

            if not token_map:
                return {}

            # Fetch quotes in batches of 200 (Kite limit)
            tokens  = list(token_map.keys())
            quotes  = {}
            for i in range(0, len(tokens), 200):
                batch = tokens[i:i + 200]
                try:
                    q = self._kite.quote(batch)
                    quotes.update(q)
                    time.sleep(0.1)
                except Exception as e:
                    print(f"[WARN] Kite quote batch failed: {e}")

            # Build NSE-compatible data structure
            entries = {}   # (expiry_str, strike) → entry dict

            for key, quote in quotes.items():
                # Kite returns key as "NFO:NIFTY24MAY23600CE" or just token int
                tok = None
                if isinstance(key, str) and ":" in key:
                    pass   # use instrument_token lookup below
                # find instrument by matching key
                for t, inst in token_map.items():
                    q_key = f"NFO:{inst.get('tradingsymbol','')}"
                    if key == q_key or key == str(t) or key == t:
                        tok = t
                        break

                if tok is None:
                    continue

                inst       = token_map[tok]
                expiry_dt  = inst["expiry"]
                expiry_str = expiry_dt.strftime("%d-%b-%Y")
                strike     = int(inst["strike"])
                opt_type   = inst["instrument_type"]   # "CE" or "PE"

                k = (expiry_str, strike)
                if k not in entries:
                    entries[k] = {
                        "expiryDate":  expiry_str,
                        "strikePrice": strike,
                        "CE": {},
                        "PE": {},
                    }

                entries[k][opt_type] = {
                    "openInterest":          quote.get("oi", 0),
                    "changeinOpenInterest":  quote.get("oi_day_change", 0),
                    "totalTradedVolume":     quote.get("volume", 0),
                    "impliedVolatility":     0,   # not in Kite quote; set neutral
                    "lastPrice":             quote.get("last_price", 0),
                }

            data_list    = list(entries.values())
            expiry_strs  = [d.strftime("%d-%b-%Y") for d in expiry_dates]

            print(f"[INFO] Kite OC: {len(data_list)} strikes across "
                  f"{len(expiry_strs)} expiries: {expiry_strs}")

            return {
                "records": {
                    "expiryDates": expiry_strs,
                    "data":        data_list,
                }
            }

        except Exception as e:
            print(f"[ERROR] Kite option chain failed: {e}")
            return {}

    # ── INTERNAL HELPERS ─────────────────────────────────────────────

    def _get_spot(self) -> float:
        try:
            q = self._kite.quote(["NSE:NIFTY 50"])
            return q.get("NSE:NIFTY 50", {}).get("last_price", 0)
        except Exception:
            return 0

    def _get_nfo_instruments(self) -> list:
        """Load NFO instruments, cached once per day."""
        today = datetime.now(IST).date()
        if self._instruments_cache and self._instruments_date == today:
            return self._instruments_cache
        try:
            print("[INFO] Loading NFO instruments from Kite...")
            self._instruments_cache = self._kite.instruments("NFO")
            self._instruments_date  = today
            nifty_count = sum(1 for i in self._instruments_cache
                              if i.get("name") == "NIFTY")
            print(f"[INFO] Loaded {len(self._instruments_cache)} NFO instruments "
                  f"({nifty_count} NIFTY options)")
        except Exception as e:
            print(f"[ERROR] Failed to load NFO instruments: {e}")
        return self._instruments_cache
