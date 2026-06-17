"""
risk/risk_gate.py
──────────────────
All GTF risk checks — every one must pass before order is placed.

RULES (non-negotiable):
  1. R:R must be at least 1:2 (risk 1 to make 2)
  2. Trade score minimum 7
  3. Market hours only (9:30 to 15:00)
  4. Single lot only — always
  5. Premium must not exceed budget
  6. Expiry has minimum 3 days left
  NOTE: No fixed daily trade limit — cash governs entries (see main.py).
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from datetime import datetime
import pytz
import config

IST = pytz.timezone("Asia/Kolkata")


class RiskGate:

    def check_all(self, decision: dict, trades_today: int = 0,
                  expiry_days_left: int = 5,
                  premium_total: float = 0,
                  available_budget: float = None) -> dict:
        """
        Run all checks. Returns go/no-go with full breakdown.
        trades_today kept for backwards compat but no longer gated here.
        available_budget: live Zerodha margin (equity net); falls back to config if None.
        """
        checks = {}

        checks["rr"]     = self._check_rr(decision)
        checks["score"]  = self._check_score(decision)
        checks["hours"]  = self._check_hours()
        checks["lots"]   = self._check_lots(decision)
        checks["budget"] = self._check_budget(premium_total, available_budget)
        checks["expiry"] = self._check_expiry(expiry_days_left)

        all_pass = all(c["pass"] for c in checks.values())
        failed   = [name for name, c in checks.items() if not c["pass"]]
        reason   = "ALL CHECKS PASSED" if all_pass else f"FAILED: {', '.join(failed)}"

        return {"go": all_pass, "checks": checks, "reason": reason}

    def _check_rr(self, decision: dict) -> dict:
        entry  = decision.get("entry_level", 0)
        sl     = decision.get("stop_loss", 0)
        target = decision.get("target", 0)
        if not entry or not sl or not target:
            return {"pass": False, "value": "missing",
                    "message": "Entry/SL/Target not set"}
        risk   = abs(entry - sl)
        reward = abs(entry - target)
        rr     = round(reward / risk, 2) if risk > 0 else 0
        ok     = rr >= config.RR_RATIO
        return {
            "pass":    ok,
            "value":   f"1:{rr}",
            "message": f"R:R = 1:{rr} — {'meets' if ok else 'BELOW'} minimum 1:{config.RR_RATIO}",
        }

    def _check_score(self, decision: dict) -> dict:
        score = decision.get("trade_score") or 0
        ok    = score >= config.MIN_TRADE_SCORE
        return {
            "pass":    ok,
            "value":   str(score),
            "message": f"Trade score {score} — {'above' if ok else 'BELOW'} minimum {config.MIN_TRADE_SCORE}",
        }

    def _check_hours(self) -> dict:
        now = datetime.now(IST)
        if now.weekday() >= 5:
            return {"pass": False, "value": "Weekend",
                    "message": "Market closed on weekends"}
        t  = now.strftime("%H:%M")
        ok = config.NO_TRADE_OPEN <= t <= config.NO_TRADE_CLOSE
        return {
            "pass":    ok,
            "value":   t,
            "message": (f"Time {t} IST — "
                       f"{'within' if ok else 'OUTSIDE'} trading window "
                       f"({config.NO_TRADE_OPEN} to {config.NO_TRADE_CLOSE})"),
        }

    def _check_lots(self, decision: dict) -> dict:
        qty = decision.get("quantity", config.NIFTY_LOT_SIZE)
        ok  = qty <= config.NIFTY_LOT_SIZE * config.LOTS_PER_TRADE
        return {
            "pass":    ok,
            "value":   f"{qty} qty",
            "message": (f"Quantity {qty} — "
                       f"{'OK single lot' if ok else 'EXCEEDS single lot limit'}"),
        }

    def _check_budget(self, premium_total: float,
                      available_budget: float = None) -> dict:
        if premium_total <= 0:
            return {"pass": True, "value": "N/A",
                    "message": "Premium not calculated yet"}
        budget = (available_budget
                  if available_budget and available_budget > 0
                  else config.MAX_PREMIUM_BUDGET)
        source = "live margin" if available_budget and available_budget > 0 else "config"
        ok = premium_total <= budget
        return {
            "pass":    ok,
            "value":   f"₹{premium_total:.0f}",
            "message": (f"Premium cost ₹{premium_total:.0f} — "
                       f"{'within' if ok else 'EXCEEDS'} budget ₹{budget:.0f} ({source})"),
        }

    def _check_expiry(self, days_left: int) -> dict:
        ok = days_left >= config.MIN_EXPIRY_DAYS
        return {
            "pass":    ok,
            "value":   f"{days_left} days",
            "message": (f"Expiry {days_left} days away — "
                       f"{'enough' if ok else 'TOO CLOSE, use next week expiry'} "
                       f"(minimum {config.MIN_EXPIRY_DAYS} days required)"),
        }
