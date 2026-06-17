"""
analysis/strategy.py
─────────────────────
Strategy is ALWAYS one of two things:
  1. Buy Call (CE) — weekly expiry
  2. Buy Put  (PE) — weekly expiry

Nothing else. No spreads. No iron condor. No straddle.
No selling. No monthly expiry. No 90 day expiry.
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class StrategySelector:

    def select(self, decision: str, spot: float,
               atm_strike: int, vix_guidance: dict) -> dict:
        """
        decision = "BUY_CALL" or "BUY_PUT"
        Returns exact instrument details for weekly expiry.
        """
        qty_factor = vix_guidance.get("qty_factor", 1.0)
        regime     = vix_guidance.get("regime", "NORMAL")

        if decision == "BUY_CALL":
            strike      = atm_strike
            option_type = "CE"
            rationale   = (
                f"Buying {strike} CE — weekly expiry. "
                f"VIX {vix_guidance.get('vix',0):.1f} ({regime}). "
                f"{vix_guidance.get('note','')}"
            )

        elif decision == "BUY_PUT":
            strike      = atm_strike
            option_type = "PE"
            rationale   = (
                f"Buying {strike} PE — weekly expiry. "
                f"VIX {vix_guidance.get('vix',0):.1f} ({regime}). "
                f"{vix_guidance.get('note','')}"
            )

        else:
            return {
                "decision":    "WAIT",
                "strike":      0,
                "option_type": "",
                "expiry_type": "WEEKLY",
                "rationale":   "No trade — waiting for valid setup",
            }

        return {
            "decision":    decision,
            "strike":      strike,
            "option_type": option_type,
            "expiry_type": "WEEKLY",
            "qty_factor":  qty_factor,
            "vix_regime":  regime,
            "rationale":   rationale,
        }
