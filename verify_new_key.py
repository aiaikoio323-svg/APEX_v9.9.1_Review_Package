#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v8 — تأیید زندهٔ جفت کلید جدید کاربر (بدون چاپ کلیدها).

۱) کلید عمومی را از کلید خصوصی مشتق می‌کنیم و با رشتهٔ دوم کاربر («امضا»)
   مقایسه می‌کنیم — اگر برابر بود، جفت کلید واقعی است.
۲) درخواست فقط-خواندنی /users/profile با هر دو گزینهٔ کلید عمومی (مشتق/داده‌شده)
   تا معلوم شود سرور کدام را ثبت کرده.
کلیدها بدون چاپ، در gov-data/settings.json (600) و data/nobitex/keys.json ذخیره می‌شوند.
"""
import base64
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nobitex_client import NobitexClient

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# v9.6 فاز ۰ (P0-1 ممیزی) — کلید خصوصی از سورس حذف شد؛ فقط از
# متغیر محیطی (کلید آزمایشی غیرعملیاتی). بدون آن، خروج صریح —
# مقدار ثابت در فایل هرگز مجاز نیست.
PRIV = os.environ.get("APEX_TEST_PRIVATE_KEY", "")
GIVEN2 = os.environ.get("APEX_TEST_PUBLIC_KEY", "")

if not PRIV or not GIVEN2:
    print("APEX_TEST_PRIVATE_KEY / APEX_TEST_PUBLIC_KEY تنظیم نیست —"
          " کلید آزمایشی تولید کن: python crypto_test_key.py")
    sys.exit(2)


def save_secret(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def b64d(s):
    # کلیدهای نوبیتکس URL-safe base64 هستند (مستندات: S5y…-…_…)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def main():
    seed = b64d(PRIV)
    priv = Ed25519PrivateKey.from_private_bytes(seed)
    derived = base64.urlsafe_b64encode(
        priv.public_key().public_bytes_raw()).decode()
    print("کلید عمومیِ مشتق‌شده (urlsafe) == رشتهٔ دوم کاربر؟", derived == GIVEN2)

    # پروفایل با کلید عمومیِ مشتق‌شده
    c = NobitexClient(public_key=derived, private_key=PRIV)
    ok, msg = False, ""
    try:
        r = c.profile()
        ok = r.get("status") == "ok"
        u = (r.get("profile") or {})
        print("احراز با کلید مشتق:", "موفق ✓" if ok else r.get("message"))
        if ok:
            print("  کاربر:", u.get("username") or u.get("email", "—"),
                  "| سطح:", u.get("level"), "| kyc:", u.get("kyc"))
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        print("احراز با کلید مشتق: خطا —", msg[:160])
    if not ok:
        # شاید سرور رشتهٔ دوم را به‌عنوان عمومی ثبت کرده (جفتِ همین خصوصی نباشد → امضا رد می‌شود)
        time.sleep(1)
        try:
            c2 = NobitexClient(public_key=GIVEN2, private_key=PRIV)
            r2 = c2.profile()
            print("احراز با رشتهٔ دوم به‌عنوان عمومی:", r2.get("status"), r2.get("message", ""))
        except Exception as e:
            print("احراز با رشتهٔ دوم: خطا —", f"{type(e).__name__}: {e}"[:160])

    if ok:
        g = os.path.join(BASE_DIR, "gov-data")
        os.makedirs(g, exist_ok=True)
        save_secret(os.path.join(g, "settings.json"),
                    {"public_key": derived, "private_key": PRIV, "token": "",
                     "auto_trade": False, "dry_run": True, "mode": "spot",
                     "risk_pct": 2.0, "max_open_positions": 3,
                     "max_exposure_pct": 60.0, "scan_interval_min": 30,
                     "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"],
                     "market_pref": "IRT", "leverage": 1,
                     "tg_bot_token": "", "tg_chat_id": "",
                     "report_hour": 23, "report_min": 50})
        save_secret("/home/z/my-project/data/nobitex/keys.json",
                    {"public_key": derived, "private_key": PRIV})
        print("کلیدها ذخیره شد (settings.json + keys.json، دسترسی 600) — بدون چاپ در خروجی")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
