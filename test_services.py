#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_services.py — ریسک-موتور + سرویس اجرا + ماندگاری (v9.3).

بخش‌ها:
  §R RiskEngine: گیت‌ها (هر کد)، حالت‌ها، روز-جدید-نیازمند-بازیابی
  §X ExecutionService: مسیر واحد دستی/خودکار + idempotency + رد ریسک
  §P Store: ledger + بازیابی کرش + redact + atomic
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# v9.5.1 — زمان-مستقل‌سازی: گیت تهران روی «باز»
from test_common_v94 import patch_tehran_open
patch_tehran_open()
from services.risk_engine import (Approval, RiskEngine, DATA_UNAVAILABLE,
                                  MANUAL_REVIEW_REQUIRED, NORMAL,
                                  RECOVERY_REQUIRED, RISK_HALT)
from persistence.store import Store, atomic_write_json, load_json, redact
# v9.9.1 PHASE 10 §۱۰.۲ (ممیزی چهارم) — env صریح per-suite:
# این suite «منطق» live/UNKNOWN را با mock-client می‌سازد؛ env
# خودش صریح ست می‌شود (وابسته به رانر نیست). کلاینت mock است؛
# هیچ شبکه‌ای در کار نیست.
import os as _os
for _k, _v in (("APEX_LIVE_ENABLED", "1"),
               ("APEX_TEST_FILL", "fill"),
               ("APEX_TEST_NET_GUARD", "1")):
    _os.environ.setdefault(_k, _v)



ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not bool(cond))


TMP = "/tmp/test_v93_services"
os.makedirs(TMP, exist_ok=True)


def fresh(sub):
    # v9.5.1 — پاک‌سازی کاملِ پوشه (rmtree): بقای ledger/residue
    # بین runها → rebuild/قفل بازیابی → flake مقطعی.
    import shutil
    p = os.path.join(TMP, sub)
    if os.path.exists(p):
        shutil.rmtree(p, ignore_errors=True)
    os.makedirs(p, exist_ok=True)
    return p


def base_req(**over):
    """درخواست نمونهٔ سالم برای ریسک."""
    r = {"symbol": "BTCUSDT", "market": "BTCUSDT", "side": "LONG",
         "amount": 0.01, "price": 100000.0, "mode": "spot",
         "leverage": 1, "order_value_usdt": 1000.0,
         "open_count": 0, "exposure_usdt": 0.0,
         "market_exposure_usdt": 0.0, "cash_usdt": 5000.0,
         "price_age_sec": 10, "usdtirt": 100000.0,
         "manual": False, "dry_run": False, "needs_usdtirt": False}
    r.update(over)
    return r



if __name__ == "__main__":
    print("═" * 66)
    print("§R) RiskEngine — گیت‌های حساب/داده/عملیاتی")
    cfg = {"auto_trade": True, "max_open_positions": 3, "max_exposure_pct": 60,
           "max_order_pct": 50, "max_leverage": 5,
           "max_market_concentration_pct": 60, "max_price_age_sec": 300}
    state = {"halt": None}
    rk = RiskEngine(cfg, state)
    a = rk.evaluate(base_req())
    check("درخواست سالم → تأیید", a.ok, str(a.code))
    # گیت‌های حساب
    a = rk.evaluate(base_req(open_count=3))
    check("سقف پوزیشن باز → رد max_positions", not a.ok and
          a.code == "max_positions")
    a = rk.evaluate(base_req(exposure_usdt=2900))
    check("سقف اکسپوژر کل → رد max_exposure", not a.ok and
          a.code == "max_exposure", f"{a.code} {a.details}")
    a = rk.evaluate(base_req(cash_usdt=0))
    check("موجودی صفر → رد no_cash", not a.ok and a.code == "no_cash")
    a = rk.evaluate(base_req(order_value_usdt=4000))
    check("سقف اندازهٔ سفارش → رد (اندازه/اکسپوژر)",
          not a.ok and a.code in ("max_order_size", "max_exposure",
                                  "concentration"), f"{a.code}")
    a = rk.evaluate(base_req(mode="margin", leverage=10))
    check("سقف اهرم → رد max_leverage", not a.ok and a.code == "max_leverage")
    a = rk.evaluate(base_req(market_exposure_usdt=2900))
    check("تمرکز بازار → رد concentration", not a.ok and
          a.code == "concentration")
    # گیت‌های داده
    a = rk.evaluate(base_req(price=0))
    check("قیمت صفر → رد bad_price", not a.ok and a.code == "bad_price")
    a = rk.evaluate(base_req(price_age_sec=400))
    check("قیمت کهنه → رد stale_price", not a.ok and a.code == "stale_price")
    a = rk.evaluate(base_req(needs_usdtirt=True, usdtirt=0))
    check("نرخ تبدیل گم → رد no_usdtirt", not a.ok and a.code == "no_usdtirt")
    # گیت‌های عملیاتی
    state["halt"] = "daily_loss"
    a = rk.evaluate(base_req())
    check("halt فعال → رد halt_active", not a.ok and a.code == "halt_active")
    state["halt"] = None
    state["needs_recovery"] = True
    a = rk.evaluate(base_req())
    check("روز جدید بدون بازیابی صریح → رد recovery_required",
          not a.ok and a.code == "recovery_required")
    rk.recover(explicit=True)
    a = rk.evaluate(base_req())
    check("بازیابی صریح → مجاز", a.ok, str(a.code))
    rk.set_mode(DATA_UNAVAILABLE, why="t")
    a = rk.evaluate(base_req())
    check("حالت DATA_UNAVAILABLE → رد risk_mode", not a.ok and
          a.code == "risk_mode")
    rk.set_mode(NORMAL, why="back")
    a = rk.evaluate(base_req(dry_run=True))
    check("paper → همیشه مجاز (ساختاری)", a.ok)
    a = rk.evaluate(base_req(manual=True))
    check("دستی با allow → مجاز", a.ok)
    cfg["allow_manual"] = False
    a = rk.evaluate(base_req(manual=True))
    check("دستی مسدود → رد manual_disabled", not a.ok and
          a.code == "manual_disabled")
    try:
        rk.set_mode("BOGUS")
        bad = False
    except ValueError:
        bad = True
    check("حالت نامعتبر → ValueError", bad)

    print("─" * 66)
    print("§X) ExecutionService — مسیر واحد + idempotency")
    # موتور مینیمال با mock برای سرویس
    from auto_trader import TradeEngine


    class MC:
        def __init__(self):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                   "_wtype": "spot"}]
            self.usdtirt = 100000
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.margin_markets_data = {"BTCUSDT": {"buyEnabled": True,
                                                    "sellEnabled": True,
                                                    "maxLeverage": 5}}

        def wallets_list(self, wtype="spot"):
            return {"wallets": [w for w in self.wallets_data
                                if w["_wtype"] == wtype]}

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
            return {"stats": {}}

        def ohlc_df(self, market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = 125000.0
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                    "volume": v}

        def margin_markets(self):
            return {"markets": self.margin_markets_data}

        def positions_list(self, src=None, status="active"):
            return {"positions": []}

        def position_status(self, position_id):
            return {"position": {"status": "active"}}

        def normalize_order(self, market, price, amount):
            return round(price, 2), round(amount, 8)

        def min_order_value(self, dst):
            return 10.0

        def _reg(self, api, otype, execution, **kw):
            rec = {"api": api, "type": otype, "execution": execution}
            rec.update(kw)
            self.orders.append(rec)
            oid = 1000 + len(self.orders)
            self.order_states[oid] = {"status": "Filled",
                                      "executedAmount": rec.get("amount"),
                                      "averagePrice": rec.get("price")}
            return {"order": {"id": oid}}

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            return self._reg("spot", otype, execution, amount=amount,
                             price=price)

        def margin_add_order(self, otype, src, dst, amount, price=None,
                             execution="limit", leverage=1, stop_price=None,
                             client_order_id=None, **kw):
            return self._reg("margin", otype, execution, amount=amount,
                             price=price)

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            return {"status": "ok"}


    from services import execution_service as XS

    c = MC()
    p = fresh("x1")
    e = TradeEngine(c, p, cfg={"market_pref": "USDT", "dry_run": False,
                               "mode": "spot", "auto_trade": True,
                               "assets": ["BTCUSDT"],
                               "permissions": ["spot_buy"],
                               "budget_amount": 5000, "max_order_pct": 50,
                               "max_open_positions": 5, "leverage": 1,
                               "equity_override": 5000})
    card, _ = e.build_card("BTCUSDT")
    nb = e._symbol_nobitex("BTCUSDT")
    order = e.compute_order(card, nb)
    r = XS.submit_auto(e, "BTCUSDT", card, nb, "LONG",
                       {"price": order["price"], "amount": order["amount"],
                        "notional": order["notional"]},
                       card["stop_long"])
    check("submit_auto → اجرا + ESM شروع", r.get("executed") and
          (list(e.state["open"].values()) or [{"esm": None}])[0]["esm"] == "ENTRY_SUBMITTED")
    oid = [k for k in e.state["open"]][0]
    # idempotency: ارسال دوم با همان oid
    r2 = XS.submit_auto(e, "BTCUSDT", card, nb, "LONG",
                        {"price": order["price"], "amount": order["amount"],
                         "notional": order["notional"],
                         "client_order_id": oid}, card["stop_long"])
    check("ارسال تکراری → duplicate-submission",
          not r2.get("executed") and r2.get("reason") == "duplicate-submission",
          str(r2.get("reason")))
    check("سفارش تکراری به صرافی نرفت",
          len(c.orders) == 1, f"{len(c.orders)} سفارش")
    # دستی از همان سرویس
    c2 = MC()
    p2 = fresh("x2")
    e2 = TradeEngine(c2, p2, cfg={"market_pref": "USDT", "dry_run": False,
                                  "mode": "spot", "auto_trade": True,
                                  "assets": ["BTCUSDT"], "permissions": [],
                                  "budget_amount": 5000, "max_order_pct": 50,
                                  "max_open_positions": 5,
                                  "equity_override": 5000})
    # v9.5.1 — مهر تازهٔ قیمت (گیت P0-2): بدون مهر، Live-OPEN رد می‌شود
    from test_common_v94 import fresh_price_ts_ms
    rm = XS.submit_manual(e2, "BTCUSDT", "buy", 0.005, "spot", 1,
                          100000.0, fresh_price_ts_ms())
    check("submit_manual → اجرا از همان مسیر", rm.get("ok"),
          str(rm.get("err", ""))[:60])
    check("دستی هم ESM گرفت", list(e2.state["open"].values())[0]["esm"]
          == "ENTRY_SUBMITTED")
    n1 = len(e.store.events(kind="order_submitted"))
    n2 = len(e2.store.events(kind="order_submitted"))
    check("هر دو مسیر ledger ثبت شدند", n1 >= 1 and n2 >= 1,
          f"auto={n1} manual={n2}")

    print("─" * 66)
    print("§P) Store — ledger + بازیابی + redact")
    p3 = fresh("p1")
    st = Store(p3)
    st.record("order_submitted", oid="T1", payload={"side": "buy"})
    st.record("esm_transition", oid="T1", payload={"esm": "ENTRY_SUBMITTED"})
    st.record("esm_transition", oid="T2", payload={"esm": "ENTRY_SUBMITTED"})
    evs = st.events(kind="esm_transition")
    check("ledger رخدادها را برمی‌گرداند", len(evs) == 2)
    # بازیابی کرش: T1 در دفتر نیست، T2 هست
    missing = st.recover({"T2": {}})
    check("recover: ENTRY_SUBMITTED بدون دفتر → پیدا شد",
          len(missing) == 1 and missing[0]["oid"] == "T1",
          str(missing))
    st.set_meta("baseline", {"equity": 5000})
    check("meta ذخیره/خوانده", st.get_meta("baseline") == {"equity": 5000})
    # redact — هیچ رازی نماند
    dirty = {"private_key": "K1", "tg_bot_token": "T", "bale_token": "B",
             "nested": {"token": "x", "name": "s"}}
    clean = redact(dirty)
    flat = json.dumps(clean)
    check("redact: کلیدها *** شدند", clean["private_key"] == "***" and
          clean["tg_bot_token"] == "***")
    check("redact: تودرتو هم پاک شد", clean["nested"]["token"] == "***")
    check("redact: مقدار سالم ماند", clean["nested"]["name"] == "s")
    # atomic write — خرابی تحمل
    atomic_write_json(os.path.join(p3, "s.json"), {"a": 1})
    open(os.path.join(p3, "s.json"), "w").write("{broken")
    v = load_json(os.path.join(p3, "s.json"), None)
    check("load_json خراب → default (بدون کرش)", v is None)
    atomic_write_json(os.path.join(p3, "s.json"), {"a": 2})
    v = load_json(os.path.join(p3, "s.json"), None)
    check("نوشتن اتمیک → خواندن درست", v == {"a": 2})
    st.close()

    print("─" * 66)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
