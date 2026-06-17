"""
data/candle_builder.py
───────────────────────
Fetches OHLC candle data from Zerodha Kite API.
Used for zone detection, indicators, and trend analysis.

Timeframes used:
  15minute  → execution timeframe (entry signals)
  75minute  → intermediate trend
  day       → overall trend and major zones
  week      → location on curve (big picture)
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from datetime import datetime, timedelta
import pytz
import logging

log = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

# Nifty 50 instrument token on NSE
NIFTY_TOKEN = 256265


class CandleBuilder:

    def __init__(self, kite=None):
        self.kite = kite

    def fetch(self, interval: str, days_back: int = 30) -> list:
        """
        Fetch candles for Nifty 50.

        interval options:
          "5minute", "15minute", "60minute", "day", "week"

        Returns list of dicts:
          [{"date":"2024-12-26","open":24000,"high":24100,
            "low":23950,"close":24080,"volume":123456}, ...]
        """
        if not self.kite:
            log.warning("Kite not connected — returning empty candles")
            return []

        try:
            ist_now = datetime.now(IST)
            from_dt = ist_now - timedelta(days=days_back)

            data = self.kite.historical_data(
                instrument_token = NIFTY_TOKEN,
                from_date        = from_dt.strftime("%Y-%m-%d"),
                to_date          = ist_now.strftime("%Y-%m-%d"),
                interval         = interval,
                continuous       = False,
                oi               = False,
            )

            candles = []
            for row in data:
                candles.append({
                    "date":   str(row["date"])[:10],
                    "open":   float(row["open"]),
                    "high":   float(row["high"]),
                    "low":    float(row["low"]),
                    "close":  float(row["close"]),
                    "volume": int(row["volume"]),
                })

            log.info(f"Fetched {len(candles)} {interval} candles")
            return candles

        except Exception as e:
            log.error(f"Candle fetch failed ({interval}): {e}")
            return []

    def fetch_all_timeframes(self) -> dict:
        """Fetch all timeframes needed for GTF analysis."""
        return {
            "15min":  self.fetch("15minute", days_back=10),
            "75min":  self.fetch("60minute", days_back=20),
            "daily":  self.fetch("day",      days_back=90),
            "weekly": self.fetch("week",     days_back=365),
        }

    def get_current_candle(self, interval: str = "15minute") -> dict:
        """Get the most recent candle."""
        candles = self.fetch(interval, days_back=3)
        if candles:
            return candles[-1]
        return {}

    def detect_gap(self, candles: list) -> dict:
        """Detect gap between yesterday's close and today's open."""
        if len(candles) < 2:
            return {"gap": False, "gap_pct": 0, "gap_type": "NONE"}

        prev_close  = candles[-2]["close"]
        today_open  = candles[-1]["open"]
        gap_pct     = (today_open - prev_close) / prev_close * 100

        if gap_pct > 0.5:
            gap_type = "GAP_UP"
        elif gap_pct < -0.5:
            gap_type = "GAP_DOWN"
        else:
            gap_type = "FLAT"

        return {
            "gap":       abs(gap_pct) > 0.5,
            "gap_pct":   round(gap_pct, 2),
            "gap_type":  gap_type,
            "prev_close":prev_close,
            "today_open":today_open,
        }

    def detect_candle_pattern(self, candle: dict) -> str:
        """
        Detect candle pattern from a single candle.
        Returns pattern name string.
        """
        o = candle["open"]
        h = candle["high"]
        l = candle["low"]
        c = candle["close"]

        body       = abs(c - o)
        total      = h - l
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l

        if total == 0:
            return "DOJI"

        body_pct       = body / total
        upper_wick_pct = upper_wick / total
        lower_wick_pct = lower_wick / total

        # Doji — very small body
        if body_pct < 0.1:
            return "DOJI"

        # Hammer — small body at top, long lower wick, bullish reversal
        if (lower_wick_pct > 0.6 and body_pct < 0.3
                and upper_wick_pct < 0.1):
            return "HAMMER"

        # Shooting star — small body at bottom, long upper wick, bearish reversal
        if (upper_wick_pct > 0.6 and body_pct < 0.3
                and lower_wick_pct < 0.1):
            return "SHOOTING_STAR"

        # Bullish engulfing — large bullish body
        if c > o and body_pct > 0.7:
            return "BULLISH_ENGULF"

        # Bearish engulfing — large bearish body
        if c < o and body_pct > 0.7:
            return "BEARISH_ENGULF"

        # Regular bullish
        if c > o and body_pct > 0.4:
            return "BULLISH"

        # Regular bearish
        if c < o and body_pct > 0.4:
            return "BEARISH"

        return "NEUTRAL"
