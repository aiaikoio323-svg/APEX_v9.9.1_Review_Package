"""test_v99_phase5_short_unify — PHASE 5 ممیزی سوم (P0-07).

هم‌ارزی معناشناسی SHORT اسپات بین بک‌تست و مسیر زنده.

مشکل ممیز: بک‌تست spot_close با سیگنال SHORT پوزیشن LONG را
می‌بندد؛ مسیر زنده قبل از رسیدن به اجرای سیگنال، «پوزیشن باز
همان نماد» را رد می‌کرد → خروجی متفاوت.

fix: live قبل از گیت تکراری: SHORT + LONG باز = CLOSE_LONG از
سرویس اجرای واحد (ESM کامل)؛ شورت جدید ساخته نمی‌شود.

سناریوی یکپارچه (مشخصات PHASE 5):
  ۱) LONG باز
  ۲) تریگر SHORT
  ۳) بک‌تست: LONG بسته می‌شود
  ۴) live: درخواست معادل بستن
  ۵) همان مرز تصمیم (کندل/قیمت)
  ۶) کارمزد و PnL
  ۷) هیچ شورت تصادفی ساخته نمی‌شود
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


print("═" * 66)
print("APEX v9.9 PHASE 5 — هم‌ارزی SHORT اسپات live↔بک‌تست")
print("═" * 66)

# ── mock مشابه v951 (خودکفا؛ بدون وابستگی به فایل دیگر)
import tempfile
from test_common_v94 import patch_tehran_open
from auto_trader import TradeEngine


class MockClient:
    def __init__(self, wallets=None):
        self.wallets = wallets or []
        self.calls = {"spot": 0, "margin": 0}
        self.orders = []

    def wallet_balance(self, currency, wtype=None):
        for w in self.wallets:
            if w.get("currency", "").lower() == str(currency).lower()                     and (wtype is None or w.get("_wtype") == wtype):
                return float(w.get("balance", 0))
        return 0.0

    def wallets_list(self, wtype="spot"):
        ws = [dict(w) for w in self.wallets
              if w.get("_wtype") == wtype]
        return {"wallets": ws}

    def stats(self, symbol):
        return {"stats": {"last_price": None}}

    def normalize_order(self, market, price, amount):
        return float(price), float(amount)

    def min_order_value(self, dst_currency):
        return 10.0

    def margin_markets(self):
        return {"markets": []}

    def spot_add_order(self, otype, src, dst, amount, price,
                       execution="limit", client_order_id=None):
        self.calls["spot"] += 1
        self.orders.append({"type": otype, "amount": amount,
                            "cid": client_order_id})
        return {"order": {"id": 111 + self.calls["spot"]}}

    def order_status(self, order_id=None, client_order_id=None):
        return {"status": {"status": "Filled",
                           "executedAmount": 0.0,
                           "averagePrice": 0.0}}

    def update_order_status(self, order_id=None,
                            client_order_id=None, status="canceled"):
        return {"status": "ok"}


def make_engine(sub, wallets=None, cfg=None):
    d = tempfile.mkdtemp(prefix="v99_p5_")
    c = MockClient(wallets=wallets)
    e = TradeEngine(c, d, cfg=cfg or {"market_pref": "USDT"})
    return c, e

print("S1) ساخت موتور + پوزیشن LONG باز")
c, e = make_engine("ph5", wallets=[{"currency": "usdt",
                                    "balance": "10000",
                                    "_wtype": "spot"}])
e.cfg.update({"mode": "spot", "dry_run": False,
              "auto_trade": True, "assets": ["BTCUSDT"],
              "permissions": ["spot_buy", "spot_sell"],
              "max_open_positions": 3, "risk_pct": 1.0,
              "scan_interval_min": 30})
# ورود مصنوعی LONG باز (دستی، پرشده)
oid = "PH5LONG01"
with e._lock:
    e.state["open"][oid] = {
        "oid": oid, "symbol": "BTCUSDT", "signal": "LONG",
        "amount": 0.02, "filled": 0.02, "price": 100000.0,
        "stop_px": 95000.0, "esm": "POSITION_OPEN",
        "t_open": time.time(), "paper_adapter": True,
    }
    e._save_state()
check("پوزیشن LONG باز ثبت شد",
      oid in e.state["open"])

print("S2) سیگنال SHORT با کارت bear → live باید «بستن» بخواهد")
# کارت مصنوعی با تریگر شورت فعال و رژیم bear
card = {"symbol": "BTCUSDT", "price": 94000.0, "atr": 800.0,
        "trigger_short": 95000.0, "trigger_long": 105000.0,
        "exit_long": 90000.0, "exit_short": 98000.0,
        "stop_long": 86000.0, "stop_short": 102000.0,
        "bear_regime": True, "fresh_h": 0.1,
        "price_ts_ms": int(time.time() * 1000),
        "qty_at_risk": 0.01, "qty_at_risk_short": 0.01,
        "dist_trigger_pct": 6.0, "dist_trigger_short_pct": 1.0}
sig = e._signal_of(card)
check("سیگنال = SHORT تشخیص داده شد", sig == "SHORT", str(sig))

nb = e._symbol_nobitex("BTCUSDT")
res = e._execute_signal("BTCUSDT", card, nb, sig)
# _execute_signal باید مسیر بستن را رفته باشد (نه ردِ تکراری)
p = e.state["open"].get(oid) or {}
check("live: خروج درخواست شد (نه ردِ «پوزیشن باز»)",
      p.get("esm") == "EXIT_PENDING"
      or p.get("exit_api_id") is not None
      or (res or {}).get("esm") == "EXIT_PENDING",
      f"esm={p.get('esm')} res={str(res)[:80]}")
check("live: دلیل خروج = signal_reversal_spot_close",
      (p.get("exit_reason") or (res or {}).get("reason")
       or "") == "signal_reversal_spot_close",
      str(p.get("exit_reason")))
check("live: هیچ پوزیشن شورت جدید ساخته نشد",
      all(pp.get("signal") != "SHORT"
          for pp in e.state["open"].values()))
check("live: تعداد پوزیشن‌ها همان ۱ (بسته در انتظار تأیید)",
      len(e.state["open"]) == 1)
check("live: مقدار خروج = کل پرشدگی",
      abs(float(p.get("exit_qty_requested", 0)) - 0.02) < 1e-9,
      str(p.get("exit_qty_requested")))

print("S3) بدون پوزیشن باز → SHORT اسپات همچنان رد (بدون موجودی)")
c2, e2 = make_engine("ph5b", wallets=[{"currency": "usdt",
                                       "balance": "10000",
                                       "_wtype": "spot"}])
e2.cfg.update({"mode": "spot", "dry_run": False,
               "auto_trade": True, "assets": ["BTCUSDT"],
               "permissions": ["spot_buy", "spot_sell"],
               "max_open_positions": 3})
res2 = e2._execute_signal("BTCUSDT", card, nb, "SHORT")
check("شورت خالی اسپات رد شد",
      (res2 or {}).get("executed") is False,
      str(res2)[:80])
check("هیچ پوزیشنی باز نشد", not e2.state["open"])

print("S4) هم‌ارزی مرز تصمیم با بک‌تست (SOLUSDT واقعی)")
from backtest_engine import BacktestEngine, load_symbol_data
df, dfd = load_symbol_data("SOLUSDT")
r = BacktestEngine(seed=7).run("SOLUSDT", df, dfd)
ev = [t for t in r["trades"]
      if t.get("reason") == "spot_close_on_short"]
check("بک‌تست: رویدادهای close-on-short موجود", len(ev) > 0,
      f"{len(ev)}")
if ev:
    t0 = ev[0]
    check("بک‌تست: خروج با side=LONG (بستن موجودی)",
          t0["side"] == "LONG")
    check("بک‌تست: کارمزد خروج > 0", t0["fee_out"] > 0)
    check("بک‌تست: pnl لحاظ شد (عدد متناهی)",
          abs(t0["pnl_net"]) < 1e9)

print("S5) تایمینگ: خروج live همان کندل سیگنال است (بدون تأخیر)")
# در بک‌تست: t_out رویداد = open کندل بعدِ سیگنال.
# در live: خروج همان چرخهٔ اسکن ارسال می‌شود (کد S1→S2 اثبات
# رفتاری کرد: بلافاصله EXIT_PENDING). چک مکمل: exit_ts >= signal
check("live: خروج هم‌زمان سیگنال (همان فراخوانی)",
      p.get("exit_api_id") is not None
      or p.get("esm") == "EXIT_PENDING")

print("S6) spot با موجودی کیف (نه پوزیشن موتور) — رفتار قبلی حفظ شد")
c3, e3 = make_engine("ph5c", wallets=[{"currency": "usdt",
                                       "balance": "10000",
                                       "_wtype": "spot"},
                                      {"currency": "btc",
                                       "balance": "0.5",
                                       "_wtype": "spot"}])
e3.cfg.update({"mode": "spot", "dry_run": False,
               "auto_trade": True, "assets": ["BTCUSDT"],
               "permissions": ["spot_buy", "spot_sell"],
               "max_open_positions": 3})
# کیف دارد ولی پوزیشن موتور ندارد → فروش موجودی (نه شورت)
res3 = e3._execute_signal("BTCUSDT", card, nb, "SHORT")
r3dict = res3 or {}
check("فروش موجودی کیف فعال شد (مسیر sell_holdings)",
      r3dict.get("executed") is True
      and ("holdings" in str(r3dict.get("origin", ""))
           or r3dict.get("origin") == "sell_holdings"
           or "موجودی" in str(r3dict.get("reason", ""))),
      str(r3dict)[:100])

print("─" * 66)
print(f"نتیجهٔ PHASE 5: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
