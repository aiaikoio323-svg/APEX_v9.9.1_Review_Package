#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v7 — تست قطعی ادعای کلید خصوصی (۲ درخواست فقط-خواندنی، بدون چاپ کلید).

آزمون A: اگر مقدار کاربر «کلید خصوصی» باشد → کلید عمومیِ مشتق‌شده از آن باید
         در سرور ثبت شده باشد → امضای درخواست باید معتبر شناخته شود (اگر فرمت امضا درست باشد
         حداقل نباید «API key is invalid» بدهد).
آزمون B: مقدار کاربر مستقیم به‌عنوان کلید عمومی (Nobitex-Key) → اگر ثبت شده باشد
         خطا «Invalid signature» است (نه «API key is invalid»).
نتیجه‌گیری:
  - B='Invalid signature' → مقدار = کلید عمومیِ ثبت‌شده.
  - A='API key is invalid' → مقدار، کلید خصوصیِ این جفت نیست.
"""
import base64
import json
import sys
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = "https://apiv2.nobitex.ir"
KEY_FILE = "/home/z/my-project/data/nobitex/api_key.txt"


def call(pub, sig, ts):
    req = urllib.request.Request(BASE + "/users/profile", method="GET")
    for k, v in {"User-Agent": "TraderBot/APEXv7", "Nobitex-Key": pub,
                 "Nobitex-Signature": sig, "Nobitex-Timestamp": ts}.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode()[:200]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:200]


def main():
    given = open(KEY_FILE).read().strip()
    ts = str(int(time.time()))
    # A) به‌عنوان کلید خصوصی: کلید عمومی مشتق + امضا با خودش
    seed = base64.b64decode(given + "==")
    priv = Ed25519PrivateKey.from_private_bytes(seed)
    derived_pub = base64.b64encode(priv.public_key().public_bytes_raw()).decode()
    sig_a = base64.b64encode(priv.sign((ts + "GET" + "/users/profile" + "").encode())).decode()
    code_a, body_a = call(derived_pub, sig_a, ts)
    print(f"آزمون A (به‌عنوان کلید خصوصی): HTTP {code_a} → {body_a}")
    # B) مستقیم به‌عنوان کلید عمومی
    time.sleep(1)
    ts2 = str(int(time.time()))
    sig_b = base64.b64encode(priv.sign((ts2 + "GET" + "/users/profile" + "").encode())).decode()
    code_b, body_b = call(given, sig_b, ts2)
    print(f"آزمون B (به‌عنوان کلید عمومی): HTTP {code_b} → {body_b}")

    a_invalid_key = "API key is invalid" in body_a
    b_invalid_sig = "Invalid signature" in body_b
    print("─" * 60)
    if b_invalid_sig and a_invalid_key:
        print("نتیجهٔ قطعی: مقدار داده‌شده = کلید عمومیِ ثبت‌شده در نوبیتکس است.")
        print("کلید خصوصیِ این جفت نیست (کلید خصوصی مقدار متفاوتی است که فقط")
        print("یک‌بار هنگام ساخت کلید در پاسخ نمایش داده شده — مستندات _intro.md:130).")
        print("راه‌حل: ساخت کلید API جدید در پنل نوبیتکس و ذخیرهٔ privateKey همان لحظه،")
        print("یا استفاده از توکن پنل (Authorization: Token).")
    elif code_b == 200 or '"status": "ok"' in body_b:
        print("نتیجه: احراز موفق!")
        sys.exit(0)
    else:
        print("نتیجهٔ نامشخص — پاسخ‌ها را بالا ببینید.")
    sys.exit(2)


if __name__ == "__main__":
    main()
