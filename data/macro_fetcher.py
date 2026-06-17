"""
data/macro_fetcher.py
──────────────────────
Fetches macro data via Zerodha Kite API only.
No NSE website calls — all data from Kite quotes.

Provides:
  - Crude oil price + change (MCX front-month future)
  - USD/INR rate + change (NSE CDS future)
  - FII/DII: returns 0 — not available on Kite; enter manually in morning input notes
  - SGX/Gift Nifty, DXY, Dow futures: not on Kite; enter in morning input notes
"""

import logging
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from datetime import datetime, date
import pytz

log = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")


class MacroFetcher:

    def __init__(self):
        self._kite = None

    def set_kite(self, kite):
        self._kite = kite

    def fetch_all(self) -> dict:
        crude_price  = 80.0
        crude_change = 0.0
        usdinr       = 83.5
        usdinr_change= 0.0

        if self._kite:
            crude_price, crude_change   = self._fetch_crude()
            usdinr, usdinr_change       = self._fetch_usdinr()

        return {
            "fii_net":                0,    # Not on Kite; enter via morning input notes
            "dii_net":                0,
            "sgx_nifty_change_pct":   0,    # Enter via morning input notes
            "dow_futures_change_pct": 0,    # Enter via morning input notes
            "dxy_change_pct":         0,    # Enter via morning input notes
            "crude_price":            crude_price,
            "crude_change_pct":       crude_change,
            "usdinr":                 usdinr,
            "usdinr_change":          usdinr_change,
        }

    # ── INTERNAL ──────────────────────────────────────────────────────

    def _fetch_crude(self):
        """Fetch crude oil front-month future from MCX via Kite."""
        symbol = self._nearest_mcx_crude_symbol()
        try:
            q    = self._kite.quote([f"MCX:{symbol}"])
            data = q.get(f"MCX:{symbol}", {})
            ltp  = float(data.get("last_price", 80))
            prev = float(data.get("ohlc", {}).get("close", ltp) or ltp)
            chg  = round((ltp - prev) / prev * 100, 2) if prev else 0.0
            log.info(f"Crude {symbol}: ₹{ltp:.1f} ({chg:+.2f}%)")
            return ltp, chg
        except Exception as e:
            log.warning(f"Crude fetch failed ({symbol}): {e}")
            return 80.0, 0.0

    def _fetch_usdinr(self):
        """Fetch USD/INR front-month future from NSE CDS via Kite."""
        symbol = self._nearest_cds_usdinr_symbol()
        try:
            q    = self._kite.quote([f"CDS:{symbol}"])
            data = q.get(f"CDS:{symbol}", {})
            ltp  = float(data.get("last_price", 83.5))
            prev = float(data.get("ohlc", {}).get("close", ltp) or ltp)
            chg  = round(ltp - prev, 4)
            log.info(f"USDINR {symbol}: ₹{ltp:.4f} ({chg:+.4f})")
            return ltp, chg
        except Exception as e:
            log.warning(f"USDINR fetch failed ({symbol}): {e}")
            return 83.5, 0.0

    def _nearest_mcx_crude_symbol(self) -> str:
        """
        MCX crude futures use symbols like CRUDEOIL25JUNFUT.
        Returns the current front-month symbol.
        """
        now    = datetime.now(IST)
        months = ["JAN","FEB","MAR","APR","MAY","JUN",
                  "JUL","AUG","SEP","OCT","NOV","DEC"]
        yr2    = str(now.year)[2:]
        month  = months[now.month - 1]
        return f"CRUDEOIL{yr2}{month}FUT"

    def _nearest_cds_usdinr_symbol(self) -> str:
        """
        NSE CDS USD/INR futures: USDINR25JUNFUT format.
        """
        now    = datetime.now(IST)
        months = ["JAN","FEB","MAR","APR","MAY","JUN",
                  "JUL","AUG","SEP","OCT","NOV","DEC"]
        yr2    = str(now.year)[2:]
        month  = months[now.month - 1]
        return f"USDINR{yr2}{month}FUT"
