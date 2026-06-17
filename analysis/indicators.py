"""
analysis/indicators.py
───────────────────────
Technical indicators calculated from OHLC candle data.
  - 50 SMA (trend direction)
  - 20 EMA (dynamic support/resistance)
  - Stochastic (5,3,3) — oversold/overbought
  - RSI (14)
"""


class Indicators:

    def calculate(self, candles: list) -> dict:
        """
        candles = list of dicts with open/high/low/close/volume
        Returns all indicator values for the latest candle.
        """
        if len(candles) < 14:
            return self._empty()

        closes = [c["close"] for c in candles]
        highs  = [c["high"]  for c in candles]
        lows   = [c["low"]   for c in candles]

        sma50  = self._sma(closes, 50)
        ema20  = self._ema(closes, 20)
        stoch  = self._stochastic(highs, lows, closes, k=5, d=3)
        rsi    = self._rsi(closes, 14)
        spot   = closes[-1]

        # Trend from 50 SMA
        if spot > sma50 * 1.002:
            trend = "UPTREND"
        elif spot < sma50 * 0.998:
            trend = "DOWNTREND"
        else:
            trend = "SIDEWAYS"

        # Stochastic signal
        if stoch["k"] < 25:
            stoch_signal = "OVERSOLD"
        elif stoch["k"] > 75:
            stoch_signal = "OVERBOUGHT"
        else:
            stoch_signal = "NEUTRAL"

        # RSI signal
        if rsi < 35:
            rsi_signal = "OVERSOLD"
        elif rsi > 65:
            rsi_signal = "OVERBOUGHT"
        else:
            rsi_signal = "NEUTRAL"

        return {
            "sma50":        round(sma50, 2),
            "ema20":        round(ema20, 2),
            "stoch_k":      round(stoch["k"], 2),
            "stoch_d":      round(stoch["d"], 2),
            "stoch_signal": stoch_signal,
            "rsi":          round(rsi, 2),
            "rsi_signal":   rsi_signal,
            "trend":        trend,
            "price_vs_sma": round((spot - sma50) / sma50 * 100, 2),
            "price_vs_ema": round((spot - ema20) / ema20 * 100, 2),
        }

    def _sma(self, closes: list, period: int) -> float:
        if len(closes) < period:
            return closes[-1] if closes else 0
        return sum(closes[-period:]) / period

    def _ema(self, closes: list, period: int) -> float:
        if len(closes) < period:
            return closes[-1] if closes else 0
        k   = 2 / (period + 1)
        ema = sum(closes[:period]) / period
        for price in closes[period:]:
            ema = price * k + ema * (1 - k)
        return ema

    def _stochastic(self, highs, lows, closes,
                     k: int = 5, d: int = 3) -> dict:
        if len(closes) < k:
            return {"k": 50, "d": 50}
        k_values = []
        for i in range(k - 1, len(closes)):
            h = max(highs[i - k + 1: i + 1])
            l = min(lows[i  - k + 1: i + 1])
            if h == l:
                k_values.append(50)
            else:
                k_values.append((closes[i] - l) / (h - l) * 100)
        # Smooth K
        smooth_k = sum(k_values[-d:]) / min(d, len(k_values))
        # D line
        d_val    = smooth_k
        return {"k": smooth_k, "d": d_val}

    def _rsi(self, closes: list, period: int = 14) -> float:
        if len(closes) < period + 1:
            return 50
        deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
        gains  = [d if d > 0 else 0 for d in deltas]
        losses = [-d if d < 0 else 0 for d in deltas]
        avg_gain = sum(gains[-period:]) / period
        avg_loss = sum(losses[-period:]) / period
        if avg_loss == 0:
            return 100
        rs  = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return rsi

    def _empty(self) -> dict:
        return {
            "sma50": 0, "ema20": 0,
            "stoch_k": 50, "stoch_d": 50,
            "stoch_signal": "NEUTRAL",
            "rsi": 50, "rsi_signal": "NEUTRAL",
            "trend": "SIDEWAYS",
            "price_vs_sma": 0, "price_vs_ema": 0,
        }
