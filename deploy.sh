#!/bin/bash
# deploy.sh — One-shot AWS server setup for NiftyBot
# Run: bash deploy.sh
# Takes ~3 minutes. No human input required.

set -e  # exit immediately on any error

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$PROJECT_DIR/venv"
SERVICE_NAME="niftybot"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
PYTHON="$VENV_DIR/bin/python"

echo ""
echo "=================================================="
echo "  NIFTYBOT — AWS Deployment Script"
echo "  Project: $PROJECT_DIR"
echo "=================================================="
echo ""

# ── Step 1: System packages ────────────────────────────────────────────
echo "[1/6] Updating package list..."
sudo apt-get update -qq

echo "[2/6] Installing Python 3, pip, venv..."
sudo apt-get install -y -qq python3 python3-pip python3-venv

# ── Step 2: Virtual environment ────────────────────────────────────────
echo "[3/6] Creating virtual environment..."
python3 -m venv "$VENV_DIR"

echo "[4/6] Installing Python packages from requirements.txt..."
"$VENV_DIR/bin/pip" install --quiet --upgrade pip
"$VENV_DIR/bin/pip" install --quiet -r "$PROJECT_DIR/requirements.txt"

# ── Step 3: Systemd service ────────────────────────────────────────────
echo "[5/6] Creating systemd service at $SERVICE_FILE..."

sudo tee "$SERVICE_FILE" > /dev/null << EOF
[Unit]
Description=NiftyBot GTF+AI Trading Bot
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=$PROJECT_DIR
ExecStart=$PYTHON $PROJECT_DIR/main.py
Restart=always
RestartSec=10
StandardOutput=append:$PROJECT_DIR/bot_startup.log
StandardError=append:$PROJECT_DIR/bot_error.log
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

echo "[6/6] Enabling service to start on reboot..."
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"

# ── Done ───────────────────────────────────────────────────────────────
echo ""
echo "=================================================="
echo "  SETUP COMPLETE"
echo "=================================================="
echo ""
echo "NEXT STEPS:"
echo ""
echo "  1. Create your .env file if you haven't already:"
echo "     nano $PROJECT_DIR/.env"
echo ""
echo "     Add these lines:"
echo "     KITE_API_KEY=your_api_key"
echo "     KITE_API_SECRET=your_api_secret"
echo "     KITE_ACCESS_TOKEN=          (filled each morning via /login)"
echo "     ANTHROPIC_API_KEY=your_claude_key"
echo "     CAPITAL=20000"
echo "     MAX_PREMIUM_BUDGET=15000"
echo "     PAPER_TRADE_MODE=true"
echo "     NTFY_TOPIC=your_ntfy_topic"
echo "     DASHBOARD_PASSWORD=your_secret_password"
echo "     FLASK_SECRET_KEY=niftybot_$(openssl rand -hex 8)"
echo ""
echo "  2. Update Zerodha Kite developer console:"
echo "     Redirect URL → http://YOUR_AWS_IP:5000/zerodha_callback"
echo ""
echo "  3. Start the bot:"
echo "     sudo systemctl start $SERVICE_NAME"
echo ""
echo "  4. Check status:"
echo "     sudo systemctl status $SERVICE_NAME"
echo "     tail -f $PROJECT_DIR/bot_startup.log"
echo ""
echo "  5. Every morning — open phone browser:"
echo "     http://YOUR_AWS_IP:5000/login"
echo ""
