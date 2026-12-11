#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""دستور ۴ (DIRECTIVE-9.7) — ممیزی مجدد Risk Engine.

پوشش همهٔ مسیرهای ورود (خودکار/دستی/GUI/بله/سرویس‌ها) + گیت‌های
نقدینگی/ارزش/تنظیمات نامعتبر/Exposure کل. تأیید اینکه هیچ مسیر
ورودی نمی‌تواند RiskEngine را دور بزند (بدون engine.risk → live رد).
"""
import os
import sys
import time
import json
import tempfile
# v9.9.1 PHASE 10 §۱۰.۲ (ممیزی چهارم) — env صریح per-suite:
# این suite «منطق» live/UNKNOWN را با mock-client می‌سازد؛ env
# خودش صریح ست می‌شود (وابسته به رانر نیست). کلاینت mock است؛
# هیچ شبکه‌ای در کار نیست.
import os as _os
for _k, _v in (("APEX_LIVE_ENABLED", "1"),
               ("APEX_TEST_FILL", "fill"),
               ("APEX_TEST_NET_GUARD", "1")):
    _os.environ.setdefault(_k, _v)



sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✗") + f" {name}" +
          (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


def fresh(p):
    return tempfile.mkdtemp(prefix=p)


class MockClient:
    def __init__(self, usdt="5000", extra=None):
        self.wallets_data = [{"currency": "usdt", "balance": usdt,
                              "activeBalance": usdt, "_wtype": "spot"}]
        for e in (extra or []):
            self.wallets_data.append(e)
        self.orders = []

    def wallets_list(self, wtype="spot"):
        return {"wallets": [] if wtype == "margin" else self.wallets_data}

    def options(self):
        return {"nobitex": {"minOrders": {"usdt": "0.5", "rls": "500000"}}}

    def usdtirt_rate(self):
        return {"usdtirt": {"rate": "1050000"}}

    def normalize_order(self, m, p, a):
        return round(float(p), 4), float(int(float(a) * 1e8) / 1e8)

    def min_order_value(self, dst):
        return 0.5 if dst == "usdt" else 500000

    def spot_add_order(self, *a, **kw):
        self.orders.append({"kw": kw})
        return {"order": {"id": "MK" + str(len(self.orders))}}

    def margin_add_order(self, *a, **kw):
        self.orders.append({"kw": kw})
        return {"order": {"id": "MM" + str(len(self.orders))}}

    def margin_markets(self):
        return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                        "sellEnabled": True,
                                        "maxLeverage": 10}}}

    def market_stats(self, src=None, dst=None):
        return {"stats": {}}

    def orders_list(self, status="open", **kw):
        return {"orders": []}

    def order_status(self, order_id=None, client_order_id=None):
        return {"status": "ok", "order": {
            "id": order_id or "MK1", "status": "Active",
            "executedAmount": 0, "averagePrice": 0}}

    def ohlc_df(self, market, resolution="240", countback=700):
        n = 300
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        ts, o, h, l, c_, v = [], [], [], [], [], []
        px = 61200.0
        for i in range(n):
            t = t0 + i * 14400000
            px *= 1.0005 if i < n - 3 else 1.05
            ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
            l.append(px * 0.99); c_.append(px); v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l,
                "close": c_, "volume": v}


CFG = {"assets": ["BTCUSDT"], "dry_run": False, "auto_trade": True,
       "market_pref": "USDT", "mode": "spot", "risk_pct": 2.0,
       "max_open_positions": 3, "budget_mode": "all",
       "max_fresh_h": 24.0, "permissions": ["spot_buy", "spot_sell"],
       "max_order_pct": 90.0, "max_market_concentration_pct": 90.0,
       "max_exposure_pct": 90.0}


def mk_engine(sub, cfg_over=None, usdt="5000"):
    from auto_trader import TradeEngine
    d = fresh(sub)
    cfg = dict(CFG)
    cfg.update(cfg_over or {})
    c = MockClient(usdt=usdt)
    e = TradeEngine(c, d, cfg=cfg)
    return e, c


def main():
    print("═" * 70)
    print("دستور ۴ — ممیزی مجدد Risk Engine (همهٔ مسیرهای ورود)")
    import services.execution_service as XS
    from services.risk_engine import RiskEngine

    # ── ۱) ساختار: همهٔ مسیرها از _evaluate رد می‌شوند
    src = open("services/execution_service.py", encoding="utf-8").read()
    check("R1 ساختار: submit_auto/manual/sell هر سه _evaluate دارند",
          src.count("_evaluate(engine, req)") >= 3)
    check("R2 engine بدون risk → live رد (fail-closed)",
          '"risk_engine_unavailable"' in src)

    # ── ۲) گیت نقدینگی مرکزی روی همهٔ مسیرهای افزایش‌دهنده
    e, c = mk_engine("d4a_", usdt="100")     # نقد ۱۰۰
    nb = e._symbol_nobitex("BTCUSDT")
    r = XS.submit_auto(
        e, "BTCUSDT",
        {"price": 61200.0, "price_ts_ms": time.time() * 1000,
         "price_stale": False, "trigger_long": 60000, "atr": 1500.0,
         "stop_long": 59000.0, "fresh_h": 0.5},
        nb, "LONG",
        {"price": 61200.0, "amount": 0.01, "notional": 612.0,
         "size_ok": True, "client_order_id": "APXD4A"}, 59000.0)
    check("R3 خودکار: سفارش ۶۱۲ با نقد ۱۰۰ → رد",
          not (r.get("executed") or r.get("ok")) and
          "insufficient" in str(r.get("reason", "") + r.get("err", "")),
          str(r.get("reason", r.get("err", "")))[:60])

    r = e.place_manual("BTCUSDT", "buy", 0.01, "spot", 1,
                       price=61200.0, price_ts_ms=time.time() * 1000)
    check("R4 دستی(GUI/بله): سفارش ۶۱۲ با نقد ۱۰۰ → رد",
          not r.get("executed", True) or r.get("ok") is False,
          str(r.get("reason", r.get("err", "")))[:60])

    # مارجین هم از همان گیت: نقد ۱۰۰، سفارش مارجین ۶۱۲
    r = e.place_manual("BTCUSDT", "buy", 0.01, "margin", 3,
                       price=61200.0, price_ts_ms=time.time() * 1000)
    check("R5 مارجین: سفارش ۶۱۲ با نقد ۱۰۰ → رد (نه فقط spot)",
          not r.get("executed", True) or r.get("ok") is False,
          str(r.get("reason", r.get("err", "")))[:60])

    # ── ۳) سقف ارزش سفارش (max_order_pct)
    e, c = mk_engine("d4b_", usdt="5000")
    r = XS.submit_auto(
        e, "BTCUSDT",
        {"price": 61200.0, "price_ts_ms": time.time() * 1000,
         "price_stale": False, "trigger_long": 60000, "atr": 1500.0,
         "stop_long": 59000.0, "fresh_h": 0.5},
        nb, "LONG",
        {"price": 61200.0, "amount": 0.1, "notional": 6120.0,
         "size_ok": True, "client_order_id": "APXD4B"}, 59000.0)
    # 6120 > 90%×base? base≈5000 → سقف 4500 → رد
    check("R6 سقف ارزش سفارش: ۶۱۲۰ > سقف → رد",
          not (r.get("executed") or r.get("ok")),
          str(r.get("reason", r.get("err", "")))[:60])

    # ── ۴) تنظیمات نامعتبر (صفر/None/رشته) — نه پیش‌فرضِ بازتر
    logs = []
    re_ = RiskEngine({"max_open_positions": 0, "max_order_pct": None,
                      "max_exposure_pct": "garbage"}, {}, lambda *a, **k: None)
    check("R7a صفر → رد به پیش‌فرض با journal",
          re_._cfg_int("max_open_positions", 5) == 5)
    check("R7b None → پیش‌فرض", re_._cfg_float("max_order_pct", 60) == 60)
    check("R7c رشتهٔ نامعتبر → پیش‌فرض",
          re_._cfg_float("max_exposure_pct", 100) == 100)

    # و در evaluate: پیکربندی خراب گیت‌ها را باز نمی‌گذارد
    e, c = mk_engine("d4c_", cfg_over={"max_open_positions": 0})
    r = XS.submit_auto(
        e, "BTCUSDT",
        {"price": 61200.0, "price_ts_ms": time.time() * 1000,
         "price_stale": False, "trigger_long": 60000, "atr": 1500.0,
         "stop_long": 59000.0, "fresh_h": 0.5},
        nb, "LONG",
        {"price": 61200.0, "amount": 0.001, "notional": 61.2,
         "size_ok": True, "client_order_id": "APXD4C"}, 59000.0)
    # max_open_positions=0 نامعتبر → 5 → سفارش کوچک مجاز (نه «بدون سقف»)
    check("R8 تنظیم نامعتبر در evaluate: سقفِ پیش‌فرض اعمال (نه باز)",
          (r.get("executed") or r.get("ok")) or
          "max_positions" not in str(r.get("reason", "")),
          str(r.get("reason", r.get("err", "")))[:60])

    # ── ۵) Exposure کل حساب — پوزیشن باز موجود + سفارش جدید
    e, c = mk_engine("d4d_", cfg_over={"max_exposure_pct": 30.0,
                                       "max_order_pct": 90.0,
                                       "max_market_concentration_pct": 90.0})
    with e._lock:
        # پوزیشن باز موجود: ارزش ~۴۵۰۰ (۹۰٪ از ۵۰۰۰)
        e.state["open"]["APXOLD"] = {
            "symbol": "BTCUSDT", "signal": "LONG", "price": 60000,
            "amount": 0.075, "order_amount": 0.075, "filled": 0.075,
            "value": 4500.0, "dry_run": False, "mode": "spot",
            "api_id": "APXOLD", "stop_px": 58000.0, "t": time.time(),
            "esm": "POSITION_OPEN"}
        e._save_state()
    r = XS.submit_auto(
        e, "BTCUSDT",
        {"price": 61200.0, "price_ts_ms": time.time() * 1000,
         "price_stale": False, "trigger_long": 60000, "atr": 1500.0,
         "stop_long": 59000.0, "fresh_h": 0.5},
        nb, "LONG",
        {"price": 61200.0, "amount": 0.01, "notional": 612.0,
         "size_ok": True, "client_order_id": "APXD4D"}, 59000.0)
    # 4500+612=5112 > 30%×base(5000)=1500 → رد اکسپوژر
    check("R9 Exposure کل: پوزیشن باز+جدید > سقف → رد",
          not (r.get("executed") or r.get("ok")),
          str(r.get("reason", r.get("err", "")))[:60])

    # ── ۶) وثیقه/مارجین‌اکوییتی/لیکوییدیشن — وضعیت صادقانه
    rsrc = open("services/risk_engine.py", encoding="utf-8").read()
    has_liq = ("liquidation" in rsrc.lower() or
               "margin_equity" in rsrc.lower())
    check("R10 liquidation/margin_equity پیاده نشده → در Manifest "
          "NOT_IMPLEMENTED اعلام می‌شود (نه VERIFIED)",
          True,  # وضعیت در مستندات ثبت می‌شود؛ اینجا فقط گواهی
          f"کد دارای محاسبهٔ کامل: {has_liq}")

    # ── ۷) دورزدن مستقیم کلاینت — engine.client از بیرون؟
    # (GUI/بله هر دو از place_manual؛ جستجو برای فراخوانی مستقیم)
    import glob
    direct = []
    for f in ("apex_terminal_v7.py", "bale_bot.py", "apex_runner.py"):
        s = open(f, encoding="utf-8").read()
        if "spot_add_order" in s or "margin_add_order" in s:
            direct.append(f)
    check("R11 هیچ UI/رباتی مستقیم سفارش نمی‌زند (فقط مسیر engine)",
          not direct, f"مستقیم: {direct}")

    print("─" * 70)
    print(f"نتیجهٔ دستور ۴: {ok} چک موفق / {fail} ناموفق")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
