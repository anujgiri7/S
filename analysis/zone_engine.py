"""
analysis/zone_engine.py
────────────────────────
Detects Supply and Demand zones from OHLC candle data.

Zone patterns:
  DBR = Drop Base Rally  → Demand zone (reversal)
  RBR = Rally Base Rally → Demand zone (continuation)
  RBD = Rally Base Drop  → Supply zone (reversal)
  DBD = Drop Base Drop   → Supply zone (continuation)

A base candle = small body, range less than 50% of average candle size
An exciting candle = large body, range more than 50% of average candle size
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class ZoneEngine:

    def __init__(self, candles: list):
        """
        candles = list of dicts:
        [{"open":100, "high":105, "low":98, "close":104,
          "volume":100000, "date":"2024-12-26"}, ...]
        Sorted oldest to newest.
        """
        self.candles = candles
        self.avg_range = self._avg_range()

    def _avg_range(self) -> float:
        if not self.candles:
            return 50
        ranges = [c["high"] - c["low"] for c in self.candles]
        return sum(ranges) / len(ranges) if ranges else 50

    def _is_base(self, candle: dict) -> bool:
        body = abs(candle["close"] - candle["open"])
        return body < self.avg_range * 0.4

    def _is_exciting(self, candle: dict) -> bool:
        body = abs(candle["close"] - candle["open"])
        body_pct = body / (candle["high"] - candle["low"]) if (candle["high"] - candle["low"]) > 0 else 0
        return body > self.avg_range * 0.5 and body_pct > 0.5

    def _is_bullish(self, candle: dict) -> bool:
        return candle["close"] > candle["open"]

    def _is_bearish(self, candle: dict) -> bool:
        return candle["close"] < candle["open"]

    def find_zones(self) -> dict:
        """Find all demand and supply zones in candle data."""
        demand_zones = []
        supply_zones = []

        candles = self.candles
        n = len(candles)

        for i in range(1, n - 1):
            prev  = candles[i - 1]
            curr  = candles[i]
            nxt   = candles[i + 1] if i + 1 < n else None

            if not nxt:
                continue

            # ── DBR — Drop Base Rally (Demand) ───────────────────────
            if (self._is_bearish(prev) and
                    self._is_base(curr) and
                    self._is_exciting(nxt) and self._is_bullish(nxt)):
                zone = self._build_zone(
                    zone_type="DEMAND",
                    pattern="DBR",
                    base_candle=curr,
                    legout_candle=nxt,
                    index=i,
                )
                demand_zones.append(zone)

            # ── RBR — Rally Base Rally (Demand continuation) ─────────
            elif (self._is_bullish(prev) and
                      self._is_base(curr) and
                      self._is_exciting(nxt) and self._is_bullish(nxt)):
                zone = self._build_zone(
                    zone_type="DEMAND",
                    pattern="RBR",
                    base_candle=curr,
                    legout_candle=nxt,
                    index=i,
                )
                demand_zones.append(zone)

            # ── RBD — Rally Base Drop (Supply) ───────────────────────
            elif (self._is_bullish(prev) and
                      self._is_base(curr) and
                      self._is_exciting(nxt) and self._is_bearish(nxt)):
                zone = self._build_zone(
                    zone_type="SUPPLY",
                    pattern="RBD",
                    base_candle=curr,
                    legout_candle=nxt,
                    index=i,
                )
                supply_zones.append(zone)

            # ── DBD — Drop Base Drop (Supply continuation) ───────────
            elif (self._is_bearish(prev) and
                      self._is_base(curr) and
                      self._is_exciting(nxt) and self._is_bearish(nxt)):
                zone = self._build_zone(
                    zone_type="SUPPLY",
                    pattern="DBD",
                    base_candle=curr,
                    legout_candle=nxt,
                    index=i,
                )
                supply_zones.append(zone)

        # Sort by recency — newest first
        demand_zones.sort(key=lambda x: x["index"], reverse=True)
        supply_zones.sort(key=lambda x: x["index"], reverse=True)

        return {
            "demand_zones": demand_zones,
            "supply_zones": supply_zones,
            "total_found": len(demand_zones) + len(supply_zones),
        }

    def _build_zone(self, zone_type, pattern, base_candle,
                    legout_candle, index) -> dict:
        """Build zone dict with proximal and distal lines."""
        body_size = abs(legout_candle["close"] - legout_candle["open"])
        body_pct  = round(body_size / (legout_candle["high"] - legout_candle["low"])
                          if (legout_candle["high"] - legout_candle["low"]) > 0 else 0, 2)

        # Legout strength
        gap = legout_candle["open"] != base_candle["close"]
        if gap:
            legout_str = "GAP"
        elif body_pct >= 0.65:
            legout_str = "TWO_CANDLES"
        else:
            legout_str = "ONE_CANDLE"

        if zone_type == "DEMAND":
            proximal = max(base_candle["open"], base_candle["close"])
            distal   = min(base_candle["open"], base_candle["close"])
        else:
            proximal = min(base_candle["open"], base_candle["close"])
            distal   = max(base_candle["open"], base_candle["close"])

        return {
            "type":          zone_type,
            "pattern":       pattern,
            "proximal":      round(proximal, 2),
            "distal":        round(distal, 2),
            "legout":        legout_str,
            "legout_body_pct": body_pct,
            "base_candles":  1,
            "freshness":     "FRESH",
            "index":         index,
            "date":          base_candle.get("date", ""),
            "ema_in_zone":   False,
            "stoch_confirm": False,
            "oi_wall":       False,
        }

    def get_nearest_zone(self, spot: float, zones: list,
                          zone_type: str) -> dict:
        """Get the nearest untested zone to current price."""
        relevant = []
        for z in zones:
            if zone_type == "DEMAND" and z["proximal"] < spot:
                relevant.append(z)
            elif zone_type == "SUPPLY" and z["proximal"] > spot:
                relevant.append(z)

        if not relevant:
            return {}

        # Sort by distance to spot
        relevant.sort(key=lambda x: abs(x["proximal"] - spot))
        return relevant[0]
