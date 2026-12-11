#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""جاروی فقط-خواندنی همهٔ دیتاهای نوبیتکس با کلید تازه — جهت تأیید احراز.

هیچ سفارش/تغییری ایجاد نمی‌کند. کلیدها از data/nobitex/keys.json (600) خوانده می‌شوند.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nobitex_client import NobitexClient

K = json.load(open("/home/z/my-project/data/nobitex/keys.json"))
PUB, PRIV = K["public_key"], K["private_key"]
# جفت درست (برچسب‌های کاربر جابه‌جا بود): عمومی = رشتهٔ «خصوصیِ» کاربر، و برعکس
c = NobitexClient(public_key=PUB, private_key=PRIV)

print("۱) پروفایل:", end=" ")
r = c.profile()
u = r.get("profile", {})
print("ok ✓" if r.get("status") == "ok" else r.get("message"), "|",
      "کاربر:", u.get("username", "—"), "| level:", u.get("level"), "| kyc:", u.get("kyc"))

print("۲) کیف اسپات:", end=" ")
try:
    w = c.wallets_list(wtype="spot")
    ws = w.get("wallets", [])
    print("ok ✓", len(ws), "کیف —", ", ".join(
        f"{x.get('currency')}={float(x.get('balance') or 0):g}" for x in ws[:8]))
except Exception as e:
    print("خطا:", str(e)[:120])

print("۳) کیف تعهدی:", end=" ")
try:
    w = c.wallets_list(wtype="margin")
    ws = w.get("wallets", [])
    print("ok ✓", len(ws), "کیف —", ", ".join(
        f"{x.get('currency')}={float(x.get('balance') or 0):g}" for x in ws[:8]))
except Exception as e:
    print("خطا:", str(e)[:120])

print("۴) سود/زیان پرتفوی:", end=" ")
try:
    p = c.portfolio("month")
    print("ok ✓ —", json.dumps(p.get("portfolio", {}), ensure_ascii=False)[:150])
except Exception as e:
    print("خطا:", str(e)[:120])

print("۵) سفارش‌های باز:", end=" ")
try:
    o = c.orders_list(status="open", details=2)
    print("ok ✓", len(o.get("orders", [])), "سفارش باز")
except Exception as e:
    print("خطا:", str(e)[:120])

print("۶) موقعیت‌های تعهدی فعال:", end=" ")
try:
    pos = c.positions_list(status="active")
    print("ok ✓", len(pos.get("positions", [])), "موقعیت فعال")
except Exception as e:
    print("خطا:", str(e)[:120])

print("۷) بازارهای مجاز تعهدی:", end=" ")
try:
    m = c.margin_markets()
    names = [x.get("name") for x in m.get("markets", [])][:6]
    print("ok ✓", len(m.get("markets", [])), "بازار —", ", ".join(names))
except Exception as e:
    print("خطا:", str(e)[:120])

print("۸) کلیدهای API ثبت‌شده:", end=" ")
try:
    k = c.apikeys_list()
    ks = k.get("keys", [])
    print("ok ✓", len(ks), "کلید — نام‌ها:",
          ", ".join(x.get("name", "?") for x in ks))
except Exception as e:
    print("خطا:", str(e)[:120])

print("۹) آخرین معاملات کاربر:", end=" ")
try:
    t = c.orders_list(status="done", details=1)
    print("ok ✓", len(t.get("orders", [])), "سفارش انجام‌شده (بازخوانی)")
except Exception as e:
    print("خطا:", str(e)[:120])
