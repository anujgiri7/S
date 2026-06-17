"""
analysis/zone_input.py
───────────────────────
Manages the manual zone input submitted every morning 8:30-9:00 AM.

Stores:
  - Strongest demand zone (proximal + distal)
  - Strong demand zone (proximal + distal)
  - Strongest supply zone (proximal + distal)
  - Strong supply zone (proximal + distal)
  - Zone note (plain language trading plan)
  - Sentiment + geopolitical note

Priority logic:
  Strongest zone = highest conviction trade
  Strong zone    = secondary trade, give respect
  If zone not given (both 0) = ignored

Zone flip:
  No automatic flip. You send update via dashboard anytime.
  Bot follows morning instruction until you send new command.
"""

import json
import pathlib
from datetime import datetime
import pytz

IST            = pytz.timezone("Asia/Kolkata")
DATA_DIR       = pathlib.Path(__file__).parent.parent / "monitor"
ZONE_FILE      = DATA_DIR / "zone_input.json"
FLIP_FILE      = DATA_DIR / "zone_flip.json"
TRADING_FILE   = DATA_DIR / "trading_enabled.json"


# ── SAVE MORNING ZONES ────────────────────────────────────────────────
def save_zones(data: dict) -> dict:
    """
    Save morning zone input from dashboard.
    Called at 8:30-9:00 AM every day.

    data = {
        "strongest_demand": {"proximal": 23500, "distal": 23400},
        "strong_demand":    {"proximal": 23700, "distal": 23600},
        "strongest_supply": {"proximal": 24500, "distal": 24600},
        "strong_supply":    {"proximal": 24200, "distal": 24300},
        "zone_note":        "Buy call at strongest demand...",
        "sentiment":        "NEGATIVE",
        "sentiment_note":   "RBI policy today, wait till 11AM",
    }
    """
    DATA_DIR.mkdir(exist_ok=True)
    today = datetime.now(IST).strftime("%Y-%m-%d")

    fii_buy  = float(data.get("fii_buy",  0) or 0)
    fii_sell = float(data.get("fii_sell", 0) or 0)
    dii_buy  = float(data.get("dii_buy",  0) or 0)
    dii_sell = float(data.get("dii_sell", 0) or 0)

    record = {
        "date":             today,
        "time_submitted":   datetime.now(IST).strftime("%H:%M"),
        "submitted":        True,
        "strongest_demand": data.get("strongest_demand", {"proximal": 0, "distal": 0}),
        "strong_demand":    data.get("strong_demand",    {"proximal": 0, "distal": 0}),
        "strongest_supply": data.get("strongest_supply", {"proximal": 0, "distal": 0}),
        "strong_supply":    data.get("strong_supply",    {"proximal": 0, "distal": 0}),
        "zone_note":        data.get("zone_note",        ""),
        "sentiment":        data.get("sentiment",        "NEUTRAL").upper(),
        "sentiment_note":   data.get("sentiment_note",   ""),
        "fii_buy":          fii_buy,
        "fii_sell":         fii_sell,
        "fii_net":          round(fii_buy - fii_sell, 2),
        "dii_buy":          dii_buy,
        "dii_sell":         dii_sell,
        "dii_net":          round(dii_buy - dii_sell, 2),
    }

    with open(ZONE_FILE, "w") as f:
        json.dump(record, f, indent=2)

    # Clear any previous flip commands for fresh day
    if FLIP_FILE.exists():
        FLIP_FILE.unlink()

    enable_trading()
    return record


# ── TRADING ENABLE / DISABLE ──────────────────────────────────────────
def enable_trading():
    """Called automatically when zones are submitted. Unlocks trading for the day."""
    DATA_DIR.mkdir(exist_ok=True)
    today = datetime.now(IST).strftime("%Y-%m-%d")
    with open(TRADING_FILE, "w") as f:
        json.dump({"date": today, "enabled": True,
                   "enabled_at": datetime.now(IST).strftime("%H:%M")}, f, indent=2)


def disable_trading():
    """Called at 3:15 PM squareoff. Resets trading lock for next morning."""
    if TRADING_FILE.exists():
        with open(TRADING_FILE) as f:
            data = json.load(f)
        data["enabled"] = False
        with open(TRADING_FILE, "w") as f:
            json.dump(data, f, indent=2)


def is_trading_enabled() -> bool:
    """Returns True only if zones were submitted today (trading explicitly unlocked)."""
    today = datetime.now(IST).strftime("%Y-%m-%d")
    if not TRADING_FILE.exists():
        return False
    try:
        with open(TRADING_FILE) as f:
            data = json.load(f)
        return data.get("date") == today and data.get("enabled", False)
    except Exception:
        return False


# ── GET TODAY'S ZONES ─────────────────────────────────────────────────
def get_zones() -> dict:
    """
    Get today's zone input.
    Returns submitted zones or empty default if not submitted yet.
    """
    today = datetime.now(IST).strftime("%Y-%m-%d")

    if ZONE_FILE.exists():
        with open(ZONE_FILE) as f:
            data = json.load(f)
        if data.get("date") == today and data.get("submitted"):
            # Apply any intraday flip commands
            flips = get_flip_commands()
            if flips:
                data["active_flips"] = flips
            else:
                data["active_flips"] = []
            return data

    # Not submitted yet — return yesterday's zones greyed out
    if ZONE_FILE.exists():
        with open(ZONE_FILE) as f:
            yesterday = json.load(f)
        yesterday["submitted"]   = False
        yesterday["greyed_out"]  = True
        yesterday["active_flips"]= []
        yesterday["note"]        = "Yesterday's zones — not yet updated for today"
        return yesterday

    return _empty_zones()


# ── ZONES SUBMITTED CHECK ─────────────────────────────────────────────
def zones_submitted_today() -> bool:
    """Returns True only if zones submitted for today."""
    today = datetime.now(IST).strftime("%Y-%m-%d")
    if ZONE_FILE.exists():
        with open(ZONE_FILE) as f:
            data = json.load(f)
        return data.get("date") == today and data.get("submitted", False)
    return False


# ── INTRADAY ZONE FLIP ────────────────────────────────────────────────
def save_flip_command(flip_note: str) -> dict:
    """
    Save an intraday zone flip command.
    You call this from dashboard anytime during trading hours.

    flip_note: plain language instruction
    Example: "Strong demand 23700 has broken, now acting as supply.
              Stop buying calls, wait for bounce to 23700 for PUT entry."
    """
    DATA_DIR.mkdir(exist_ok=True)
    record = {
        "time":      datetime.now(IST).strftime("%H:%M"),
        "timestamp": datetime.now(IST).isoformat(),
        "note":      flip_note,
    }

    flips = get_flip_commands()
    flips.append(record)

    with open(FLIP_FILE, "w") as f:
        json.dump(flips, f, indent=2)

    return record


def get_flip_commands() -> list:
    """Get all intraday flip commands submitted today."""
    if not FLIP_FILE.exists():
        return []
    try:
        with open(FLIP_FILE) as f:
            return json.load(f)
    except Exception:
        return []


# ── ZONE VALIDITY CHECK ───────────────────────────────────────────────
def is_zone_valid(zone: dict) -> bool:
    """A zone is valid if both proximal and distal are non-zero."""
    return (zone.get("proximal", 0) > 0 and
            zone.get("distal", 0) > 0)


def get_active_demand_zones(zones: dict) -> list:
    """
    Returns active demand zones in priority order.
    Strongest first, then strong.
    Skips zones that are not filled (both 0).
    """
    active = []
    sd = zones.get("strongest_demand", {})
    strd = zones.get("strong_demand", {})

    if is_zone_valid(sd):
        active.append({
            **sd,
            "type":     "DEMAND",
            "strength": "STRONGEST",
            "label":    "Strongest Demand",
        })
    if is_zone_valid(strd):
        active.append({
            **strd,
            "type":     "DEMAND",
            "strength": "STRONG",
            "label":    "Strong Demand",
        })
    return active


def get_active_supply_zones(zones: dict) -> list:
    """
    Returns active supply zones in priority order.
    Strongest first, then strong.
    """
    active = []
    ss  = zones.get("strongest_supply", {})
    sts = zones.get("strong_supply", {})

    if is_zone_valid(ss):
        active.append({
            **ss,
            "type":     "SUPPLY",
            "strength": "STRONGEST",
            "label":    "Strongest Supply",
        })
    if is_zone_valid(sts):
        active.append({
            **sts,
            "type":     "SUPPLY",
            "strength": "STRONG",
            "label":    "Strong Supply",
        })
    return active


def get_nearest_zone_to_price(spot: float, zones: dict) -> dict:
    """
    Find the nearest active zone to current price.
    Used by Claude to determine what zone price is approaching.
    """
    all_zones = get_active_demand_zones(zones) + get_active_supply_zones(zones)
    if not all_zones:
        return {}

    # Calculate distance from spot to each zone's proximal
    for z in all_zones:
        z["dist"] = abs(spot - z.get("proximal", 0))

    nearest = min(all_zones, key=lambda x: x["dist"])
    return nearest


def build_zone_summary(zones: dict, spot: float) -> str:
    """
    Build a text summary of zones for Claude's context.
    """
    if not zones.get("submitted"):
        return "ZONES NOT SUBMITTED YET — DO NOT TRADE"

    lines = ["MANUAL ZONES (marked by trader this morning):"]

    demand = get_active_demand_zones(zones)
    supply = get_active_supply_zones(zones)

    for z in demand:
        dist = abs(spot - z["proximal"])
        lines.append(
            f"  {z['label']}: {z['proximal']} - {z['distal']} "
            f"(price is {dist:.0f} pts away)"
        )

    for z in supply:
        dist = abs(spot - z["proximal"])
        lines.append(
            f"  {z['label']}: {z['proximal']} - {z['distal']} "
            f"(price is {dist:.0f} pts away)"
        )

    if zones.get("zone_note"):
        lines.append(f"\nTRADER ZONE NOTE: {zones['zone_note']}")

    flips = zones.get("active_flips", [])
    if flips:
        lines.append("\nINTRADAY ZONE FLIP COMMANDS:")
        for f in flips:
            lines.append(f"  [{f['time']}] {f['note']}")

    return "\n".join(lines)


def _empty_zones() -> dict:
    return {
        "date":             "",
        "submitted":        False,
        "greyed_out":       False,
        "strongest_demand": {"proximal": 0, "distal": 0},
        "strong_demand":    {"proximal": 0, "distal": 0},
        "strongest_supply": {"proximal": 0, "distal": 0},
        "strong_supply":    {"proximal": 0, "distal": 0},
        "zone_note":        "",
        "sentiment":        "NEUTRAL",
        "sentiment_note":   "",
        "fii_buy":          0,
        "fii_sell":         0,
        "fii_net":          0,
        "dii_buy":          0,
        "dii_sell":         0,
        "dii_net":          0,
        "active_flips":     [],
        "note":             "No zones submitted",
    }