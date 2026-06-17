"""
analysis/zone_scorer.py
─────────────────────────────────────────────────────────────────────
ZONE SCORER — gives points to every demand and supply zone

Each zone gets a score 0-20.
Higher score = stronger zone = more reliable.

Also calculates:
  - Curve position of current price (0=at support, 1=at resistance)
  - Which zone is most relevant right now
  - Entry, SL, Target with FIXED 1:2 RR ratio
─────────────────────────────────────────────────────────────────────
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class ZoneScorer:

    def score_zone(self, zone: dict, spot: float) -> dict:
        """
        Score a zone based on GTF criteria.
        Returns zone with score + breakdown.

        zone = {
            "type":         "DEMAND" or "SUPPLY",
            "proximal":     24200,   # entry line
            "distal":       24100,   # SL line
            "legout":       "GAP" / "TWO_CANDLES" / "ONE_CANDLE",
            "freshness":    "FRESH" / "TESTED_ONCE" / "TESTED_TWICE",
            "base_candles": 2,       # candles in the base
            "ema_in_zone":  True,    # 20 EMA inside zone
            "stoch_confirm":True,    # stochastic oversold/overbought at zone
            "oi_wall":      True,    # massive OI at this strike
            "pattern":      "DBR",   # DBR / RBR / RBD / DBD
        }
        """
        points     = 0
        breakdown  = []

        # ── LEGOUT STRENGTH (max 3 points) ──────────────────────────
        legout = zone.get("legout", "ONE_CANDLE")
        if legout == "GAP":
            points += 3
            breakdown.append({"criterion": "Legout", "points": 3,
                "note": "Gap legout — strongest possible, price left fast"})
        elif legout == "TWO_CANDLES":
            points += 2
            breakdown.append({"criterion": "Legout", "points": 2,
                "note": "Two exciting candles — strong legout"})
        else:
            points += 1
            breakdown.append({"criterion": "Legout", "points": 1,
                "note": "One exciting candle — acceptable"})

        # ── FRESHNESS (max 3 points) ─────────────────────────────────
        fresh = zone.get("freshness", "FRESH")
        if fresh == "FRESH":
            points += 3
            breakdown.append({"criterion": "Freshness", "points": 3,
                "note": "Fresh zone — never tested before, maximum reliability"})
        elif fresh == "TESTED_ONCE":
            points += 1
            breakdown.append({"criterion": "Freshness", "points": 1,
                "note": "Tested once — still tradeable but weaker"})
        else:
            points += 0
            breakdown.append({"criterion": "Freshness", "points": 0,
                "note": "Tested twice — DO NOT TRADE this zone"})

        # ── BASE CANDLES (max 2 points) ───────────────────────────────
        base = zone.get("base_candles", 1)
        if 1 <= base <= 3:
            points += 2
            breakdown.append({"criterion": "Base candles", "points": 2,
                "note": f"{base} base candles — ideal, tight consolidation"})
        elif 4 <= base <= 5:
            points += 1
            breakdown.append({"criterion": "Base candles", "points": 1,
                "note": f"{base} base candles — acceptable"})
        else:
            points += 0
            breakdown.append({"criterion": "Base candles", "points": 0,
                "note": f"{base}+ base candles — too many, zone is weak"})

        # ── EMA IN ZONE (+2 points) ───────────────────────────────────
        if zone.get("ema_in_zone", False):
            points += 2
            breakdown.append({"criterion": "EMA in zone", "points": 2,
                "note": "20 EMA sitting inside zone — adds confluence"})

        # ── STOCHASTIC CONFIRMATION (+2 points) ──────────────────────
        if zone.get("stoch_confirm", False):
            points += 2
            breakdown.append({"criterion": "Stochastic", "points": 2,
                "note": "Stochastic oversold at demand / overbought at supply"})

        # ── OI WALL CONFIRMATION (+3 points) ─────────────────────────
        if zone.get("oi_wall", False):
            points += 3
            breakdown.append({"criterion": "OI wall", "points": 3,
                "note": "Massive OI at this strike — institutional money at level"})

        # ── PATTERN TYPE (+2 points for reversal, +1 for continuation)
        pattern = zone.get("pattern", "")
        if pattern in ["DBR", "RBD"]:
            points += 2
            breakdown.append({"criterion": "Pattern", "points": 2,
                "note": f"{pattern} — reversal pattern, strongest type"})
        elif pattern in ["RBR", "DBD"]:
            points += 1
            breakdown.append({"criterion": "Pattern", "points": 1,
                "note": f"{pattern} — continuation pattern, good"})

        # ── ZONE PROXIMITY — is price near this zone? ─────────────────
        proximal = zone.get("proximal", 0)
        zone_type = zone.get("type", "DEMAND")
        dist_pct = abs(spot - proximal) / spot * 100

        if dist_pct < 0.3:
            proximity = "AT_ZONE"
            prox_note = f"Price {dist_pct:.1f}% from zone — AT THE ZONE, act now"
        elif dist_pct < 0.8:
            proximity = "NEAR_ZONE"
            prox_note = f"Price {dist_pct:.1f}% from zone — approaching"
        elif dist_pct < 1.5:
            proximity = "APPROACHING"
            prox_note = f"Price {dist_pct:.1f}% from zone — watching"
        else:
            proximity = "FAR"
            prox_note = f"Price {dist_pct:.1f}% from zone — not relevant yet"

        # ── FINAL SCORE ───────────────────────────────────────────────
        max_points = 17
        pct_score  = round(points / max_points * 100)

        if points >= 12:
            grade = "A+ — Trade immediately"
        elif points >= 9:
            grade = "A — High quality setup"
        elif points >= 7:
            grade = "B — Tradeable (min score met)"
        elif points >= 5:
            grade = "C — Below minimum, wait"
        else:
            grade = "D — Do not trade"

        tradeable = points >= config.MIN_TRADE_SCORE

        zone_result = dict(zone)
        zone_result.update({
            "points":       points,
            "max_points":   max_points,
            "pct_score":    pct_score,
            "grade":        grade,
            "tradeable":    tradeable,
            "proximity":    proximity,
            "prox_note":    prox_note,
            "dist_pct":     round(dist_pct, 2),
            "breakdown":    breakdown,
        })
        return zone_result

    def calculate_curve_position(self, spot: float,
                                  support: float,
                                  resistance: float) -> dict:
        """
        Where is price on the curve between support and resistance?
        0.0 = at support (BUY CALL territory)
        1.0 = at resistance (BUY PUT territory)
        0.5 = middle (equilibrium)

        CRITICAL LOGIC:
        You do NOT wait for price to reach the zone.
        You trade NOW based on where price IS.

        Example:
          Spot=23900, Support=23500, Resistance=24000
          Position = (23900-23500)/(24000-23500) = 400/500 = 0.80
          → HIGH on curve → BUY PUT now
          → Price is close to resistance, will come down
        """
        if resistance <= support:
            return {"position": 0.5, "label": "INVALID_LEVELS",
                    "action": "WAIT", "reasoning": "Support above resistance — recheck levels"}

        total_range = resistance - support
        from_support = spot - support
        position = from_support / total_range
        position = max(0.0, min(1.0, position))

        # Distance from each level
        dist_from_support    = abs(spot - support)
        dist_from_resistance = abs(spot - resistance)
        dist_pct_support     = round(dist_from_support / spot * 100, 2)
        dist_pct_resistance  = round(dist_from_resistance / spot * 100, 2)

        if position >= config.CURVE_HIGH:
            label  = "HIGH_ON_CURVE"
            action = "BUY_PUT"
            reasoning = (
                f"Price {spot} is HIGH on curve — {position*100:.0f}% of the way "
                f"from support ({support}) to resistance ({resistance}). "
                f"Only {dist_pct_resistance:.1f}% away from resistance. "
                f"Resistance will push price down. BUY PUT now. "
                f"Target: support at {support}. "
                f"SL: above resistance {resistance + 50}."
            )
        elif position <= config.CURVE_LOW:
            label  = "LOW_ON_CURVE"
            action = "BUY_CALL"
            reasoning = (
                f"Price {spot} is LOW on curve — {position*100:.0f}% of the way "
                f"from support ({support}) to resistance ({resistance}). "
                f"Only {dist_pct_support:.1f}% away from support. "
                f"Support will push price up. BUY CALL now. "
                f"Target: resistance at {resistance}. "
                f"SL: below support {support - 50}."
            )
        else:
            label  = "EQUILIBRIUM"
            action = "CHECK_TREND"
            reasoning = (
                f"Price {spot} is in EQUILIBRIUM — {position*100:.0f}% between "
                f"support ({support}) and resistance ({resistance}). "
                f"No clear directional edge from position alone. "
                f"Check trend direction and sentiment to decide."
            )

        return {
            "position":             round(position, 3),
            "position_pct":         round(position * 100, 1),
            "label":                label,
            "action":               action,
            "reasoning":            reasoning,
            "support":              support,
            "resistance":           resistance,
            "spot":                 spot,
            "dist_from_support":    dist_from_support,
            "dist_from_resistance": dist_from_resistance,
            "dist_pct_support":     dist_pct_support,
            "dist_pct_resistance":  dist_pct_resistance,
            "range_points":         total_range,
        }

    def build_trade_levels(self, action: str, spot: float,
                            support: float, resistance: float,
                            vix: float = 15) -> dict:
        """
        Build exact entry / SL / target with FIXED 1:2 RR ratio.

        BUY CALL:
          Entry = slightly above spot (confirm upward momentum)
          SL    = below support distal
          Target = entry + 2 × risk  (1:2 ratio)

        BUY PUT:
          Entry = slightly below spot (confirm downward momentum)
          SL    = above resistance distal
          Target = entry - 2 × risk  (1:2 ratio)

        SL buffer increases slightly when VIX is high (wider markets)
        """
        vix_buffer = max(1.0, vix / 15)  # normal VIX=15 → buffer=1.0x

        if action == "BUY_CALL":
            entry  = round(spot + 5)
            sl     = round(support - (50 * vix_buffer))
            risk   = entry - sl
            target = round(entry + (risk * config.RR_RATIO))

        elif action == "BUY_PUT":
            entry  = round(spot - 5)
            sl     = round(resistance + (50 * vix_buffer))
            risk   = sl - entry
            target = round(entry - (risk * config.RR_RATIO))

        else:
            return {"action": "WAIT", "reason": "Equilibrium — no trade levels"}

        reward     = abs(target - entry)
        actual_rr  = round(reward / risk, 2) if risk > 0 else 0

        return {
            "action":       action,
            "entry":        entry,
            "stop_loss":    sl,
            "target":       target,
            "risk_points":  round(risk),
            "reward_points":round(reward),
            "rr_ratio":     actual_rr,
            "rr_label":     f"1:{actual_rr}",
            "rr_valid":     actual_rr >= config.RR_RATIO,
        }
