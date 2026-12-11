#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ماتریس آزمون انکودینگ کلید/امضا — تشخیص «کلید شناخته‌شده» از «ناشناخته».

خطاها: 'API key is invalid' = کلید در سرور نیست؛ 'Invalid signature' = کلید هست، امضا غلط.
"""
import base64
import os
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = "https://apiv2.nobitex.ir/users/profile"
# v9.6 فاز ۰ (P0-1 ممیزی) — کلید خصوصی از سورس حذف شد؛ فقط از
# متغیر محیطی خوانده می‌شود (کلید آزمایشی غیرعملیاتی). بدون آن،
# ابزار با پیام صریح خارج می‌شود — نه fallback به مقدار ثابت.
PRIV_STR = os.environ.get("APEX_TEST_PRIVATE_KEY", "")
GIVEN2 = os.environ.get("APEX_TEST_PUBLIC_KEY", "")

if not PRIV_STR or not GIVEN2:
    print("APEX_TEST_PRIVATE_KEY / APEX_TEST_PUBLIC_KEY تنظیم نیست —"
          " کلید آزمایشی تولید کن: python crypto_test_key.py")
    sys.exit(2)


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


priv = Ed25519PrivateKey.from_private_bytes(b64d(PRIV_STR))
pub_bytes = priv.public_key().public_bytes_raw()
candidates = {
    "derived·urlsafe+pad": base64.urlsafe_b64encode(pub_bytes).decode(),
    "derived·urlsafe·nopad": base64.urlsafe_b64encode(pub_bytes).decode().rstrip("="),
    "derived·std+pad": base64.b64encode(pub_bytes).decode(),
    "given2·asis": GIVEN2,
    "privstr·asis(key?)": PRIV_STR,
}

for name, key in candidates.items():
    time.sleep(1.2)
    ts = str(int(time.time()))
    msg = (ts + "GET" + "/users/profile").encode()
    sig_std = base64.b64encode(priv.sign(msg)).decode()
    req = urllib.request.Request(BASE, method="GET")
    for k, v in {"User-Agent": "TraderBot/APEXv7", "Nobitex-Key": key,
                 "Nobitex-Signature": sig_std, "Nobitex-Timestamp": ts}.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out = r.read().decode()[:120]
            print(f"{name:28s} → HTTP {r.status} {out}")
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:90]
        print(f"{name:28s} → HTTP {e.code} {body}")
