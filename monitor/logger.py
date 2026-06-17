"""
monitor/logger.py
──────────────────
Trade journal with trailing SL tracking fields.
"""
import csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from datetime import datetime
import pytz
import config

IST = pytz.timezone("Asia/Kolkata")

HEADERS = [
    "date", "time", "tradingsymbol", "direction", "strategy",
    "option_type", "entry_price", "sl_price", "target_price",
    "quantity", "exit_price", "pnl", "status", "error",
    "entry_order_id", "sl_order_id", "target_order_id",
    "trade_score", "rr_ratio",
    "entry_premium", "initial_sl", "initial_target",
    "trailing_sl_final", "sl_updates", "stage_reached",
    "vix_at_entry", "iv_regime",
    "claude_reason", "sentiment_score",
]


class TradeLogger:

    def __init__(self):
        self.filepath = config.TRADE_LOG_CSV
        self.filepath.parent.mkdir(exist_ok=True)
        self._ensure_headers()

    def _ensure_headers(self):
        if not self.filepath.exists():
            with open(self.filepath, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=HEADERS)
                writer.writeheader()
            return
        # File exists — check if first row is actually a header row.
        # If the file was created before header-writing was in place, the first
        # row will be a data row (starts with a date like "2026-"). Prepend headers.
        with open(self.filepath, "r", encoding="utf-8", errors="ignore") as f:
            first = f.readline()
        if not first.startswith("date"):
            existing = self.filepath.read_bytes()
            with open(self.filepath, "wb") as f:
                header_line = ",".join(HEADERS) + "\n"
                f.write(header_line.encode("utf-8"))
                f.write(existing)

    def log_trade(self, trade: dict):
        now = datetime.now(IST)
        row = {h: "" for h in HEADERS}
        row.update({
            "date":             now.strftime("%Y-%m-%d"),
            "time":             now.strftime("%H:%M:%S"),
            "tradingsymbol":    trade.get("tradingsymbol", ""),
            "direction":        trade.get("direction", ""),
            "strategy":         trade.get("strategy", ""),
            "option_type":      trade.get("option_type", ""),
            "entry_price":      trade.get("entry_price", ""),
            "sl_price":         trade.get("sl_price", ""),
            "target_price":     trade.get("target_price", ""),
            "quantity":         trade.get("quantity", ""),
            "exit_price":       trade.get("exit_price", ""),
            "pnl":              trade.get("pnl", ""),
            "status":           trade.get("status", "OPEN"),
            "error":            str(trade.get("error", ""))[:200],
            "entry_order_id":   trade.get("entry_order_id", ""),
            "sl_order_id":      trade.get("sl_order_id", ""),
            "target_order_id":  trade.get("target_order_id", ""),
            "trade_score":      trade.get("trade_score", ""),
            "rr_ratio":         trade.get("rr_ratio", ""),
            "entry_premium":    trade.get("entry_premium", trade.get("entry_price", "")),
            "initial_sl":       trade.get("initial_sl", trade.get("sl_price", "")),
            "initial_target":   trade.get("initial_target", trade.get("target_price", "")),
            "trailing_sl_final":trade.get("trailing_sl_final", ""),
            "sl_updates":       trade.get("sl_updates", 0),
            "stage_reached":    trade.get("stage_reached", 1),
            "vix_at_entry":     trade.get("vix_at_entry", ""),
            "iv_regime":        trade.get("iv_regime", ""),
            "claude_reason":    str(trade.get("claude_reason", ""))[:200],
            "sentiment_score":  trade.get("sentiment_score", ""),
        })
        with open(self.filepath, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=HEADERS)
            writer.writerow(row)

    def update_trade_exit(self, entry_order_id: str,
                           exit_price: float, pnl: float, status: str):
        rows = self._read_all()
        for row in rows:
            if row["entry_order_id"] == entry_order_id:
                if exit_price > 0:
                    row["exit_price"]  = exit_price
                    row["pnl"]         = pnl
                row["status"] = status
                break
        self._write_all(rows)

    def update_trailing_fields(self, entry_order_id: str,
                                trailing_sl: float, sl_updates: int,
                                stage: int):
        rows = self._read_all()
        for row in rows:
            if row["entry_order_id"] == entry_order_id:
                row["trailing_sl_final"] = trailing_sl
                row["sl_updates"]        = sl_updates
                row["stage_reached"]     = stage
                break
        self._write_all(rows)

    def get_todays_summary(self) -> dict:
        today = datetime.now(IST).strftime("%Y-%m-%d")
        rows  = [r for r in self._read_all() if r.get("date") == today]
        total_pnl = wins = losses = open_trades = 0
        for r in rows:
            pnl_val = float(r["pnl"]) if r["pnl"] else 0
            total_pnl += pnl_val
            st = str(r.get("status", ""))
            if "TARGET" in st or "EXIT" in st: wins += 1
            elif "SL" in st:                   losses += 1
            elif st == "OPEN":                 open_trades += 1
            # FAILED trades are included in total_trades count but not wins/losses
        return {
            "total_pnl":    round(total_pnl, 2),
            "wins":         wins,
            "losses":       losses,
            "open_trades":  open_trades,
            "total_trades": len(rows),
            "win_rate":     round(wins / max(wins+losses, 1) * 100, 1),
            "trades":       rows,
        }

    def get_all_trades(self) -> list:
        return self._read_all()

    def _read_all(self) -> list:
        if not self.filepath.exists(): return []
        with open(self.filepath, "r", encoding="utf-8", errors="ignore") as f:
            return list(csv.DictReader(f))

    def _write_all(self, rows: list):
        with open(self.filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=HEADERS)
            writer.writeheader()
            writer.writerows(rows)