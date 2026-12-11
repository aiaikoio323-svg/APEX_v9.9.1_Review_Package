import os
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تشخیص وضعیت کلیدها در سرور نوبیتکس (فقط ۳ درخواست فقط-خواندنی).

- کلید قدیمی هنوز ثبت شده؟ (اگر بله → خطا «Invalid signature» می‌گیریم)
- کلید عمومی مشتق از خصوصی جدید چاپ می‌شود (راز نیست) تا کاربر با پنلش مقایسه کند.
"""
import base64
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = "https://apiv2.nobitex.ir"
OLD_PUB = os.environ.get("NOBITEX_PUBLIC_KEY", "")
NEW_PRIV = os.environ.get("NOBITEX_PRIVATE_KEY", "")
GIVEN2 = os.environ.get("NOBITEX_SIG2", "")


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def probe(nobitex_key, signer):
    ts = str(int(time.time()))
    sig = base64.b64encode(signer.sign((ts + "GET" + "/users/profile").encode())).decode()
    req = urllib.request.Request(BASE + "/users/profile", method="GET")
    for k, v in {"User-Agent": "TraderBot/APEXv7", "Nobitex-Key": nobitex_key,
                 "Nobitex-Signature": sig, "Nobitex-Timestamp": ts}.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()[:150]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:150]


priv = Ed25519PrivateKey.from_private_bytes(b64d(NEW_PRIV))
derived_pub = base64.urlsafe_b64encode(priv.public_key().public_bytes_raw()).decode()
print("کلید عمومیِ مشتق‌شده از کلید خصوصی جدید:", derived_pub)
print("(این مقدار راز نیست — با کلید عمومی که در پنل نوبیتکس می‌بینید مقایسه کنید)")
print("رشتهٔ دوم شما («امضا»):", GIVEN2)
print()
for label, key in (("کلید قدیمی", OLD_PUB), ("مشتق جدید", derived_pub),
                    ("رشتهٔ دوم", GIVEN2)):
    time.sleep(1.2)
    code, body = probe(key, priv)
    print(f"{label}: HTTP {code} → {body}")
    if label == "کلید قدیمی" and "Invalid signature" in body:
        print("→ نتیجه: کلید قدیمی هنوز در سرور ثبت است و جایگزین نشده است")
