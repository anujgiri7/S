"""
risk/position_sizer.py
───────────────────────
Calculates position size for every trade.

Rules:
  - Always single lot (75 quantity)
  - Premium × 75 must fit within MAX_PREMIUM_BUDGET
  - If premium too high, suggest OTM strike
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class PositionSizer:

    def calculate(self, entry: float, sl: float,
                   premium: float = 0) -> dict:
        """
        Calculate position details for a trade.

        Returns quantity (always 1 lot = 75),
        risk in rupees, and budget check.
        """
        qty        = config.NIFTY_LOT_SIZE  # Always 1 lot
        risk_pts   = abs(entry - sl)
        risk_rs    = round(risk_pts * qty, 2)
        reward_rs  = round(risk_rs * config.RR_RATIO, 2)
        premium_cost = round(premium * qty, 2) if premium > 0 else 0

        fits_budget = (premium_cost <= config.MAX_PREMIUM_BUDGET
                       if premium_cost > 0 else True)

        return {
            "quantity":      qty,
            "lots":          1,
            "risk_points":   round(risk_pts, 2),
            "risk_rupees":   risk_rs,
            "reward_rupees": reward_rs,
            "premium_cost":  premium_cost,
            "fits_budget":   fits_budget,
            "budget_limit":  config.MAX_PREMIUM_BUDGET,
            "note": (
                f"1 lot ({qty} qty). "
                f"Risk: ₹{risk_rs:,.0f}. "
                f"Target reward: ₹{reward_rs:,.0f}. "
                + (f"Premium cost: ₹{premium_cost:,.0f}."
                   if premium_cost > 0 else "")
            ),
        }
