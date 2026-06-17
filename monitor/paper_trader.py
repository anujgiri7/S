"""
monitor/paper_trader.py
────────────────────────
Paper Trading Engine — simulates trades without real Zerodha orders.

When PAPER_TRADE_MODE=True in .env:
  - All signals intercepted before Zerodha
  - Trades recorded as simulated with fake order IDs
  - Trailing SL applied on LIVE NSE premiums every 30 seconds
  - Full P&L tracked to paper_trade_log.csv
  - Dashboard shows hypothetical results

When PAPER_TRADE_MODE=False:
  - Normal live trading, this file not used
"""

import csv, json, time, uuid, threading, logging
from datetime import datetime
import pathlib, pytz, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import config

log = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

PAPER_LOG_FILE = config.BASE_DIR / "monitor" / "paper_trade_log.csv"

PAPER_HEADERS = [
    "date", "time", "tradingsymbol", "strike", "option_type", "direction",
    "nifty_entry", "entry_premium", "initial_sl", "nifty_target", "initial_target",
    "exit_premium", "pnl_points", "pnl_rupees",
    "status", "stage_reached", "sl_updates",
    "trailing_sl_final", "vix_at_entry", "iv_regime",
    "trade_score", "claude_reason", "sentiment_score",
    "fake_order_id",
]


class PaperTrader:

    def __init__(self, nse_fetcher, sentiment_engine, notifier):
        self.nse_fetcher      = nse_fetcher
        self.sentiment_engine = sentiment_engine
        self.notifier         = notifier
        self._ensure_log()
        self.positions = {}
        self._lock     = threading.Lock()
        self._running  = False

    def start(self):
        self._running = True
        self._restore_open_positions()
        threading.Thread(target=self._monitor_loop, daemon=True).start()
        log.info("📄 Paper trading monitor started")

    def stop(self):
        self._running = False

    def _restore_open_positions(self):
        """Reload today's OPEN positions from CSV after a bot restart."""
        import time as _time
        today = datetime.now(IST).strftime("%Y-%m-%d")
        rows = self._read_log()
        restored = 0
        for row in rows:
            if row.get("date") != today or row.get("status") != "OPEN":
                continue
            fid = row.get("fake_order_id", "")
            if not fid or fid in self.positions:
                continue
            try:
                self.positions[fid] = {
                    "fake_order_id":  fid,
                    "tradingsymbol":  row.get("tradingsymbol", "NIFTY_PAPER"),
                    "strike":         row.get("strike", ""),
                    "option_type":    row.get("option_type", "CE"),
                    "direction":      row.get("direction", "BUY"),
                    "nifty_entry":    float(row.get("nifty_entry",    0) or 0),
                    "nifty_target":   float(row.get("nifty_target",   0) or 0),
                    "entry_premium":  float(row.get("entry_premium",  0) or 0),
                    "current_sl":     float(row.get("initial_sl",     0) or 0),
                    "current_target": float(row.get("initial_target", 0) or 0),
                    "initial_sl":     float(row.get("initial_sl",     0) or 0),
                    "initial_target": float(row.get("initial_target", 0) or 0),
                    "stage":          int(row.get("stage_reached", 1) or 1),
                    "sl_updates":     int(row.get("sl_updates",    0) or 0),
                    "quantity":       config.NIFTY_LOT_SIZE,
                    "vix_at_entry":   float(row.get("vix_at_entry", 15) or 15),
                    "iv_regime":      row.get("iv_regime", "NORMAL"),
                    "trade_score":    float(row.get("trade_score",   0) or 0),
                    "claude_reason":  row.get("claude_reason", ""),
                    "sentiment_score":float(row.get("sentiment_score", 0) or 0),
                    "peak_premium":   float(row.get("entry_premium",  0) or 0),
                    "status":         "OPEN",
                    "entry_time":     0,  # grace period already past after restart
                }
                restored += 1
            except Exception as e:
                log.warning(f"Could not restore position {fid}: {e}")
        if restored:
            log.info(f"📄 Restored {restored} OPEN position(s) from CSV after restart")

    # ── SIMULATE TRADE ENTRY ─────────────────────────────────────────
    def place_paper_trade(self, signal, decision,
                           vix, iv_regime, sentiment_score) -> dict:
        fake_id = f"PAPER_{uuid.uuid4().hex[:8].upper()}"
        sym     = signal.get("tradingsymbol", "NIFTY_PAPER")

        # Use live market premium as entry price; fall back to signal price if unavailable
        live_entry = self._get_live_premium(sym)
        entry      = live_entry if live_entry > 0 else signal.get("entry_price", 0)

        sl      = round(entry - config.TRAILING_SL_POINTS, 1)
        target  = round(entry + (config.TRAILING_SL_POINTS * 2), 1)

        import time as _time
        position = {
            "fake_order_id":  fake_id,
            "tradingsymbol":  sym,
            "strike":         signal.get("strike", ""),
            "option_type":    signal.get("option_type", "CE"),
            "direction":      "BUY",
            "nifty_entry":    signal.get("nifty_entry", 0),
            "nifty_target":   signal.get("nifty_target", 0),
            "entry_premium":  entry,
            "current_sl":     sl,
            "current_target": target,
            "initial_sl":     sl,
            "initial_target": target,
            "stage":          1,
            "sl_updates":     0,
            "quantity":       config.NIFTY_LOT_SIZE,
            "vix_at_entry":   vix,
            "iv_regime":      iv_regime,
            "trade_score":    decision.get("trade_score", 0),
            "claude_reason":  decision.get("reasoning", "")[:200],
            "sentiment_score":sentiment_score,
            "peak_premium":   entry,
            "status":         "OPEN",
            "entry_time":     _time.time(),
        }

        # Save to CSV first — only register the position if the write succeeds
        try:
            self._log_paper_trade(position)
        except Exception as e:
            log.error(f"📄 PAPER: CSV write failed, trade NOT counted: {e}")
            return {
                "tradingsymbol":  sym,
                "entry_order_id": fake_id,
                "sl_order_id":    f"SL_{fake_id}",
                "target_order_id":f"TGT_{fake_id}",
                "status":         "ERROR",
                "error":          str(e),
                "entry_premium":  entry,
                "initial_sl":     sl,
                "initial_target": target,
                "paper_trade":    True,
            }

        # Trade counter increments only after successful CSV write
        with self._lock:
            self.positions[fake_id] = position

        log.info(f"📄 PAPER: {sym} Entry=Rs{entry} SL=Rs{sl} Target=Rs{target}")

        self.notifier._send(
            title   = f"PAPER {signal.get('option_type','CE')} — {sym}",
            message = (f"SIMULATED ENTRY\nEntry: Rs{entry}  SL: Rs{sl}  "
                       f"Target: Rs{target}\nScore: {decision.get('trade_score',0)}"),
            priority= "default", tags="memo"
        )

        return {
            "tradingsymbol":  sym,
            "entry_order_id": fake_id,
            "sl_order_id":    f"SL_{fake_id}",
            "target_order_id":f"TGT_{fake_id}",
            "status":         "OPEN",
            "error":          None,
            "entry_premium":  entry,
            "initial_sl":     sl,
            "initial_target": target,
            "paper_trade":    True,
        }

    # ── MONITOR LOOP ─────────────────────────────────────────────────
    def _monitor_loop(self):
        while self._running:
            try:
                with self._lock:
                    keys = list(self.positions.keys())
                for key in keys:
                    self._check_position(key)
            except Exception as e:
                log.error(f"Paper monitor error: {e}")
            time.sleep(config.TRAILING_CHECK_SEC)

    def _check_position(self, fake_order_id):
        import time as _time
        pos = self.positions.get(fake_order_id)
        if not pos or pos["status"] != "OPEN":
            return

        # Grace period: skip SL checks for first 90 seconds after entry
        elapsed = _time.time() - pos.get("entry_time", _time.time())
        if elapsed < 90:
            return

        live_premium = self._estimate_premium(pos)
        if live_premium <= 0:
            return

        # Store live P&L for dashboard display
        pos["current_premium"]  = round(live_premium, 1)
        pos["current_pnl_pts"]  = round(live_premium - pos["entry_premium"], 1)
        pos["current_pnl_rs"]   = round(pos["current_pnl_pts"] * pos["quantity"], 0)

        entry          = pos["entry_premium"]
        current_sl     = pos["current_sl"]
        current_target = pos["current_target"]

        # SL hit
        if live_premium <= current_sl:
            pnl_pts = round(current_sl - entry, 1)
            pnl_rs  = round(pnl_pts * pos["quantity"], 2)
            self._close_position(fake_order_id, current_sl, pnl_pts, pnl_rs, "SL_HIT")
            return

        # Target hit — re-analyze then trail or exit (mirrors position_monitor logic)
        if live_premium >= current_target:
            hold_decision = self._reanalyze_for_hold(pos, live_premium)

            if hold_decision == "EXIT":
                pnl_pts = round(live_premium - entry, 1)
                pnl_rs  = round(pnl_pts * pos["quantity"], 2)
                self._close_position(fake_order_id, live_premium,
                                      pnl_pts, pnl_rs, "TARGET_HIT_EXIT")
                return

            new_sl     = round(live_premium - config.TRAILING_SL_POINTS, 1)
            new_sl     = max(new_sl, entry)
            new_target = round(live_premium + (config.TRAILING_SL_POINTS * 2), 1)

            pos["current_sl"]     = new_sl
            pos["current_target"] = new_target
            pos["stage"]         += 1
            pos["sl_updates"]    += 1

            log.info(f"📄 PAPER SL TRAILED: Stage {pos['stage']} "
                     f"SL→Rs{new_sl:.1f} Target→Rs{new_target:.1f}")

            self.notifier._send(
                title   = "PAPER TARGET HIT — SL TRAILED",
                message = (f"{pos['tradingsymbol']}\nPremium: Rs{live_premium:.1f}\n"
                           f"New SL: Rs{new_sl:.1f} | Stage {pos['stage']}"),
                priority="default", tags="chart_increasing"
            )

            try:
                self._update_paper_log(
                    fake_order_id, live_premium,
                    round(live_premium - entry, 1),
                    round((live_premium - entry) * pos["quantity"], 2),
                    f"STAGE_{pos['stage']}_SL_{new_sl:.0f}",
                    pos["stage"], pos["sl_updates"], new_sl,
                )
            except Exception as e:
                log.warning(f"📄 PAPER: failed to write trail to CSV: {e}")

        # VIX tighten check — mirrors position_monitor (CE on VIX rise, PE on VIX drop)
        try:
            vix_data    = self.nse_fetcher.fetch_vix_and_spot()
            current_vix = vix_data.get("vix", pos["vix_at_entry"])
            vix_rise_pct = ((current_vix - pos["vix_at_entry"]) /
                             max(pos["vix_at_entry"], 0.1) * 100)
            vix_drop_pct = -vix_rise_pct
            should_tighten = (
                (pos["option_type"] == "CE" and vix_rise_pct >= config.VIX_TIGHTEN_THRESHOLD) or
                (pos["option_type"] == "PE" and vix_drop_pct >= config.VIX_TIGHTEN_THRESHOLD)
            )
            if should_tighten:
                tight_sl = round(live_premium - config.TIGHTEN_SL_POINTS, 1)
                tight_sl = max(tight_sl, entry)
                if tight_sl > pos["current_sl"]:
                    pos["current_sl"] = tight_sl
                    direction = "rose" if pos["option_type"] == "CE" else "dropped"
                    log.info(f"📄 PAPER VIX TIGHTEN ({direction}): SL→Rs{tight_sl:.1f}")
        except Exception:
            pass

    def _reanalyze_for_hold(self, pos: dict, _live_premium: float) -> str:
        """Mirror of position_monitor._reanalyze_for_hold. Returns HOLD or EXIT."""
        try:
            vix_spot = self.nse_fetcher.fetch_vix_and_spot()
            if not vix_spot:
                return "EXIT"
            vix       = vix_spot.get("vix", 15)
            vix_entry = pos["vix_at_entry"]
            sent_data = {
                "vix": vix, "vix_change_pct": vix_spot.get("vix_pChange", 0),
                "pcr_oi": 1.0, "user_sentiment": "NEUTRAL",
                "fii_net": 0, "dii_net": 0,
                "sgx_nifty_change_pct": 0, "dow_futures_change_pct": 0,
                "dxy_change_pct": 0, "crude_price": 80, "crude_change_pct": 0,
                "usdinr": 83.5, "usdinr_change": 0,
                "geopolitical": "NONE", "event_today": "NONE",
                "nifty_change_pct": vix_spot.get("spot_pChange", 0),
                "nifty_open_gap_pct": 0, "candle_pattern": "NONE", "volume_vs_avg": 1.0,
            }
            sent = self.sentiment_engine.score(sent_data)
            option_type  = pos["option_type"]
            vix_rise_pct = ((vix - vix_entry) / vix_entry * 100) if vix_entry > 0 else 0
            if option_type == "CE" and vix_rise_pct > 15:
                return "EXIT"
            if option_type == "CE" and sent["score"] < -20:
                return "EXIT"
            if option_type == "PE" and sent["score"] > 20:
                return "EXIT"
            if datetime.now(IST).strftime("%H:%M") >= "15:00":
                return "EXIT"
            if pos["stage"] >= 3:
                return "EXIT"
            return "HOLD"
        except Exception as e:
            log.error(f"📄 PAPER re-analysis error: {e}")
            return "EXIT"

    def _close_position(self, fake_order_id, exit_premium,
                         pnl_pts, pnl_rs, reason):
        pos = self.positions.get(fake_order_id)
        if not pos:
            return

        pos["status"] = reason
        self._update_paper_log(fake_order_id, exit_premium, pnl_pts,
                                pnl_rs, reason, pos["stage"],
                                pos["sl_updates"], pos["current_sl"])

        emoji = "TARGET" if "TARGET" in reason or "EXIT" in reason else "SL HIT"
        self.notifier._send(
            title   = f"PAPER {emoji} — {pos['tradingsymbol']}",
            message = (f"Exit: Rs{exit_premium:.1f}\n"
                       f"P&L: {pnl_pts:+.1f} pts = Rs{pnl_rs:+,.0f}"),
            priority="default",
            tags="tada" if pnl_rs > 0 else "stop_sign"
        )
        log.info(f"📄 PAPER CLOSED: {pos['tradingsymbol']} "
                 f"P&L=Rs{pnl_rs:+,.0f} {reason}")

        with self._lock:
            if fake_order_id in self.positions:
                del self.positions[fake_order_id]

    def _estimate_premium(self, pos) -> float:
        """Estimate current option premium from live spot + ATM delta 0.5."""
        try:
            spot_data    = self.nse_fetcher.fetch_vix_and_spot()
            current_spot = spot_data.get("spot", 0)
            entry_spot   = pos.get("nifty_entry", 0)
            entry_prem   = pos["entry_premium"]
            if not current_spot or not entry_spot:
                return entry_prem
            spot_move = current_spot - entry_spot
            # Use 0.35 delta — typical for slightly OTM Nifty options
            if pos["option_type"] == "CE":
                estimated = entry_prem + spot_move * 0.35
            else:
                estimated = entry_prem - spot_move * 0.35
            return max(round(estimated, 1), 5)
        except Exception:
            return pos["entry_premium"]

    def get_active_pnl(self) -> dict:
        """Return live P&L for all open positions keyed by fake_order_id."""
        with self._lock:
            return {
                fid: {
                    "current_premium": pos.get("current_premium", pos["entry_premium"]),
                    "current_pnl_pts": pos.get("current_pnl_pts", 0),
                    "current_pnl_rs":  pos.get("current_pnl_rs",  0),
                }
                for fid, pos in self.positions.items()
            }

    def _get_live_premium(self, tradingsymbol) -> float:
        try:
            oc = self.nse_fetcher.fetch_option_chain()
            if not oc:
                return 0.0
            for entry in oc.get("records", {}).get("data", []):
                for side in ["CE", "PE"]:
                    d = entry.get(side, {})
                    if d and d.get("identifier", "") == tradingsymbol:
                        return float(d.get("lastPrice", 0))
        except Exception:
            pass
        return 0.0

    def get_todays_summary(self) -> dict:
        today = datetime.now(IST).strftime("%Y-%m-%d")
        rows  = [r for r in self._read_log() if r.get("date") == today]
        total_pnl = wins = losses = open_trades = 0
        for r in rows:
            pnl = float(r.get("pnl_rupees", 0) or 0)
            total_pnl += pnl
            st = r.get("status", "")
            if "TARGET" in st or "EXIT" in st: wins += 1
            elif "SL" in st:                   losses += 1
            elif st == "OPEN":                  open_trades += 1
        return {
            "mode": "PAPER",
            "total_pnl":    round(total_pnl, 2),
            "wins":         wins,
            "losses":       losses,
            "open_trades":  open_trades,
            "total_trades": len(rows),
            "win_rate":     round(wins / max(wins + losses, 1) * 100, 1),
            "trades":       rows,
            "active_positions": len(self.positions),
        }

    def get_all_paper_trades(self) -> list:
        return self._read_log()

    def _ensure_log(self):
        PAPER_LOG_FILE.parent.mkdir(exist_ok=True)
        if not PAPER_LOG_FILE.exists():
            with open(PAPER_LOG_FILE, "w", newline="", encoding="utf-8") as f:
                csv.DictWriter(f, fieldnames=PAPER_HEADERS).writeheader()

    def _log_paper_trade(self, pos):
        now = datetime.now(IST)
        row = {h: "" for h in PAPER_HEADERS}
        row.update({
            "date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S"),
            "tradingsymbol": pos["tradingsymbol"], "strike": pos.get("strike", ""),
            "option_type": pos["option_type"],
            "direction": pos["direction"],
            "nifty_entry": pos.get("nifty_entry", ""), "entry_premium": pos["entry_premium"],
            "initial_sl": pos["initial_sl"],
            "nifty_target": pos.get("nifty_target", ""), "initial_target": pos["initial_target"],
            "status": "OPEN", "stage_reached": 1, "sl_updates": 0,
            "vix_at_entry": pos["vix_at_entry"], "iv_regime": pos["iv_regime"],
            "trade_score": pos["trade_score"], "claude_reason": pos["claude_reason"],
            "sentiment_score": pos["sentiment_score"], "fake_order_id": pos["fake_order_id"],
        })
        with open(PAPER_LOG_FILE, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=PAPER_HEADERS).writerow(row)

    def _update_paper_log(self, fake_order_id, exit_premium, pnl_pts,
                           pnl_rs, status, stage, sl_updates, trailing_sl):
        rows = self._read_log()
        for row in rows:
            if row.get("fake_order_id") == fake_order_id:
                row.update({
                    "exit_premium": exit_premium, "pnl_points": pnl_pts,
                    "pnl_rupees": pnl_rs, "status": status,
                    "stage_reached": stage, "sl_updates": sl_updates,
                    "trailing_sl_final": trailing_sl,
                })
                break
        self._write_log(rows)

    def _read_log(self) -> list:
        if not PAPER_LOG_FILE.exists(): return []
        with open(PAPER_LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
            return list(csv.DictReader(f))

    def _write_log(self, rows):
        with open(PAPER_LOG_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=PAPER_HEADERS)
            w.writeheader()
            w.writerows(rows)