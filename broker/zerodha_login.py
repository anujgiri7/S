"""
broker/zerodha_login.py
────────────────────────
Run this ONCE every morning before 9:15 AM IST.
It opens the Zerodha login URL in your browser,
you log in, paste the request_token here, and it
saves the access_token automatically to .env and
to a local file so the main bot can use it.

HOW TO RUN:
    python broker/zerodha_login.py
"""

import sys
import os
import webbrowser
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from kiteconnect import KiteConnect
import config

# ── Step 1: Generate login URL ──────────────────────────────────────
kite = KiteConnect(api_key=config.KITE_API_KEY)
login_url = kite.login_url()

print("\n" + "="*60)
print("  ZERODHA DAILY LOGIN")
print("="*60)
print(f"\n1. Opening this URL in your browser:\n   {login_url}")
print("\n2. Log in with your Zerodha credentials.")
print("3. After login, you'll be redirected to a URL like:")
print("   http://127.0.0.1/?request_token=XXXXXX&action=login&status=success")
print("4. Copy the 'request_token' value from that URL.")
print("="*60)

webbrowser.open(login_url)

# ── Step 2: User pastes the request token ──────────────────────────
request_token = input("\nPaste your request_token here: ").strip()

if not request_token:
    print("❌ No token entered. Exiting.")
    sys.exit(1)

# ── Step 3: Generate access token ──────────────────────────────────
try:
    data = kite.generate_session(request_token, api_secret=config.KITE_API_SECRET)
    access_token = data["access_token"]
    print(f"\n✅ Access token generated: {access_token[:10]}...")
except Exception as e:
    print(f"\n❌ Failed to generate session: {e}")
    sys.exit(1)

# ── Step 4: Save token ──────────────────────────────────────────────
# Save to file (read by the bot at startup)
token_file = config.TOKEN_FILE
token_file.parent.mkdir(exist_ok=True)
with open(token_file, "w") as f:
    f.write(access_token)
print(f"💾 Token saved to: {token_file}")

# Also update .env file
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

print(f"💾 .env updated with new access token")
print("\n✅ Login complete! You can now run: python main.py")
print("="*60 + "\n")