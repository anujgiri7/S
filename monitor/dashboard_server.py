"""
monitor/dashboard_server.py
────────────────────────────
Flask server with all APIs including zone input and flip commands.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from flask import Flask, jsonify, send_from_directory, request, session, redirect
from flask_cors import CORS
from analysis.morning_input import save_morning_input, get_morning_input
from analysis.zone_input import save_zones, get_zones, save_flip_command
import config

app   = Flask(__name__)
app.json.sort_keys = False   # prevents None-key crash in Python 3.14 json encoder
app.secret_key = config.FLASK_SECRET_KEY
CORS(app)

# Routes exempt from password check
_AUTH_EXEMPT = {"/auth", "/zerodha_callback", "/login_success", "/api/status", "/login", "/api/zerodha_login_url"}

@app.before_request
def require_auth():
    if request.path in _AUTH_EXEMPT:
        return
    if request.path.startswith("/static"):
        return
    if not session.get("authenticated"):
        return redirect("/auth")
_state              = {}
_logger             = None
_paper_trader       = None
_position_monitor   = None
_scan_trigger       = None   # callable set by main.py to fire an immediate scan
_zerodha_connected  = False
_claude_log         = []     # accumulates every Claude decision through the day

def update_state(data):
    global _state, _claude_log
    _state = data
    # Capture every Claude decision into the daily log
    dec = data.get("decision", {})
    if dec and dec.get("decision"):
        from datetime import datetime
        import pytz
        ist = pytz.timezone("Asia/Kolkata")
        entry = {
            "time":           datetime.now(ist).strftime("%H:%M:%S"),
            "scan":           data.get("scan_count", "?"),
            "spot":           data.get("spot", 0),
            "vix":            data.get("vix", 0),
            "pcr":            data.get("pcr", 0),
            "decision":       dec.get("decision", "WAIT"),
            "instrument":     dec.get("instrument", ""),
            "entry_level":    dec.get("entry_level", ""),
            "stop_loss":      dec.get("stop_loss", ""),
            "target":         dec.get("target", ""),
            "confidence":     dec.get("confidence", ""),
            "trade_score":    dec.get("trade_score", 0),
            "rr_ratio":       dec.get("rr_ratio", ""),
            "primary_reason": dec.get("primary_reason", ""),
            "reasoning":      dec.get("reasoning", "") or dec.get("wait_reason", ""),
            "sentiment_score":data.get("sentiment", {}).get("score", 0),
            "sentiment_label":data.get("sentiment", {}).get("label", ""),
            "gate_go":        data.get("risk_gate", {}).get("go", False),
            "gate_reason":    data.get("risk_gate", {}).get("reason", ""),
        }
        _claude_log.append(entry)

def set_logger(l):               global _logger;             _logger = l
def set_paper_trader(pt):        global _paper_trader;       _paper_trader = pt
def set_position_monitor(pm):    global _position_monitor;   _position_monitor = pm
def set_scan_trigger(fn):        global _scan_trigger;       _scan_trigger = fn
def set_zerodha_connected(v):    global _zerodha_connected;  _zerodha_connected = v

@app.route("/auth", methods=["GET"])
def auth_page():
    return """<!DOCTYPE html>
<html><head><meta charset="UTF-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>NiftyBot — Login</title>
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{background:#0b0f1a;color:#e8edf5;font-family:-apple-system,sans-serif;
     display:flex;align-items:center;justify-content:center;min-height:100vh;}
.box{background:#111827;border:1px solid rgba(255,255,255,.07);border-radius:12px;
     padding:36px;width:100%;max-width:360px;}
h2{font-family:'Courier New',monospace;font-size:16px;color:#00d4aa;margin-bottom:6px;}
p{font-size:12px;color:#6b7a96;margin-bottom:24px;font-family:'Courier New',monospace;}
input{width:100%;background:#1a2235;border:1px solid rgba(255,255,255,.1);border-radius:6px;
      padding:10px 14px;color:#e8edf5;font-size:14px;margin-bottom:14px;}
input:focus{outline:none;border-color:#00d4aa;}
button{width:100%;padding:11px;background:#00d4aa;border:none;border-radius:6px;
       color:#000;font-size:13px;font-weight:700;cursor:pointer;font-family:'Courier New',monospace;}
.err{color:#ff4d6d;font-size:12px;font-family:'Courier New',monospace;margin-bottom:10px;}
</style></head>
<body><div class="box">
  <h2>NIFTYBOT ▸ GTF+AI</h2>
  <p>Enter dashboard password to continue</p>
  <form method="POST" action="/auth">
    <div class="err">""" + (request.args.get("error", "")) + """</div>
    <input type="password" name="password" placeholder="Password" autofocus/>
    <button type="submit">Unlock Dashboard</button>
  </form>
</div></body></html>"""

@app.route("/auth", methods=["POST"])
def auth_submit():
    if request.form.get("password") == config.DASHBOARD_PASSWORD:
        session["authenticated"] = True
        return redirect("/")
    return redirect("/auth?error=Wrong+password.+Try+again.")

@app.route("/")
def index():
    return send_from_directory(str(config.BASE_DIR / "ui"), "dashboard.html")

@app.route("/api/analysis")
def api_analysis():
    if not _state:
        return jsonify({"status": "waiting"})
    state = dict(_state)
    # If bot state is stale (zones submitted between scan cycles), inject zone data
    if state.get("status") == "WAITING_FOR_ZONES":
        try:
            from analysis.zone_input import get_zones, zones_submitted_today
            if zones_submitted_today():
                state["manual_zones"] = get_zones()
                state["status"] = "SCAN_PENDING"
                state["message"] = "Zones received — scanning now..."
        except Exception:
            pass
    return jsonify(state)

@app.route("/api/trades")
def api_trades():
    import config as _cfg
    # In paper mode the live trade_log.csv is always empty — serve paper trades instead
    if _cfg.PAPER_TRADE_MODE and _paper_trader:
        summary = _paper_trader.get_todays_summary()
        # Merge live P&L into OPEN paper rows
        live_pnl = _paper_trader.get_active_pnl()
        for row in summary.get("trades", []):
            fid = row.get("fake_order_id", "")
            if fid in live_pnl and row.get("status") == "OPEN":
                row["current_premium"]  = live_pnl[fid]["current_premium"]
                row["current_pnl_pts"]  = live_pnl[fid]["current_pnl_pts"]
                row["current_pnl_rs"]   = live_pnl[fid]["current_pnl_rs"]
        # Normalise paper field names so the dashboard table renders correctly
        for row in summary.get("trades", []):
            row.setdefault("entry_order_id", row.get("fake_order_id", ""))
            row.setdefault("entry_price",    row.get("entry_premium", ""))
            row.setdefault("sl_price",       row.get("initial_sl", ""))
            row.setdefault("target_price",   row.get("initial_target", ""))
        return jsonify(summary)

    if not _logger:
        return jsonify({"trades": [], "total_pnl": 0, "wins": 0, "losses": 0,
                        "total_trades": 0, "win_rate": 0, "open_trades": 0})
    summary = _logger.get_todays_summary()
    # Merge live P&L into OPEN rows from position monitor
    if _position_monitor:
        live_pnl = _position_monitor.get_active_pnl()
        for row in summary.get("trades", []):
            oid = row.get("entry_order_id", "")
            if oid in live_pnl and row.get("status") == "OPEN":
                row["current_premium"]  = live_pnl[oid]["current_premium"]
                row["current_pnl_pts"]  = live_pnl[oid]["current_pnl_pts"]
                row["current_pnl_rs"]   = live_pnl[oid]["current_pnl_rs"]
    return jsonify(summary)

# ── MORNING INPUT ─────────────────────────────────────────────────────
@app.route("/api/morning_input", methods=["POST"])
def api_morning_input():
    data = request.get_json() or {}
    result = save_morning_input(
        sentiment       = data.get("sentiment", "NEUTRAL"),
        notes           = data.get("notes", ""),
        no_trade_reason = data.get("no_trade_reason", ""),
    )
    return jsonify(result)

@app.route("/api/morning_input", methods=["GET"])
def api_get_morning():
    return jsonify(get_morning_input())

# ── ZONE INPUT ────────────────────────────────────────────────────────
@app.route("/api/zones", methods=["POST"])
def api_save_zones():
    """Save morning zone submission from dashboard."""
    import threading
    data = request.get_json() or {}
    result = save_zones(data)
    result["trading_enabled"] = True
    # Fire an immediate scan so dashboard updates within seconds
    if _scan_trigger:
        threading.Thread(target=_scan_trigger, daemon=True).start()
    return jsonify(result)

@app.route("/api/zones", methods=["GET"])
def api_get_zones():
    """Get today's zones (or yesterday's greyed out)."""
    return jsonify(get_zones())

# ── INTRADAY FLIP COMMAND ─────────────────────────────────────────────
@app.route("/api/flip", methods=["POST"])
def api_flip():
    """Save an intraday zone flip command."""
    data = request.get_json() or {}
    note = data.get("note", "")
    if not note:
        return jsonify({"error": "note is required"}), 400
    result = save_flip_command(note)
    return jsonify(result)

# ── DOWNLOADS ────────────────────────────────────────────────────────
@app.route("/download/<filename>")
def download_file(filename):
    allowed = {
        "nifty_bot.log":        config.BOT_LOG,
        "paper_trade_log.csv":  config.PAPER_LOG_CSV,
        "trade_log.csv":        config.TRADE_LOG_CSV,
    }
    if filename not in allowed:
        return "Not found", 404
    path = allowed[filename]
    if not path.exists():
        return "File not found", 404
    return send_from_directory(str(path.parent), path.name, as_attachment=True)

@app.route("/download/paper_trades.xlsx")
def download_paper_excel():
    import pandas as pd, io
    from flask import send_file
    path = config.PAPER_LOG_CSV
    if not path.exists():
        return "No trades yet", 404
    df  = pd.read_csv(path)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Paper Trades")
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name="paper_trades.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

# ── CLAUDE DECISIONS LOG DOWNLOAD ────────────────────────────────────
@app.route("/api/download_claude_log")
def download_claude_log():
    from flask import send_file
    import io
    from datetime import datetime
    import pytz

    ist   = pytz.timezone("Asia/Kolkata")
    now   = datetime.now(ist)
    today = now.strftime("%Y-%m-%d")
    ts    = now.strftime("%H:%M:%S IST")

    lines = []
    def h(text=""): lines.append(text)

    h("=" * 65)
    h("  NIFTYBOT — CLAUDE AI DECISIONS LOG")
    h(f"  Date : {today}     Generated : {ts}")
    h(f"  Total decisions logged : {len(_claude_log)}")
    h("=" * 65)

    if not _claude_log:
        h()
        h("  No Claude decisions logged yet today.")
        h("  Decisions are logged live as the bot scans the market.")
    else:
        for i, e in enumerate(_claude_log, 1):
            h()
            d = e["decision"]
            lbl = "BUY CALL" if d == "BUY_CALL" else ("BUY PUT" if d == "BUY_PUT" else "WAIT")
            h(f"[{e['time']}]  SCAN #{e['scan']}  —  {lbl}")
            h("─" * 65)
            h(f"  Spot       : {e['spot']:,.0f}   VIX : {e['vix']:.2f}   PCR : {e['pcr']:.3f}" if e['spot'] else "  Market data unavailable")
            h(f"  Sentiment  : {'+' if (e['sentiment_score'] or 0) >= 0 else ''}{e['sentiment_score']:.0f}  ({e['sentiment_label']})")
            if d != "WAIT":
                h(f"  Instrument : {e['instrument']}")
                h(f"  Entry      : {e['entry_level']}   SL : {e['stop_loss']}   Target : {e['target']}")
                h(f"  Confidence : {e['confidence']}   Score : {e['trade_score']}/17   R:R : {e['rr_ratio']}")
            gate_txt = "GO" if e["gate_go"] else f"BLOCKED — {e['gate_reason']}"
            h(f"  Risk Gate  : {gate_txt}")
            if e["primary_reason"]:
                h()
                h(f"  WHY : {e['primary_reason']}")
            if e["reasoning"]:
                h()
                h("  FULL REASONING :")
                for chunk in [e["reasoning"][j:j+62] for j in range(0, len(e["reasoning"]), 62)]:
                    h(f"    {chunk}")

    h()
    h("=" * 65)
    h(f"  End of log — {today}  {ts}")
    h("=" * 65)

    content = "\n".join(lines)
    buf = io.BytesIO(content.encode("utf-8"))
    buf.seek(0)
    fname = f"claude_log_{today}.txt"
    return send_file(buf, as_attachment=True,
                     download_name=fname,
                     mimetype="text/plain; charset=utf-8")

# ── DAY SUMMARY DOWNLOAD ─────────────────────────────────────────────
@app.route("/api/download_day_summary")
def download_day_summary():
    from flask import send_file
    import io
    from datetime import datetime
    import pytz

    ist   = pytz.timezone("Asia/Kolkata")
    now   = datetime.now(ist)
    today = now.strftime("%Y-%m-%d")
    ts    = now.strftime("%H:%M:%S IST")

    lines = []
    def h(text=""):
        lines.append(text)

    h("=" * 65)
    h("  NIFTYBOT — DAILY TRADING SUMMARY")
    h(f"  Date : {today}     Generated : {ts}")
    h("=" * 65)

    # ── MARKET OVERVIEW ──────────────────────────────────────────────
    h()
    h("─── MARKET OVERVIEW ───────────────────────────────────────────")
    a = dict(_state) if _state else {}
    if a:
        spot = a.get("spot", 0)
        vix  = a.get("vix", 0)
        pcr  = a.get("pcr", 0)
        mp   = a.get("max_pain", 0)
        scans= a.get("scan_count", 0)
        last = a.get("timestamp", "")
        h(f"  Nifty 50 Spot : {spot:,.0f}" if spot else "  Nifty 50 Spot : –")
        h(f"  India VIX     : {vix:.2f}"  if vix  else "  India VIX     : –")
        h(f"  PCR (OI)      : {pcr:.3f}"  if pcr  else "  PCR (OI)      : –")
        h(f"  Max Pain      : {mp:,.0f}"   if mp   else "  Max Pain      : –")
        h(f"  Scans Today   : {scans}")
        if last:
            h(f"  Last Scan     : {last}")
    else:
        h("  No market data available yet.")

    # ── MORNING INPUT / ZONES ────────────────────────────────────────
    h()
    h("─── MORNING INPUT & ZONES ──────────────────────────────────────")
    mz = a.get("manual_zones", {}) if a else {}
    if mz and mz.get("submitted"):
        h(f"  Submitted at  : {mz.get('time_submitted', '–')}")
        h(f"  Sentiment     : {mz.get('sentiment', '–')}")
        fii_net = (mz.get('fii_buy') or 0) - (mz.get('fii_sell') or 0)
        dii_net = (mz.get('dii_buy') or 0) - (mz.get('dii_sell') or 0)
        if fii_net or dii_net:
            h(f"  FII Net       : {'+' if fii_net>=0 else ''}{fii_net:,.0f} Cr  |  DII Net : {'+' if dii_net>=0 else ''}{dii_net:,.0f} Cr")
        sn = mz.get("sentiment_note", "")
        if sn:
            h(f"  Sentiment Note: {sn}")
        h()
        h("  DEMAND ZONES:")
        sd   = mz.get("strongest_demand", {})
        strd = mz.get("strong_demand", {})
        h(f"    Strongest : {sd.get('proximal','–')} – {sd.get('distal','–')}")
        h(f"    Strong    : {strd.get('proximal','–')} – {strd.get('distal','–')}")
        h()
        h("  SUPPLY ZONES:")
        ss   = mz.get("strongest_supply", {})
        strs = mz.get("strong_supply", {})
        h(f"    Strongest : {ss.get('proximal','–')} – {ss.get('distal','–')}")
        h(f"    Strong    : {strs.get('proximal','–')} – {strs.get('distal','–')}")
        zn = mz.get("zone_note", "")
        if zn:
            h()
            h(f"  Zone Note     : {zn}")
        flips = mz.get("active_flips", [])
        if flips:
            h()
            h("  INTRADAY FLIP COMMANDS:")
            for f in flips:
                h(f"    [{f.get('time','?')}] {f.get('note','')}")
    else:
        h("  Zones not submitted today.")

    # ── AI ANALYSIS — FINAL DECISION ────────────────────────────────
    h()
    h("─── AI ANALYSIS — FINAL DECISION ──────────────────────────────")
    dec  = a.get("decision", {}) if a else {}
    sent = a.get("sentiment", {}) if a else {}
    gate = a.get("risk_gate", {}) if a else {}
    if dec:
        decision = dec.get("decision", "WAIT")
        lbl = "▲ BUY CALL" if decision == "BUY_CALL" else ("▼ BUY PUT" if decision == "BUY_PUT" else "⏸ WAIT")
        h(f"  Decision      : {lbl}")
        if dec.get("instrument"):
            h(f"  Instrument    : {dec['instrument']}")
        if dec.get("entry_level"):
            h(f"  Entry Level   : ₹{dec['entry_level']}")
        if dec.get("stop_loss"):
            h(f"  Stop Loss     : ₹{dec['stop_loss']}")
        if dec.get("target"):
            h(f"  Target        : ₹{dec['target']}")
        if dec.get("confidence"):
            h(f"  Confidence    : {dec['confidence']}")
        if dec.get("trade_score") is not None:
            h(f"  Trade Score   : {dec['trade_score']}/17")
        if dec.get("rr_ratio"):
            h(f"  R:R Ratio     : {dec['rr_ratio']}")
        if dec.get("primary_reason"):
            h(f"  Primary Reason: {dec['primary_reason']}")
        reasoning = dec.get("reasoning") or dec.get("wait_reason", "")
        if reasoning:
            h()
            h("  DETAILED REASONING:")
            for chunk in [reasoning[i:i+60] for i in range(0, len(reasoning), 60)]:
                h(f"    {chunk}")
    else:
        h("  No AI decision data available yet.")

    # ── SENTIMENT ANALYSIS ───────────────────────────────────────────
    h()
    h("─── SENTIMENT ANALYSIS ─────────────────────────────────────────")
    if sent:
        sc = sent.get("score", 0)
        h(f"  Score  : {'+' if sc>=0 else ''}{sc:.0f}  ({sent.get('label','–')})")
        for f in (sent.get("factors") or []):
            sign = "+" if f.get("score", 0) >= 0 else ""
            h(f"    {f.get('factor',''):<18} {sign}{f.get('score', 0):+d}  {f.get('reason','')}")
    else:
        h("  No sentiment data available.")

    # ── RISK GATE ────────────────────────────────────────────────────
    h()
    h("─── RISK GATE ──────────────────────────────────────────────────")
    if gate:
        h(f"  Overall       : {'✓ GO — READY TO TRADE' if gate.get('go') else '✗ NO-GO — ' + (gate.get('reason') or '')}")
        checks = gate.get("checks", {})
        for key, label in [("rr","R:R ≥ 1:2"),("score","Score ≥ 7"),
                            ("budget","Budget OK"),("expiry","Expiry days")]:
            c = checks.get(key, {})
            if c:
                status = "PASS ✓" if c.get("pass") else "FAIL ✗"
                h(f"  {label:<18}: {status}  {c.get('value','')}")
    else:
        h("  No risk gate data available.")

    # ── TRADES TODAY ────────────────────────────────────────────────
    h()
    h("─── TRADES TODAY ───────────────────────────────────────────────")
    trade_data = {}
    if _logger:
        trade_data = _logger.get_todays_summary()
    trades_list = trade_data.get("trades", [])
    if trades_list:
        for i, t in enumerate(trades_list, 1):
            h()
            h(f"  TRADE #{i}  [{t.get('time','–')}]")
            h(f"    Symbol      : {t.get('tradingsymbol','–')}")
            h(f"    Direction   : {t.get('direction','–')}  ({t.get('option_type','–')})")
            h(f"    Strategy    : {t.get('strategy','–')}")
            ep = t.get('entry_premium') or t.get('entry_price','–')
            h(f"    Entry ₹     : {ep}")
            h(f"    Initial SL  : {t.get('initial_sl') or t.get('sl_price','–')}")
            h(f"    Initial Tgt : {t.get('initial_target') or t.get('target_price','–')}")
            if t.get('trailing_sl_final'):
                h(f"    Trailing SL : {t['trailing_sl_final']}  (updates: {t.get('sl_updates',0)})")
            h(f"    Stage Reached: {t.get('stage_reached',1)}")
            h(f"    Trade Score : {t.get('trade_score','–')}")
            h(f"    R:R Ratio   : {t.get('rr_ratio','–')}")
            if t.get('exit_price'):
                h(f"    Exit ₹      : {t['exit_price']}")
            pnl = t.get('pnl','')
            if pnl:
                try:
                    pnl_f = float(pnl)
                    h(f"    P&L         : {'+'if pnl_f>=0 else ''}₹{pnl_f:,.2f}")
                except Exception:
                    h(f"    P&L         : {pnl}")
            h(f"    Status      : {t.get('status','OPEN')}")
            if t.get('vix_at_entry'):
                h(f"    VIX at Entry: {t['vix_at_entry']}")
            if t.get('iv_regime'):
                h(f"    IV Regime   : {t['iv_regime']}")
            cr = t.get('claude_reason','')
            if cr:
                h()
                h(f"    WHY BOT {'BOUGHT' if 'BUY' in str(t.get('direction','')).upper() else 'ACTED'}:")
                for chunk in [cr[i:i+58] for i in range(0, len(cr), 58)]:
                    h(f"      {chunk}")
    else:
        h("  No trades today.")

    # ── P&L SUMMARY ─────────────────────────────────────────────────
    h()
    h("─── P&L SUMMARY ────────────────────────────────────────────────")
    if trade_data:
        total_pnl = trade_data.get("total_pnl", 0)
        wins      = trade_data.get("wins", 0)
        losses    = trade_data.get("losses", 0)
        open_t    = trade_data.get("open_trades", 0)
        total_t   = trade_data.get("total_trades", 0)
        wr        = trade_data.get("win_rate", 0)
        h(f"  Total Trades  : {total_t}")
        h(f"  Wins          : {wins}  |  Losses : {losses}  |  Open : {open_t}")
        h(f"  Win Rate      : {wr:.1f}%")
        h(f"  Total P&L     : {'+'if total_pnl>=0 else ''}₹{total_pnl:,.2f}")
    else:
        h("  No trade data available.")

    # ── OI REFERENCE ─────────────────────────────────────────────────
    h()
    h("─── OI REFERENCE ───────────────────────────────────────────────")
    oi_sr = a.get("oi_sr", {}) if a else {}
    if oi_sr:
        h(f"  OI Support    : {oi_sr.get('strongest_support','–')}")
        h(f"  OI Resistance : {oi_sr.get('strongest_resistance','–')}")
    ob_sigs = (a.get("oi_buildup", {}) or {}).get("signals", []) if a else []
    if ob_sigs:
        h(f"  OI Signals    : {' | '.join(ob_sigs)}")

    # ── FOOTER ───────────────────────────────────────────────────────
    h()
    h("=" * 65)
    h(f"  Report generated by NiftyBot  —  {today}  {ts}")
    h("=" * 65)

    content = "\n".join(lines)
    buf = io.BytesIO(content.encode("utf-8"))
    buf.seek(0)
    fname = f"niftybot_summary_{today}.txt"
    return send_file(buf, as_attachment=True,
                     download_name=fname,
                     mimetype="text/plain; charset=utf-8")

# ── CLAUDE API USAGE ──────────────────────────────────────────────────
@app.route("/api/usage")
def api_usage():
    import pathlib
    from datetime import datetime
    import pytz
    ist   = pytz.timezone("Asia/Kolkata")
    today = datetime.now(ist).strftime("%Y-%m-%d")
    month = datetime.now(ist).strftime("%Y-%m")
    log_path = pathlib.Path(__file__).parent / "api_usage_log.json"
    if not log_path.exists():
        return jsonify({"calls_today":0,"cost_today":0,"calls_month":0,"cost_month":0})
    try:
        with open(log_path) as f:
            entries = f.read().strip()
        entries = __import__('json').loads(entries) if entries else []
        calls_today = cost_today = calls_month = cost_month = 0
        for e in entries:
            if e.get("date") == today:
                calls_today += 1
                cost_today  += e.get("cost_rupees", 0)
            if e.get("date", "").startswith(month):
                calls_month += 1
                cost_month  += e.get("cost_rupees", 0)
        return jsonify({
            "calls_today": calls_today,
            "cost_today":  round(cost_today, 2),
            "calls_month": calls_month,
            "cost_month":  round(cost_month, 2),
        })
    except Exception as e:
        return jsonify({"error": str(e)})

# ── STATUS ────────────────────────────────────────────────────────────
@app.route("/api/status")
def api_status():
    from datetime import datetime
    import pytz
    ist = pytz.timezone("Asia/Kolkata")
    return jsonify({
        "status": "running",
        "time_ist": datetime.now(ist).strftime("%H:%M:%S"),
        "analysis_available": bool(_state),
        "zerodha_connected": _zerodha_connected,
    })

# ── PAPER TRADING APIs ───────────────────────────────────────────────
@app.route("/paper")
def paper_dashboard():
    return send_from_directory(str(config.BASE_DIR / "ui"), "paper_dashboard.html")

@app.route("/api/paper/trades")
def api_paper_trades():
    try:
        from monitor.paper_trader import PAPER_LOG_FILE
        import csv
        from datetime import datetime
        import pytz
        ist = pytz.timezone("Asia/Kolkata")
        today = datetime.now(ist).strftime("%Y-%m-%d")
        if not PAPER_LOG_FILE.exists():
            return jsonify({"mode":"PAPER","trades":[],"total_pnl":0,
                            "wins":0,"losses":0,"total_trades":0,
                            "win_rate":0,"open_trades":0})
        with open(PAPER_LOG_FILE) as f:
            rows = list(csv.DictReader(f))
        today_rows = [r for r in rows if r.get("date") == today]
        total_pnl = wins = losses = open_trades = 0
        for r in today_rows:
            pnl = float(r.get("pnl_rupees", 0) or 0)
            total_pnl += pnl
            st = r.get("status","")
            if "TARGET" in st or "EXIT" in st: wins += 1
            elif "SL" in st:                   losses += 1
            elif st == "OPEN":                  open_trades += 1
        # Merge live P&L into OPEN rows
        if _paper_trader:
            live_pnl = _paper_trader.get_active_pnl()
            for row in today_rows:
                fid = row.get("fake_order_id", "")
                if fid in live_pnl and row.get("status") == "OPEN":
                    row["current_pnl_pts"] = live_pnl[fid]["current_pnl_pts"]
                    row["current_pnl_rs"]  = live_pnl[fid]["current_pnl_rs"]
                    row["current_premium"] = live_pnl[fid]["current_premium"]

        return jsonify({
            "mode":"PAPER", "trades":today_rows,
            "total_pnl":round(total_pnl,2), "wins":wins,
            "losses":losses, "total_trades":len(today_rows),
            "win_rate":round(wins/max(wins+losses,1)*100,1),
            "open_trades":open_trades,
        })
    except Exception as e:
        return jsonify({"error":str(e)})

@app.route("/api/paper/mode")
def api_paper_mode():
    import config as cfg
    return jsonify({"paper_mode": cfg.PAPER_TRADE_MODE})

@app.route("/api/switch_mode", methods=["POST"])
def api_switch_mode():
    """Switch between paper and live mode by updating .env"""
    data    = request.get_json() or {}
    mode    = data.get("mode", "paper").lower()
    env_path= config.BASE_DIR / ".env"
    lines   = []
    if env_path.exists():
        with open(env_path) as f:
            lines = f.readlines()
    updated = False
    for i, line in enumerate(lines):
        if line.startswith("PAPER_TRADE_MODE="):
            lines[i] = f"PAPER_TRADE_MODE={'true' if mode=='paper' else 'false'}\n"
            updated  = True
            break
    if not updated:
        lines.append(f"PAPER_TRADE_MODE={'true' if mode=='paper' else 'false'}\n")
    with open(env_path, "w") as f:
        f.writelines(lines)
    return jsonify({"success":True, "mode":mode,
                    "message":f"Switched to {mode.upper()} mode. Restart bot to apply."})

# ── ZERODHA PHONE LOGIN ───────────────────────────────────────────────
@app.route("/login")
def login_page():
    return send_from_directory(str(config.BASE_DIR / "ui"), "login.html")

@app.route("/login_success")
def login_success_page():
    return send_from_directory(str(config.BASE_DIR / "ui"), "login_success.html")

@app.route("/api/zerodha_login_url")
def api_zerodha_login_url():
    try:
        from kiteconnect import KiteConnect
        kite = KiteConnect(api_key=config.KITE_API_KEY)
        return jsonify({"login_url": kite.login_url()})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/zerodha_callback")
def zerodha_callback():
    """Receives redirect from Zerodha after login. Exempt from auth check."""
    request_token = request.args.get("request_token", "")
    if not request_token:
        return "Missing request_token in callback URL", 400
    try:
        from kiteconnect import KiteConnect
        kite = KiteConnect(api_key=config.KITE_API_KEY)
        data = kite.generate_session(request_token, api_secret=config.KITE_API_SECRET)
        access_token = data["access_token"]

        # Save to broker/access_token.txt
        token_file = config.BASE_DIR / "broker" / "access_token.txt"
        token_file.parent.mkdir(exist_ok=True)
        with open(token_file, "w") as f:
            f.write(access_token)

        # Update KITE_ACCESS_TOKEN= line in .env
        env_path = config.BASE_DIR / ".env"
        lines = []
        if env_path.exists():
            with open(env_path) as f:
                lines = f.readlines()
        updated = False
        for i, line in enumerate(lines):
            if line.startswith("KITE_ACCESS_TOKEN="):
                lines[i] = f"KITE_ACCESS_TOKEN={access_token}\n"
                updated = True
                break
        if not updated:
            lines.append(f"KITE_ACCESS_TOKEN={access_token}\n")
        with open(env_path, "w") as f:
            f.writelines(lines)

        # Refresh the live bot's Kite singleton
        try:
            from broker.kite_connector import refresh_kite
            refresh_kite(access_token)
        except Exception:
            pass  # token file is enough if bot isn't live yet

        return redirect("/login_success")
    except Exception as e:
        return f"<h2 style='color:red;font-family:monospace;padding:40px'>Login failed: {e}</h2>", 500

def run_dashboard():
    app.run(host=config.FLASK_HOST, port=config.FLASK_PORT,
            debug=False, use_reloader=False)