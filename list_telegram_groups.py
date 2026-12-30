"""
One-time helper: lists every chat your Telegram account can see, with its
ID, so you can identify which IDs belong to your signal groups and
analysis group(s) for config.yaml.

First run will prompt interactively for your phone number, then a login
code sent to your Telegram app (or SMS), and a 2FA password if you have
one set on your account. After that first successful login, a local
session file (trade_dashboard.session) gets created so you won't be
asked again on future runs.

IMPORTANT: that .session file is as sensitive as your login credentials
-- anyone who has it can access your Telegram account without needing a
new code. Treat it like config.yaml: never share it, never commit it.

Setup: add your real api_id/api_hash to config.yaml first:

    telegram:
      api_id: 12345678
      api_hash: "your_api_hash_here"

Run:
    python list_telegram_groups.py
"""
from telethon.sync import TelegramClient

from config import CONFIG

SESSION_NAME = "trade_dashboard"

with TelegramClient(SESSION_NAME, CONFIG.telegram.api_id, CONFIG.telegram.api_hash) as client:
    MY_ID = client.get_me().id
    print(f"{'Chat ID':>15}  {'Type':<10}  Name")
    print("-" * 70)
    for dialog in client.get_dialogs():
        if dialog.is_group:
            kind = "Group"
        elif dialog.is_channel:
            kind = "Channel"
        elif dialog.is_user:
            kind = "User/DM"
        else:
            kind = "Other"
        print(f"{dialog.id:>15}  {kind:<10}  {dialog.name}")

print("\nTip -- to test without a real group, use your own Saved Messages chat.")
print(f"Its Chat ID is your own account id: {MY_ID}")
print("\nFind your signal groups and analysis group(s) above and note their")
print("Chat ID values -- you'll add these to config.yaml's groups_config next.")
