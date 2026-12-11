#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v8 — تست دیتاهاب زنده (کلید واقعی، فقط-خواندنی)."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from data_hub import DataHub
from nobitex_client import NobitexClient

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


# v9.5.1 — این suite «زنده» است و gov-data/settings.json (کلیدهای
# واقعی، محرمانه، خارج از بستهٔ بازبینی) لازم دارد؛ فقط وقتی
# کلید حاضر است اجرا می‌شود. pytest-collect بدون کلید سبز می‌مانَد.
_GOV = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "gov-data", "settings.json")
if os.path.exists(_GOV) and __name__ == "__main__":
    S = json.load(open(_GOV))
    c = NobitexClient(public_key=S["public_key"],
                      private_key=S["private_key"])
    hub = DataHub(c, os.path.dirname(_GOV))
else:
    S = None
    c = None
    hub = None
    print("⏭ data-hub زنده: gov-data/settings.json نیست — skip")


if __name__ == "__main__" and S is not None:
    print("═" * 68)
    print("همگام‌سازی کامل دیتاهاب (زنده، فقط-خواندنی)")
    hub.sync(assets=S.get("assets"))
    d = hub.data
    check("پروفایل", bool(d["profile"]), str((d["profile"] or {}).get("username", ""))[:30])
    check("کیف‌های اسپات ≥ ۱", len(d["wallets_spot"]) >= 1, f"{len(d['wallets_spot'])} کیف")
    check("کیف‌های تعهدی ≥ ۰", len(d["wallets_margin"]) >= 0, f"{len(d['wallets_margin'])} کیف")
    check("سود/زیان هفتگی", len(d["pnl_weekly"]) >= 1, f"{len(d['pnl_weekly'])} روز")
    check("سفارش‌های باز لیست شد", isinstance(d["open_orders"], list))
    check("موقعیت‌ها لیست شد", isinstance(d["positions"], list))
    check("بازارهای تعهدی", len(d["margin_markets"]) > 100, f"{len(d['margin_markets'])} بازار")
    check("گام‌ها/options", d["options"] is not None)
    check("نرخ دلار آزاد (USDTIRT)", d["usdtirt"] > 10000, f"{d['usdtirt']:,.0f}")
    check("بدون کرش با چند خطا", isinstance(d["errors"], dict))

    print("─" * 68)
    print("خلاصه‌ها")
    brief = hub.brief()
    check("brief فارسی", "وضعیت" in brief and "کیف" in brief)
    check("brief: دلار آزاد", "دلار آزاد" in brief)

    b, s, lv = hub.margin_allowed("BTCIRT")
    print(f"  BTCIRT مجاز: خرید={b} فروش={s} اهرم≤{lv}")
    check("BTCIRT: فیلد مجازها از API زنده خوانده شد", isinstance(b, bool)
          and isinstance(s, bool) and lv >= 1)
    b2, s2, lv2 = hub.margin_allowed("BTCUSDT")
    check("BTCUSDT: هر دو جهت", b2 and s2)

    print("─" * 68)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
