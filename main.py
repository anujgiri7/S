"""
main.py — NIFTY BOT MASTER CONTROLLER
─────────────────────────────────────────────────────
HOW TO RUN EVERY MORNING:
  1. cd C:/Users/anujg/nifty_bot
  2. venv/Scripts/activate
  3. python broker/zerodha_login.py
  4. python main.py
  5. Open http://localhost:5000
  6. Submit zones + sentiment by 9:00 AM
─────────────────────────────────────────────────────
"""
import sys, time, threading, logging
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
from datetime import datetime
import pytz, schedule
import config

from data.nse_fetcher import NiftyDataFetcher
from data.candle_builder import CandleBuilder
from data.macro_fetcher import MacroFetcher
from analysis.option_chain import OptionChainProcessor
from analysis.vix_analyzer import VIXAnalyzer
from analysis.zone_scorer import ZoneScorer
from analysis.zone_input import (get_zones, zones_submitted_today,
                                  get_active_demand_zones, get_active_supply_zones,
                                  get_nearest_zone_to_price, build_zone_summary,
                                  is_trading_enabled, disable_trading)
from analysis.indicators import Indicators
from analysis.sentiment_engine import SentimentEngine
from analysis.morning_input import get_morning_input, is_no_trade_day
from analysis.expiry_selector import select_expiry, select_strike
from analysis.claude_brain import ClaudeBrain
from risk.risk_gate import RiskGate
from monitor.logger import TradeLogger
from monitor.position_monitor import PositionMonitor
from monitor.paper_trader import PaperTrader
from monitor.dashboard_server import run_dashboard, update_state, set_logger, set_paper_trader, set_position_monitor, set_scan_trigger, set_zerodha_connected
from monitor.notifier import Notifier

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout),
              logging.FileHandler(str(config.BOT_LOG), encoding='utf-8')]
)
log = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

# ── Global instances ──────────────────────────────────────────────────
nse_fetcher    = NiftyDataFetcher()
macro_fetcher  = MacroFetcher()
sentiment_eng  = SentimentEngine()
zone_scorer    = ZoneScorer()
indic_calc     = Indicators()
brain          = ClaudeBrain()
risk_gate      = RiskGate()
logger         = TradeLogger()
notifier       = Notifier()
kite_instance  = None
order_mgr      = None
candle_builder = None
pos_monitor    = None
paper_trader   = None
_prev_atm_ce      = 0.0
_prev_atm_pe      = 0.0
_last_claude_call = 0.0   # epoch seconds of last successful Claude API call
_last_decision    = None  # cached decision returned when interval not yet elapsed
_active_positions = []    # list of open live position dicts; cash governs new entries


def is_market_open():
    now = datetime.now(IST)
    if now.weekday() >= 5: return False
    t = now.strftime("%H:%M")
    return config.MARKET_OPEN <= t <= config.MARKET_CLOSE

def is_tradeable_time():
    t = datetime.now(IST).strftime("%H:%M")
    return config.NO_TRADE_OPEN <= t <= config.NO_TRADE_CLOSE

def get_day():
    return ["MONDAY","TUESDAY","WEDNESDAY","THURSDAY",
            "FRIDAY","SATURDAY","SUNDAY"][datetime.now(IST).weekday()]

def is_sideways(daily_candles, threshold=0.8):
    if len(daily_candles) < 3:
        return {"sideways": False, "reason": "Insufficient data", "range_pct": 0}
    r = daily_candles[-3:]
    rng_pct = (max(c["high"] for c in r) - min(c["low"] for c in r)) / \
               min(c["low"] for c in r) * 100
    sw = rng_pct < threshold
    return {
        "sideways":  sw,
        "range_pct": round(rng_pct, 2),
        "reason":    f"3-day range {rng_pct:.2f}% "
                     f"({'SIDEWAYS — no trade' if sw else 'Directional OK'})"
    }


# ─────────────────────────────────────────────────────────────────────
# MAIN ANALYSIS CYCLE
# ─────────────────────────────────────────────────────────────────────
def run_cycle():
    global _active_positions
    if not is_market_open():
        return

    # Refresh kite token on every scan — picks up a new morning login from
    # access_token.txt without requiring a bot restart.
    if not config.PAPER_TRADE_MODE:
        try:
            from broker.kite_connector import get_kite
            get_kite()  # updates token in-place on the singleton if file is newer
        except Exception as _e:
            log.warning(f"Token refresh check failed: {_e}")

    now_str = datetime.now(IST).strftime("%H:%M:%S")
    day     = get_day()
    log.info(f"{'─'*55}")
    log.info(f"Scan {now_str} IST ({day})")

    # ── Check no-trade day ────────────────────────────────────────────
    no_trade, reason = is_no_trade_day()
    if no_trade:
        log.info(f"NO TRADE DAY: {reason}")
        update_state({"status":"NO_TRADE_DAY","reason":reason,
                      "timestamp":datetime.now(IST).isoformat()})
        return

    # ── CRITICAL: Check zones submitted ──────────────────────────────
    if not zones_submitted_today():
        log.warning("⚠️  ZONES NOT SUBMITTED — Bot waiting for your zones")
        update_state({
            "status":    "WAITING_FOR_ZONES",
            "timestamp": datetime.now(IST).isoformat(),
            "message":   "Please submit your zones on dashboard before 9:15 AM",
        })
        return

    # ── CRITICAL: Check trading explicitly enabled via Submit button ──
    if not is_trading_enabled():
        log.info("🔴 TRADING DISABLED — Submit zones to unlock trading today")
        update_state({
            "status":    "WAITING_FOR_SUBMIT",
            "timestamp": datetime.now(IST).isoformat(),
            "message":   "Click 'Submit Zones + Sentiment' to start trading today",
        })
        return

    # ── Get today's zones and morning input ───────────────────────────
    zones   = get_zones()
    morning = get_morning_input()

    # ── Step 1: Fetch NSE data (Kite fallback for VIX/spot) ──────────
    vix_spot = nse_fetcher.fetch_vix_and_spot()
    oc_raw   = nse_fetcher.fetch_option_chain()
    if not vix_spot:
        log.warning("Kite data fetch failed — run zerodha_login.py to connect")
        return

    spot = vix_spot.get("spot", 0)
    vix  = vix_spot.get("vix", 15)
    if not oc_raw:
        log.warning("Option chain unavailable — using neutral OC defaults")
        oc_raw = {}   # OptionChainProcessor handles empty dict gracefully
    log.info(f"Nifty={spot:,.0f}  VIX={vix:.2f}")

    # ── Step 2: Zerodha candles ───────────────────────────────────────
    c15m = cdaily = []
    gap_data = {}
    if candle_builder:
        try:
            c15m    = candle_builder.fetch("15minute", days_back=5)
            cdaily  = candle_builder.fetch("day",      days_back=60)
            gap_data= candle_builder.detect_gap(cdaily)
        except Exception as e:
            log.warning(f"Candle fetch error: {e}")

    # ── Step 3: Macro ─────────────────────────────────────────────────
    macro = macro_fetcher.fetch_all()

    # ── Step 4: Sideways check ────────────────────────────────────────
    sw = is_sideways(cdaily) if cdaily else \
         {"sideways":False,"reason":"no data","range_pct":0}
    if sw["sideways"]:
        log.info(f"SIDEWAYS: {sw['reason']} — no trade (Rule 1)")
        update_state({"timestamp":datetime.now(IST).isoformat(),
                      "status":"SIDEWAYS_NO_TRADE","spot":spot,
                      "vix":vix,"sideways":sw,"morning":morning})
        return

    # ── Step 5: Option chain ──────────────────────────────────────────
    oc       = OptionChainProcessor(oc_raw, spot)
    atm      = oc.get_atm_strike()
    expiry_i = select_expiry(oc.expiry_dates)
    expiry   = expiry_i["expiry"]
    days_left= expiry_i["days_left"]
    oi_data  = oc.get_oi_data(expiry)
    pcr_data = oc.compute_pcr(oi_data)
    max_pain = oc.find_max_pain(oi_data)
    oi_sr    = oc.find_support_resistance_oi(oi_data)
    oi_bld   = oc.detect_oi_buildup(oi_data)

    # ── Use MANUAL ZONES for support/resistance ───────────────────────
    # Your zones override OI-based S/R completely
    demand_zones = get_active_demand_zones(zones)
    supply_zones = get_active_supply_zones(zones)

    # Primary support = strongest demand proximal
    # Primary resistance = strongest supply proximal
    if demand_zones:
        support = demand_zones[0]["proximal"]   # Strongest demand
    else:
        support = oi_sr["strongest_support"]    # Fallback to OI

    if supply_zones:
        resistance = supply_zones[0]["proximal"] # Strongest supply
    else:
        resistance = oi_sr["strongest_resistance"]

    # Build zone summary text for Claude
    zone_summary = build_zone_summary(zones, spot)

    # ── Step 6: VIX ───────────────────────────────────────────────────
    vix_a     = VIXAnalyzer(vix)
    iv_regime = vix_a.get_iv_regime()

    # ── Step 7: Indicators ────────────────────────────────────────────
    i15  = indic_calc.calculate(c15m)   if c15m   else indic_calc._empty()
    idly = indic_calc.calculate(cdaily) if cdaily  else indic_calc._empty()

    candle_pat = "NONE"
    body_pct   = 0.5
    vol_vs_avg = 1.0
    if c15m and candle_builder:
        latest     = c15m[-1]
        candle_pat = candle_builder.detect_candle_pattern(latest)
        rng = latest["high"] - latest["low"]
        body_pct = round(abs(latest["close"]-latest["open"])/rng, 2) if rng>0 else 0.5
        if len(c15m) >= 20:
            avg_v = sum(c["volume"] for c in c15m[-20:]) / 20
            vol_vs_avg = round(latest["volume"]/avg_v, 2) if avg_v > 0 else 1.0

    # ── Step 8: Curve position ────────────────────────────────────────
    curve = zone_scorer.calculate_curve_position(spot, support, resistance)

    # Zone score using manual zones (nearest zone to price)
    nearest = get_nearest_zone_to_price(spot, zones)
    best_zone = {}
    if nearest:
        nearest["oi_wall"] = (pcr_data["pcr_oi"] > config.PCR_BULL
                              if nearest.get("type") == "DEMAND"
                              else pcr_data["pcr_oi"] < config.PCR_BEAR)
        nearest["stoch_confirm"] = (i15["stoch_k"] < 25
                                    if nearest.get("type") == "DEMAND"
                                    else i15["stoch_k"] > 75)
        nearest["ema_in_zone"] = (
            nearest.get("distal", 0) <= i15["ema20"] <= nearest.get("proximal", 0)
            if i15["ema20"] > 0 else False
        )
        # Manual zones are always FRESH (you marked them today)
        nearest.setdefault("freshness", "FRESH")
        nearest.setdefault("legout", "ONE_CANDLE")
        nearest.setdefault("base_candles", 2)
        nearest.setdefault("pattern", "DBR" if nearest.get("type")=="DEMAND" else "RBD")
        best_zone = zone_scorer.score_zone(nearest, spot)

    # ── Step 8b: ATM premium pulse (60s change) ───────────────────────
    global _prev_atm_ce, _prev_atm_pe
    atm_ce_ltp = atm_pe_ltp = 0.0
    for row in oi_data:
        if row["strike"] == atm:
            atm_ce_ltp = float(row.get("CE_ltp", 0) or 0)
            atm_pe_ltp = float(row.get("PE_ltp", 0) or 0)
            break
    ce_change = round(atm_ce_ltp - _prev_atm_ce, 1) if _prev_atm_ce > 0 and atm_ce_ltp > 0 else 0
    pe_change = round(atm_pe_ltp - _prev_atm_pe, 1) if _prev_atm_pe > 0 and atm_pe_ltp > 0 else 0
    atm_premium_pulse = {
        "atm_strike":   atm,
        "ce_ltp":       atm_ce_ltp,
        "pe_ltp":       atm_pe_ltp,
        "ce_change":    ce_change,
        "pe_change":    pe_change,
        "last_updated": datetime.now(IST).strftime("%H:%M:%S"),
    }
    if atm_ce_ltp > 0: _prev_atm_ce = atm_ce_ltp
    if atm_pe_ltp > 0: _prev_atm_pe = atm_pe_ltp

    # ── Step 9: Strike selection (real-time balance) ─────────────────
    available_budget = None
    if not config.PAPER_TRADE_MODE and order_mgr:
        try:
            margins = order_mgr.kite.margins()
            fo_margin = margins.get("equity", {})
            available_cash = float(fo_margin.get("net", 0) or 0)
            if available_cash > 0:
                available_budget = available_cash
                log.info(f"[MARGIN] Available F&O margin: ₹{available_cash:,.2f}")
            else:
                log.warning("[MARGIN] Net margin 0 — using config budget as fallback")
        except Exception as _me:
            log.warning(f"[MARGIN] Fetch failed ({_me}) — using config budget as fallback")
    opt_type    = "CE" if curve["action"] == "BUY_CALL" else "PE"
    strike_info = select_strike(opt_type, atm, oi_data, expiry, available_budget)
    if strike_info is None:
        log.warning(f"[STRIKE] No {opt_type} strike under ₹{config.MAX_PREMIUM_PER_UNIT} — "
                    f"will not trade this scan but analysis continues")

    # ── Step 10: Sentiment ────────────────────────────────────────────
    sent_data = {
        "vix": vix,
        "vix_change_pct":         vix_spot.get("vix_pChange", 0),
        "pcr_oi":                 pcr_data["pcr_oi"],
        "pcr_change":             pcr_data["pcr_oi"] - 1.0,
        "ce_oi_change":           oi_bld.get("ce_oi_change", 0),
        "pe_oi_change":           oi_bld.get("pe_oi_change", 0),
        "fii_net":                zones.get("fii_net", 0),
        "dii_net":                zones.get("dii_net", 0),
        "sgx_nifty_change_pct":   macro.get("sgx_nifty_change_pct", 0),
        "dow_futures_change_pct": macro.get("dow_futures_change_pct", 0),
        "dxy_change_pct":         macro.get("dxy_change_pct", 0),
        "crude_price":            macro.get("crude_price", 80),
        "crude_change_pct":       macro.get("crude_change_pct", 0),
        "usdinr":                 macro.get("usdinr", 83.5),
        "usdinr_change":          macro.get("usdinr_change", 0),
        "geopolitical":           morning.get("notes", "NONE"),
        "event_today":            "NONE",
        "user_sentiment":         zones.get("sentiment", "NEUTRAL"),
        "nifty_change_pct":       vix_spot.get("spot_pChange", 0),
        "nifty_open_gap_pct":     gap_data.get("gap_pct", 0),
        "candle_pattern":         candle_pat,
        "volume_vs_avg":          vol_vs_avg,
    }
    sent = sentiment_eng.score(sent_data)
    log.info(f"Sentiment: {sent['score']:+.0f} ({sent['label']})")

    # ── Step 11: Trade count ──────────────────────────────────────────
    # Paper mode: count from paper_trade_log so the daily limit applies correctly
    if config.PAPER_TRADE_MODE and paper_trader:
        summary = paper_trader.get_todays_summary()
    else:
        summary = logger.get_todays_summary()
    trades_today = summary["total_trades"]
    last_trade   = ("WIN"  if summary["wins"] > summary["losses"] else
                    "LOSS" if summary["losses"] > 0 else "NONE")

    # ── Step 12: Claude snapshot ──────────────────────────────────────
    snapshot = {
        "spot": spot, "support": support, "resistance": resistance,
        "curve_position": curve, "sentiment": sent, "best_zone": best_zone,
        "vix": vix, "vix_change_pct": vix_spot.get("vix_pChange", 0),
        "iv_regime": iv_regime,
        "pcr": pcr_data["pcr_oi"], "max_pain": max_pain,
        "oi_buildup": oi_bld, "atm_strike": atm,
        "expiry": expiry, "days_left": days_left,
        "strike_selected": strike_info,
        "premium_budget": available_budget or config.MAX_PREMIUM_BUDGET,
        "available_cash": available_budget or 0,
        "open_positions": len(_active_positions),
        "day_of_week": day, "gap_data": gap_data, "sideways": sw,
        # Manual zones — most important input
        "zone_summary":   zone_summary,
        "zone_note":      zones.get("zone_note", ""),
        "zone_sentiment": zones.get("sentiment", "NEUTRAL"),
        "zone_note_geo":  zones.get("sentiment_note", ""),
        "active_flips":   zones.get("active_flips", []),
        "demand_zones":   demand_zones,
        "supply_zones":   supply_zones,
        "indicators": {
            "sma50":        i15["sma50"],
            "ema20":        i15["ema20"],
            "stoch_k":      i15["stoch_k"],
            "stoch_d":      i15["stoch_d"],
            "stoch_signal": i15["stoch_signal"],
            "rsi":          i15["rsi"],
            "rsi_signal":   i15["rsi_signal"],
            "trend":        idly["trend"],
        },
        "candle_15m": {
            "pattern":       candle_pat,
            "body_pct":      body_pct,
            "volume_vs_avg": vol_vs_avg,
        },
        "trades_today": trades_today,
        "last_trade":   last_trade,
        "time_ist":     datetime.now(IST).strftime("%H:%M"),
    }

    # ── Step 13: Claude decides ───────────────────────────────────────
    global _last_claude_call, _last_decision
    elapsed = time.time() - _last_claude_call
    if elapsed >= config.CLAUDE_CALL_INTERVAL_SEC or _last_decision is None:
        log.info("Calling Claude AI...")
        decision = brain.decide(snapshot)
        _last_claude_call = time.time()
        _last_decision    = decision
        log.info(f"Decision: {decision['decision']} | "
                 f"Score:{decision.get('trade_score',0)} | "
                 f"R:R:{decision.get('rr_ratio','?')} | "
                 f"{decision.get('primary_reason','')[:60]}")
    else:
        decision = _last_decision
        log.info(f"Claude interval not reached ({elapsed:.0f}s < {config.CLAUDE_CALL_INTERVAL_SEC}s) "
                 f"— reusing last decision: {decision['decision']}")

    # ── Step 14: Risk gate ────────────────────────────────────────────
    gate = risk_gate.check_all(
        decision,
        trades_today     = trades_today,
        expiry_days_left = days_left,
        premium_total    = strike_info.get("total_cost", 0) if strike_info else 0,
        available_budget = available_budget,
    )

    # ── Step 14b: Clear positions whose SL or target has hit ─────────
    if _active_positions and not config.PAPER_TRADE_MODE and order_mgr:
        still_open = []
        for pos in _active_positions:
            sl_id  = pos.get("sl_order_id")
            tgt_id = pos.get("target_order_id")
            sl_done  = (order_mgr.get_order_status(sl_id)  == "COMPLETE") if sl_id  else False
            tgt_done = (order_mgr.get_order_status(tgt_id) == "COMPLETE") if tgt_id else False
            if sl_done or tgt_done:
                log.info(f"[POSITIONS] Closed {pos.get('tradingsymbol','')} "
                         f"({'SL' if sl_done else 'TARGET'} hit) — cash freed")
            else:
                still_open.append(pos)
        _active_positions = still_open
        if _active_positions:
            log.info(f"[POSITIONS] {len(_active_positions)} position(s) still open")

    # Cash check: trade cost must fit available margin (live mode only)
    has_cash = True
    if strike_info and not config.PAPER_TRADE_MODE and available_budget and available_budget > 0:
        needed = strike_info.get("total_cost", 0)
        if needed > 0 and needed > available_budget:
            has_cash = False
            log.info(f"[MARGIN] Insufficient — need ₹{needed:.0f}, "
                     f"available ₹{available_budget:.0f} — waiting for cash")

    # ── Step 15: Execute ──────────────────────────────────────────────
    if (strike_info is not None
            and decision["decision"] in ["BUY_CALL","BUY_PUT"]
            and gate["go"]
            and is_tradeable_time()
            and has_cash
            and (order_mgr is not None or config.PAPER_TRADE_MODE)):
        mode = "PAPER" if config.PAPER_TRADE_MODE else "LIVE"
        log.info(f"✅ ALL CHECKS PASSED — {mode} order")
        _execute(decision, sent, iv_regime, expiry, strike_info,
                 snapshot, vix)

    elif decision["decision"] == "WAIT":
        log.info(f"WAIT: {decision.get('wait_reason','')[:60]}")
        notifier.trade_skipped(
            decision.get("wait_reason","No signal"),
            decision.get("trade_score", 0)
        )
    elif not gate["go"]:
        log.info(f"BLOCKED: {gate['reason']}")
    else:
        log.info("Analysis only — no Zerodha connection")

    # ── Step 16: Dashboard ────────────────────────────────────────────
    update_state({
        "timestamp":   datetime.now(IST).isoformat(),
        "spot": spot, "vix": vix, "iv_regime": iv_regime,
        "pcr": pcr_data["pcr_oi"], "max_pain": max_pain,
        "support": support, "resistance": resistance,
        "atm_strike": atm, "expiry": expiry, "days_left": days_left,
        "gap_data": gap_data, "sideways": sw,
        "sentiment": sent, "curve": curve, "best_zone": best_zone,
        "manual_zones": zones,
        "demand_zones": demand_zones, "supply_zones": supply_zones,
        "zone_summary": zone_summary,
        "oi_sr": oi_sr,
        "indicators": snapshot["indicators"],
        "decision": decision, "risk_gate": gate,
        "pnl_summary": summary, "morning": morning,
        "scan_count": getattr(run_cycle, "_count", 0) + 1,
        "day_of_week": day,
        "atm_premium_pulse": atm_premium_pulse,
        "strike_info": strike_info,
        "no_affordable_strike": strike_info is None,
        "status": ("WAITING_FOR_AFFORDABLE_PREMIUM"
                   if strike_info is None
                   else "SCAN_COMPLETE"),
    })
    run_cycle._count = getattr(run_cycle, "_count", 0) + 1


# ─────────────────────────────────────────────────────────────────────
# TRADE EXECUTION
# ─────────────────────────────────────────────────────────────────────
def _execute(decision, sent, iv_regime, expiry,
              strike_info, snapshot, vix):
    opt_type = "CE" if decision["decision"] == "BUY_CALL" else "PE"
    strike   = strike_info.get("strike", snapshot["atm_strike"])
    qty      = config.NIFTY_LOT_SIZE

    nifty_entry = decision.get("entry_level", 0)   # Nifty spot entry level (context only)
    nifty_sl    = decision.get("stop_loss",   0)   # Nifty spot SL   (context only)
    nifty_tgt   = decision.get("target",      0)   # Nifty spot target (context only)

    # Option premium SL/target — always based on fixed entry premium of 100
    # SL   = 100 - 25  = 75   (lose 25 premium points)
    # Target = 100 + 50 = 150  (gain 50 premium points, 1:2 R:R)
    entry_premium       = strike_info.get("premium", 100) or 100
    initial_sl_premium  = round(entry_premium - config.TRAILING_SL_POINTS, 1)
    initial_tgt_premium = round(entry_premium + (config.TRAILING_SL_POINTS * 2), 1)

    # Build the Zerodha trading symbol so paper trades record the real instrument name
    try:
        _exp_dt       = datetime.strptime(expiry, "%d-%b-%Y")
        tradingsymbol = (f"NIFTY{_exp_dt.strftime('%y')}"
                         f"{_exp_dt.month}{_exp_dt.strftime('%d')}"
                         f"{strike}{opt_type}")
    except Exception:
        tradingsymbol = f"NIFTY_{strike}{opt_type}"

    signal = {
        "direction":      "BUY",
        "tradingsymbol":  tradingsymbol,
        "strike":         strike,
        "option_type":    opt_type,
        "expiry":         expiry,
        "entry_price":    entry_premium,
        "sl_price":       initial_sl_premium,
        "target_price":   initial_tgt_premium,
        "nifty_entry":    nifty_entry,
        "nifty_sl":       nifty_sl,
        "nifty_target":   nifty_tgt,
        "quantity":       qty,
        "strategy":       decision.get("primary_reason", ""),
    }

    # Paper trading mode — simulate, do not place real order
    if config.PAPER_TRADE_MODE or order_mgr is None:
        result = paper_trader.place_paper_trade(
            signal, decision, vix, iv_regime, sent.get('score', 0)
        ) if paper_trader else {
            'tradingsymbol': signal.get('tradingsymbol',''),
            'entry_order_id': 'PAPER_NO_TRADER',
            'sl_order_id': '', 'target_order_id': '',
            'status': 'OPEN', 'error': None,
            'entry_premium': signal['entry_price'],
            'initial_sl': signal['sl_price'],
            'initial_target': signal['target_price'],
        }
    else:
        result = order_mgr.place_options_trade(signal)

    trade_record = {
        **signal, **result,
        "trade_score":     decision.get("trade_score", 0),
        "rr_ratio":        "1:2",
        "entry_premium":   entry_premium,
        "initial_sl":      initial_sl_premium,
        "initial_target":  initial_tgt_premium,
        "vix_at_entry":    vix,
        "iv_regime":       iv_regime,
        "claude_reason":   decision.get("reasoning", ""),
        "sentiment_score": sent.get("score", 0),
        "status":          result.get("status", "OPEN"),
    }
    # Paper trades are already logged by paper_trader — don't double-log to live trade_log.csv
    if not (config.PAPER_TRADE_MODE or order_mgr is None):
        logger.log_trade(trade_record)

    if result.get("status") == "OPEN":
        log.info(f"✅ Order: {result.get('entry_order_id')} | "
                 f"Entry={entry_premium} SL={initial_sl_premium} "
                 f"Target={initial_tgt_premium}")
        notifier.trade_placed(decision)

        # Track this position; new trades allowed as long as cash covers them
        if not config.PAPER_TRADE_MODE:
            global _active_positions
            _active_positions.append({
                "tradingsymbol":   result.get("tradingsymbol"),
                "entry_order_id":  result.get("entry_order_id"),
                "sl_order_id":     result.get("sl_order_id"),
                "target_order_id": result.get("target_order_id"),
            })
            log.info(f"[POSITIONS] Added {result.get('tradingsymbol')} "
                     f"(total open: {len(_active_positions)})")

        # Add to position monitor for trailing SL — live mode only
        # Paper trades are already monitored by paper_trader; never send them to pos_monitor
        if pos_monitor and not config.PAPER_TRADE_MODE:
            pos_monitor.add_position({
                **result,
                "entry_premium":   entry_premium,
                "sl_price":        initial_sl_premium,
                "target_price":    initial_tgt_premium,
                "option_type":     opt_type,
                "quantity":        qty,
                "direction":       "BUY",
                "vix_at_entry":    vix,
            })
    else:
        log.error(f"❌ Order failed: {result.get('error')}")


# ─────────────────────────────────────────────────────────────────────
# STARTUP
# ─────────────────────────────────────────────────────────────────────
def _on_zerodha_reconnect(access_token: str):
    """Called automatically after the browser-based Zerodha OAuth login completes."""
    global kite_instance, order_mgr, candle_builder, pos_monitor
    try:
        from broker.kite_connector import refresh_kite
        from broker.order_manager import OrderManager
        kite_instance  = refresh_kite(access_token)
        order_mgr      = OrderManager()
        candle_builder = CandleBuilder(kite=kite_instance)
        nse_fetcher.set_kite(kite_instance)
        macro_fetcher.set_kite(kite_instance)
        set_zerodha_connected(True)
        log.info("Zerodha reconnected via auto-login — trading enabled")

        if pos_monitor is None:
            pos_monitor = PositionMonitor(
                order_mgr        = order_mgr,
                claude_brain     = brain,
                nse_fetcher      = nse_fetcher,
                sentiment_engine = sentiment_eng,
                logger           = logger,
                notifier         = notifier,
            )
            pos_monitor.start()
            set_position_monitor(pos_monitor)
            log.info("Position monitor started (trailing SL active)")
    except Exception as e:
        log.error(f"Reconnect failed: {e}")


def startup():
    global kite_instance, order_mgr, candle_builder, pos_monitor

    print("\n" + "="*60)
    print("  NIFTY BOT — GTF + CLAUDE AI + TRAILING SL")
    print(f"  {datetime.now(IST).strftime('%d-%b-%Y %H:%M:%S')} IST")
    print("="*60)

    # ── Start Zerodha OAuth callback catcher on port 80 ──────────────
    from broker.callback_catcher import start as start_catcher, set_reconnect_callback
    set_reconnect_callback(_on_zerodha_reconnect)
    if start_catcher(port=80):
        log.info("Zerodha callback catcher ready on port 80 — auto-login enabled")
    else:
        log.warning(
            "Port 80 unavailable (needs admin). "
            "Either run as admin OR change Zerodha redirect URL to "
            "http://127.0.0.1:5000/zerodha_callback in kite.trade/connect/apps"
        )

    try:
        from broker.kite_connector import get_kite
        from broker.order_manager import OrderManager
        kite_instance  = get_kite()
        order_mgr      = OrderManager()
        candle_builder = CandleBuilder(kite=kite_instance)
        nse_fetcher.set_kite(kite_instance)
        macro_fetcher.set_kite(kite_instance)
        set_zerodha_connected(True)
        log.info("Zerodha connected — LIVE trading enabled")

        # Start position monitor
        pos_monitor = PositionMonitor(
            order_mgr        = order_mgr,
            claude_brain     = brain,
            nse_fetcher      = nse_fetcher,
            sentiment_engine = sentiment_eng,
            logger           = logger,
            notifier         = notifier,
        )
        pos_monitor.start()
        set_position_monitor(pos_monitor)
        log.info("Position monitor started (trailing SL active)")

    except Exception as e:
        log.warning(f"Zerodha not connected: {e}")
        log.warning("Visit http://localhost:5000/login to connect Zerodha")
        candle_builder = CandleBuilder(kite=None)

    # Init paper trader (always available, active only when PAPER_TRADE_MODE=True)
    global paper_trader
    paper_trader = PaperTrader(
        nse_fetcher      = nse_fetcher,
        sentiment_engine = sentiment_eng,
        notifier         = notifier,
    )
    paper_trader.start()
    set_paper_trader(paper_trader)

    if config.PAPER_TRADE_MODE:
        log.info("📄 PAPER TRADING MODE ACTIVE — No real orders will be placed")
    else:
        log.info("💰 LIVE TRADING MODE")

    set_logger(logger)
    set_scan_trigger(run_cycle)
    threading.Thread(target=run_dashboard, daemon=True).start()
    log.info(f"✅ Dashboard: http://localhost:{config.FLASK_PORT}")

    schedule.every(config.SCAN_INTERVAL_SEC).seconds.do(run_cycle)

    def _squareoff():
        if order_mgr and not config.PAPER_TRADE_MODE:
            order_mgr.square_off_all()
        disable_trading()
        log.info("🔒 Trading disabled for today — submit fresh zones tomorrow")

    schedule.every().day.at("15:15").do(_squareoff)

    notifier.bot_started()
    run_cycle()

    print(f"\nBot running → http://localhost:{config.FLASK_PORT}")
    print("Submit your zones + sentiment before 9:15 AM!")
    print("Press Ctrl+C to stop.\n")

    while True:
        schedule.run_pending()
        time.sleep(1)


if __name__ == "__main__":
    try:
        startup()
    except KeyboardInterrupt:
        log.info("Bot stopped.")
        notifier.bot_stopped()
        sys.exit(0)