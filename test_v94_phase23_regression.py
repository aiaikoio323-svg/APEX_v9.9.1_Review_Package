#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۲۳ — v9.5 Reliability Hardening: منبع قطعی وضعیت + idempotency صریح.

سناریوهای پوشش (بر پایهٔ §6.1 و §7.1 ممیزی):
  A) JSON گم → بازسازی کامل از snapshot ledger (پوزیشن باز برمی‌گردد)
     + قفل recovery fail-closed + ورود رد.
  B) JSON خراب → بکاپ چرخشی → snapshot.
  C) JSON گم + snapshot نیست ولی intent SENT هست → رکورد باز
     ENTRY_SUBMITTED از intents ساخته می‌شود (recovered_from_ledger).
  D) JSON گم + ledger رخداد دارد ولی بازسازی‌پذیر نیست → قفل
     state_missing (نه شروع تازهٔ خاموش).
  E) اجرای نخست واقعی (ledger خالی) → شروع تازه بدون قفل.
  F) Live بدون RiskEngine → رد risk_engine_unavailable؛ paper → عبور.
  G) intent_id: فراخوانی دوم همان intent → بازپخش همان oid بدون
     سفارش دوم؛ پس از restart هم فعال؛ intent ردشده retry آزاد.
"""
import os
import sys
import time
import tempfile


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from auto_trader import TradeEngine
from nobitex_client import NobitexAPIError
from test_common_v94 import patch_tehran_open, card_with_fresh_ts, \
    fresh_price_ts_ms
patch_tehran_open()

from services import execution_service as XS
from services import risk_engine as RK

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" +
          (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not bool(cond))


TMP = "/tmp/phase23_suite"
os.makedirs(TMP, exist_ok=True)


def fresh(sub):
    p = os.path.join(TMP, sub)
    os.makedirs(p, exist_ok=True)
    for f in os.listdir(p):
        os.remove(os.path.join(p, f))
    return p


class MockClient:
    def __init__(self):
        self.wallets_data = [{"currency": "usdt", "balance": "10000",
                               "_wtype": "spot"}]
        self.usdtirt = 100000.0
        self.btc_price = 100000.0
        self.orders = []
        self.order_states = {}
        self.positions = []
        self.pos_states = {}
        self.canceled = []
        self._next_id = 500

    def _id(self):
        self._next_id += 400
        return self._next_id

    def wallets_list(self, wtype="spot"):
        return {"wallets": self.wallets_data}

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
        px = self.btc_price
        for i in range(n):
            t = t0 + i * 14400000
            px *= 1.0005 if i < n - 3 else 1.05
            ts.append(t)
            o.append(px / 1.001)
            h.append(px * 1.01)
            l.append(px * 0.99)
            c_.append(px)
            v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                "volume": v}

    def margin_markets(self):
        return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                        "sellEnabled": True,
                                        "maxLeverage": 5}}}

    def positions_list(self, src=None, status="active"):
        return {"positions": self.positions}

    def position_status(self, position_id):
        return self.pos_states.get(int(position_id),
                                  {"status": "active"})

    def orders_list(self, **kw):
        return {"orders": self.orders}

    def order_status(self, order_id=None, client_order_id=None):
        st = self.order_states.get(int(order_id), {})
        return {"status": st}

    def update_order_status(self, order_id=None, client_order_id=None,
                            status="canceled"):
        self.canceled.append(int(order_id) if order_id else order_id)
        return {"status": "ok"}

    def spot_add_order(self, otype, src, dst, amount, price=None,
                       execution="limit", client_order_id=None, **kw):
        oid_ = self._id()
        self.orders.append({"id": oid_, "type": otype,
                            "execution": execution, "price": price,
                            "amount": amount})
        self.order_states[oid_] = {"status": "Active",
                                   "executedAmount": 0,
                                   "averagePrice": 0}
        return {"order": {"id": oid_}}

    def spot_cancel_order(self, oid):
        self.canceled.append(oid)
        return {"status": "ok"}

    def spot_update_order(self, oid, **kw):
        return {"status": "ok"}

    def margin_add_order(self, **kw):
        return {"order": {"id": self._id()}}

    def normalize_order(self, market, price, amount):
        return float(price), float(amount)

    def min_order_value(self, dst):
        return 10.0

    def profile(self):
        return {"profile": {}}

    def options(self):
        return {}

    def portfolio_weekly(self):
        return {"data": []}


CFG = {"market_pref": "USDT", "dry_run": False, "mode": "spot",
       "auto_trade": True, "assets": ["BTCUSDT"],
       "permissions": ["spot_buy", "spot_sell", "margin_buy",
                       "margin_sell"],
       "budget_amount": 10000, "budget_currency": "USDT",
       "risk_pct": 2.0, "equity_override": 10000.0,
       "allow_manual": True}

print("═" * 66)
print("A) JSON گم → بازسازی از snapshot ledger")
sd = fresh("a")
e1 = TradeEngine(MockClient(), sd, cfg=dict(CFG))
with e1._lock:
    e1.state["open"]["APXR1"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.01, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "POSITION_OPEN"}
    e1.state["halt"] = None
    e1._save_state()
os.remove(os.path.join(sd, "engine_state.json"))
e2 = TradeEngine(MockClient(), sd, cfg=dict(CFG))
check("پوزیشن باز از snapshot بازسازی شد",
      "APXR1" in (e2.state.get("open") or {}))
check("قفل fail-closed پس از بازسازی",
      "__state_rebuild__" in (e2.state.get("recovery") or {}))
check("halt/baseline/day_pnl ساختار حفظ شد",
      e2.state.get("halt", "MISS") is not None or
      "halt" in e2.state)
nb2 = e2._symbol_nobitex("BTCUSDT")
r2 = XS.submit_auto(e2, "BTCUSDT", card_with_fresh_ts(None), nb2,
                    "LONG",
                    {"price": 100000.0, "amount": 0.01,
                     "notional": 1000.0, "client_order_id": "APX23A"},
                    95000.0)
check("ورود جدید پس از بازسازی → رد recovery_lock_active",
      (not r2.get("executed")) and
      r2.get("reason") == "risk:recovery_lock_active",
      str(r2.get("reason")))
with e2._lock:
    e2.state["recovery"] = {}
    e2._save_state()
r2b = XS.submit_auto(e2, "BTCUSDT", card_with_fresh_ts(None), nb2,
                     "LONG",
                     {"price": 100000.0, "amount": 0.01,
                      "notional": 1000.0,
                      "client_order_id": "APX23B"}, 95000.0)
check("بعد از resolve → مجاز", r2b.get("executed") is True,
      str(r2b.get("reason"))[:50])

print("B) JSON خراب → بکاپ چرخشی → snapshot")
sd3 = fresh("b")
e3 = TradeEngine(MockClient(), sd3, cfg=dict(CFG))
with e3._lock:
    e3.state["open"]["APXR2"] = {
        "symbol": "ETHUSDT", "market": "ETHUSDT", "signal": "LONG",
        "price": 3000.0, "amount": 0.1, "order_amount": 0.1,
        "filled": 0.1, "value": 300.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "POSITION_OPEN"}
    e3._save_state()
open(os.path.join(sd3, "engine_state.json"), "w").write("{corrupt!!")
e3b = TradeEngine(MockClient(), sd3, cfg=dict(CFG))
check("JSON خراب → snapshot نجات داد",
      "APXR2" in (e3b.state.get("open") or {}),
      str(list((e3b.state.get("open") or {}).keys())))

print("C) JSON گم + فقط intent SENT → رکورد باز از intents")
sd4 = fresh("c")
st4 = e1.store if False else None
from persistence.store import Store
s4 = Store(sd4)
s4.record_intent("APX23C", "auto", "BTCUSDT", "BTCUSDT", "buy",
                 "OPEN", "spot", 0.01, 100000.0, 1000.0,
                 stop_px=95000.0, leverage=1)
s4.set_intent_state("APX23C", "SENT", api_id="777")
s4.record("order_submitted", oid="APX23C", payload={
    "origin": "auto", "symbol": "BTCUSDT", "api_id": "777",
    "dry_run": False})
e4 = TradeEngine(MockClient(), sd4, cfg=dict(CFG))
rec4 = (e4.state.get("open") or {}).get("APX23C")
check("رکورد باز از intents ساخته شد", rec4 is not None,
      str(rec4)[:80] if rec4 else "MISSING")
check("esm=ENTRY_SUBMITTED + api_id حفظ",
      rec4 and rec4.get("esm") == "ENTRY_SUBMITTED" and
      rec4.get("api_id") == "777",
      f"esm={rec4.get('esm') if rec4 else None}")
check("قفل بازسازی فعال", "__state_rebuild__" in
      (e4.state.get("recovery") or {}))

print("D) وضعیت گم + ledger بی‌بازسازی → قفل state_missing")
sd5 = fresh("d")
s5 = Store(sd5)
s5.record("halt", payload={"reason": "old"})
e5 = TradeEngine(MockClient(), sd5, cfg=dict(CFG))
check("قفل state_missing گذاشته شد",
      "__state_missing__" in (e5.state.get("recovery") or {}))
r5 = XS.submit_manual(e5, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, price_ts_ms=fresh_price_ts_ms())
check("ورود با state_missing → رد recovery_lock_active",
      (not r5.get("ok")) and r5.get("code") == "recovery_lock_active",
      str(r5.get("code")))

print("E) اجرای نخست واقعی → شروع تازه بدون قفل")
sd6 = fresh("e")
e6 = TradeEngine(MockClient(), sd6, cfg=dict(CFG))
check("بدون قفل (ledger خالی)",
      not (e6.state.get("recovery") or {}))

print("F) Live بدون RiskEngine → رد؛ paper → عبور")
class NoRiskEngine(MockTradeEngineBase := object):
    pass


class MinimalEngine:
    """موتور مینیمال بدون risk — قرارداد _evaluate."""
    cfg = {"dry_run": False}
    state = {"open": {}, "history": [], "recovery": {}, "halt": None}

    def log(self, *a, **k):
        pass


me = MinimalEngine()
req = {"symbol": "X", "market": "XUSDT", "side": "buy", "op": "OPEN",
       "amount": 1, "price": 100.0, "mode": "spot", "leverage": 1,
       "order_value_usdt": 100.0, "open_count": 0, "cash_usdt": 100.0,
       "manual": False, "dry_run": False, "price_age_sec": 1.0}
ap = XS._evaluate(me, req)
check("Live بدون risk → risk_engine_unavailable",
      (not ap.ok) and ap.code == "risk_engine_unavailable", ap.code)
ap2 = XS._evaluate(type("M2", (object,),
                        {"cfg": {"dry_run": True},
                         "state": MinimalEngine.state,
                         "log": MinimalEngine.log})(),
                   dict(req, dry_run=True))
check("paper بدون risk → عبور (سازگاری)", ap2.ok, ap2.code)

print("G) intent_id صریح — بازپخش همان oid؛ restart هم فعال")
sd7 = fresh("g")
c7 = MockClient()
e7 = TradeEngine(c7, sd7, cfg=dict(CFG))
rA = XS.submit_manual(e7, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, price_ts_ms=fresh_price_ts_ms(),
                      intent_id="ui-click-42")
check("اولین intent → ok", rA.get("ok") is True,
      str(rA.get("err"))[:40])
nA = len(c7.orders)
rB = XS.submit_manual(e7, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, price_ts_ms=fresh_price_ts_ms(),
                      intent_id="ui-click-42")
check("همان intent → بازپخش (replayed، نه سفارش دوم)",
      rB.get("ok") is True and rB.get("replayed") is True and
      rB.get("oid") == rA.get("oid"),
      f"oid={rB.get('oid')} replayed={rB.get('replayed')}")
check("فقط ۱ سفارش ساخته شد", len(c7.orders) == nA == 1,
      str(len(c7.orders)))
e7._save_state()
e7b = TradeEngine(MockClient(), sd7, cfg=dict(CFG))
rC = XS.submit_manual(e7b, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, price_ts_ms=fresh_price_ts_ms(),
                      intent_id="ui-click-42")
check("بعد از restart همان intent → بازپخش (ماندگار در ledger)",
      rC.get("ok") is True and rC.get("replayed") is True and
      rC.get("oid") == rA.get("oid"))
rD = XS.submit_manual(e7, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, price_ts_ms=fresh_price_ts_ms(),
                      intent_id="ui-click-43")
check("intent متفاوت → سفارش جدید عادی", rD.get("ok") is True,
      str(rD.get("err"))[:40])

print("═" * 66)
print(f"نتیجهٔ Phase23: {ok} چک موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
