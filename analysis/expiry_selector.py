"""
analysis/expiry_selector.py
────────────────────────────
Selects the correct expiry date based on your rule:

  Minimum 3 days left in expiry before buying it.

  If today is Monday  → Thursday is 3 days away → use this week
  If today is Tuesday → Thursday is 2 days away → use NEXT week
  If today is Wednesday → Thursday is 1 day away → use NEXT week
  If today is Thursday  → expiry today → use NEXT week
  If today is Friday → next Thursday is 6 days away → use this (next week)

Also selects the correct strike based on budget:
  Try ATM first.
  If ATM premium × 75 > MAX_PREMIUM_BUDGET → go 1 strike OTM.
  If still too expensive → go 2 strikes OTM.
  Always use the strike where premium fits budget.
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config
from datetime import datetime, timedelta
import pytz

IST = pytz.timezone("Asia/Kolkata")


def select_expiry(available_expiries: list) -> dict:
    """
    From the list of expiry dates returned by NSE option chain,
    pick the one with minimum MIN_EXPIRY_DAYS remaining.

    available_expiries: list of date strings like ["26-Dec-2024", "02-Jan-2025", ...]
    Returns: {"expiry": "26-Dec-2024", "days_left": 5, "reason": "..."}
    """
    today = datetime.now(IST).date()

    for expiry_str in available_expiries:
        try:
            # NSE returns dates like "26-Dec-2024"
            exp_date = datetime.strptime(expiry_str, "%d-%b-%Y").date()
            days_left = (exp_date - today).days

            if days_left >= config.MIN_EXPIRY_DAYS:
                return {
                    "expiry":    expiry_str,
                    "days_left": days_left,
                    "exp_date":  exp_date.strftime("%d-%b-%Y"),
                    "reason":    (
                        f"Selected {expiry_str} — {days_left} days remaining. "
                        f"Minimum required: {config.MIN_EXPIRY_DAYS} days."
                    ),
                }
        except Exception:
            continue

    # Fallback — use first available
    if available_expiries:
        return {
            "expiry":    available_expiries[0],
            "days_left": 0,
            "exp_date":  available_expiries[0],
            "reason":    "Fallback to first available expiry",
        }

    return {"expiry": "", "days_left": 0, "exp_date": "", "reason": "No expiry found"}


def select_strike(option_type: str, atm_strike: int,
                  oi_data: list, expiry: str,
                  available_budget: float = None) -> dict:
    """
    Walk outward from ATM in 50-point steps (up to 1500 pts) and return
    the FIRST strike (closest to ATM) where:
      - premium is read from row[option_type]['lastPrice']
      - premium <= config.MAX_PREMIUM_PER_UNIT (Rs 110)
      - premium * 65 <= available_budget (or config.MAX_PREMIUM_BUDGET fallback)
    ATM itself is checked first. Returns None if nothing qualifies.
    """
    budget = (available_budget
              if available_budget and available_budget > 0
              else config.MAX_PREMIUM_BUDGET)

    # Build strike → premium lookup.
    #
    # Two formats arrive here:
    #   RAW dict  — {"records": {"data": [{"expiryDate": ..., "CE": {"lastPrice": X}, ...}]}}
    #               Must be extracted and filtered by expiry.
    #   FLAT list — already filtered by get_oi_data(); rows have keys
    #               "strike", "CE_ltp", "PE_ltp" and no "expiryDate".
    #               Use as-is — no expiry filter needed.
    premiums = {}

    if isinstance(oi_data, dict) and "records" in oi_data:
        # Raw NSE dict — extract and filter by expiry
        raw_rows = oi_data.get("records", {}).get("data", [])
        for row in raw_rows:
            if row.get("expiryDate") != expiry:
                continue
            s = int(row.get("strikePrice", 0) or 0)
            if not s:
                continue
            side = row.get(option_type, {}) or {}
            ltp  = float(side.get("lastPrice", 0) or 0)
            if ltp > 0:
                premiums[s] = ltp
    else:
        # Flat list from get_oi_data() — already filtered, use CE_ltp / PE_ltp
        ltp_key = "CE_ltp" if option_type == "CE" else "PE_ltp"
        for row in (oi_data or []):
            s = int(row.get("strikePrice", 0) or row.get("strike", 0) or 0)
            if not s:
                continue
            # Try nested CE/PE dict first (in case caller passes mixed format)
            side = row.get(option_type, {}) or {}
            ltp  = float(side.get("lastPrice", 0) or 0)
            if ltp <= 0:
                ltp = float(row.get(ltp_key, 0) or 0)
            if ltp > 0:
                premiums[s] = ltp

    # Walk from ATM outward, 50 points at a time, max 1500 points.
    # CE goes up (ATM, ATM+50, ATM+100, ...).
    # PE goes down (ATM, ATM-50, ATM-100, ...).
    direction = 1 if option_type == "CE" else -1

    for offset in range(0, 1550, 50):   # 0, 50, 100, ..., 1500
        strike  = atm_strike + direction * offset
        premium = premiums.get(strike, 0)
        if premium <= 0:
            continue
        if premium > config.MAX_PREMIUM_PER_UNIT:
            continue
        total_cost = premium * 65
        if total_cost > budget:
            continue
        dist        = offset
        strike_type = "ATM" if offset == 0 else "OTM"
        sign        = "+" if option_type == "CE" else "-"
        return {
            "strike":      strike,
            "premium":     premium,
            "total_cost":  total_cost,
            "fits_budget": True,
            "strike_type": strike_type,
            "reason": (
                f"Selected {strike_type} {strike} "
                f"({sign}{dist} from ATM {atm_strike}) "
                f"at ₹{premium:.1f}/unit "
                f"(₹{total_cost:.0f} total, budget ₹{budget:.0f})"
            ),
        }

    # Nothing found within 1500 points — do not trade this scan
    return None
