#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v9.6 فاز ۰ (P0-1 ممیزی) — تولید جفت‌کلید ed25519 آزمایشی.

تست‌های کلید فقط با کلید آزمایشی غیرعملیاتی اجرا می‌شوند؛ هرگز با
کلید ثابت داخل سورس. این ابزار یک جفت تازه می‌سازد و «فرمان export»
را چاپ می‌کند تا در همان shell استفاده شود:

  python crypto_test_key.py          → ساخت + چاپ فرمان export
  python crypto_test_key.py --json   → خروجی JSON برای اسکریپت تست

کلید در هیچ فایلی ذخیره نمی‌شود (فایل، کلید می‌مانَد؛ متغیر محیطی
پس از بستن shell می‌میرد). probe_matrix.py / verify_new_key.py /
تست‌های کلید، هر دو متغیر APEX_TEST_PRIVATE_KEY و
APEX_TEST_PUBLIC_KEY را می‌خوانند.
"""
import base64
import json
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def make_test_pair():
    priv = Ed25519PrivateKey.generate()
    seed = priv.private_bytes_raw()
    pub = priv.public_key().public_bytes_raw()
    priv_b64 = base64.urlsafe_b64encode(seed).decode().rstrip("=")
    pub_b64 = base64.urlsafe_b64encode(pub).decode().rstrip("=")
    return priv_b64, pub_b64


def main():
    priv_b64, pub_b64 = make_test_pair()
    if "--json" in sys.argv[1:]:
        print(json.dumps({"APEX_TEST_PRIVATE_KEY": priv_b64,
                          "APEX_TEST_PUBLIC_KEY": pub_b64}))
        return 0
    # خروجی قابل source-کردن در bash/zsh (کلید آزمایشی، غیرعملیاتی)
    print(f'export APEX_TEST_PRIVATE_KEY="{priv_b64}"')
    print(f'export APEX_TEST_PUBLIC_KEY="{pub_b64}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
