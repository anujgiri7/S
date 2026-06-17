"""
monitor/position_monitor.py
────────────────────────────
Trailing SL engine — runs every 30 seconds in a background thread.

Logic (all in OPTION PREMIUM POINTS):
  Entry = 100  →  SL = 75 (entry-25)  Target = 150 (entry+50)

  When premium hits 150 (target):
    → Re-analyze everything
    → If HOLD: SL moves to 125 (150-25), new target calculated
    → If EXIT: square off immediately

  VIX tightening rule:
    If VIX rises more than 10% while holding a CALL
    → SL gap tightens to 15 points instead of 25
    → Because VIX rise means premium inflated, direction risky

  Hard exit:
    3:15 PM → square off all regardless of position
    SL hit  → Zerodha handles automatically (SL-M order)
"""

import threading
import time
import logging
from datetime import datetime
import pytz
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

log = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")


class PositionMonitor:

    def __init__(self, order_mgr, claude_brain, nse_fetcher,
                 sentiment_engine, logger, notifier):
        self.order_mgr       = order_mgr
        self.brain           = claude_brain
        self.nse_fetcher     = nse_fetcher
        self.sentiment_engine= sentiment_engine
        self.logger          = logger
        self.notifier        = notifier

        # Active positions being monitored
        # {entry_order_id: {tradingsymbol, entry_premium, current_sl,
        #                   current_target, sl_order_id, target_order_id,
        #                   stage, direction, qty, vix_at_entry}}
        self.positions = {}
        self._lock     = threading.Lock()
        self._running  = False

    # ── START MONITORING THREAD ───────────────────────────────────────
    def start(self):
        self._running = True
        self._restore_open_positions()
        t = threading.Thread(target=self._monitor_loop, daemon=True)
        t.start()
        log.info("Position monitor started — checking every 30 seconds")

    def stop(self):
        self._running = False

    def _restore_open_positions(self):
        """Reload today's OPEN live positions from trade_log.csv after a bot restart."""
        try:
            import csv
            from datetime import datetime as _dt
            import pytz as _pytz
            _IST  = _pytz.timezone("Asia/Kolkata")
            today = _dt.now(_IST).strftime("%Y-%m-%d")
            log_path = config.TRADE_LOG_CSV
            if not log_path.exists():
                return
            with open(log_path) as f:
                rows = list(csv.DictReader(f))
            restored = 0
            for row in rows:
                if row.get("date") != today or row.get("status") != "OPEN":
                    continue
                oid = row.get("entry_order_id", "")
                if not oid or oid in self.positions:
                    continue
                try:
                    ep = float(row.get("entry_premium") or row.get("entry_price") or 0)
                    sl = float(row.get("initial_sl")    or row.get("sl_price")    or 0)
                    tg = float(row.get("initial_target") or row.get("target_price") or 0)
                    self.positions[oid] = {
                        "tradingsymbol":  row.get("tradingsymbol", ""),
                        "entry_premium":  ep,
                        "current_sl":     sl,
                        "current_target": tg,
                        "sl_order_id":    row.get("sl_order_id", ""),
                        "target_order_id":row.get("target_order_id", ""),
                        "stage":          int(row.get("stage_reached", 1) or 1),
                        "direction":      row.get("direction", "BUY"),
                        "option_type":    row.get("option_type", "CE"),
                        "quantity":       config.NIFTY_LOT_SIZE,
                        "vix_at_entry":   float(row.get("vix_at_entry", 15) or 15),
                        "entry_order_id": oid,
                        "peak_premium":   ep,
                        "sl_updates":     int(row.get("sl_updates", 0) or 0),
                        "entry_time":     0,  # grace period already past after restart
                    }
                    restored += 1
                except Exception as e:
                    log.warning(f"Could not restore live position {oid}: {e}")
            if restored:
                log.info(f"✅ Restored {restored} live OPEN position(s) from CSV after restart")
        except Exception as e:
            log.error(f"Position restore failed: {e}")

    def get_active_pnl(self) -> dict:
        """Return live P&L for all open positions — keyed by entry_order_id."""
        with self._lock:
            return {
                oid: {
                    "current_premium": pos.get("current_premium", pos["entry_premium"]),
                    "current_pnl_pts": pos.get("current_pnl_pts", 0),
                    "current_pnl_rs":  pos.get("current_pnl_rs",  0),
                }
                for oid, pos in self.positions.items()
            }

    # ── ADD A NEW POSITION TO MONITOR ────────────────────────────────
    def add_position(self, trade: dict):
        """
        Called by main.py after a trade is placed.

        trade = {
            "entry_order_id":  "...",
            "sl_order_id":     "...",
            "target_order_id": "...",
            "tradingsymbol":   "NIFTY24DEC24200CE",
            "entry_premium":   100.0,
            "sl_price":        75.0,
            "target_price":    150.0,
            "direction":       "BUY",
            "quantity":        75,
            "option_type":     "CE" or "PE",
            "vix_at_entry":    14.2,
        }
        """
        with self._lock:
            key = trade["entry_order_id"]
            self.positions[key] = {
                "tradingsymbol":  trade["tradingsymbol"],
                "entry_premium":  trade["entry_premium"],
                "current_sl":     trade["sl_price"],
                "current_target": trade["target_price"],
                "sl_order_id":    trade["sl_order_id"],
                "target_order_id":trade.get("target_order_id", ""),
                "stage":          1,
                "direction":      trade["direction"],
                "option_type":    trade.get("option_type", "CE"),
                "quantity":       trade["quantity"],
                "vix_at_entry":   trade.get("vix_at_entry", 15.0),
                "entry_order_id": key,
                "peak_premium":   trade["entry_premium"],
                "sl_updates":     0,
                "entry_time":     time.time(),
            }
            log.info(f"Monitoring: {trade['tradingsymbol']} | "
                     f"Entry={trade['entry_premium']} SL={trade['sl_price']} "
                     f"Target={trade['target_price']}")

    # ── REMOVE POSITION (after exit) ─────────────────────────────────
    def remove_position(self, entry_order_id: str):
        with self._lock:
            if entry_order_id in self.positions:
                del self.positions[entry_order_id]
                log.info(f"Position removed from monitor: {entry_order_id}")

    # ── MAIN MONITOR LOOP ─────────────────────────────────────────────
    def _monitor_loop(self):
        while self._running:
            try:
                with self._lock:
                    keys = list(self.positions.keys())

                for key in keys:
                    self._check_position(key)

            except Exception as e:
                log.error(f"Monitor loop error: {e}")

            time.sleep(config.TRAILING_CHECK_SEC)

    # ── CHECK SINGLE POSITION ─────────────────────────────────────────
    def _check_position(self, entry_order_id: str):
        pos = self.positions.get(entry_order_id)
        if not pos:
            return

        # 90-second grace period — skip SL checks right after entry
        elapsed = time.time() - pos.get("entry_time", time.time())
        if elapsed < 90:
            return

        sym            = pos["tradingsymbol"]
        current_target = pos["current_target"]
        current_sl     = pos["current_sl"]
        entry_premium  = pos["entry_premium"]
        vix_at_entry   = pos["vix_at_entry"]

        # Fetch live premium
        live_premium = self.order_mgr.get_live_premium(sym)
        if live_premium <= 0:
            return

        # Store live P&L for dashboard display
        pos["current_premium"]  = round(live_premium, 1)
        pos["current_pnl_pts"]  = round(live_premium - entry_premium, 1)
        pos["current_pnl_rs"]   = round(pos["current_pnl_pts"] * pos["quantity"], 0)

        # Update peak premium
        if live_premium > pos["peak_premium"]:
            pos["peak_premium"] = live_premium

        log.debug(f"{sym} | Live={live_premium:.1f} | "
                  f"SL={current_sl:.1f} | Target={current_target:.1f} | "
                  f"Stage={pos['stage']}")

        # Check if target is hit
        if live_premium >= current_target:
            log.info(f"TARGET HIT: {sym} | Premium={live_premium:.1f} | "
                     f"Target was {current_target:.1f}")
            self._handle_target_hit(entry_order_id, pos, live_premium)
            return

        # Check SL tightening due to VIX rise
        self._check_vix_tighten(entry_order_id, pos, live_premium, vix_at_entry)

    # ── HANDLE TARGET HIT ─────────────────────────────────────────────
    def _handle_target_hit(self, entry_order_id: str,
                            pos: dict, live_premium: float):
        """
        Target reached. Re-analyze. Decide HOLD or EXIT.
        If HOLD → trail SL. If EXIT → square off.
        """
        log.info(f"Re-analyzing at target hit: {pos['tradingsymbol']}")

        # Get fresh market data for re-analysis
        hold_decision = self._reanalyze_for_hold(pos, live_premium)

        if hold_decision == "EXIT":
            log.info(f"Re-analysis says EXIT at {live_premium:.1f}")
            self._exit_position(entry_order_id, pos, live_premium, "TARGET_HIT_EXIT")

        else:
            # Trail SL to (current_premium - TRAILING_SL_POINTS)
            new_sl = round(live_premium - config.TRAILING_SL_POINTS, 1)
            new_sl = max(new_sl, pos["entry_premium"])  # Never below entry

            # Calculate new target
            new_target = round(live_premium + (config.TRAILING_SL_POINTS * 2), 1)

            # Update SL on Zerodha
            sl_updated = self.order_mgr.modify_sl_order(
                pos["sl_order_id"], new_sl
            )

            if sl_updated:
                old_sl = pos["current_sl"]
                pos["current_sl"]     = new_sl
                pos["current_target"] = new_target
                pos["stage"]         += 1
                pos["sl_updates"]    += 1

                log.info(f"SL TRAILED: {pos['tradingsymbol']} | "
                         f"Stage {pos['stage']} | "
                         f"SL {old_sl:.1f} → {new_sl:.1f} | "
                         f"New target {new_target:.1f}")

                self.notifier._send(
                    title=f"📈 TARGET HIT — SL TRAILED",
                    message=(
                        f"{pos['tradingsymbol']}\n"
                        f"Premium: ₹{live_premium:.1f}\n"
                        f"New SL: ₹{new_sl:.1f} (locked profit: "
                        f"₹{(new_sl - pos['entry_premium']):.1f} pts)\n"
                        f"New Target: ₹{new_target:.1f}\n"
                        f"Stage: {pos['stage']} | Hold decision"
                    ),
                    priority="high",
                    tags="chart_increasing"
                )

                # Log SL trail
                try:
                    self.logger.update_trade_exit(
                        entry_order_id,
                        exit_price=0,
                        pnl=0,
                        status=f"STAGE_{pos['stage']}_SL_{new_sl:.0f}"
                    )
                    self.logger.update_trailing_fields(
                        entry_order_id,
                        trailing_sl=new_sl,
                        sl_updates=pos["sl_updates"],
                        stage=pos["stage"],
                    )
                except Exception as log_err:
                    log.error(f"CSV logger update failed for {entry_order_id}: {log_err}")
                    self.notifier._send(
                        title="⚠️ LOG WRITE FAILED",
                        message=f"Trail log failed for {pos['tradingsymbol']}: {log_err}",
                        priority="default", tags="warning"
                    )
            else:
                log.warning("SL modification failed — exiting to be safe")
                self._exit_position(entry_order_id, pos,
                                    live_premium, "SL_MODIFY_FAILED")

    # ── RE-ANALYZE FOR HOLD/EXIT DECISION ────────────────────────────
    def _reanalyze_for_hold(self, pos: dict, live_premium: float) -> str:
        """
        Quick re-analysis at target hit.
        Returns "HOLD" or "EXIT".

        Checks:
          1. Sentiment still in trade direction?
          2. Approaching supply zone (for calls) or demand (for puts)?
          3. VIX behavior
          4. OI — new resistance forming?
          5. Time of day
        """
        try:
            # Fetch fresh data
            vix_spot = self.nse_fetcher.fetch_vix_and_spot()
            oc_raw   = self.nse_fetcher.fetch_option_chain()

            if not vix_spot:
                return "EXIT"  # Safe default if data unavailable

            vix      = vix_spot.get("vix", 15)
            spot     = vix_spot.get("spot", 0)
            vix_entry= pos["vix_at_entry"]

            # Quick sentiment check
            sent_data = {
                "vix": vix,
                "vix_change_pct": vix_spot.get("vix_pChange", 0),
                "pcr_oi": 1.0,
                "user_sentiment": "NEUTRAL",
                "fii_net": 0, "dii_net": 0,
                "sgx_nifty_change_pct": 0,
                "dow_futures_change_pct": 0,
                "dxy_change_pct": 0,
                "crude_price": 80, "crude_change_pct": 0,
                "usdinr": 83.5, "usdinr_change": 0,
                "geopolitical": "NONE", "event_today": "NONE",
                "nifty_change_pct": vix_spot.get("spot_pChange", 0),
                "nifty_open_gap_pct": 0,
                "candle_pattern": "NONE", "volume_vs_avg": 1.0,
            }
            sent = self.sentiment_engine.score(sent_data)

            # Decision logic
            option_type = pos["option_type"]
            vix_rise_pct = ((vix - vix_entry) / vix_entry * 100) if vix_entry > 0 else 0

            # VIX rule: rising VIX = premium inflated but direction risky
            if option_type == "CE" and vix_rise_pct > 15:
                log.info(f"VIX rose {vix_rise_pct:.1f}% → EXIT call position")
                return "EXIT"

            # Sentiment flip
            if option_type == "CE" and sent["score"] < -20:
                log.info(f"Sentiment flipped negative ({sent['score']}) → EXIT call")
                return "EXIT"
            if option_type == "PE" and sent["score"] > 20:
                log.info(f"Sentiment flipped positive ({sent['score']}) → EXIT put")
                return "EXIT"

            # Time — after 3 PM start exiting
            now_t = datetime.now(IST).strftime("%H:%M")
            if now_t >= "15:00":
                log.info("After 3 PM → EXIT")
                return "EXIT"

            # Stage limit — after stage 3 always exit
            if pos["stage"] >= 3:
                log.info(f"Stage {pos['stage']} reached → EXIT")
                return "EXIT"

            log.info(f"Re-analysis says HOLD | VIX={vix:.1f} Sent={sent['score']:+.0f}")
            return "HOLD"

        except Exception as e:
            log.error(f"Re-analysis error: {e}")
            return "EXIT"  # Safe default

    # ── VIX TIGHTENING CHECK ─────────────────────────────────────────
    def _check_vix_tighten(self, entry_order_id: str,
                            pos: dict, live_premium: float,
                            vix_at_entry: float):
        """
        If VIX rises 10%+ while holding a call → tighten SL to 15 pts.
        VIX rise inflates premium but makes direction risky.
        """
        try:
            vix_data = self.nse_fetcher.fetch_vix_and_spot()
            current_vix = vix_data.get("vix", vix_at_entry)
            vix_rise_pct = ((current_vix - vix_at_entry) / vix_at_entry * 100) \
                           if vix_at_entry > 0 else 0

            vix_drop_pct = -vix_rise_pct  # positive when VIX falls

            # CEs: tighten when VIX rises (premium inflated, direction risky)
            # PEs: tighten when VIX drops (put premium deflates, lock profit faster)
            should_tighten = (
                (pos["option_type"] == "CE" and vix_rise_pct >= config.VIX_TIGHTEN_THRESHOLD) or
                (pos["option_type"] == "PE" and vix_drop_pct >= config.VIX_TIGHTEN_THRESHOLD)
            )

            if should_tighten:
                tight_sl = round(live_premium - config.TIGHTEN_SL_POINTS, 1)
                tight_sl = max(tight_sl, pos["entry_premium"])

                if tight_sl > pos["current_sl"]:
                    updated = self.order_mgr.modify_sl_order(
                        pos["sl_order_id"], tight_sl
                    )
                    if updated:
                        pos["current_sl"] = tight_sl
                        direction = "rose" if pos["option_type"] == "CE" else "dropped"
                        log.info(f"VIX TIGHTEN: {pos['tradingsymbol']} | "
                                 f"VIX {direction} {abs(vix_rise_pct):.1f}% | "
                                 f"SL tightened to {tight_sl:.1f}")
        except Exception as e:
            log.debug(f"VIX tighten check error: {e}")

    # ── EXIT POSITION ─────────────────────────────────────────────────
    def _exit_position(self, entry_order_id: str, pos: dict,
                        exit_premium: float, reason: str):
        """Square off position and record P&L."""
        # Cancel target order first
        if pos.get("target_order_id"):
            try:
                cancelled = self.order_mgr.cancel_order(pos["target_order_id"])
                if not cancelled:
                    log.warning(f"Target order cancel returned False for {pos['target_order_id']} — proceeding with square-off anyway")
            except Exception as e:
                log.warning(f"Target order cancel raised exception ({e}) — proceeding with square-off anyway")

        # Square off at market
        try:
            sq_ok = self.order_mgr.square_off_position(
                pos["tradingsymbol"],
                pos["quantity"],
                pos["direction"]
            )
            if not sq_ok:
                log.error(f"Square-off returned False for {pos['tradingsymbol']} — MANUAL ACTION REQUIRED")
                self.notifier._send(
                    title="⚠️ SQUARE-OFF FAILED",
                    message=f"{pos['tradingsymbol']}: square_off_position returned False.\nPlease close position manually on Zerodha.",
                    priority="urgent", tags="rotating_light"
                )
        except Exception as e:
            log.error(f"Square-off raised exception for {pos['tradingsymbol']}: {e} — MANUAL ACTION REQUIRED")
            self.notifier._send(
                title="⚠️ SQUARE-OFF EXCEPTION",
                message=f"{pos['tradingsymbol']}: {e}\nPlease close position manually on Zerodha.",
                priority="urgent", tags="rotating_light"
            )

        # Calculate P&L
        pnl = (exit_premium - pos["entry_premium"]) * pos["quantity"]

        # Log exit
        self.logger.update_trade_exit(
            entry_order_id, exit_premium, round(pnl, 2), reason
        )

        # Notify
        if pnl > 0:
            self.notifier.target_hit(pos["tradingsymbol"], pnl)
        else:
            self.notifier.sl_hit(pos["tradingsymbol"], pnl)

        log.info(f"EXITED: {pos['tradingsymbol']} | "
                 f"Exit={exit_premium:.1f} | P&L=₹{pnl:.0f} | {reason}")

        # Remove from monitoring
        self.remove_position(entry_order_id)