"""
analysis/sentiment_engine.py
─────────────────────────────────────────────────────────────────────
SENTIMENT ENGINE
Scores market sentiment from -100 (extreme bearish) to +100 (extreme bullish)

Positive = supports BUY CALL
Negative = supports BUY PUT
Near zero = check curve position and trend

CRITICAL RULE:
  Negative sentiment + price at/near support  = BUY PUT (support will break)
  Positive sentiment + price at/near resistance = BUY CALL (resistance will break)
  Never just WAIT when there is a clear directional sentiment.
─────────────────────────────────────────────────────────────────────
"""

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class SentimentEngine:

    def score(self, data: dict) -> dict:
        """
        Score all sentiment factors and return final score + breakdown.

        Input data dict keys:
            vix, vix_change_pct
            pcr_oi, pcr_change
            ce_oi_change, pe_oi_change
            fii_net, dii_net          (crore)
            sgx_nifty_change_pct
            dow_futures_change_pct
            dxy_change_pct
            crude_price, crude_change_pct
            usdinr, usdinr_change
            geopolitical              (WAR / TENSION / CRISIS / NONE)
            event_today               (RBI / BUDGET / FED / RESULTS / NONE)
            user_sentiment            (POSITIVE / NEGATIVE / NEUTRAL) ← your 9AM input
            nifty_change_pct
            nifty_open_gap_pct
            candle_pattern            (HAMMER / SHOOTING_STAR / DOJI / BULLISH / BEARISH)
            volume_vs_avg             (1.0 = average, 1.5 = 50% above average)
        """
        score  = 0
        factors = []
        override = None   # Hard override for extreme events

        # ── USER MORNING SENTIMENT (9 AM input — highest weight) ────
        user = data.get("user_sentiment", "NEUTRAL").upper()
        if user == "POSITIVE":
            score += 20
            factors.append({"factor": "Your morning read", "score": +20,
                "reason": "You assessed POSITIVE sentiment at market open"})
        elif user == "NEGATIVE":
            score -= 20
            factors.append({"factor": "Your morning read", "score": -20,
                "reason": "You assessed NEGATIVE sentiment at market open"})
        else:
            factors.append({"factor": "Your morning read", "score": 0,
                "reason": "Neutral — system decides from data"})

        # ── GEOPOLITICAL (critical — can override everything) ────────
        geo = data.get("geopolitical", "NONE").upper()
        if geo == "WAR":
            score -= 50
            override = "STRONG_BEAR"
            factors.append({"factor": "Geopolitical", "score": -50,
                "reason": "WAR declared — all supports will fail. Only buy PUTs. "
                          "Do not buy calls under any circumstances."})
        elif geo == "CRISIS":
            score -= 35
            override = "STRONG_BEAR"
            factors.append({"factor": "Geopolitical", "score": -35,
                "reason": "Global crisis — defensive mode only. Buy PUTs on any bounce."})
        elif geo == "TENSION":
            score -= 20
            factors.append({"factor": "Geopolitical", "score": -20,
                "reason": "Military tension — prefer PUTs, be cautious with calls."})

        # ── SCHEDULED EVENTS ─────────────────────────────────────────
        event = data.get("event_today", "NONE").upper()
        if event == "BUDGET":
            score -= 10
            factors.append({"factor": "Event", "score": -10,
                "reason": "Budget day — wait till 11 AM after initial reaction. "
                          "High volatility. Widen SL by 50%."})
        elif event == "RBI":
            score -= 8
            factors.append({"factor": "Event", "score": -8,
                "reason": "RBI policy day — wait till announcement + 30 min. "
                          "Do not trade before 12 PM."})
        elif event == "FED":
            score -= 6
            factors.append({"factor": "Event", "score": -6,
                "reason": "Fed meeting day — US decision affects global sentiment. "
                          "Be cautious with overnight positions."})
        elif event == "RESULTS":
            score -= 4
            factors.append({"factor": "Event", "score": -4,
                "reason": "Result season — individual heavyweights can move index. "
                          "Check Reliance, HDFC, Infosys results specifically."})

        # ── VIX ──────────────────────────────────────────────────────
        vix     = data.get("vix", 15)
        vix_chg = data.get("vix_change_pct", 0)

        if vix < 12:
            s = +15
            r = f"VIX {vix:.1f} — extreme calm, very cheap options, ideal buy environment"
        elif vix < 15:
            s = +10
            r = f"VIX {vix:.1f} — calm market, buy options are cheap"
        elif vix < 18:
            s = +3
            r = f"VIX {vix:.1f} — normal range, neutral"
        elif vix < 22:
            s = -8
            r = f"VIX {vix:.1f} — elevated fear, options expensive, be selective"
        elif vix < 27:
            s = -15
            r = f"VIX {vix:.1f} — high fear, bearish environment"
        else:
            s = -20
            r = f"VIX {vix:.1f} — extreme fear, panic selling likely"
        score += s
        factors.append({"factor": "India VIX level", "score": s, "reason": r})

        if vix_chg < -4:
            s = +10; r = f"VIX falling {vix_chg:.1f}% fast — fear rapidly reducing, bullish"
        elif vix_chg < -2:
            s = +5;  r = f"VIX falling {vix_chg:.1f}% — positive"
        elif vix_chg > 8:
            s = -15; r = f"VIX spiking {vix_chg:.1f}% — panic entering market, buy PUTs"
        elif vix_chg > 4:
            s = -8;  r = f"VIX rising {vix_chg:.1f}% — fear increasing"
        elif vix_chg > 2:
            s = -4;  r = f"VIX rising {vix_chg:.1f}% — mild caution"
        else:
            s = 0;   r = f"VIX change {vix_chg:.1f}% — stable"
        score += s
        factors.append({"factor": "VIX direction", "score": s, "reason": r})

        # ── PCR ───────────────────────────────────────────────────────
        pcr     = data.get("pcr_oi", 1.0)
        pcr_chg = data.get("pcr_change", 0)

        if pcr > 1.5:
            s = +15; r = f"PCR {pcr:.2f} — extreme put writing, support very strong"
        elif pcr > 1.3:
            s = +10; r = f"PCR {pcr:.2f} — strong put writing, support holds"
        elif pcr > 1.1:
            s = +5;  r = f"PCR {pcr:.2f} — mild bullish bias"
        elif pcr > 0.9:
            s = 0;   r = f"PCR {pcr:.2f} — neutral"
        elif pcr > 0.7:
            s = -7;  r = f"PCR {pcr:.2f} — call writers dominant, bearish"
        else:
            s = -12; r = f"PCR {pcr:.2f} — heavy call writing, resistance strong"
        score += s
        factors.append({"factor": "PCR (OI)", "score": s, "reason": r})

        if pcr_chg > 0.15:
            s = +5;  r = "PCR rising fast — put writers increasing bullish bets aggressively"
        elif pcr_chg < -0.15:
            s = -5;  r = "PCR falling fast — put writers exiting, support weakening"
        else:
            s = 0;   r = f"PCR change {pcr_chg:.2f} — stable"
        score += s
        factors.append({"factor": "PCR direction", "score": s, "reason": r})

        # ── OI BUILDUP ────────────────────────────────────────────────
        ce_chg = data.get("ce_oi_change", 0)
        pe_chg = data.get("pe_oi_change", 0)

        if pe_chg > 0 and ce_chg < 0:
            s = +12; r = "PE buildup + CE unwinding — strong bullish OI signal"
        elif pe_chg > 50000 and ce_chg > 0:
            s = +4;  r = "PE building faster than CE — mild bullish"
        elif ce_chg > 0 and pe_chg < 0:
            s = -12; r = "CE buildup + PE unwinding — strong bearish OI signal"
        elif ce_chg > 50000 and pe_chg > 0:
            s = -4;  r = "CE building faster than PE — mild bearish"
        elif pe_chg < 0 and ce_chg < 0:
            s = -3;  r = "Both CE and PE unwinding — uncertainty, possible reversal"
        else:
            s = +2;  r = "Both building — range bound market"
        score += s
        factors.append({"factor": "OI buildup", "score": s, "reason": r})

        # ── FII / DII ─────────────────────────────────────────────────
        fii = data.get("fii_net", 0)
        dii = data.get("dii_net", 0)

        # FII is the most important institutional signal
        if fii > 4000:
            s = +20; r = f"FII buying ₹{fii:.0f}Cr — massive institutional buying, supports WILL hold"
        elif fii > 2000:
            s = +13; r = f"FII buying ₹{fii:.0f}Cr — strong institutional support"
        elif fii > 500:
            s = +6;  r = f"FII buying ₹{fii:.0f}Cr — mild institutional buying"
        elif fii > -500:
            s = 0;   r = f"FII flat ₹{fii:.0f}Cr — no strong institutional signal"
        elif fii > -2000:
            s = -8;  r = f"FII selling ₹{abs(fii):.0f}Cr — institutional pressure on supports"
        elif fii > -4000:
            s = -15; r = f"FII selling ₹{abs(fii):.0f}Cr — heavy selling, supports likely to break"
        else:
            s = -22; r = (f"FII HEAVY selling ₹{abs(fii):.0f}Cr — "
                         "retail put writers CANNOT hold support against this. "
                         "Support WILL break. BUY PUT.")
        score += s
        factors.append({"factor": "FII activity", "score": s, "reason": r})

        if dii > 2000:
            s = +8;  r = f"DII buying ₹{dii:.0f}Cr — domestic institutions providing support"
        elif dii > 500:
            s = +3;  r = f"DII buying ₹{dii:.0f}Cr — mild domestic support"
        elif dii < -2000:
            s = -8;  r = f"DII selling ₹{abs(dii):.0f}Cr — domestic institutions also exiting"
        else:
            s = 0;   r = "DII neutral"
        score += s
        factors.append({"factor": "DII activity", "score": s, "reason": r})

        # ── GLOBAL MARKETS ────────────────────────────────────────────
        sgx = data.get("sgx_nifty_change_pct", 0)
        dow = data.get("dow_futures_change_pct", 0)
        dxy = data.get("dxy_change_pct", 0)

        if sgx > 0.8:
            s = +10; r = f"SGX Nifty +{sgx:.1f}% — strong positive global cue"
        elif sgx > 0.3:
            s = +5;  r = f"SGX Nifty +{sgx:.1f}% — positive pre-market cue"
        elif sgx < -0.8:
            s = -10; r = f"SGX Nifty {sgx:.1f}% — gap down expected, supports at risk"
        elif sgx < -0.3:
            s = -5;  r = f"SGX Nifty {sgx:.1f}% — negative cue"
        else:
            s = 0;   r = f"SGX Nifty {sgx:.1f}% — flat"
        score += s
        factors.append({"factor": "SGX Nifty", "score": s, "reason": r})

        if dow > 0.8:
            s = +8;  r = "Dow futures strongly positive — global risk-on"
        elif dow > 0.3:
            s = +4;  r = "Dow futures positive — mild global support"
        elif dow < -0.8:
            s = -8;  r = "Dow futures negative — global risk-off, India will follow"
        elif dow < -0.3:
            s = -4;  r = "Dow futures slightly negative"
        else:
            s = 0;   r = "Dow futures flat"
        score += s
        factors.append({"factor": "Dow futures", "score": s, "reason": r})

        # DXY — rising dollar = bad for India (FII exits)
        if dxy > 0.8:
            s = -10; r = f"DXY +{dxy:.1f}% — dollar strengthening fast, rupee weakens, FII will exit"
        elif dxy > 0.3:
            s = -5;  r = f"DXY +{dxy:.1f}% — mild dollar strength, some FII pressure"
        elif dxy < -0.8:
            s = +8;  r = f"DXY {dxy:.1f}% — dollar weakening, rupee strong, FII inflows likely"
        elif dxy < -0.3:
            s = +4;  r = f"DXY {dxy:.1f}% — mild dollar weakness, positive for India"
        else:
            s = 0;   r = "DXY flat"
        score += s
        factors.append({"factor": "Dollar index", "score": s, "reason": r})

        # ── CRUDE OIL ─────────────────────────────────────────────────
        crude     = data.get("crude_price", 80)
        crude_chg = data.get("crude_change_pct", 0)

        if crude > 100:
            s = -15; r = f"Crude ${crude:.0f} — very high, serious inflation risk for India"
        elif crude > 90:
            s = -8;  r = f"Crude ${crude:.0f} — elevated, negative for India CAD"
        elif crude > 85:
            s = -4;  r = f"Crude ${crude:.0f} — slightly high"
        elif crude < 70:
            s = +10; r = f"Crude ${crude:.0f} — very low, excellent for India"
        elif crude < 78:
            s = +5;  r = f"Crude ${crude:.0f} — comfortable range, positive"
        else:
            s = 0;   r = f"Crude ${crude:.0f} — neutral range"
        score += s
        factors.append({"factor": "Crude oil", "score": s, "reason": r})

        if crude_chg > 4:
            s = -8;  r = f"Crude spiking +{crude_chg:.1f}% today — sudden cost shock"
            score += s
            factors.append({"factor": "Crude spike", "score": s, "reason": r})

        # ── RUPEE ─────────────────────────────────────────────────────
        usdinr_chg = data.get("usdinr_change", 0)
        usdinr     = data.get("usdinr", 83)

        if usdinr > 86:
            s = -8;  r = f"Rupee at {usdinr:.1f} — very weak rupee, FII returns eroded"
        elif usdinr > 84.5:
            s = -4;  r = f"Rupee at {usdinr:.1f} — weak rupee, mild negative"
        elif usdinr < 82:
            s = +6;  r = f"Rupee at {usdinr:.1f} — strong rupee, FII favorable"
        else:
            s = 0;   r = f"Rupee at {usdinr:.1f} — normal range"
        score += s
        factors.append({"factor": "Rupee", "score": s, "reason": r})

        # ── CANDLE PATTERN AT ZONE ────────────────────────────────────
        candle = data.get("candle_pattern", "NONE").upper()
        vol    = data.get("volume_vs_avg", 1.0)

        if candle == "HAMMER":
            s = +10; r = "Hammer candle at support — buyers rejecting lower prices, reversal signal"
        elif candle == "BULLISH_ENGULF":
            s = +12; r = "Bullish engulfing — strong reversal, high conviction buy signal"
        elif candle == "SHOOTING_STAR":
            s = -10; r = "Shooting star at resistance — sellers rejecting higher prices, reversal signal"
        elif candle == "BEARISH_ENGULF":
            s = -12; r = "Bearish engulfing — strong reversal, high conviction sell/put signal"
        elif candle == "DOJI":
            s = 0;   r = "Doji — indecision, wait for next candle to confirm direction"
        elif candle == "BULLISH":
            s = +5;  r = "Bullish candle — positive momentum"
        elif candle == "BEARISH":
            s = -5;  r = "Bearish candle — negative momentum"
        else:
            s = 0;   r = "No specific candle pattern"
        score += s
        factors.append({"factor": "Candle pattern", "score": s, "reason": r})

        # Volume confirmation
        if vol > 1.8 and candle in ["HAMMER", "BULLISH_ENGULF"]:
            s = +8;  r = f"Volume {vol:.1f}x average on bullish candle — strong institutional confirmation"
            score += s
            factors.append({"factor": "Volume confirm", "score": s, "reason": r})
        elif vol > 1.8 and candle in ["SHOOTING_STAR", "BEARISH_ENGULF"]:
            s = -8;  r = f"Volume {vol:.1f}x average on bearish candle — strong selling pressure"
            score += s
            factors.append({"factor": "Volume confirm", "score": s, "reason": r})
        elif vol < 0.5:
            s = -3;  r = "Low volume — weak conviction in current move"
            score += s
            factors.append({"factor": "Volume", "score": s, "reason": r})

        # ── INTRADAY GAP ──────────────────────────────────────────────
        gap = data.get("nifty_open_gap_pct", 0)

        if gap > 1.5:
            s = +8;  r = f"Gap up {gap:.1f}% — strong positive sentiment at open"
        elif gap > 0.5:
            s = +4;  r = f"Gap up {gap:.1f}% — mild positive open"
        elif gap < -1.5:
            s = -8;  r = f"Gap down {gap:.1f}% — strong negative sentiment at open"
        elif gap < -0.5:
            s = -4;  r = f"Gap down {gap:.1f}% — mild negative open"
        else:
            s = 0;   r = "Flat open — no gap"
        score += s
        if s != 0:
            factors.append({"factor": "Opening gap", "score": s, "reason": r})

        # ── CLAMP SCORE ────────────────────────────────────────────────
        score = max(-100, min(100, score))

        # ── SENTIMENT LABEL ────────────────────────────────────────────
        if score >= config.SENTIMENT_STRONG_BULL:
            label = "STRONG_BULLISH"
        elif score >= config.SENTIMENT_BULL:
            label = "BULLISH"
        elif score <= config.SENTIMENT_STRONG_BEAR:
            label = "STRONG_BEARISH"
        elif score <= config.SENTIMENT_BEAR:
            label = "BEARISH"
        else:
            label = "NEUTRAL"

        return {
            "score":    round(score, 1),
            "label":    label,
            "override": override,
            "factors":  factors,
            "summary":  self._summarize(score, label, override, factors),
        }

    def _summarize(self, score, label, override, factors) -> str:
        top = sorted(factors, key=lambda x: abs(x["score"]), reverse=True)[:3]
        top_text = " | ".join(f["reason"] for f in top)
        return (f"Sentiment score: {score:+.0f} ({label}). "
                f"Key drivers: {top_text}"
                + (f" OVERRIDE: {override}" if override else ""))
