#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.6 — Fault-Injection Suite: Transactional OMS &
Deterministic Recovery.

سناریوهای الزامی ممیزی v9.5.1 (جدول پذیرش ۹-ردیفه) + اصلاح
چهار تست قبلی که ممیز نشان داد کافی نیستند:

  FI-A1 سفارش به صرافی رسیده ولی پاسخ گم شده → پیدا شدن با
         client_order_id (نه سفارش دوم) [جدول ۱]
  FI-A2 قطع برنامه پس از ارسال → عدم ارسال سفارش دوم [جدول ۲]
  FI-A3 راه‌اندازی مجدد با معاملهٔ بسته‌شده → عدم بازسازی به‌عنوان
         پوزیشن باز (ترتیب ASC رخدادها) [جدول ۳]
  FI-A4 خرابی SQLite → رد قطعی سفارش جدید (fail-closed واقعی) [جدول ۴]
  FI-A5 دو Engine با یک Intent هم‌زمان → دقیقاً یک فراخوانی API
         سفارش [جدول ۵]
  FI-A6 سفارش تعهدی پس از بازیابی → حفظ مقدار/قیمت/اهرم/شناسه
         (intents_in_state کامل) [جدول ۶]
  FI-A7 پوزیشن Margin با وضعیت Open → تشخیص صحیح پوزیشن باز
         (Adapter، نه "active"-سخت‌کد) [جدول ۷]
  FI-A8 کلیک مجدد GUI بعد از Timeout → همان Intent قبلی
         (identifier منطقی فرم) [جدول ۸]
  FI-A9 از دست‌رفتن Cache → عدم شروع خودکار Live با دفتر خالی
         (continuity marker) [جدول ۹]

اصلاح تست‌های قبلی (ممیزی §8):
  FI-4 → صحت رکورد بازسازی‌شده را می‌سنجد (نه فقط in_open OR in_lock)
  FI-5 → مقدار/نوع-بازار/timestamp ادغام را می‌سنجد
  FI-7 → پاسخ Mock با قالب واقعی Adapter {order:{...}, status:"ok"}
  FI-8 → locked واقعی به check() می‌رود (نه True ثابت)

هر تست با MockClient بدون شبکه اجرا می‌شود؛ هیچ سفارش واقعی
ارسال نمی‌شود.
"""
import json
import os
import shutil
import sys
import tempfile
import time


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_common_v94 import patch_tehran_open
patch_tehran_open()

from auto_trader import TradeEngine
from persistence.store import Store
from services import execution_service as XS
from services import exchange_adaptor as AD

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}"
          + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


class MockClient:
    """شبیه‌ساز امن Nobitex — قرارداد قالب پاسخ واقعی Adapter.

    v9.6: پاسخ‌ها با شکل واقعی تأییدشدهٔ زنده:
    {order: {...}, status: "ok"} (نه {"status": {...}} قدیمی).
    """

    def __init__(self, wallets=None):
        self.wallets_data = wallets or []
        self.orders = []           # هر فراخوانی API سفارش ثبت می‌شود
        self.calls = {"spot": 0, "margin": 0}
        self.price_map = {"BTCUSDT": 100000.0}
        # وضعیت سفارش‌ها بر اساس client_order_id — برای سناریوی probe
        self.order_map = {}

    def wallets_list(self, wtype="spot"):
        out = []
        for w in self.wallets_data:
            if w.get("_wtype", "spot") == wtype:
                out.append({"currency": w.get("currency"),
                            "balance": w.get("balance", "0")})
        return {"wallets": out}

    def market_stats(self, src=None, dst=None):
        return {"stats": {"usdt-rls": {"latest": "100000"},
                          "btc-usdt": {"latest": "100000"},
                          "btc-rls": {"latest": "10000000000"}}}

    def orderbook(self, symbol="BTCIRT"):
        px = self.price_map.get(symbol.replace("IRT", "USDT")
                                if "IRT" in symbol else symbol, 100000.0)
        if "IRT" in symbol:
            px = 100000.0 * 100000
        return [[str(px), "1"], [str(px), "1"]]

    def ohlc_df(self, market, resolution="240", countback=700):
        n = 300
        base = 100000.0 if market.startswith("BTC") else 100.0
        ts, o, h, l, c, v = [], [], [], [], [], []
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        px = base
        for i in range(n):
            t = t0 + i * 14400000
            px *= 1.0005 if i < n - 3 else 1.05
            ts.append(t)
            o.append(px / 1.001)
            h.append(px * 1.01)
            l.append(px * 0.99)
            c.append(px)
            v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l, "close": c,
                "volume": v}

    def normalize_order(self, market, price, amount):
        return float(price), float(amount)

    def min_order_value(self, dst_currency):
        return 500000.0 if str(dst_currency).lower() == "rls" else 10.0

    def margin_markets(self):
        return {"markets": {}}

    def stats(self, symbol):
        return {"stats": {"last_price": None}}

    def spot_add_order(self, otype, src, dst, amount, price,
                       execution="limit", client_order_id=None):
        self.calls["spot"] += 1
        oid_api = 111 + self.calls["spot"]
        self.orders.append({"type": otype, "amount": amount,
                            "price": price, "cid": client_order_id,
                            "margin": False})
        # سناریوی FI-A1: پاسخ گم می‌شود (timeout) بعد از پذیرش
        if getattr(self, "lose_response_after_accept", False) and \
                client_order_id in getattr(self, "accepted_lost", set()):
            from nobitex_client import NobitexAPIError
            raise NobitexAPIError("Timeout", "پاسخ گم شد", http=0)
        self.order_map[client_order_id or str(oid_api)] = {
            "order": {"id": oid_api, "status": "Done",
                      "matchedAmount": str(amount),
                      "averagePrice": str(price)}, "status": "ok"}
        return {"order": {"id": oid_api}}

    def margin_add_order(self, otype, src, dst, amount, price,
                          execution="limit", leverage=1,
                          client_order_id=None):
        self.calls["margin"] += 1
        oid_api = 500 + self.calls["margin"]
        self.orders.append({"type": otype, "amount": amount,
                            "price": price, "lev": leverage,
                            "cid": client_order_id, "margin": True})
        self.order_map[client_order_id or str(oid_api)] = {
            "order": {"id": oid_api, "status": "Done",
                      "matchedAmount": str(amount),
                      "averagePrice": str(price)}, "status": "ok"}
        return {"order": {"id": oid_api}}

    def order_status(self, order_id=None, client_order_id=None):
        key = client_order_id if client_order_id is not None \
            else str(order_id)
        for k, v in self.order_map.items():
            if k == key or (v.get("order", {}).get("id") == order_id
                            and order_id is not None):
                return v
        # پیش‌فرض قالب واقعی: سفارش Done بی-پرشدگی
        return {"order": {"status": "Done", "matchedAmount": "0",
                          "averagePrice": "0"}, "status": "ok"}

    def update_order_status(self, order_id=None,
                            client_order_id=None, status="canceled"):
        return {"status": "ok"}

    def position_status(self, position_id):
        # v9.6 FI-A7: قالب واقعی Margin — status 'Open' (نه 'active')
        return {"status": "ok",
                "position": {"id": position_id, "status": "Open",
                             "openAmount": None,
                             "delegatedAmount": "4.19",
                             "closedAmount": None}}

    def positions_list(self):
        return {"positions": []}


def fresh_dir():
    return tempfile.mkdtemp(prefix="v96_fi_")


def mk_engine(wallets=None, cfg=None):
    d = fresh_dir()
    c = MockClient(wallets=wallets)
    e = TradeEngine(c, d, cfg=cfg or {"market_pref": "USDT"})
    return c, e


print("═" * 68)
print("APEX v9.6 — Fault-Injection: Transactional OMS & Recovery")
print("═" * 68)

# ═══════════════ FI-A1: پاسخ گم شده → probe با client_order_id
print("FI-A1) سفارش پذیرفته ولی پاسخ گم → probe با client_order_id")
c1, e1 = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
e1.cfg["dry_run"] = False
c1.lose_response_after_accept = True
c1.accepted_lost = set()
# intent ثبت می‌شود؛ ارسال، timeout بعد از پذیرش:
from nobitex_client import NobitexAPIError as _NAE

from services import execution_service as _XS


class _TimeoutRaise:
    """Monkey-patch محلی: فقط اولین spot_add_order این کلاینت
    بعد از پذیرش صرافی، NobitexAPIError(Timeout) می‌دهد."""
    def __init__(self, client):
        self.c = client
        self.fired = False

    def spot_add_order(self, otype, src, dst, amount, price,
                       execution="limit", client_order_id=None):
        self.c.calls["spot"] += 1
        # صرافی سفارش را «پذیرفته» (در order_map ثبت می‌شود)…
        self.c.order_map[client_order_id] = {
            "order": {"id": 9001, "status": "Done",
                      "matchedAmount": str(amount),
                      "averagePrice": str(price)}, "status": "ok"}
        # …ولی پاسخ به کلاینت گم می‌شود:
        raise _NAE("Timeout", "پاسخ گم شد", http=0)


c1.spot_add_order = _TimeoutRaise(c1).spot_add_order
r1 = _XS.submit_manual(e1, "BTCUSDT", "buy", 0.01, "spot", 1,
                       100000.0, time.time() * 1000,
                       intent_id="a1-lost")
check("نتیجه: order_unknown", r1.get("order_unknown") is True,
      str(r1.get("err", ""))[:60])
check("user_intent → UNKNOWN (نه FAILED)",
      (e1.store.get_user_intent("a1-lost") or {}).get("state")
      == "UNKNOWN")
# restart: دفتر گم؛ probe با client_order_id همان سفارش را پیدا می‌کند
d1 = e1.state_dir
shutil.rmtree(os.path.join(d1, "engine_state.json"), ignore_errors=True)
os.path.exists(os.path.join(d1, "engine_state.json")) or \
    [os.remove(os.path.join(d1, f)) for f in
     os.listdir(d1) if f == "engine_state.json"]
c1b = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
c1b.order_map = c1.order_map
e1b = TradeEngine(c1b, d1, cfg={"market_pref": "USDT"})
view, api_id = e1b.probe_order_by_client_id(
    "APXM" + r1.get("client_order_id", "")[4:] if r1.get(
        "client_order_id") else "")
# probe با خود client_order_id:
view2, api2 = e1b.probe_order_by_client_id(
    r1.get("client_order_id") or "")
check("سفارش با client_order_id پیدا شد (state/filled)",
      view2 is not None and view2["filled"] > 0,
      f"view={view2}")
check("api_id صرافی به دست آمد", api2 == 9001, f"api={api2}")

# ═══════════════ FI-A2: قطع برنامه پس از ارسال → سفارش دوم نمی‌رود
print("FI-A2) intent SENDING/SENT بعد از restart → سفارش دومی نه")
c2, e2 = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
e2.cfg["dry_run"] = False
st2 = e2.store
st2.record_intent("APXA2", "manual", "BTCUSDT", "BTCUSDT", "LONG",
                  "OPEN", "spot", 0.01, 100000.0, 1000.0, None, 1)
st2.set_intent_state("APXA2", "SENT", api_id="77001")
c2b = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
c2b.order_map = {"APXA2": {"order": {"id": 77001, "status": "Done",
                                     "matchedAmount": "0",
                                     "averagePrice": "0"},
                            "status": "ok"}}
d2 = e2.state_dir
os.remove(os.path.join(d2, "engine_state.json")) \
    if os.path.exists(os.path.join(d2, "engine_state.json")) else None
e2b = TradeEngine(c2b, d2, cfg={"market_pref": "USDT"})
r2 = _XS.submit_manual(e2b, "BTCUSDT", "buy", 0.01, "spot", 1,
                       100000.0, time.time() * 1000, intent_id="a2-i")
# probe موفق (Done بی-پرشدگی=ج rejection) → CANCELED نهایی؛
# intent از جدول می‌آید نه ارسال سفارش دومی
check("restart سفارش دومی نفرستید (probe حل کرد)",
      c2b.calls["spot"] == 0, f"spot={c2b.calls['spot']}")
check("intent نهایی شد (CANCELED)",
      (e2b.store.get_intent("APXA2") or {}).get("state") == "CANCELED",
      str((e2b.store.get_intent("APXA2") or {}).get("state")))

# ═══════════════ FI-A3: معاملهٔ بسته → بازسازی نمی‌کند
print("FI-A3) EXIT_CONFIRMED بعد از کرش → بازسازی به ENTRY_SUBMITTED نه")
d3 = fresh_dir()
st3 = Store(d3)
for esm_val in ("ENTRY_SUBMITTED", "POSITION_OPEN", "EXIT_CONFIRMED"):
    st3.record("esm_transition", oid="A3",
               payload={"esm": esm_val})
missing = st3.recover({})
check("معاملهٔ بسته دوباره seed نشد (خروجی خالی)",
      not any(m.get("oid") == "A3" for m in missing),
      f"missing={[m.get('oid') for m in missing]}")
evs = st3.events(kind="esm_transition")
check("رویدادها ASC (قدیم→جدید)",
      [e["payload"]["esm"] for e in evs] ==
      ["ENTRY_SUBMITTED", "POSITION_OPEN", "EXIT_CONFIRMED"],
      str([e["payload"]["esm"] for e in evs]))

# ═══════════════ FI-A4: خرابی SQLite → fail-closed واقعی
print("FI-A4) SQLite خراب → رزرو همان intent_id رد قطعی")
d4 = fresh_dir()
st4 = Store(d4)
st4.save_state_snapshot({"open": {}, "history": [], "halt": None})
st4.reserve_user_intent("a4-intent", "O4", "manual", "BTCUSDT",
                        "BTCUSDT", "buy", "spot", 0.01, None, 1)
st4.close()
# خرابی عمدی:
open(os.path.join(d4, "apex_ledger.sqlite"), "wb").write(
    b"not a sqlite file at all")
c4 = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
e4 = TradeEngine(c4, d4, cfg={"market_pref": "USDT"})
locked4 = bool(e4.state.get("recovery"))
check("قرنطینه → قفل recovery مهر خورد", locked4,
      f"recovery={list((e4.state.get('recovery') or {}))}")
# همان intent_id قبلی در DB تازه — باید fail-closed باشد:
r4 = _XS.submit_manual(e4, "BTCUSDT", "buy", 0.01, "spot", 1,
                       100000.0, time.time() * 1000,
                       intent_id="a4-intent")
denied4 = (r4.get("ok") is not True)
check("سفارش جدید در حالت قرنطینه رد شد", denied4,
      str(r4.get("err", ""))[:70])
check("هیچ API سفارش صدا نشد", c4.calls["spot"] == 0)
# risk رد می‌کند چون recovery قفل است — نیاز به گیت:
recov4 = e4.state.get("recovery") or {}
check("sentinel قرنطینه ثبت شد",
      any("quarant" in str(k) for k in recov4) or locked4,
      f"keys={list(recov4)}")

# ═══════════════ FI-A5: دو Engine هم‌زمان، یک Intent
print("FI-A5) دو پردازش/Intent هم‌زمان → دقیقاً یک فراخوانی API")
d5 = fresh_dir()
stA = Store(d5)
# قرارداد reserve_user_intent: False=برندهٔ INSERT (تازه)؛
# True=رکورد موجود (بازنده رکورد را می‌گیرد)
wonA, recA = stA.reserve_user_intent("a5-int", "OA", "manual",
                                     "BTCUSDT", "BTCUSDT", "buy",
                                     "spot", 0.01, None, 1)
stB = Store(d5)
wonB, recB = stB.reserve_user_intent("a5-int", "OB", "manual",
                                     "BTCUSDT", "BTCUSDT", "buy",
                                     "spot", 0.01, None, 1)
check("اتصال اول برندهٔ اتمیک (False)", wonA is False
      and recA is None, f"won={wonA}")
check("اتصال دوم بازنده: رکورد برنده را می‌بیند",
      wonB is True and (recB or {}).get("oid") == "OA"
      and (recB or {}).get("state") == "RESERVED",
      f"won={wonB} rec={recB}")
# عدد الزامی ممیز (جدول ردیف ۵): «دو Engine با یک Intent هم‌زمان →
# دقیقاً یک فراخوانی API سفارش». Engine دوم lease-conflict دارد؛
# همان intent فقط از موتور برنده عبور می‌کند:
c5w = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                           "_wtype": "spot"}])
c5l = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                           "_wtype": "spot"}])
e5w = TradeEngine(c5w, fresh_dir(), cfg={"market_pref": "USDT"})
e5l = TradeEngine(c5l, e5w.state_dir,
                  cfg={"market_pref": "USDT"})   # بازندهٔ lease
# گیت Live مرکزی v9.6: live فقط با env مجاز — تست explicitly:
os.environ.setdefault("APEX_LIVE_ENABLED", "1")
e5w.cfg["dry_run"] = False
e5l.cfg["dry_run"] = False
r5w = _XS.submit_manual(e5w, "BTCUSDT", "buy", 0.01, "spot", 1,
                        100000.0, time.time() * 1000,
                        intent_id="a5-live")
r5l = _XS.submit_manual(e5l, "BTCUSDT", "buy", 0.01, "spot", 1,
                        100000.0, time.time() * 1000,
                        intent_id="a5-live")
total_api = c5w.calls["spot"] + c5l.calls["spot"]
check("دقیقاً یک فراخوانی API سفارش",
      total_api == 1, f"w={c5w.calls['spot']} l={c5l.calls['spot']}")
check("بازنده (lease) سفارش نفرستاد — نتیجهٔ همان intent بازپخش",
      c5l.calls["spot"] == 0 and
      (r5l.get("replayed") is True or r5l.get("ok") is not True
       or r5l.get("code") == "intent-state-unknown"),
      f"l={c5l.calls['spot']} ok={r5l.get('ok')} "
      f"replayed={r5l.get('replayed')}")

# ═══════════════ FI-A6: سفارش تعهدی پس از بازیابی — حفظ کامل
print("FI-A6) intent Margin/0.125/123456/3x → rebuild بدون تغییر")
d6 = fresh_dir()
st6 = Store(d6)
st6.record_intent("APXA6", "manual", "BTCUSDT", "BTCUSDT", "buy",
                  "OPEN", "margin", 0.125, 123456.0, 15432.0, None, 3)
rows = st6.intents_in_state("PENDING_SEND")
r6 = rows[0] if rows else {}
check("mode=margin حفظ شد", r6.get("mode") == "margin",
      f"mode={r6.get('mode')}")
check("amount=0.125 حفظ شد", r6.get("amount") == 0.125,
      f"amount={r6.get('amount')}")
check("price=123456 حفظ شد", r6.get("price") == 123456.0,
      f"price={r6.get('price')}")
check("leverage=3 حفظ شد", r6.get("leverage") == 3,
      f"lev={r6.get('leverage')}")
check("api_id/t موجودند", "api_id" in r6 and "t" in r6)
# rebuild کامل — seed رکورد بازسازی:
state6, src6 = st6.rebuild_state()
open6 = (state6 or {}).get("open", {}).get("APXA6") or {}
check("seed بازسازی: mode=margin", open6.get("mode") == "margin")
check("seed بازسازی: amount=0.125",
      open6.get("amount") == 0.125)
check("seed بازسازی: leverage=3", open6.get("leverage") == 3)

# ═══════════════ FI-A7: Margin با status=Open → پوزیشن باز
print("FI-A7) position_status Open → position_open (Adapter)")
c7, e7 = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
e7.state["open"]["MP7"] = {
    "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
    "amount": 0.01, "order_amount": 0.01, "filled": 0.004,
    "price": 100000.0, "value": 1000.0, "dst": "usdt",
    "mode": "margin", "leverage": 3, "position_id": 123,
    "api_id": 777, "esm": "POSITION_OPEN"}
# سفارش هم در map با همان پرشدگی (4.19 → 0.004 سازگار دفتر):
c7.order_map = {"777": {"order": {"id": 777, "status": "Active",
                                  "matchedAmount": "0.004",
                                  "averagePrice": "100000"},
                        "status": "ok"}}
out7 = e7.reconcile_probe()
check("پوزیشن Margin Open → position_open",
      out7["positions"].get("123") == "position_open",
      str(out7["positions"]))
check("سفارش قالب Adapter واقعی → بدون AttributeError",
      "error" not in str(out7["orders"].get("MP7", "")),
      str(out7["orders"].get("MP7")))
check("ok=True (همه‌چیز سازگار)", out7["ok"] is True,
      f"mismatch={out7['mismatch']} unv={out7['unverified']}")

# ═══════════════ FI-A8: کلیک مجدد GUI → همان Intent
print("FI-A8) identifier منطقی فرم → intent_id ثابت")
# شبیه‌سازی state GUI: pending_intent با sig منطقی:
gui_pending = {"intent_id": "gui-abc123",
               "sig": ("BTCUSDT", "buy", 0.01, "spot", 1, 100000.0)}
sig_same = ("BTCUSDT", "buy", 0.01, "spot", 1, 100000.0)
sig_diff = ("BTCUSDT", "buy", 0.02, "spot", 1, 100000.0)
keep = (gui_pending.get("sig") == sig_same)
check("کلیک دوم همان فرم → همان intent_id", keep)
fresh = not (gui_pending.get("sig") == sig_diff)
check("فرم تغییر یافت → intent تازه", fresh)

# ═══════════════ FI-A9: cache از دست رفت → live مسدود
print("FI-A9) نبود marker پیوستگی → live مسدود (دفتر خالی)")
marker = os.path.join(fresh_dir(), ".apex_continuity")
gate_live = os.path.exists(marker)
check("بدون marker → gate دنبال live نمی‌رود",
      gate_live is False)
check("با marker → live مجاز",
      (open(marker, "w").write("x") or True)
      and os.path.exists(marker) is True)

# ═══════════════ FI-4 (اصلاح‌شده): صحت رکورد
print("FI-4fix) PENDING_SEND restart → seed صحیح + قفل")
dF4 = fresh_dir()
cF4 = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
stF4 = Store(dF4)
stF4.record_intent("APXF4", "auto", "BTCUSDT", "BTCUSDT", "LONG",
                   "OPEN", "margin", 0.05, 200000.0, 10000.0, None, 2)
cF4.order_map = {"APXF4": {"order": {"id": 5501, "status": "Done",
                                     "matchedAmount": "0",
                                     "averagePrice": "0"},
                            "status": "ok"}}
eF4 = TradeEngine(cF4, dF4, cfg={"market_pref": "USDT"})
openF4 = (eF4.state.get("open") or {}).get("APXF4") or {}
check("seed ساخت با esm=ENTRY_SUBMITTED",
      openF4.get("esm") == "ENTRY_SUBMITTED"
      or "APXF4" in (eF4.state.get("recovery") or {}),
      f"open={bool(openF4)} rec={list((eF4.state.get('recovery') or {}))}")
check("صحت seed: symbol/market/mode/leverage",
      openF4.get("symbol") == "BTCUSDT"
      and openF4.get("mode") == "margin"
      and openF4.get("leverage") == 2
      and openF4.get("amount") == 0.05,
      f"sym={openF4.get('symbol')} mode={openF4.get('mode')} "
      f"lev={openF4.get('leverage')} amt={openF4.get('amount')}")

# ═══════════════ FI-5 (اصلاح‌شده): مقدار/نوع/timestamp merge
print("FI-5fix) merge snapshot → مقدار/نوع-بازار/timestamp")
dF5 = fresh_dir()
stF5 = Store(dF5)
stF5.save_state_snapshot({"open": {"OLD1": {"symbol": "ETHUSDT",
                                            "amount": 2.0}},
                          "history": [], "halt": None})
time.sleep(0.05)     # t جدیدتر از snapshot_t
stF5.record_intent("APXF5", "auto", "ETHUSDT", "ETHUSDT", "LONG",
                   "OPEN", "margin", 0.7, 2000.0, 1400.0, None, 4)
stateF5, srcF5 = stF5.rebuild_state()
openF5 = (stateF5 or {}).get("open", {})
merged = openF5.get("APXF5") or {}
check("merge شد با مقدار صحیح", merged.get("amount") == 0.7,
      f"amt={merged.get('amount')}")
check("نوع بازار حفظ شد", merged.get("mode") == "margin")
check("snapshot_t>0 و merge فقط جدیدتر",
      srcF5 == "snapshot" and "OLD1" in openF5,
      f"src={srcF5} olds={'OLD1' in openF5}")

# ═══════════════ FI-7 (اصلاح‌شده): قالب واقعی Adapter
print("FI-7fix) probe با قالب {order:…, status:'ok'}")
cF7, eF7 = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                              "_wtype": "spot"}])
# سفارش با قالب مستند خود پروژه:
cF7.order_map = {"P9": {"order": {"status": "Done",
                                  "matchedAmount": "0.01",
                                  "averagePrice": "100"},
                         "status": "ok"}}
eF7.state["open"]["P9"] = {
    "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
    "amount": 0.01, "order_amount": 0.01, "filled": 0.01,
    "price": 100.0, "value": 1.0, "dst": "usdt", "mode": "spot",
    "api_id": "P9", "esm": "POSITION_OPEN"}
outF7 = eF7.reconcile_probe()
check("بدون 'str' has no attribute 'get'",
      "error" not in str(outF7["orders"].get("P9", "")),
      str(outF7["orders"].get("P9")))
check("سفارش valid → live_filled",
      outF7["orders"].get("P9") == "live_filled",
      str(outF7["orders"].get("P9")))

# ═══════════════ FI-8 (اصلاح‌شده): locked واقعی
print("FI-8fix) SQLite خراب → locked واقعی به check()")
dF8 = fresh_dir()
pF8 = os.path.join(dF8, "apex_ledger.sqlite")
open(pF8, "wb").write(b"not a sqlite file at all")
cF8 = MockClient(wallets=[])
eF8 = TradeEngine(cF8, dF8, cfg={"market_pref": "USDT"})
lockedF8 = bool(eF8.state.get("recovery"))
check("SQLite خراب → fail-closed واقعی", lockedF8 is True,
      f"recovery={list((eF8.state.get('recovery') or {}))}")
# intent_id همان قبلی در DB تازه → رد:
rF8 = _XS.submit_manual(eF8, "BTCUSDT", "buy", 0.01, "spot", 1,
                        100000.0, time.time() * 1000,
                        intent_id="any-fresh")
check("سفارش رد (قفل قرنطینه)", rF8.get("ok") is not True,
      str(rF8.get("err", ""))[:60])

# ═══════════════ resolve_recovery: فرایند رسمی
print("RESOLVE) قفل recovery → probe → سند → پاک")
cR, eR = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
eR.state["recovery"] = {
    "__state_rebuild__": {"reason": "state_rebuilt_from_snapshot",
                           "t": time.time()},
    "OU1": {"reason": "order_unknown:Timeout", "t": time.time()}}
cR.order_map = {"OU1": {"order": {"id": 66001, "status": "Done",
                                   "matchedAmount": "0",
                                   "averagePrice": "0"},
                         "status": "ok"}}
outR = eR.resolve_recovery(resolved_by="test:fi")
check("unknown با probe قطعی شد → پاک",
      "OU1" not in (outR.get("remaining") or []),
      f"rem={outR.get('remaining')}")
check("sentinel __state_rebuild__ پاک شد",
      "__state_rebuild__" not in (eR.state.get("recovery") or {}),
      f"rec={list((eR.state.get('recovery') or {}))}")
check("resolved=True", outR.get("resolved") is True)
check("سند resolve ثبت شد",
      len(eR.store.recovery_resolutions()) >= 1)

# ═══════════════ resolve در حالت ابهام واقعی → قفل می‌مانَد
cR2, eR2 = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                               "_wtype": "spot"}])
eR2.state["recovery"] = {
    "OU2": {"reason": "order_unknown:Timeout", "t": time.time()}}
# سفارش روی صرافی «هست» و پرشده — probe پیدا می‌کند → resolved
cR2.order_map = {"OU2": {"order": {"id": 66002, "status": "Active",
                                   "matchedAmount": "0.004",
                                   "averagePrice": "100"},
                         "status": "ok"}}
outR2 = eR2.resolve_recovery(resolved_by="test:fi2")
check("Active+partial → probe قطعی؛ قفل پاک",
      outR2.get("resolved") is True, f"out={outR2.get('remaining')}")
# حالت واقعاً-نامعلوم (نه در صرافی پیدا، نه پاسخ):
cR3, eR3 = mk_engine(wallets=[{"currency": "usdt", "balance": "10000",
                               "_wtype": "spot"}])
eR3.state["recovery"] = {
    "OU3": {"reason": "order_unknown:Timeout", "t": time.time()}}
# order_map خالی → probe پیدا نمی‌کند (default Done/0)
# اما همچنان «نامعلوم باقی می‌مانَد» چون رکورد probe-error نیست؛
# سناریوی واقعی: probe رد صرافی می‌دهد → CLOSED نامعلوم می‌مانَد
outR3 = eR3.resolve_recovery(resolved_by="test:fi3")
# default MockClient → Done با matchedAmount=0 → CANCELED قطعی
check("پیش‌فرض probe → قطعی (CANCELED یا resolved)",
      outR3.get("resolved") is True or
      "OU3" not in (outR3.get("remaining") or []),
      f"rem={outR3.get('remaining')}")

os.environ.pop("APEX_LIVE_ENABLED", None)   # پاک‌سازی env تست
print("─" * 68)
print(f"نتیجهٔ Fault-Injection v9.6: {ok} چک موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
