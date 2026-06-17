"""
backtest.py
───────────
Backtest the Nifty bot strategy using Kite historical data.
Uses dummy entry premium of 100; simulates premium movement
with ATM delta 0.5 (1 Nifty point = 0.5 premium point).

How to run:
  venv\\Scripts\\Activate.ps1
  python broker\\zerodha_login.py          # once to get token
  python backtest.py                       # last 30 days, Claude decisions
  python backtest.py --days 60             # extend to 60 days
  python backtest.py --no-claude           # fast mode: rule-based decisions
"""

import sys, os, csv, argparse, time
from datetime import datetime, timedelta
import pytz

sys.path.insert(0, os.path.dirname(__file__))

import config
from broker.kite_connector import get_kite
from data.candle_builder import CandleBuilder
from analysis.indicators import Indicators
from analysis.claude_brain import ClaudeBrain

IST           = pytz.timezone("Asia/Kolkata")
NIFTY_TOKEN   = 256265

ENTRY_PREMIUM = 100
SL_POINTS     = config.TRAILING_SL_POINTS   # 25 pts below current peak
TARGET_POINTS = SL_POINTS * 2               # 50 pts above entry
DELTA         = 0.5                          # ATM call/put delta


# ── Fetch 15min candles preserving full datetime ────────────────────────────

def _fetch_15m(kite, days_back: int) -> list:
    ist_now = datetime.now(IST)
    from_dt = ist_now - timedelta(days=days_back)

    raw = kite.historical_data(
        instrument_token = NIFTY_TOKEN,
        from_date        = from_dt.strftime("%Y-%m-%d"),
        to_date          = ist_now.strftime("%Y-%m-%d"),
        interval         = "15minute",
        continuous       = False,
        oi               = False,
    )

    candles = []
    for row in raw:
        dt = row["date"]
        if hasattr(dt, "tzinfo") and dt.tzinfo is not None:
            dt = dt.astimezone(IST)
        candles.append({
            "datetime": dt,
            "date":     dt.strftime("%Y-%m-%d"),
            "time":     dt.strftime("%H:%M"),
            "open":     float(row["open"]),
            "high":     float(row["high"]),
            "low":      float(row["low"]),
            "close":    float(row["close"]),
            "volume":   int(row["volume"]),
        })
    return candles


# ── Build synthetic snapshot for ClaudeBrain ────────────────────────────────

def _build_snapshot(candle, preceding, daily_up_to, indic_calc,
                    trades_today, last_trade):
    spot = candle["close"]

    recent_daily = daily_up_to[-20:] if len(daily_up_to) >= 20 else daily_up_to
    if recent_daily:
        support    = min(c["low"]  for c in recent_daily)
        resistance = max(c["high"] for c in recent_daily)
    else:
        support    = spot * 0.98
        resistance = spot * 1.02

    rng = resistance - support
    curve_pct = (spot - support) / rng * 100 if rng > 0 else 50

    if curve_pct >= 65:
        c_action, c_label = "BUY_PUT",     "NEAR_RESISTANCE"
    elif curve_pct <= 35:
        c_action, c_label = "BUY_CALL",    "NEAR_SUPPORT"
    else:
        c_action, c_label = "CHECK_TREND", "MIDRANGE"

    indic = indic_calc.calculate(preceding) if len(preceding) >= 14 else indic_calc._empty()

    cb      = CandleBuilder()
    pattern = cb.detect_candle_pattern(candle)
    span    = candle["high"] - candle["low"]
    body    = abs(candle["close"] - candle["open"]) / span if span > 0 else 0.5

    recent_for_vol = preceding[-20:] if len(preceding) >= 20 else preceding
    avg_vol    = sum(c["volume"] for c in recent_for_vol) / len(recent_for_vol) if recent_for_vol else 1
    vol_vs_avg = round(candle["volume"] / avg_vol, 2) if avg_vol > 0 else 1.0

    return {
        "spot":           spot,
        "support":        support,
        "resistance":     resistance,
        "curve_position": {
            "position_pct": curve_pct,
            "label":        c_label,
            "action":       c_action,
            "reasoning":    f"Spot at {curve_pct:.1f}% of 20-day range",
        },
        "sentiment": {
            "score":    0,
            "label":    "NEUTRAL",
            "factors":  [],
            "override": "None",
            "summary":  "No live sentiment in backtest mode",
        },
        "best_zone": {
            "type": "NONE", "strength": 0, "points": 0, "max_points": 17,
            "grade": "N/A", "proximal": 0, "distal": 0,
            "freshness": "N/A", "legout": "N/A", "base_candles": 0,
            "oi_wall": False, "proximity": "N/A", "prox_note": "N/A",
        },
        "vix":            15.0,
        "vix_change_pct": 0,
        "iv_regime":      "NORMAL",
        "pcr":            1.0,
        "max_pain":       round(spot / 50) * 50,
        "oi_buildup":     {"signals": ["NONE"]},
        "atm_strike":     round(spot / 50) * 50,
        "indicators": {
            "sma50":        indic["sma50"],
            "ema20":        indic["ema20"],
            "stoch_k":      indic["stoch_k"],
            "stoch_d":      indic["stoch_d"],
            "stoch_signal": indic["stoch_signal"],
            "rsi":          indic["rsi"],
            "rsi_signal":   indic["rsi_signal"],
            "trend":        indic["trend"],
        },
        "candle_15m": {
            "pattern":       pattern,
            "body_pct":      body,
            "volume_vs_avg": vol_vs_avg,
        },
        "zone_summary":   "BACKTEST — no manual zones. Decide from technicals only.",
        "zone_note":      "BACKTEST",
        "zone_sentiment": "NEUTRAL",
        "zone_note_geo":  "None",
        "active_flips":   [],
        "trades_today":   trades_today,
        "last_trade":     last_trade,
        "time_ist":       candle["time"],
    }


# ── Rule-based decision (no Claude API) ─────────────────────────────────────

def _rule_decision(snapshot):
    indic  = snapshot["indicators"]
    action = snapshot["curve_position"]["action"]
    rsi    = indic.get("rsi", 50)
    stoch  = indic.get("stoch_k", 50)
    trend  = indic.get("trend", "SIDEWAYS")

    if (rsi < 35 and stoch < 25 and action == "BUY_CALL"
            and trend in ("UPTREND", "SIDEWAYS")):
        return {
            "decision": "BUY_CALL", "trade_score": 8,
            "entry_level": 100, "stop_loss": 75, "target": 150,
            "primary_reason": f"RSI {rsi:.0f}+Stoch {stoch:.0f} oversold near support",
        }

    if (rsi > 65 and stoch > 75 and action == "BUY_PUT"
            and trend in ("DOWNTREND", "SIDEWAYS")):
        return {
            "decision": "BUY_PUT", "trade_score": 8,
            "entry_level": 100, "stop_loss": 75, "target": 150,
            "primary_reason": f"RSI {rsi:.0f}+Stoch {stoch:.0f} overbought near resistance",
        }

    return {
        "decision": "WAIT", "trade_score": 0,
        "primary_reason": "No strong signal",
        "wait_reason": "Indicators not aligned",
    }


# ── Simulate trade using trailing SL ────────────────────────────────────────

def _simulate_trade(direction, entry_spot, subsequent):
    """
    Returns (exit_premium, status, duration_candles).
    Premium modelled as: ENTRY + spot_move * delta.
    Trailing SL: SL moves up as premium peaks.
    """
    current_sl   = ENTRY_PREMIUM - SL_POINTS   # 75 initially
    peak_premium = ENTRY_PREMIUM

    for i, candle in enumerate(subsequent):
        # Auto square-off at 15:15
        if candle["time"] >= config.SQUAREOFF_TIME:
            spot_move = candle["close"] - entry_spot
            prem = ENTRY_PREMIUM + spot_move * (DELTA if direction == "BUY_CALL" else -DELTA)
            prem = max(prem, 5)     # option can't go to 0 in this model
            return prem, "SQUAREOFF", i + 1

        spot_move = candle["close"] - entry_spot
        if direction == "BUY_CALL":
            prem = ENTRY_PREMIUM + spot_move * DELTA
        else:
            prem = ENTRY_PREMIUM - spot_move * DELTA
        prem = max(prem, 5)

        # Trail SL when premium makes new highs
        if prem > peak_premium:
            peak_premium = prem
            new_sl = peak_premium - SL_POINTS
            if new_sl > current_sl:
                current_sl = new_sl

        # SL hit
        if prem <= current_sl:
            return current_sl, "SL_HIT", i + 1

    # No more candles (end of day data)
    if not subsequent:
        return ENTRY_PREMIUM, "SQUAREOFF", 0

    last_move = subsequent[-1]["close"] - entry_spot
    if direction == "BUY_CALL":
        final_prem = ENTRY_PREMIUM + last_move * DELTA
    else:
        final_prem = ENTRY_PREMIUM - last_move * DELTA
    return max(final_prem, 5), "SQUAREOFF", len(subsequent)


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Nifty Bot Backtest")
    parser.add_argument("--days",      type=int, default=30,
                        help="Days to backtest (default: 30)")
    parser.add_argument("--no-claude", action="store_true",
                        help="Use rule-based decisions (no Claude API calls)")
    args = parser.parse_args()

    mode_label = "Rule-based (fast)" if args.no_claude else "Claude AI"
    print(f"\n{'='*58}")
    print("  NIFTY BOT BACKTEST")
    print(f"  Period  : Last {args.days} trading days")
    print(f"  Decisions: {mode_label}")
    print(f"  Entry premium: {ENTRY_PREMIUM}  SL: {SL_POINTS} pts  Target: {TARGET_POINTS} pts")
    print(f"  Lot size: {config.NIFTY_LOT_SIZE}  Max trades/day: {config.MAX_TRADES_PER_DAY}")
    print(f"{'='*58}\n")

    # Connect Kite
    try:
        kite = get_kite()
    except RuntimeError as e:
        print(f"\nERROR: {e}\n")
        sys.exit(1)

    # Fetch data
    print(f"Fetching {args.days}d of 15min candles from Kite...")
    candles_15m = _fetch_15m(kite, days_back=args.days)
    if not candles_15m:
        print("ERROR: No candles returned. Token may be expired — run zerodha_login.py.")
        sys.exit(1)

    print(f"Fetching 90d daily candles for support/resistance...")
    cb_daily = CandleBuilder(kite=kite)
    candles_daily = cb_daily.fetch("day", days_back=90)

    print(f"Got {len(candles_15m)} 15min candles, {len(candles_daily)} daily candles\n")

    # Group 15min candles by day
    days_map: dict[str, list] = {}
    for c in candles_15m:
        days_map.setdefault(c["date"], []).append(c)

    indic_calc = Indicators()
    brain      = None if args.no_claude else ClaudeBrain()

    results: list[dict] = []
    all_preceding: list[dict] = []   # rolling window of all 15min candles seen

    for day_str in sorted(days_map.keys()):
        day_candles = [c for c in days_map[day_str]
                       if "09:15" <= c["time"] <= "15:30"]
        if not day_candles:
            all_preceding.extend(days_map[day_str])
            continue

        daily_up_to = [c for c in candles_daily if c["date"] < day_str]

        trades_today   = 0
        last_trade     = "NONE"
        skip_until_idx = 0     # resume scanning after an active trade exits

        for idx, candle in enumerate(day_candles):
            if idx < skip_until_idx:
                continue

            time_str = candle["time"]

            # Only analyse during tradeable window
            if time_str < config.NO_TRADE_OPEN or time_str > config.NO_TRADE_CLOSE:
                continue

            if trades_today >= config.MAX_TRADES_PER_DAY:
                break

            preceding = all_preceding + day_candles[:idx]

            snapshot = _build_snapshot(
                candle, preceding, daily_up_to,
                indic_calc, trades_today, last_trade,
            )

            if args.no_claude:
                decision = _rule_decision(snapshot)
            else:
                decision = brain.decide(snapshot)
                time.sleep(0.5)   # gentle rate limit on Claude API

            direction = decision.get("decision", "WAIT")
            score     = decision.get("trade_score") or 0

            if direction in ("BUY_CALL", "BUY_PUT") and score >= config.MIN_TRADE_SCORE:
                entry_spot  = candle["close"]
                subsequent  = day_candles[idx + 1:]
                exit_prem, status, duration = _simulate_trade(direction, entry_spot, subsequent)

                pnl_points = round(exit_prem - ENTRY_PREMIUM, 1)
                pnl_rupees = round(pnl_points * config.NIFTY_LOT_SIZE, 0)

                record = {
                    "date":             day_str,
                    "time":             time_str,
                    "direction":        direction,
                    "entry_spot":       entry_spot,
                    "entry_premium":    ENTRY_PREMIUM,
                    "exit_premium":     round(exit_prem, 1),
                    "pnl_points":       pnl_points,
                    "pnl_rupees":       pnl_rupees,
                    "status":           status,
                    "duration_candles": duration,
                    "trade_score":      score,
                    "reason":           decision.get("primary_reason", "")[:60],
                }
                results.append(record)

                trades_today   += 1
                last_trade      = "WIN" if pnl_points > 0 else "LOSS"
                skip_until_idx  = idx + 1 + duration

                mark = "WIN" if pnl_points > 0 else "LOSS"
                print(f"  {day_str} {time_str}  {direction:8s}  "
                      f"Spot={entry_spot:,.0f}  "
                      f"PnL={pnl_points:+.0f}pts / Rs{pnl_rupees:+,.0f}  "
                      f"{status:10s}  [{mark}]")

        all_preceding.extend(day_candles)

        day_results = [r for r in results if r["date"] == day_str]
        if day_results:
            day_pnl = sum(r["pnl_rupees"] for r in day_results)
            print(f"  >>> {day_str}: {len(day_results)} trade(s)  "
                  f"Day PnL = Rs{day_pnl:+,.0f}\n")

    # Save CSV
    if results:
        out_path = os.path.join(os.path.dirname(__file__), "monitor", "backtest_results.csv")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=results[0].keys())
            writer.writeheader()
            writer.writerows(results)
        print(f"\nResults saved -> {out_path}")

    _print_summary(results, args.days)


def _print_summary(results, days):
    print(f"\n{'='*58}")
    print("  BACKTEST SUMMARY")
    print(f"{'='*58}")

    if not results:
        print("  No trades fired in the period.")
        print(f"{'='*58}\n")
        return

    total      = len(results)
    wins       = sum(1 for r in results if r["pnl_points"] > 0)
    losses     = total - wins
    win_rate   = wins / total * 100
    total_pts  = sum(r["pnl_points"] for r in results)
    total_rs   = sum(r["pnl_rupees"] for r in results)

    by_day: dict[str, float] = {}
    for r in results:
        by_day[r["date"]] = by_day.get(r["date"], 0) + r["pnl_rupees"]

    best_day  = max(by_day, key=lambda d: by_day[d])
    worst_day = min(by_day, key=lambda d: by_day[d])
    avg_pts   = total_pts / total

    print(f"  Period        : {days} days")
    print(f"  Total trades  : {total}")
    print(f"  Wins          : {wins}  ({win_rate:.0f}%)")
    print(f"  Losses        : {losses}")
    print(f"  Avg P&L/trade : {avg_pts:+.1f} pts")
    print(f"  Total P&L     : {total_pts:+.0f} pts  /  Rs{total_rs:+,.0f}")
    print(f"  Best day      : {best_day}  Rs{by_day[best_day]:+,.0f}")
    print(f"  Worst day     : {worst_day}  Rs{by_day[worst_day]:+,.0f}")
    print(f"{'='*58}\n")


if __name__ == "__main__":
    main()
