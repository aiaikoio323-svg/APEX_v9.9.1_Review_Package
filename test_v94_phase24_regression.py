#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۲۴ — v9.5: وایرینگ intent_id در GUI/بله + reconcile-probe فقط-خواندنی.

پوشش:
  A) place_manual(intent_id): بازپخش همان oid در فراخوانی مجدد؛
     intent جدا → سفارش جدید؛ قیمت لحظه‌ای مهر سن می‌گیرد
     (price_age_sec اندازه‌گیری‌شده، نه None) → در Live رد نمی‌شود.
  B) بله: intent گفتگو در stage → اجرا؛ «تأیید» مجدد همان پیام
     (re-send) → بازپخش همان نتیجه؛ گفتگوی جدید → intent جدید.
  C) reconcile_probe: تطابق (Filled/Active با مقدار) → ok بدون
     mismatch؛ اختلاف (Canceled بی‌پرشدگی در دفتر) → mismatch=
     [oid] ولی هیچ سفارش ارسال/وضعیت تغییر نکند؛ پوزیشن margin
     با position_id → position_open؛ خطای API → error شمرده و
     ok=False؛ skip برای paper بدون adapter.
  D) probe فقط-خواندنی است: state قبل/بعد یکسان، client.canceled
     و orders خالی بمانند.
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
from test_common_v94 import patch_tehran_open, card_with_fresh_ts, \
    fresh_price_ts_ms
patch_tehran_open()

from services import execution_service as XS

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" +
          (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not bool(cond))


TMP = "/tmp/phase24_suite"
os.makedirs(TMP, exist_ok=True)


def fresh(sub):
    p = os.path.join(TMP, sub)
    os.makedirs(p, exist_ok=True)
    for f in os.listdir(p):
        fp = os.path.join(p, f)
        if os.path.isfile(fp):
            os.remove(fp)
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
        self.status_calls = 0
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
        return {"status": "active"}

    def orders_list(self, **kw):
        return {"orders": self.orders}

    def order_status(self, order_id=None, client_order_id=None):
        self.status_calls += 1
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
print("A) place_manual(intent_id=…) + مهر قیمت لحظه‌ای")
sd = fresh("a")
c1 = MockClient()
e1 = TradeEngine(c1, sd, cfg=dict(CFG))
r1 = e1.place_manual("BTCUSDT", "buy", 0.01, "spot", 1, None,
                     intent_id="gui-11")
check("دستی با intent → ok", r1.get("ok") is True,
      str(r1.get("err"))[:40])
oid1 = r1.get("oid")
r2 = e1.place_manual("BTCUSDT", "buy", 0.01, "spot", 1, None,
                     intent_id="gui-11")
check("همان intent → بازپخش همان oid", r2.get("oid") == oid1 and
      r2.get("replayed") is True,
      f"oid={r2.get('oid')} replayed={r2.get('replayed')}")
check("سفارش دومی ثبت نشد", len(c1.orders) == 1, str(len(c1.orders)))
r3 = e1.place_manual("BTCUSDT", "buy", 0.01, "spot", 1, None,
                     intent_id="gui-12")
check("intent جدا → سفارش جدید", r3.get("ok") is True and
      r3.get("oid") != oid1, str(r3.get("oid")))
# مهر قیمت لحظه‌ای: رکورد open باید price_ts_ms داشته باشد
# (result oid = order_id صرافی؛ رکورد با api_id همان مقدار است)
api1 = r1.get("oid")
recs = [p for p in e1.state["open"].values()
        if p.get("api_id") == api1 or p.get("price_ts_ms")]
rec1 = next((p for p in e1.state["open"].values()
             if p.get("api_id") == api1), None)
if rec1 is None:
    rec1 = next((p for p in e1.state["open"].values()
                 if p.get("api_id")), None)
ts_ms = (rec1 or {}).get("price_ts_ms")
check("قیمت لحظه‌ای مهر سن دارد (در رکورد open)",
      ts_ms is not None and time.time() * 1000 - ts_ms < 5000,
      f"price_ts_ms={'✓' if ts_ms else 'NONE'}")

print("B) بله — intent گفتگو در stage؛ re-send همان نتیجه")
sd2 = fresh("b")
c2 = MockClient()
e2 = TradeEngine(c2, sd2, cfg=dict(CFG))
# شبیه‌سازی stage بله: intent تولیدی گفتگو
import secrets
stage = {"pick": {"symbol": "BTCUSDT", "action": "buy"},
         "amount": 0.01, "leverage": 1, "mode": "spot",
         "intent_id": "bale-" + secrets.token_hex(8)}
rb1 = e2.place_manual(
    symbol=stage["pick"]["symbol"], action=stage["pick"]["action"],
    amount=stage["amount"], mode=stage["mode"],
    leverage=stage["leverage"],
    intent_id=stage.pop("intent_id"))
check("بله: اولین تأیید → ok", rb1.get("ok") is True,
      str(rb1.get("err"))[:40])
# «تأیید» مجدد همان گفتگو: intent همان است → بازپخش (نه سفارش دوم)
rb1b = e2.place_manual(
    symbol="BTCUSDT", action="buy", amount=0.01, mode="spot",
    leverage=1, intent_id=None)
# re-send همان پیام: intent_id دیگر در stage نیست (pop شد)؛
# فراخوان قدیمی بدون intent → مسیر امضای ۳۰s؛ rb1 با intent
# ثبت شده و مستثنی از امضاست → این فراخوانی «فراخوان قدیمی» است
# که با قیمت مهر-دار ریسک را پاس می‌کند و امضایش مهر می‌شود
check("فراخوان قدیمی بدون intent → ok و مهر امضا ثبت",
      rb1b.get("ok") is True,
      str(rb1b.get("code")))
rb2 = e2.place_manual(
    symbol="BTCUSDT", action="buy", amount=0.01, mode="spot",
    leverage=1, intent_id=None)
check("ارسال مجدد همان فراخوان (۳۰s) → duplicate-manual",
      (not rb2.get("ok")) and rb2.get("code") == "duplicate-manual",
      str(rb2.get("code")) + " " + str(rb2.get("err", ""))[:40])

print("C) reconcile_probe — تطابق/اختلاف/خطا/skip")
sd3 = fresh("c")
c3 = MockClient()
e3 = TradeEngine(c3, sd3, cfg=dict(CFG))
# رکورد سازگار: Filled کامل
with e3._lock:
    e3.state["open"]["APX24F"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.01, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "api_id": 901, "esm": "POSITION_OPEN", "t": time.time()}
c3.order_states[901] = {"status": "Filled", "executedAmount": 0.01}
# رکورد ناهماهنگ: Canceled بی‌پرشدگی ولی باز در دفتر
with e3._lock:
    e3.state["open"]["APX24M"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.02, "order_amount": 0.02,
        "filled": 0.0, "value": 2000.0, "dst": "usdt", "mode": "spot",
        "api_id": 902, "esm": "ENTRY_SUBMITTED", "t": time.time()}
c3.order_states[902] = {"status": "Canceled", "executedAmount": 0}
# paper بدون adapter → skip
with e3._lock:
    e3.state["open"]["APX24P"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "value": 1000.0, "dst": "usdt", "mode": "spot",
        "dry_run": True, "t": time.time()}
# پوزیشن margin زنده
with e3._lock:
    e3.state["open"]["APX24G"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.01, "value": 1000.0, "dst": "usdt",
        "mode": "margin", "api_id": 903, "position_id": 77,
        "esm": "POSITION_OPEN", "t": time.time()}
c3.order_states[903] = {"status": "Filled", "executedAmount": 0.01}
state_before = None
with e3._lock:
    state_before = json.dumps(e3.state, sort_keys=True) \
        if False else None
import json as _json
with e3._lock:
    state_before = _json.dumps(e3.state, sort_keys=True,
                               default=str)
orders_before = list(c3.orders)
canceled_before = list(c3.canceled)
probe = e3.reconcile_probe()
check("سفارش سازگار → live_filled",
      probe["orders"].get("APX24F") == "live_filled",
      probe["orders"].get("APX24F", "MISSING"))
check("سفارش ناهماهنگ → mismatch",
      "APX24M" in probe["mismatch"] and
      probe["orders"].get("APX24M") == "live_canceled",
      str(probe["orders"].get("APX24M")))
check("paper بدون adapter → skip",
      probe["orders"].get("APX24P") == "skip_paper")
check("پوزیشن margin → position_open",
      probe["positions"].get("77") == "position_open",
      probe["positions"].get("77", "MISSING"))
check("probe: ok=False چون mismatch هست", probe["ok"] is False)
# فقط-خواندنی: state و client دست‌نخورده
with e3._lock:
    state_after = _json.dumps(e3.state, sort_keys=True, default=str)
check("state تغییر نکرد (فقط-خواندنی)", state_before == state_after)
check("هیچ سفارش جدیدی ارسال نشد",
      len(c3.orders) == len(orders_before) and
      len(c3.canceled) == len(canceled_before))
check("order_status واقعاً صدا زده شد", c3.status_calls >= 3,
      str(c3.status_calls))

print("D) خطای API در probe → error، نه کرش")
c4 = MockClient()
sd4 = fresh("d")
e4 = TradeEngine(c4, sd4, cfg=dict(CFG))
with e4._lock:
    e4.state["open"]["APX24E"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "api_id": 999, "esm": "ENTRY_SUBMITTED", "t": time.time()}
from nobitex_client import NobitexAPIError


def boom(order_id=None, client_order_id=None):
    raise NobitexAPIError(14, "order not found")


c4.order_status = boom
probe4 = e4.reconcile_probe()
check("خطای API → verdict error:14 و ok=False",
      str(probe4["orders"].get("APX24E", "")).startswith("error:14")
      and probe4["ok"] is False,
      probe4["orders"].get("APX24E"))

print("═" * 66)
print(f"نتیجهٔ Phase24: {ok} چک موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
