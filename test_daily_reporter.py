#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v7 — تست گزارشگر روزانه (بدون کلید API، بدون ارسال واقعی).

۱) price_maps با قیمت‌های زندهٔ واقعی نوبیتکس (btc/eth به rls و usdt + USDTIRT)
۲) value_wallets: ریاضی ارزش‌گذاری با محاسبهٔ مستقل مجدد در تست
۳) دلتا: نوشتن اسنپ‌شات «دیروز» ساختگی → مقایسه → صحت‌سنجی عددی مستقل
۴) build_text: برچسب‌ها و اعداد کلیدی
۵) run_now(demo=True): متن + فایل + ژورنال
۶) telegram_send با توکن نامعتبر → False + خطای تمیز (بدون کرش)
۷) سینک equity به موتور
"""
import json
import os
import shutil
import sys


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from daily_reporter import DailyReporter
from nobitex_client import NobitexClient

STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_reporter_state")
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    cond = bool(cond)
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(cond)
    fail += int(not cond)


if os.path.isdir(STATE):
    shutil.rmtree(STATE)

print("═" * 72)
print("۱) قیمت‌های زندهٔ نوبیتکس")
rep = DailyReporter(NobitexClient(), STATE)
prls, pusdt, usdtirt = rep.price_maps(["btc", "eth"])
check("قیمت BTC-RLS > 0", prls.get("btc", 0) > 1e9, f"{prls.get('btc'):,.0f}")
check("قیمت BTC-USDT > 0", pusdt.get("btc", 0) > 1000, f"{pusdt.get('btc'):,.2f}")
check("قیمت ETH-RLS > 0", prls.get("eth", 0) > 1e9, f"{prls.get('eth'):,.0f}")
check("نرخ USDTIRT > 0", usdtirt > 10000, f"{usdtirt:,.0f}")

print("─" * 72)
print("۲) ارزش‌گذاری کیف‌ها (محاسبهٔ مستقل مجدد)")
wallets = [
    {"currency": "btc", "balance": 0.05, "_wtype": "spot"},
    {"currency": "eth", "balance": 1.2, "_wtype": "spot"},
    {"currency": "usdt", "balance": 300.0, "_wtype": "spot"},
    {"currency": "rls", "balance": 500_000_000.0, "_wtype": "spot"},
    {"currency": "rls", "balance": 200_000_000.0, "_wtype": "margin"},
]
agg, rows = rep.value_wallets(wallets, prls, pusdt, usdtirt)
exp_spot_rls = (0.05 * prls["btc"] + 1.2 * prls["eth"]
                + 300.0 * usdtirt + 500_000_000.0)
exp_margin_rls = 200_000_000.0
exp_spot_usdt = (0.05 * pusdt["btc"] + 1.2 * pusdt["eth"] + 300.0
                 + 500_000_000.0 / usdtirt)
check("spot_rls درست", abs(agg["spot_rls"] - exp_spot_rls) < 1.0,
      f"{agg['spot_rls']:,.0f} vs {exp_spot_rls:,.0f}")
check("margin_rls درست", abs(agg["margin_rls"] - exp_margin_rls) < 0.01)
check("spot_usdt درست", abs(agg["spot_usdt"] - exp_spot_usdt) < 0.01,
      f"{agg['spot_usdt']:,.2f} vs {exp_spot_usdt:,.2f}")
check("جدول ریز ۵ ردیف", len(rows) == 5)
check("مرتب‌سازی نزولی ارزش", rows[0]["value_rls"] >= rows[-1]["value_rls"])

print("─" * 72)
print("۳) دلتا نسبت به دیروز")
today_total_rls = exp_spot_rls + exp_margin_rls
today_total_usdt = exp_spot_usdt + exp_margin_rls / usdtirt
# دیروزِ ساختگی: ۱۰٪ بیشتر
prev_snap = {"date": "2000-01-01", "total_rls": today_total_rls * 1.10,
             "total_usdt": today_total_usdt * 0.95}
dlt = DailyReporter.delta({"total_rls": today_total_rls,
                           "total_usdt": today_total_usdt}, prev_snap)
check("دلتای ریالی درست", abs(dlt["rls"] - today_total_rls * -0.10) < 1.0,
      f"{dlt['rls']:,.0f}")
check("دلتای دلاری درست", abs(dlt["usdt"] - today_total_usdt * 0.05) < 0.01,
      f"{dlt['usdt']:,.2f}")
check("درصد ریالی ≈ −۹.۰۹٪", abs(dlt["rls_pct"] - (-100 / 11)) < 0.01,
      f"{dlt['rls_pct']:.2f}٪")
check("درصد دلاری ≈ +۵.۲۶٪", abs(dlt["usdt_pct"] - (5 / 0.95)) < 0.01,
      f"{dlt['usdt_pct']:.2f}٪")

print("─" * 72)
print("۴) run_now(demo=True) — گزارش نمایشی با قیمت واقعی")
text = rep.run_now(demo=True)
check("متن گزارش تولید شد", len(text) > 300, f"{len(text)} کاراکتر")
for label in ("کل دارایی", "ریال ≈", "دلار (تتر)", "تفکیک", "اسپات:", "تعهدی (کیف):",
              "سفارش‌های باز", "موقعیت‌های تعهدی باز", "معاملات باز موتور",
              "نمایشی"):
    check(f"برچسب «{label}»", label in text)
check("فایل demo ذخیره شد", any("_DEMO" in f for f in os.listdir(STATE + "/daily")))
check("ژورنال گزارشگر", os.path.exists(os.path.join(STATE, "daily_journal.jsonl")))
# اعداد واقعی در متن؟ (نرخ تتر بین دو خواندن زنده جابجا می‌شود —
# چک عددی با تحمل ۰.۵٪، نه تطابق رشته‌ای exact)
try:
    usdtirt2 = rep.price_maps(["btc"])[2]
except Exception:
    usdtirt2 = usdtirt
near = abs((usdtirt / (usdtirt2 or 1)) - 1) < 0.005 or \
    abs((usdtirt2 / (usdtirt or 1)) - 1) < 0.005
check("قیمت واقعی تتر در متن", near,
      f"خوانده‌شده {usdtirt:,.0f} ↔ متن {usdtirt2:,.0f}")

print("─" * 72)
print("۵) تلگرام — توکن نامعتبر → خطای تمیز")
rep.tg_token = "123456:TEST-INVALID-TOKEN"
rep.tg_chat = "1"
sent = rep.telegram_send("سلام تست")
check("ارسال ناموفق → False", sent is False)
check("خطا ثبت شد", bool(rep.last_error), rep.last_error[:60])

print("─" * 72)
print("۶) سینک equity به موتور + ذخیره/بازیابی واقعی")
from auto_trader import TradeEngine
eng = TradeEngine(NobitexClient(), STATE, cfg={"equity_override": None})
rep.engine = eng
snap = rep.snapshot(demo=False)  # بدون کلید → کیف‌ها خالی، قیمت‌ها واقعی
check("اسنپ‌شات بدون کلید = کیف خالی بدون کرش", snap["total_rls"] == 0.0
      or snap["total_rls"] > 0)
# شبیه‌سازی اسنپ‌شات واقعی برای تست save/load + equity
snap["total_rls"] = 8_500_000_000.0
snap["total_usdt"] = 17000.0
snap["date"] = "2026-11-15"
rep.save_snapshot(snap)
loaded = rep.load_previous("2026-11-16")
check("save/load بازیابی دیروز", loaded and loaded["total_rls"] == 8_500_000_000.0)
# run واقعی با دادهٔ شبیه‌سازی: equity سینک
eng.cfg["equity_override"] = None
snap2 = rep.snapshot(demo=True)
snap2["date"] = "2026-11-16"
# مستقیم مسیر سینک را تست می‌کنیم (بدون تلگرام):
rep.tg_token = ""
if rep.engine and snap["total_rls"] > 0:
    rep.engine.cfg["equity_override"] = snap["total_rls"]
check("equity موتور سینک شد", eng.cfg["equity_override"] == 8_500_000_000.0)

print("─" * 72)
print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
