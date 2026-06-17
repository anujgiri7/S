"""
analysis/option_chain.py
─────────────────────────
Option chain processor — PCR, Max Pain, OI S/R, OI Buildup.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config


class OptionChainProcessor:

    def __init__(self, raw_data: dict, spot_price: float):
        self.raw      = raw_data
        self.spot     = spot_price
        self.records  = raw_data.get("records", {})
        self.expiry_dates = self.records.get("expiryDates", [])
        self.data     = self.records.get("data", [])

    def get_nearest_expiry(self) -> str:
        return self.expiry_dates[0] if self.expiry_dates else ""

    def get_atm_strike(self) -> int:
        return round(self.spot / 50) * 50

    def get_oi_data(self, expiry: str = None) -> list:
        if not expiry:
            expiry = self.get_nearest_expiry()
        strikes = {}
        for entry in self.data:
            if entry.get("expiryDate") != expiry:
                continue
            s = entry.get("strikePrice", 0)
            if s not in strikes:
                strikes[s] = {"strike": s, "CE_OI": 0, "CE_changeOI": 0,
                               "CE_volume": 0, "CE_IV": 0, "CE_ltp": 0,
                               "PE_OI": 0, "PE_changeOI": 0,
                               "PE_volume": 0, "PE_IV": 0, "PE_ltp": 0}
            ce = entry.get("CE") or {}
            pe = entry.get("PE") or {}
            # Use explicit key presence rather than truthiness so an entry
            # with only OI data (lastPrice=0) is not silently skipped.
            if "lastPrice" in ce or "openInterest" in ce:
                strikes[s].update({
                    "CE_OI":       ce.get("openInterest", 0) or 0,
                    "CE_changeOI": ce.get("changeinOpenInterest", 0) or 0,
                    "CE_volume":   ce.get("totalTradedVolume", 0) or 0,
                    "CE_IV":       ce.get("impliedVolatility", 0) or 0,
                    "CE_ltp":      ce.get("lastPrice", 0) or 0,
                })
            if "lastPrice" in pe or "openInterest" in pe:
                strikes[s].update({
                    "PE_OI":       pe.get("openInterest", 0) or 0,
                    "PE_changeOI": pe.get("changeinOpenInterest", 0) or 0,
                    "PE_volume":   pe.get("totalTradedVolume", 0) or 0,
                    "PE_IV":       pe.get("impliedVolatility", 0) or 0,
                    "PE_ltp":      pe.get("lastPrice", 0) or 0,
                })
        return sorted(strikes.values(), key=lambda x: x["strike"])

    def compute_pcr(self, oi_data: list) -> dict:
        total_ce = sum(s["CE_OI"] for s in oi_data)
        total_pe = sum(s["PE_OI"] for s in oi_data)
        total_ce_vol = sum(s["CE_volume"] for s in oi_data)
        total_pe_vol = sum(s["PE_volume"] for s in oi_data)
        pcr_oi  = round(total_pe / total_ce, 3) if total_ce > 0 else 0
        pcr_vol = round(total_pe_vol / total_ce_vol, 3) if total_ce_vol > 0 else 0
        if pcr_oi > config.PCR_BULL:
            signal = "BULLISH"
        elif pcr_oi < config.PCR_BEAR:
            signal = "BEARISH"
        else:
            signal = "NEUTRAL"
        return {"pcr_oi": pcr_oi, "pcr_volume": pcr_vol,
                "total_ce_oi": total_ce, "total_pe_oi": total_pe, "signal": signal}

    def find_max_pain(self, oi_data: list) -> int:
        strikes = [s["strike"] for s in oi_data]
        min_pain, max_pain_strike = float("inf"), 0
        for test in strikes:
            pain = sum(
                (test - s["strike"]) * s["CE_OI"] if test > s["strike"] else 0
                for s in oi_data
            ) + sum(
                (s["strike"] - test) * s["PE_OI"] if test < s["strike"] else 0
                for s in oi_data
            )
            if pain < min_pain:
                min_pain, max_pain_strike = pain, test
        return max_pain_strike

    def find_support_resistance_oi(self, oi_data: list) -> dict:
        near = [s for s in oi_data if abs(s["strike"] - self.spot) / self.spot <= 0.05]
        if not near:
            near = oi_data
        top_ce = sorted(near, key=lambda x: x["CE_OI"], reverse=True)[:3]
        top_pe = sorted(near, key=lambda x: x["PE_OI"], reverse=True)[:3]
        return {
            "resistance_strikes": [s["strike"] for s in top_ce],
            "support_strikes":    [s["strike"] for s in top_pe],
            "strongest_resistance": top_ce[0]["strike"] if top_ce else 0,
            "strongest_support":    top_pe[0]["strike"] if top_pe else 0,
        }

    def detect_oi_buildup(self, oi_data: list) -> dict:
        atm = self.get_atm_strike()
        atm_data = next((s for s in oi_data if s["strike"] == atm), None)
        if not atm_data:
            return {"signals": []}
        ce_chg = atm_data["CE_changeOI"]
        pe_chg = atm_data["PE_changeOI"]
        signals = []
        if pe_chg > 0 and ce_chg < 0:
            signals.append("BULLISH: PE buildup + CE unwinding at ATM")
        if ce_chg > 0 and pe_chg < 0:
            signals.append("BEARISH: CE buildup + PE unwinding at ATM")
        if ce_chg > 0 and pe_chg > 0:
            signals.append("SIDEWAYS: Both CE & PE building — range bound")
        if ce_chg < 0 and pe_chg < 0:
            signals.append("UNCERTAIN: Both unwinding — possible reversal")
        return {"atm_strike": atm, "ce_oi_change": ce_chg,
                "pe_oi_change": pe_chg, "signals": signals}