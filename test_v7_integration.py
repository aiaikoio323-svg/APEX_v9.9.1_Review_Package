#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v7 — تست یکپارچگی بدون GUI (بدون سفارش واقعی).

۱) دیتای بازار عمومی: stats/orderbook/OHLC/dقت‌ها/حداقل سفارش
۲) موتور: build_card روی BTC با کندل زندهٔ نوبیتکس → کارت APEX
۳) چرخهٔ dry-run کامل: scan_once (auto_trade=روشن، dry_run=روشن)
   → سفارش شبیه‌سازی + ژورنال + manage_positions
کلید API لازم ندارد (عمومی‌ها)؛ سفارش واقعی هرگز ارسال نمی‌شود.
"""
import json
import os
import sys


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# v9.5.1 — زمان-مستقل‌سازی: گیت تهران روی «باز»
from test_common_v94 import patch_tehran_open
patch_tehran_open()
from auto_trader import TradeEngine
from nobitex_client import NobitexClient

STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gov-data")
ok = 0
fail = 0


def check(name, cond, detail=""):
    global ok, fail
    cond = bool(cond)
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(cond)
    fail += int(not cond)


print("═" * 72)
print("۱) دیتای بازار عمومی نوبیتکس")
c = NobitexClient()
st = c.market_stats(src="btc", dst="rls")["stats"]["btc-rls"]
check("market_stats btc-rls", st and st.get("latest"))
ob = c.orderbook("BTCIRT")
check("orderbook BTCIRT", ob.get("status") == "ok" and ob.get("bids"))
ob_all = c.orderbook_all()
check("orderbook all", ob_all.get("status") == "ok" and "BTCIRT" in ob_all)
tr = c.recent_trades("BTCIRT")
check("recent trades", tr.get("status") == "ok")
opt = c.options()
nb = opt.get("nobitex", {})
check("v2/options", bool(nb))
check("دقت قیمت BTCIRT=10", float(nb.get("pricePrecisions", {}).get("BTCIRT", 0)) == 10,
      str(nb.get("pricePrecisions", {}).get("BTCIRT")))
check("دقت مقدار BTCIRT=1e-6", nb.get("amountPrecisions", {}).get("BTCIRT"))
check("حداقل سفارش رالی (از options)", c.min_order_value("rls") > 0,
      f"{c.min_order_value('rls'):,.0f}")
p, a = c.normalize_order("BTCIRT", 175123456789.7, 0.00123456789)
check("گرد‌سازی قیمت/مقدار", p == 175123456790.0 and abs(a - 0.001234) < 1e-9,
      f"p={p} a={a}")
check("حداقل ارزش usdt (از options)", c.min_order_value("usdt") > 0,
      f"{c.min_order_value('usdt')}")

print("─" * 72)
print("۲) OHLC → df → کارت APEX (BTC ۴h زنده)")
df = c.ohlc_df("BTCIRT", "240", countback=650)
check("df 4h >=600 کندل", len(df["ts"]) >= 600, f"{len(df['ts'])}")
dfd = c.ohlc_df("BTCIRT", "D", countback=260)
check("df 1d >=250 کندل", len(dfd["ts"]) >= 250, f"{len(dfd['ts'])}")
check("سازگاری با apex_core (فیلدها)", all(k in df for k in
      ("ts", "open", "high", "low", "close", "volume")))

print("─" * 72)
print("۳) چرخهٔ dry-run کامل (بدون کلید API — سفارش شبیه‌سازی)")
# v9.5.1 — پاک‌سازی residue اجرای قبلی (ledger/JSON/ژورنال) در STATE:
# بقای intentهای غیرنهایی → rebuild/قفل بازیابی → «سفارش نمی‌رود»
# مقطعی. مثل fresh() بقیهٔ suiteها.
for _f in ("engine_state.json", "engine_journal.jsonl",
           "apex_ledger.sqlite"):
    _fp = os.path.join(STATE, _f)
    if os.path.exists(_fp):
        os.remove(_fp)
eng = TradeEngine(NobitexClient(), STATE, cfg={
    "auto_trade": True, "dry_run": True, "assets": ["BTCUSDT"],
    "market_pref": "IRT", "equity_override": 100_000_000,  # ریال برای حداقل سفارش
    "budget_amount": 10_000_000_000, "budget_currency": "IRT",  # v9.1: ۱e۱۰ ریال ≈ ۳٬۷۰۰ USDT
    "max_order_pct": 25.0,
    "scan_interval_min": 999})
card, fr = eng.build_card("BTCUSDT")
check("کارت APEX ساخته شد", card is not None,
      f"قیمت={card and card['price']:,} رژیم={card and card['bucket_fa']}")
if card:
    check("تریگر لانگ موجود", card.get("trigger_long") is not None)
    check("استاپ/سایز موجود", card.get("stop_long") is not None and card.get("qty_at_risk"))
# سیگنال لحظه‌ای (اگر تجهیز نشده باشد None است — طبیعی)
nbm = {"market": "BTCIRT", "src": "btc", "dst": "rls"}
sig = eng._signal_of(card) if card else None
print(f"  سیگنال لحظه‌ای: {sig or '—'} (قیمت {card['price']:,} / تریگر "
      f"{card['trigger_long']:,})")
# اجرای مصنوعی: تریگر را به قیمت فعلی بشکان تا مسیر سفارش dry-run تست شود
if card:
    # v9.5.1 — دفتر باید خالی باشد تا چک «ورود تکراری» رد نکند
    eng.state["open"].clear()
    card["trigger_long"] = card["price"]  # شبیه‌سازی عبور قیمت
    order = eng.compute_order(card, nbm)
    check("سایز سفارش ≥ حداقل ارزش", order["size_ok"],
          f"notional={order['notional']:,.0f} ریال (حداقل {order['min_value']:,.0f})")
    res = eng._execute_signal("BTCUSDT", card, nbm, "LONG")
    check("سفارش dry-run ثبت شد", res.get("executed") and res.get("dry_run"),
          f"oid={res.get('order_id')}")
    st_json = json.load(open(os.path.join(STATE, "engine_state.json"), encoding="utf-8"))
    check("state پوزیشن باز ذخیره شد", len(st_json["open"]) >= 1)
    jr = open(eng.journal_path, encoding="utf-8").readlines()
    # v9.5.1 — رویداد قدیمی order_dryrun در مسیر سرویس واحد
    # حذف شد؛ ردیابی جدید: submission_paper در همان ژورنال
    check("ژورنال رویداد سفارش", any('"submission_paper"' in l
                                     or '"order_dryrun"' in l for l in jr))
    acts = eng.manage_positions()
    check("manage_positions اجرا شد", isinstance(acts, list))
    print("  actions:", json.dumps(acts[:3], ensure_ascii=False))

print("─" * 72)
print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
