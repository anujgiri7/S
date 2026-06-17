"""
config.py — Central configuration
All settings in one place. Never hardcode values elsewhere.
"""
import os
from dotenv import load_dotenv
import pathlib

load_dotenv()
BASE_DIR = pathlib.Path(__file__).parent

# ── ZERODHA ──────────────────────────────────────────────────────────
KITE_API_KEY       = os.getenv("KITE_API_KEY", "")
KITE_API_SECRET    = os.getenv("KITE_API_SECRET", "")
KITE_ACCESS_TOKEN  = os.getenv("KITE_ACCESS_TOKEN", "")

# ── ANTHROPIC ────────────────────────────────────────────────────────
ANTHROPIC_API_KEY  = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL       = "claude-sonnet-4-20250514"
CLAUDE_MAX_TOKENS  = 1500

# ── CAPITAL & RISK ───────────────────────────────────────────────────
CAPITAL            = float(os.getenv("CAPITAL", 10000))
RISK_PERCENT       = 1.0
RISK_PER_TRADE     = CAPITAL * RISK_PERCENT / 100
RR_RATIO           = 2.0

# ── LOT SIZE ─────────────────────────────────────────────────────────
NIFTY_LOT_SIZE     = 65
LOTS_PER_TRADE     = 1

# ── EXPIRY ───────────────────────────────────────────────────────────
MIN_EXPIRY_DAYS    = 3

# ── TRADE SCORE ──────────────────────────────────────────────────────
MIN_TRADE_SCORE       = 7
MAX_PREMIUM_PER_UNIT  = 110   # skip any strike with premium above this per unit

# ── TRAILING SL ──────────────────────────────────────────────────────
# All values are in OPTION PREMIUM POINTS (not Nifty index points)
TRAILING_SL_POINTS      = 25   # SL sits 25 premium points below current premium
TRAILING_CHECK_SEC      = 30   # Check live premium every 30 seconds
VIX_TIGHTEN_THRESHOLD   = 10.0 # If VIX rises more than 10% while in trade → tighten
TIGHTEN_SL_POINTS       = 15   # Tighter SL when VIX rising fast (15 instead of 25)
# Example:
#   Entry premium = 100  →  SL = 75  (100 - 25)  Target = 150
#   Premium hits 150     →  Re-analyze → if HOLD: SL = 125  (150 - 25)
#   Premium hits 200     →  Re-analyze → if HOLD: SL = 175  (200 - 25)
#   If VIX rises 10%+ while holding call → SL = current - 15 (tighter)

# ── PREMIUM BUDGET ───────────────────────────────────────────────────
MAX_PREMIUM_BUDGET = float(os.getenv("MAX_PREMIUM_BUDGET", 6500))

# ── VIX THRESHOLDS ───────────────────────────────────────────────────
VIX_DEFLATED       = 14.0
VIX_NORMAL_HI      = 20.0
VIX_INFLATED       = 25.0

# ── PCR THRESHOLDS ───────────────────────────────────────────────────
PCR_BULL           = 1.2
PCR_BEAR           = 0.8
PCR_STRONG_BULL    = 1.4
PCR_STRONG_BEAR    = 0.6

# ── CURVE POSITION ───────────────────────────────────────────────────
CURVE_HIGH         = 0.65
CURVE_LOW          = 0.35

# ── SENTIMENT ────────────────────────────────────────────────────────
SENTIMENT_STRONG_BULL  =  30
SENTIMENT_BULL         =  10
SENTIMENT_BEAR         = -10
SENTIMENT_STRONG_BEAR  = -30

# ── FII THRESHOLDS (crore) ───────────────────────────────────────────
FII_HEAVY_BUY      =  3000
FII_MILD_BUY       =   500
FII_MILD_SELL      =  -500
FII_HEAVY_SELL     = -3000

# ── MARKET TIMING ────────────────────────────────────────────────────
MARKET_OPEN        = "09:15"
MARKET_CLOSE       = "15:30"
NO_TRADE_OPEN      = "09:30"
NO_TRADE_CLOSE     = "15:00"
SQUAREOFF_TIME     = "15:15"
SCAN_INTERVAL_SEC        = 150
CLAUDE_CALL_INTERVAL_SEC = 150  # Call Claude at most once every 150 seconds

# ── ZONE INPUT TIMING ────────────────────────────────────────────────
ZONE_SUBMIT_DEADLINE = "09:15"  # Must submit zones before this time

# All market data fetched from Zerodha Kite API — no NSE URLs needed

# ── PATHS ─────────────────────────────────────────────────────────────
TRADE_LOG_CSV = BASE_DIR / "monitor" / "trade_log.csv"
BOT_LOG       = BASE_DIR / "monitor" / "nifty_bot.log"
TOKEN_FILE    = BASE_DIR / "broker"  / "access_token.txt"
ZONE_FILE     = BASE_DIR / "monitor" / "zone_input.json"
FLIP_FILE     = BASE_DIR / "monitor" / "zone_flip.json"

# ── FLASK ─────────────────────────────────────────────────────────────
FLASK_HOST          = os.getenv("FLASK_HOST", "0.0.0.0")
FLASK_PORT          = int(os.getenv("FLASK_PORT", 5000))
FLASK_SECRET_KEY    = os.getenv("FLASK_SECRET_KEY", "niftybot_default_secret_change_me")
DASHBOARD_PASSWORD  = os.getenv("DASHBOARD_PASSWORD", "nifty2024")
# On AWS set this to http://<public-ip>:<port> or https://<domain>
DASHBOARD_BASE_URL  = os.getenv("DASHBOARD_BASE_URL", f"http://127.0.0.1:{int(os.getenv('FLASK_PORT', 5000))}")

# ── PAPER TRADING ────────────────────────────────────────────────────
PAPER_TRADE_MODE = os.getenv('PAPER_TRADE_MODE', 'false').lower() == 'true'
PAPER_LOG_CSV    = BASE_DIR / 'monitor' / 'paper_trade_log.csv'

# ── NTFY NOTIFICATIONS ───────────────────────────────────────────────
NTFY_TOPIC    = os.getenv("NTFY_TOPIC", "niftybot_default")