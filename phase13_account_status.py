#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۳A — وضعیت حساب زنده (فقط-خواندنی).

کیف‌ها، دارایی‌های قابل‌معامله، مجوزهای کلید، وضعیت margin
و ساختار markets — بدون هیچ سفارش.
"""
import base64
import json
import os
import time
import urllib.error
import urllib.request

ENV = "/home/z/my-project/work_v94/secrets/nobitex.env"


def load_env():
    d = {}
    for line in open(ENV):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            d[k] = v
    return d


from cryptography.hazmat.primitives.asymmetric.ed25519 import \
    Ed25519PrivateKey


class RO:
    """فقط-خواندنی با امضای صحیح فاز ۱۲."""

    def __init__(self):
        env = load_env()
        self.pk = env["NOBITEX_PUBLIC_KEY"]
        self._k = Ed25519PrivateKey.from_private_bytes(
            base64.urlsafe_b64decode(env["NOBITEX_PRIVATE_KEY"] + "=="))

    def _sign(self, ts, method, path, body):
        return base64.urlsafe_b64encode(
            self._k.sign((ts + method + path + body).encode())
        ).decode().rstrip("=")

    def get(self, path):
        ts = str(int(time.time()))
        req = urllib.request.Request(
            "https://apiv2.nobitex.ir" + path, method="GET")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "TraderBot/APEXv7")
        req.add_header("Nobitex-Key", self.pk)
        req.add_header("Nobitex-Signature", self._sign(ts, "GET", path, ""))
        req.add_header("Nobitex-Timestamp", ts)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode())
            except Exception:
                return {"http": e.code}


c = RO()
print("═══ A) کیف‌ها (دارایی مثبت)")
w = c.get("/users/wallets/list")
tot_rls = 0.0
for wallet in w.get("wallets") or []:
    bal = float(wallet.get("activeBalance") or 0)
    if bal > 0:
        cur = wallet.get("currency")
        print(f"  {cur:12s} active={bal}")
        if cur in ("rls", "usdt", "btc"):
            pass
time.sleep(0.5)

print("═══ B) مجوزهای کلید (api)")
keys = c.get("/api-key/list")
# ممکن است 404/نیاز مسیر دیگر باشد — به‌هرحال ثبت می‌کنیم
print("  resp keys:", sorted(list(keys))[:10] if isinstance(keys, dict) else keys)
time.sleep(0.5)

print("═══ C) بازارهای margin")
mk = c.get("/margin/markets/list")
if isinstance(mk, dict):
    ms = mk.get("markets") or []
    # پاسخ واقعی ۱۳-D: markets لیست نیست — dict از نام → مشخصات
    if isinstance(ms, dict):
        ms = list(ms.values())
    print("  count:", len(ms))
    if ms and isinstance(ms[0], dict):
        print("  first keys:", sorted(list(ms[0])))
        for m in ms[:5]:
            nm = m.get("name") or m.get("symbol")
            print(f"   {nm}: leverage={m.get('leverage') or m.get('maxLeverage')} | "
                  f"minNotional={m.get('minNotionalSize') or m.get('minNotional')}")
    elif ms:
        print("  نمونهٔ اول (نوع:", type(ms[0]).__name__, "):",
              str(ms[0])[:200])
else:
    print("  ", str(mk)[:200])
time.sleep(0.5)

print("═══ D) وضعیت margin حساب")
for st in ("active", "past"):
    r = c.get(f"/positions/list?status={st}")
    ps = r.get("positions") or []
    print(f"  {st}: count={len(ps)}")
    time.sleep(0.6)

print("═══ E) قیمت‌های لحظه‌ای بازارها (برای انتخاب نماد)")
st = c.get("/market/stats?srcCurrency=btc,eth,ton,eth-mul&dstCurrency=rls")
stats = st.get("stats") or {}
for k in sorted(stats):
    v = stats[k]
    print(f"  {k:14s} latest={v.get('latest')} dayChange={v.get('dayChange')}")
