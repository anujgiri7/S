"""
analysis/morning_input.py
─────────────────────────────────────────────────────────────────────
YOUR MORNING INPUT LAYER — 9:00 AM every day

Before market opens you tell the system:
  1. Your overall sentiment (POSITIVE / NEGATIVE / NEUTRAL)
  2. Any specific instructions for today
  3. Any news you are aware of

This gets stored and used in every Claude decision today.
Dashboard has a simple form to submit this.
─────────────────────────────────────────────────────────────────────
"""

import json
import pathlib
from datetime import datetime
import pytz

IST      = pytz.timezone("Asia/Kolkata")
DATA_DIR = pathlib.Path(__file__).parent.parent / "monitor"
INPUT_FILE = DATA_DIR / "morning_input.json"


def save_morning_input(sentiment: str, notes: str = "",
                        no_trade_reason: str = "") -> dict:
    """
    Save your morning assessment.
    Called from dashboard form at 9 AM.

    sentiment: "POSITIVE" / "NEGATIVE" / "NEUTRAL"
    notes: any free text — "Budget day, wait after announcement"
    no_trade_reason: if you want to block all trades today
    """
    DATA_DIR.mkdir(exist_ok=True)
    today = datetime.now(IST).strftime("%Y-%m-%d")

    data = {
        "date":             today,
        "time":             datetime.now(IST).strftime("%H:%M"),
        "sentiment":        sentiment.upper(),
        "notes":            notes,
        "no_trade_today":   bool(no_trade_reason),
        "no_trade_reason":  no_trade_reason,
        "submitted":        True,
    }

    with open(INPUT_FILE, "w") as f:
        json.dump(data, f, indent=2)

    return data


def get_morning_input() -> dict:
    """Get today's morning input. Returns neutral default if not submitted."""
    today = datetime.now(IST).strftime("%Y-%m-%d")

    if INPUT_FILE.exists():
        with open(INPUT_FILE) as f:
            data = json.load(f)
        if data.get("date") == today:
            return data

    # Default if not submitted
    return {
        "date":           today,
        "sentiment":      "NEUTRAL",
        "notes":          "Morning input not submitted yet",
        "no_trade_today": False,
        "no_trade_reason":"",
        "submitted":      False,
    }


def is_no_trade_day() -> tuple:
    """Check if you blocked trading today."""
    inp = get_morning_input()
    return inp.get("no_trade_today", False), inp.get("no_trade_reason", "")
