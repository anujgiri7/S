"""
analysis/vix_analyzer.py
─────────────────────────
VIX tells us HOW CONFIDENT to be and HOW MUCH to buy.
It does NOT change our strategy.
We ALWAYS only buy Call or Put on weekly expiry.
No spreads. No selling. No complex strategies. Ever.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class VIXAnalyzer:

    def __init__(self, vix: float):
        self.vix = vix

    def get_iv_regime(self) -> str:
        if self.vix < config.VIX_DEFLATED:   return "DEFLATED"
        elif self.vix < config.VIX_NORMAL_HI: return "NORMAL"
        elif self.vix < config.VIX_INFLATED:  return "INFLATED"
        else:                                  return "EXTREME"

    def get_buying_guidance(self) -> dict:
        """
        VIX only affects confidence level and quantity sizing.
        Strategy is ALWAYS buy call or buy put on weekly expiry.
        """
        regime = self.get_iv_regime()

        guidance = {
            "DEFLATED": {
                "regime":     "DEFLATED",
                "vix":        self.vix,
                "strategy":   "Buy Call or Buy Put — weekly expiry only",
                "confidence": "HIGH",
                "qty_factor": 1.0,
                "note": (f"VIX {self.vix:.1f} — options are CHEAP. "
                         "Best time to buy. Full quantity allowed."),
            },
            "NORMAL": {
                "regime":     "NORMAL",
                "vix":        self.vix,
                "strategy":   "Buy Call or Buy Put — weekly expiry only",
                "confidence": "NORMAL",
                "qty_factor": 1.0,
                "note": (f"VIX {self.vix:.1f} — options fairly priced. "
                         "Trade normally on score 7+ setups."),
            },
            "INFLATED": {
                "regime":     "INFLATED",
                "vix":        self.vix,
                "strategy":   "Buy Call or Buy Put — weekly expiry only",
                "confidence": "SELECTIVE",
                "qty_factor": 0.75,
                "note": (f"VIX {self.vix:.1f} — options EXPENSIVE. "
                         "Only take score 8+ setups. Reduce qty to 75%."),
            },
            "EXTREME": {
                "regime":     "EXTREME",
                "vix":        self.vix,
                "strategy":   "Buy Call or Buy Put — weekly expiry only",
                "confidence": "VERY_SELECTIVE",
                "qty_factor": 0.5,
                "note": (f"VIX {self.vix:.1f} — options VERY EXPENSIVE. "
                         "Score 9+ only. Reduce qty to 50%. Check premium carefully."),
            },
        }
        return guidance.get(regime, guidance["NORMAL"])

    # Keep old name as alias so existing code doesn't break
    def get_strategy_bias(self) -> dict:
        return self.get_buying_guidance()
