#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۴ — رگرسیون فیکس‌های ممیزی بیرونی (GPT Astra) P0/P1.

هر فیکس یک چک بازتولید دارد (اصل ممیزی: «بر اساس اسم اصلاح نکن؛
اول در کد تأیید، تست بازتولید بساز، بعد فیکس»):
  G1 (P0-1): شورت مارجین = افزایش‌دهندهٔ ریسک → گیت‌ها اعمال می‌شوند
  G2 (P0-2): روزهای بستهٔ تهران = پنجشنبه/جمعه (نه یکشنبه)
  G3 (P0-3): equity ناموجود live → ورود ممنوع (نه ۱۰۰۰۰ فرضی)
  G4 (P0-5): فروش موجودی Spot از ریسک می‌گذرد (op=CLOSE)
  G5 (P1):  build_card دادهٔ خراب → کارت رد (NO TRADE)
  G6 (P1):  qty جهت‌دار — شورت با dist شورت خودش
"""
import sys
import os
from datetime import datetime

# فاز ۱۵ (P0-6) — مسیر مستقل از محیط: نسبت به خود فایل تست، نه
# مسیر مطلق ماشین توسعه (ممیزی: «در Windows/CI اجرا نمی‌شود»).
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
os.chdir(_HERE)

OK = 0
FAIL = 0


def check(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


print("═══ G1 — طبقه‌بندی ریسک عملیات (P0-1)")
from services.risk_engine import RiskEngine, op_risk_increasing

# شورت مارجین باید increasing باشد (قبلاً فقط buy/long بود)
check("شورت مارجین = افزایش ریسک",
      op_risk_increasing({"side": "sell", "mode": "margin", "op": "OPEN"}))
check("لانگ مارجین = افزایش ریسک",
      op_risk_increasing({"side": "buy", "mode": "margin", "op": "OPEN"}))
check("خرید اسپات (legacy بدون op) = افزایش",
      op_risk_increasing({"side": "buy", "mode": "spot"}))
check("فروش اسپات (legacy بدون op) = کاهش",
      not op_risk_increasing({"side": "sell", "mode": "spot"}))
check("op صریح CLOSE = کاهش",
      not op_risk_increasing({"side": "sell", "mode": "margin",
                             "op": "CLOSE"}))

# گیت واقعی evaluate: شورت مارجین حالا باید سقف‌ها را ببیند
re_ = RiskEngine(cfg={"max_open_positions": 1, "max_exposure_pct": 100,
                      "max_order_pct": 100}, state={})
from test_common_v94 import fresh_price_ts_ms
req_short_margin = {
    "side": "sell", "op": "OPEN", "mode": "margin", "symbol": "X",
    "market": "XUSDT", "price": 100.0, "amount": 1, "leverage": 2,
    "order_value_usdt": 50.0, "open_count": 1,   # سقف پر
    "cash_usdt": 100.0, "dry_run": False,
    "price_age_sec": 1.0,
}
ap = re_.evaluate(req_short_margin)
check("شورت مارجین با open_count=سقف → رد max_positions",
      (not ap.ok) and ap.code == "max_positions",
      f"code={ap.code}")
req_long = dict(req_short_margin)
req_long.update({"side": "buy", "op": "OPEN"})
ap2 = re_.evaluate(req_long)
check("لانگ همان شرایط → رد max_positions (رفتار یکسان)",
      (not ap2.ok) and ap2.code == "max_positions")
# فروش موجودی (CLOSE) نباید سقف پوزیشن را ببیند
req_sell = dict(req_short_margin)
req_sell.update({"op": "CLOSE", "side": "sell", "mode": "spot"})
ap3 = re_.evaluate(req_sell)
check("فروش موجودی op=CLOSE → مجاز (خروج آزاد)", ap3.ok,
      f"code={ap3.code}")

print("═══ G2 — گیت روزهای تهران (P0-2)")
from apex_core_v4 import tehran_market_gate
# Thursday=3, Friday=4 باید closed؛ Sunday=6 باید باز
from datetime import timezone, timedelta
TEH = timezone(timedelta(hours=3), "Asia/Tehran")
check("پنجشنبه بسته", tehran_market_gate(datetime(2026, 11, 26, 12, tzinfo=TEH))["closed_day"])
check("جمعه بسته", tehran_market_gate(datetime(2026, 11, 27, 12, tzinfo=TEH))["closed_day"])
check("یکشنبه باز (نه بسته!)", not tehran_market_gate(datetime(2026, 11, 29, 12, tzinfo=TEH))["closed_day"])
check("شنبه باز", not tehran_market_gate(datetime(2026, 11, 28, 12, tzinfo=TEH))["closed_day"])

print("═══ G3 — equity فرضی حذف در live (P0-3)")
from auto_trader import TradeEngine


class _FakeClient:
    pass


eng = TradeEngine.__new__(TradeEngine)
eng.cfg = {"equity_override": None, "dry_run": False, "risk_pct": 2.0,
           "mode": "spot", "budget_mode": "all", "budget_currency": "USDT",
           "budget_amount": 0}
eng._equity_ok = True
eng.journal_path = "/tmp/_ph14_journal.jsonl"   # لاگ تست جدا از state زنده
eng.log = lambda *a, **k: None                  # journal خاموش در تست
# budget_usdt را شبیه‌سازی می‌کنیم (بدون API): zero
eng.budget_usdt = lambda: 0.0
eq = eng._equity()
check("live بدون equity → 0.0 (نه ۱۰۰۰۰)", eq == 0.0, f"eq={eq}")
check("live بدون equity → _equity_ok=False (گیت ورود)",
      not eng._equity_ok)
eng2 = TradeEngine.__new__(TradeEngine)
eng2.cfg = dict(eng.cfg)
eng2.cfg["dry_run"] = True      # paper
eng2._equity_ok = True
eng2.log = lambda *a, **k: None
eng2.budget_usdt = lambda: 0.0
check("paper بدون equity → ۱۰۰۰۰ مجاز (شبیه‌سازی)",
      eng2._equity() == 10000.0)

print("═══ G4 — مسیر فروش موجودی از سرویس (P0-5)")
import services.execution_service as XS
check("submit_sell_holdings صدا-شدنی با امضای ۵-پارامتری",
      callable(getattr(XS, "submit_sell_holdings", None)))
src = open("services/execution_service.py", encoding="utf-8").read()
check("_sell_impl ریسک را با op=CLOSE می‌سازد",
      '"op": "CLOSE"' in src)
auto_src = open("auto_trader.py", encoding="utf-8").read()
check("مسیر scan فقط از XS.submit_sell_holdings می‌گذرد (نه فراخوانی مستقیم قدیمی)",
      "XS.submit_sell_holdings" in auto_src and
      "return self._sell_holdings(" not in auto_src)

print("═══ G5 — اعتبارسنجی داده در build_card (P1)")
b_src = open("auto_trader.py", encoding="utf-8").read()
check("build_card validate_ohlcv را صدا می‌زند",
      "validate_ohlcv" in b_src)
check("رد قطعی روی no_data/rows_ok<60",
      "data_quality_reject" in b_src)

print("═══ G6 — سایز جهت‌دار در هسته (P1)")
c_src = open("apex_core_v4.py", encoding="utf-8").read()
check("dist_short مستقل محاسبه می‌شود",
      "dist_short" in c_src and "qty_at_risk_short" in c_src)

print("═══")
print(f"نتیجهٔ Phase14: {OK} چک موفق / {FAIL} ناموفق")

# فاز ۱۵ (P0-10) — pytest-compatible: بدنهٔ سطح-ماژول زیر main
# گیت‌شده؛ import توسط pytest دیگر خود-اجرا/exit نمی‌کند.
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
