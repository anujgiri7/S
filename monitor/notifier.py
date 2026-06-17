"""
monitor/notifier.py
────────────────────
Sends phone notifications using ntfy.sh (free, no signup needed).

Setup:
  1. Download ntfy app on your phone (iOS or Android) — free
  2. Subscribe to your topic name in the app
  3. Set NTFY_TOPIC in your .env file to any unique name
     Example: NTFY_TOPIC=niftybot_anuj_2024

You will receive notifications when:
  - Trade is placed (BUY CALL or BUY PUT)
  - Stop loss is hit
  - Target is hit
  - Setup found but rejected (with reason)
  - Bot starts / stops
"""

import requests
import os
import logging
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

log = logging.getLogger(__name__)

NTFY_BASE  = "https://ntfy.sh"
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "niftybot_default")


class Notifier:

    def __init__(self, topic: str = None):
        self.topic = topic or NTFY_TOPIC
        self.url   = f"{NTFY_BASE}/{self.topic}"

    def _send(self, title: str, message: str,
               priority: str = "default", tags: str = "") -> bool:
        try:
            headers = {
                "Title":    title.encode("ascii", errors="ignore").decode("ascii").strip() or "Nifty Bot",
                "Priority": priority,
            }
            if tags:
                headers["Tags"] = tags

            r = requests.post(self.url, data=message.encode("utf-8"),
                               headers=headers, timeout=5)
            return r.status_code == 200
        except Exception as e:
            log.warning(f"Notification failed: {e}")
            return False

    def trade_placed(self, decision: dict):
        d    = decision.get("decision", "")
        inst = decision.get("instrument", "")
        entry= decision.get("entry_level", 0)
        sl   = decision.get("stop_loss", 0)
        tgt  = decision.get("target", 0)
        score= decision.get("trade_score", 0)
        rr   = decision.get("rr_ratio", "1:2")

        emoji = "🟢" if "CALL" in d else "🔴"
        title = f"{emoji} {d} — {inst}"
        msg   = (f"Entry: {entry}\n"
                 f"SL: {sl}\n"
                 f"Target: {tgt}\n"
                 f"R:R: {rr}  Score: {score}\n"
                 f"Reason: {decision.get('primary_reason','')}")

        self._send(title, msg, priority="high",
                   tags="chart_increasing" if "CALL" in d else "chart_decreasing")

    def trade_skipped(self, reason: str, score: int = 0):
        self._send(
            title   = f"⏸ SETUP SKIPPED — Score {score}",
            message = reason,
            priority= "low",
            tags    = "pause_button",
        )

    def sl_hit(self, instrument: str, pnl: float):
        self._send(
            title   = f"🛑 SL HIT — {instrument}",
            message = f"Stop loss triggered. P&L: ₹{pnl:,.0f}",
            priority= "high",
            tags    = "stop_sign",
        )

    def target_hit(self, instrument: str, pnl: float):
        self._send(
            title   = f"🎯 TARGET HIT — {instrument}",
            message = f"Target achieved! P&L: ₹{pnl:,.0f}",
            priority= "high",
            tags    = "tada",
        )

    def bot_started(self):
        self._send(
            title   = "✅ Nifty Bot Started",
            message = "Bot is running. Market opens at 9:15 AM IST.",
            tags    = "robot",
        )

    def bot_stopped(self):
        self._send(
            title   = "⛔ Nifty Bot Stopped",
            message = "Bot has been stopped.",
            tags    = "robot",
        )

    def squareoff_done(self):
        self._send(
            title   = "🔔 3:15 PM — Auto Square Off",
            message = "All open positions squared off for today.",
            tags    = "bell",
        )
