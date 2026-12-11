#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""پیش‌پر کردن settings.json با جفت کلید درست (بدون چاپ کلیدها)."""
import base64
import json
import os
import stat

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SRC = "/home/z/my-project/data/nobitex/keys.json"
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gov-data")
os.makedirs(STATE, exist_ok=True)

k = json.load(open(SRC))
priv = Ed25519PrivateKey.from_private_bytes(base64.urlsafe_b64decode(
    k["private_key"] + "=" * (-len(k["private_key"]) % 4)))
pub = base64.urlsafe_b64encode(priv.public_key().public_bytes_raw()).decode()
assert pub == k["public_key"], "جفت کلید ناسازگار!"

settings = {
    "public_key": pub, "private_key": k["private_key"], "token": "",
    "auto_trade": False, "dry_run": True, "mode": "spot",
    "risk_pct": 2.0, "max_open_positions": 3, "max_exposure_pct": 60.0,
    "scan_interval_min": 30, "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"],
    "market_pref": "IRT", "leverage": 1,
    "tg_bot_token": "", "tg_chat_id": "",
    "report_hour": 23, "report_min": 50,
    "bale_token": "", "bale_chat_id": "", "bale_menu_hash": None,
}
p = os.path.join(STATE, "settings.json")
with open(p, "w", encoding="utf-8") as f:
    json.dump(settings, f, ensure_ascii=False, indent=1)
os.chmod(p, stat.S_IRUSR | stat.S_IWUSR)
print("settings.json آماده شد (600) — کلیدها ست، بدون چاپ")
