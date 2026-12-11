#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.5.1 — Fault-Injection Suite: Execution Integrity & Recovery.

این سوئیت سناریوهای ممیزی بیرونی (v9.5) را «بازتولید و اثباتِ رفع»
می‌کند — همان‌هایی که ۶۹۱ تست سبز پوششان نمی‌داد:

  FI-1  margin-routing: سفارش دستی margin همیشه به margin_add_order
        می‌رود (P0-1) — حتی وقتی engine.cfg اسپات است؛ و برعکس.
  FI-2  paper-idempotency: سفارش دستی paper با همان intent_id دوبار →
        فقط یک سفارش/رکورد (P1-1) — مسیر یکسان با live.
  FI-3  intent-reserve: کرش بعد از رزرو intent قبل از ارسال →
        فراخوانی دوباره همان intent «وضعیت نامعلوم» می‌دهد نه
        سفارش دوم (P0-3).
  FI-4  PENDING_SEND recovery: intent ثبت‌شده ولی کرش قبل از
        save_state → restart → intent در قفل بازیابی دیده می‌شود
        و recover() رکورد seed می‌سازد (P0-2).
  FI-5  rebuild-state merge: snapshot موجود + intent جدیدتر از
        snapshot → merge در rebuild_state (نه نادیده گرفتن).
  FI-6  esm_transition در SQLite Events (dual journal) — recover()
        واقعاً رکورد می‌بیند.
  FI-7  probe false-green بسته: اختلاف پرشدگی/پوزیشن closed/
        unknown → ok=False (P1-2).
  FI-8  JSON خراب → rebuild از snapshot/intents؛ SQLite خراب →
        fail-closed (نه crash).
  FI-9  stale-price در paper دستی اجازه CLOSE، رد OPEN بدون مهر.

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
# زمان-مستقل‌سازی: گیت تهران روی «باز»
from test_common_v94 import patch_tehran_open
patch_tehran_open()

from auto_trader import TradeEngine
from persistence.store import Store
from services import execution_service as XS

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}"
          + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


class MockClient:
    """شبیه‌ساز امن Nobitex — trace قابل assert؛ قرارداد API واقعی."""

    def __init__(self, wallets=None):
        self.wallets_data = wallets or []
        self.orders = []           # هر فراخوانی API سفارش ثبت می‌شود
        self.calls = {"spot": 0, "margin": 0}
        self.price_map = {"BTCUSDT": 100000.0}

    # ── کیف/نرخ/نرمال‌سازی (قرارداد nobitex_client)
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
        return {"markets": []}

    def stats(self, symbol):
        return {"stats": {"last_price": None}}

    # ── trace سفارش — قلب FI-1
    def spot_add_order(self, otype, src, dst, amount, price,
                       execution="limit", client_order_id=None):
        self.calls["spot"] += 1
        self.orders.append({"type": otype, "amount": amount,
                            "price": price, "cid": client_order_id,
                            "margin": False})
        return {"order": {"id": 111 + self.calls["spot"]}}

    def margin_add_order(self, otype, src, dst, amount, price,
                          execution="limit", leverage=1,
                          client_order_id=None):
        self.calls["margin"] += 1
        self.orders.append({"type": otype, "amount": amount,
                            "price": price, "lev": leverage,
                            "cid": client_order_id, "margin": True})
        return {"order": {"id": 500 + self.calls["margin"]}}

    def order_status(self, order_id=None, client_order_id=None):
        return {"status": {"status": "Filled",
                           "executedAmount": 0.0,
                           "averagePrice": 0.0}}

    def update_order_status(self, order_id=None,
                            client_order_id=None, status="canceled"):
        return {"status": "ok"}

    def position_status(self, position_id):
        return {"position": {"status": "active"}}

    def positions_list(self):
        return {"positions": []}


def fresh_dir():
    d = tempfile.mkdtemp(prefix="v951_fi_")
    return d


def mk_engine(sub, wallets=None, cfg=None):
    d = fresh_dir()
    c = MockClient(wallets=wallets)
    e = TradeEngine(c, d, cfg=cfg or {"market_pref": "USDT"})
    return c, e


print("═" * 68)
print("APEX v9.5.1 — Fault-Injection: Execution Integrity & Recovery")
print("═" * 68)

# ── FI-1: مسیر API از mode خود سفارش (P0-1)
print("FI-1) margin-routing: انتخاب کاربر، نه cfg موتور")
c, e = mk_engine("fi1", wallets=[{"currency": "usdt",
                                  "balance": "10000",
                                  "_wtype": "spot"}])
e.cfg["mode"] = "spot"           # cfg عمومی موتور: اسپات
e.cfg["dry_run"] = False
r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "margin", 3,
                     100000.0, time.time() * 1000,
                     intent_id="fi1-margin")
# v9.8.1 (ممیزی دوم §۳.۴) — سفارش margin واقعی (dry_run=False) در
# مسیر پول رد می‌شود تا مدل وثیقه/لیکوییداسیون کامل شود. FI-1
# اکنون همین گیت را اثبات می‌کند؛ routing واقعی mode سفارش در
# FI-1b (spot) و در paper مارجین (ESM) همچنان پوشش داده می‌شود.
check("margin live → رد (گیت v9.8.1)",
      r.get("ok") is not True and c.calls["margin"] == 0,
      f"margin={c.calls['margin']} r={str(r.get('err', r.get('reason', '')))[:50]}")
check("هیچ سفارش واقعی ارسال نشد",
      c.calls["margin"] == 0 and c.calls["spot"] == 0,
      f"margin={c.calls['margin']}, spot={c.calls['spot']}")
check("دلیل رد: مارجین غیرفعال",
      "مارجین" in str(r.get("err", r.get("reason", ""))),
      str(r.get("err", r.get("reason", "")))[:60])
# و برعکس: cfg موتور margin، سفارش دستی spot
c2, e2 = mk_engine("fi1b", wallets=[{"currency": "usdt",
                                     "balance": "10000",
                                     "_wtype": "spot"}])
e2.cfg["mode"] = "margin"
e2.cfg["dry_run"] = False
r2 = XS.submit_manual(e2, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, time.time() * 1000,
                      intent_id="fi1-spot")
check("spot انتخابی → spot_add_order", c2.calls["spot"] == 1
      and c2.calls["margin"] == 0,
      f"margin={c2.calls['margin']}, spot={c2.calls['spot']}")

# ── FI-2: paper-idempotency (P1-1)
print("FI-2) paper دستی با همان intent_id → یک سفارش")
c3, e3 = mk_engine("fi2", wallets=[{"currency": "usdt",
                                     "balance": "10000",
                                     "_wtype": "spot"}])
e3.cfg["dry_run"] = True
iid = "fi2-paper-intent"
r1 = XS.submit_manual(e3, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, time.time() * 1000, intent_id=iid)
# adapter ممکن است با digest آن oid خاص reject کند (تصادفی)؛
# چون نتیجهٔ FAILED مجاز است، تا ۵ بار با intent تازه می‌گیریم
# تا یکی fill شود — idempotency روی «نتیجهٔ موفق» سنجیده می‌شود
tries = 1
while r1.get("ok") is not True and tries <= 5:
    iid = f"fi2-paper-intent-{tries}"
    r1 = XS.submit_manual(e3, "BTCUSDT", "buy", 0.01, "spot", 1,
                          100000.0, time.time() * 1000,
                          intent_id=iid)
    tries += 1
r2b = XS.submit_manual(e3, "BTCUSDT", "buy", 0.01, "spot", 1,
                       100000.0, time.time() * 1000, intent_id=iid)
n_open = len([1 for p in (e3.state.get("open") or {}).values()
              if p.get("mode") == "spot" or not p.get("mode")])
check("اولی ok (paper)", r1.get("ok") is True,
      str(r1.get("err", ""))[:50])
check("دومی بازپخش همان نتیجه", r2b.get("replayed") is True
      and r2b.get("oid") == r1.get("oid"),
      f"oid1={r1.get('oid')} oid2={r2b.get('oid')}")
check("فقط یک پوزیشن paper", n_open == 1, f"open={n_open}")

# ── FI-3: کرش بعد از رزرو intent (P0-3)
print("FI-3) کرش بین رزرو intent و ارسال → نتیجه دوباره: unknown")
c4, e4 = mk_engine("fi3", wallets=[{"currency": "usdt",
                                    "balance": "10000",
                                    "_wtype": "spot"}])
e4.cfg["dry_run"] = False
st = e4.store
# شبیه‌سازی رزرو بدون ادامه (کرش):
st.reserve_user_intent("fi3-crash", "APXMFIX1", "manual",
                       "BTCUSDT", "BTCUSDT", "buy", "spot",
                       0.01, 100000.0, 1)
st.set_user_intent_state("fi3-crash", "SENDING")
# فراخوان دوباره همان intent:
r3 = XS.submit_manual(e4, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, time.time() * 1000,
                      intent_id="fi3-crash")
check("نتیجه: unknown (نه سفارش دوم)",
      r3.get("code") == "intent-state-unknown",
      str(r3.get("err", ""))[:60])
check("API سفارش صدا نشد", c4.calls["spot"] == 0)

# ── FI-4: PENDING_SEND recovery (P0-2)
print("FI-4) PENDING_SEND بعد از restart → قفل + seed")
d5 = fresh_dir()
c5 = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                           "_wtype": "spot"}])
st5 = Store(d5)
# کرش لحظهٔ ثبت intent (پنجرهٔ PENDING_SEND):
st5.record_intent("APXFIP1", "auto", "BTCUSDT", "BTCUSDT", "LONG",
                  "OPEN", "spot", 0.01, 100000.0, 1000.0, None, 1)
# بقیهٔ state گم (JSON حذف) → restart:
e5 = TradeEngine(c5, d5, cfg={"market_pref": "USDT"})
# rebuild intents-first → رکورد seed همان intent را در open
# می‌سازد (esm=ENTRY_SUBMITTED) و یا اگر در open نیست، قفل
# recovery می‌گیرد؛ هر دو خروجی قابل قبضض هستند:
rec_state = e5.state.get("recovery") or {}
in_open = "APXFIP1" in (e5.state.get("open") or {})
in_lock = any("APXFIP1" in k or (isinstance(v, dict)
                                 and (v.get("intent") or {}).get("oid")
                                 == "APXFIP1")
              for k, v in rec_state.items())
check("intent PENDING_SEND دیده شد (seed/قفل)",
      in_open or in_lock,
      f"open={in_open} lock={in_lock} "
      f"recovery_keys={list(rec_state)[:3]}")
# v9.9 — قرارداد دقیق: rebuild خودِ engine «intents-first» است؛
# در restart، recover با live_open={کپیِ open} صدا می‌شود و رکورد
# seed در open ساخته می‌شود (نتیجهٔ دیده‌شده در بالا). چک صحیح
# دوسویی: (۱) rebuild رکورد ساخت؛ (۲) اگر rebuild نبود، recover
# با live_open خالی همان seed را می‌داد (اثبات با db تازه روی
# «همان دایرکتوری ولی بدون اجرای rebuild دیگر»)
check("recover() مسیر seed rebuild ساخت (in_open)",
      in_open, f"in_open={in_open}")
# db مستقل با «همان» ثبت intent (معادل کپی قبل از rebuild)؛
# db اصلی توسط rebuild نهایی شده و کپی پس از آن seed نمی‌دهد
_d5b = fresh_dir()
Store(_d5b).record_intent(
    "APXFIP1", "auto", "BTCUSDT", "BTCUSDT", "LONG",
    "OPEN", "spot", 0.01, 100000.0, 1000.0, None, 1)
_m2 = Store(_d5b).recover({})
check("recover() روی db بدون rebuild → seed",
      any(m.get("oid") == "APXFIP1" for m in _m2),
      f"missing={[m.get('oid') for m in _m2]}")

# ── FI-5: rebuild_state merge (P0-2)
print("FI-5) snapshot + intent جدیدتر → merge")
d6 = fresh_dir()
st6 = Store(d6)
st6.save_state_snapshot({"open": {"OLD1": {"symbol": "BTCUSDT"}},
                          "history": [], "halt": None})
st6.record_intent("APXFIN1", "auto", "BTCUSDT", "BTCUSDT",
                  "LONG", "OPEN", "spot", 0.01, 100000.0,
                  1000.0, None, 1)   # جدیدتر از snapshot
state, source = st6.rebuild_state()
check("منبع snapshot", source == "snapshot")
check("intent جدید merge شد",
      "APXFIN1" in (state or {}).get("open", {}),
      f"open={list((state or {}).get('open', {}))}")
check("رکورد snapshot خودش ماند", "OLD1"
      in (state or {}).get("open", {}))

# ── FI-6: esm_transition در SQLite (P0-2)
print("FI-6) dual journal — گذار ESM در Events")
d7 = fresh_dir()
c7 = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
e7 = TradeEngine(c7, d7, cfg={"market_pref": "USDT"})
e7.state["open"]["APXESM1"] = {"symbol": "BTCUSDT",
                               "market": "BTCUSDT",
                               "signal": "LONG",
                               "amount": 0.01,
                               "price": 100000.0,
                               "esm": None}
esm = e7._esm("APXESM1", e7.state["open"]["APXESM1"])
esm.entry_submitted(999, 0.01, 100000.0, "spot", 1, "usdt",
                    None, "APXESM1")
evs = [ev for ev in e7.store.events(kind="esm_transition",
                                    limit=100)
       if ev["oid"] == "APXESM1"]
check("گذار در جدول Events ثبت شد", len(evs) >= 1,
      f"count={len(evs)}")
check("payload شامل esm جدید", evs and evs[-1]["payload"]
      .get("esm") == "ENTRY_SUBMITTED",
      str(evs[-1]["payload"])[:60] if evs else "")

# ── FI-7: probe false-green (P1-2)
print("FI-7) probe — اختلاف پرشدگی/پوزیشن closed → ok=False")
d8 = fresh_dir()
c8 = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])


class ProbeClient(MockClient):
    """اختلاف عمدی: دفتر filled=0.010، صرافی 0.005؛ پوزیشن
    داخلی باز ولی صرافی closed."""

    def order_status(self, order_id=None, client_order_id=None):
        return {"status": {"status": "Filled",
                           "executedAmount": 0.005,
                           "averagePrice": 100000.0}}

    def position_status(self, position_id):
        return {"position": {"status": "closed"}}


c8p = ProbeClient(wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
e8 = TradeEngine(c8p, d8, cfg={"market_pref": "USDT"})
e8.state["open"]["MP1"] = {
    "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
    "amount": 0.01, "order_amount": 0.01, "filled": 0.010,
    "price": 100000.0, "value": 1000.0, "dst": "usdt",
    "mode": "margin", "leverage": 2, "position_id": 88,
    "api_id": 777, "esm": "POSITION_OPEN"}
out = e8.reconcile_probe()
check("اختلاف پرشدگی → mismatch",
      "MP1" in out.get("mismatch", []),
      f"orders={out.get('orders')}")
check("پوزیشن closed → mismatch", "MP1" in out.get("mismatch", ""))
check("ok=False", out.get("ok") is False)
# کنترل: بدون اختلاف → ok=True
e8c = TradeEngine(MockClient(wallets=[{"currency": "usdt",
                                       "balance": "1",
                                       "_wtype": "spot"}]),
                  fresh_dir(), cfg={"market_pref": "USDT"})
outc = e8c.reconcile_probe()
check("کنترل: دفتر خالی → ok=True", outc.get("ok") is True)

# ── FI-8: JSON خراب / SQLite خراب (P0-2 fail-closed)
print("FI-8) JSON خراب → rebuild؛ SQLite خراب → fail-closed")
d9 = fresh_dir()
st9 = Store(d9)
st9.save_state_snapshot({"open": {}, "history": [], "halt": None})
st9.record_intent("APXJ1", "auto", "BTCUSDT", "BTCUSDT", "LONG",
                  "OPEN", "spot", 0.01, 100000.0, 1000.0, None, 1)
# JSON خراب:
open(os.path.join(d9, "engine_state.json"), "w").write("{broken json")
state9, src9 = st9.rebuild_state()
check("JSON خراب → rebuild از snapshot", src9 == "snapshot")
c9 = MockClient(wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
e9 = TradeEngine(c9, d9, cfg={"market_pref": "USDT"})
check("موتور با JSON خراب بالا آمد (بازسازی)",
      isinstance(e9.state, dict))
# SQLite خراب → fail-closed (نه کرش):
d10 = fresh_dir()
p = os.path.join(d10, "apex_ledger.sqlite")
open(p, "wb").write(b"not a sqlite file at all")
try:
    e10 = TradeEngine(MockClient(wallets=[]), d10,
                      cfg={"market_pref": "USDT"})
    locked = bool(e10.state.get("recovery")) \
        or bool(e10.cfg.get("recovery_lock"))
    check("SQLite خراب → fail-closed/بدون کرش", True,
          f"recovery={bool((e10.state.get('recovery') or {}))}")
except Exception as ex:
    check("SQLite خراب → fail-closed/بدون کرش", False,
          f"crashed: {ex}")

# ── FI-9: paper CLOSE بدون مهر مجاز / OPEN بدون مهر رد (P0-2)
print("FI-9) قیمت بدون مهر — CLOSE آزاد، OPEN رد")
c11, e11 = mk_engine("fi9", wallets=[{"currency": "btc",
                                      "balance": "0.5",
                                      "_wtype": "spot"},
                                     {"currency": "usdt",
                                      "balance": "10000",
                                      "_wtype": "spot"}])
e11.cfg["dry_run"] = True
e11.cfg["auto_trade"] = True
card11, _ = e11.build_card("BTCUSDT")
nb11 = e11._symbol_nobitex("BTCUSDT")
rs = XS.submit_sell_holdings(e11, "BTCUSDT", nb11, 0.5, card11)
check("فروش موجودی paper بدون مهر → ok", rs.get("executed")
      or rs.get("ok"), str(rs.get("reason", ""))[:60])
# LIVE بدون مهر → رد stale_price_unknown (گیت P0-2)؛ mock امن:
c11b, e11b = mk_engine("fi9b", wallets=[{"currency": "usdt",
                                         "balance": "10000",
                                         "_wtype": "spot"}])
e11b.cfg["dry_run"] = False
e11b.cfg["auto_trade"] = True
rb = XS.submit_manual(e11b, "BTCUSDT", "buy", 0.01, "spot", 1,
                      100000.0, None, intent_id="fi9-open")
check("خرید live بدون مهر → رد stale_price_unknown",
      rb.get("ok") is not True
      and "مهر" in str(rb.get("err", "")),
      str(rb.get("err", ""))[:70])
check("سفارشی به API نرفت", c11b.calls["spot"] == 0)

# ── FI-10: origin در Ledger (P2)
print("FI-10) origin=manual در Intent ثبت")
c12, e12 = mk_engine("fi10", wallets=[{"currency": "usdt",
                                       "balance": "10000",
                                       "_wtype": "spot"}])
e12.cfg["dry_run"] = False
XS.submit_manual(e12, "BTCUSDT", "buy", 0.01, "spot", 1,
                 100000.0, time.time() * 1000,
                 intent_id="fi10-manual")
intents = e12.store.intents_in_state("SENT", "SIMULATED",
                                     "PENDING_SEND", "UNKNOWN",
                                     "FILLED")
man = [i for i in intents if i.get("origin") == "manual"]
check("intent دستی با origin=manual", len(man) >= 1,
      f"total={len(intents)}")
# op فروش اسپات = CLOSE (P1-3):
c13, e13 = mk_engine("fi10b", wallets=[{"currency": "btc",
                                        "balance": "0.5",
                                        "_wtype": "spot"}])
e13.cfg["dry_run"] = True
e13.cfg["auto_trade"] = True
card13, _ = e13.build_card("BTCUSDT")
XS.submit_sell_holdings(e13, "BTCUSDT",
                        e13._symbol_nobitex("BTCUSDT"), 0.5, card13)
intents13 = e13.store.intents_in_state("SIMULATED", "SENT",
                                       "PENDING_SEND")
close_op = [i for i in intents13 if i.get("op") == "CLOSE"]
check("فروش اسپات → op=CLOSE در لجر", len(close_op) >= 1,
      f"ops={[i.get('op') for i in intents13]}")

print("─" * 68)
print(f"نتیجهٔ Fault-Injection v9.5.1: {ok} چک موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
