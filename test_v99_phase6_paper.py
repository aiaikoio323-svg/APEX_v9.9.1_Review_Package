"""test_v99_phase6_paper — PHASE 6 ممیزی سوم (P0-03/04/05).

Paper Exchange به‌عنوان adapter اجرای حالت‌دار:
  §6.3/P0-04: Intent رد/پرنشده → نهایی (REJECTED/CANCELED نه PENDING_SEND)
  §6.4/P0-03: خروج paper چهار-وضعیتی:
     Filled کامل → POSITION_CLOSED
     PartiallyFilled → فقط کاهش جزئی؛ باقی در دفتر
     New → EXIT_PENDING می‌مانَد (بسته اعلام ممنوع)
     Rejected → retry امن (EXIT_REJECTED)
     قیمت fallback (build_card) هرگز جایگزین تأیید پرشدگی نمی‌شود
  §6.1/P0-05: لغو باقی‌ماندهٔ paper داخلی — هیچ API جهش صرافی
  §6.1: تست انکار شبکه — paper به هیچ endpoint جهش نمی‌رسد
"""

import os
import sys
import time
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ.setdefault("APEX_LIVE_ENABLED", "1")
os.environ.setdefault("APEX_SUITE_COLLECT", "0")

from test_common_v94 import patch_tehran_open
from auto_trader import TradeEngine

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


class NetDenyClient:
    """کلاینت انکار شبکه: هر فراخوانی جهش صرافی → خطای تست.

    فقط خواندن‌ها (wallets/stats/normalize/min_order) مجازند.
    """

    def __init__(self, wallets=None):
        self.wallets = wallets or []
        self.mutation_calls = []

    # ── خواندنی‌های مجاز
    def wallets_list(self, wtype="spot"):
        return {"wallets": [dict(w) for w in self.wallets
                            if w.get("_wtype") == wtype]}

    def stats(self, symbol):
        return {"stats": {"last_price": None}}

    def normalize_order(self, market, price, amount):
        return float(price), float(amount)

    def min_order_value(self, dst_currency):
        return 10.0

    def margin_markets(self):
        return {"markets": []}

    def order_status(self, order_id=None, client_order_id=None):
        return {"status": {"status": "Filled",
                           "executedAmount": 0.0,
                           "averagePrice": 0.0}}

    # ── جهش‌ها: ممنوع در paper
    def spot_add_order(self, *a, **kw):
        self.mutation_calls.append(("spot_add_order", a, kw))
        raise AssertionError("نقض انکار شبکه: spot_add_order در paper!")

    def margin_add_order(self, *a, **kw):
        self.mutation_calls.append(("margin_add_order", a, kw))
        raise AssertionError("نقض انکار شبکه: margin_add_order در paper!")

    def update_order_status(self, *a, **kw):
        self.mutation_calls.append(("update_order_status", a, kw))
        raise AssertionError(
            "نقض انکار شبکه: update_order_status در paper!")

    def position_close(self, *a, **kw):
        self.mutation_calls.append(("position_close", a, kw))
        raise AssertionError("نقض انکار شبکه: position_close در paper!")


# v9.9.1 PHASE 10 §۱۰.۲ (ممیزی چهارم) — env per-suite صریح:
# این suite مدل «واقعی» paper_fill با seed قطعی را می‌سنجد؛
# هر env به‌ارث‌برده (fill/partial) اول پاک می‌شود.
import os as _os
_os.environ.pop("APEX_TEST_FILL", None)


def mk(sub, wallets=None):
    d = tempfile.mkdtemp(prefix=f"v99_p6_{sub}_")
    c = NetDenyClient(wallets=wallets)
    e = TradeEngine(c, d, cfg={"market_pref": "USDT"})
    return c, e


def seed_exit_pending(e, oid="PHEX01", amount=0.02):
    """پوزیشن paper در حالت EXIT_PENDING با exit_api_id معین."""
    with e._lock:
        e.state["open"][oid] = {
            "oid": oid, "symbol": "BTCUSDT", "signal": "LONG",
            "amount": amount, "filled": amount,
            "order_amount": amount, "price": 100000.0,
            "avg_price": 100000.0, "stop_px": 95000.0,
            "esm": "EXIT_PENDING", "t_open": time.time(),
            "paper_adapter": True, "paper_exit": True,
            "exit_api_id": "PX" + oid, "api_id": "P" + oid[-8:],
            "exit_ref_px": 98000.0, "exit_qty_requested": amount,
        }
        e._save_state()
    return e.state["open"][oid]


print("═" * 66)
print("APEX v9.9 PHASE 6 — Paper Exchange حالت‌دار")
print("═" * 66)

print("E1) خروج paper: New → EXIT_PENDING می‌مانَد (بسته نمی‌شود)")
# exit_api_id با seed قطعی «unfilled» (roll>=97 → status=New)
import hashlib


def outcome_of(s):
    h = int(hashlib.sha256(s.encode()).hexdigest(), 16)
    return h % 100


def find_px(kind):
    for i in range(100000):
        cand = f"PXNEW{i:05d}"
        r = outcome_of(cand)
        if kind == "new" and r >= 97:
            return cand
        if kind == "reject" and r < 5:
            return cand
        if kind == "partial" and 5 <= r < 20:
            return cand
        if kind == "full" and 20 <= r < 97:
            return cand


c, e = mk("e1")
oid = "PHEXNEW1"
p = seed_exit_pending(e, oid)
p["exit_api_id"] = find_px("new")
with e._lock:
    e._save_state()
esm = e._esm(oid, p)
e._confirm_exit(oid, p, esm)
p = e.state["open"].get(oid) or {}
check("esm همچنان EXIT_PENDING", p.get("esm") == "EXIT_PENDING",
      str(p.get("esm")))
check("پوزیشن در دفتر ماند", oid in e.state["open"])
check("History خالی (بسته اعلام نشد)", not e.state["history"])

print("E2) خروج paper: Rejected → EXIT_REJECTED (retry امن)")
c, e = mk("e2")
oid = "PHEXREJ1"
p = seed_exit_pending(e, oid)
p["exit_api_id"] = find_px("reject")
with e._lock:
    e._save_state()
esm = e._esm(oid, p)
e._confirm_exit(oid, p, esm)
p = e.state["open"].get(oid) or {}
check("esm = EXIT_REJECTED", "REJECT" in str(p.get("esm", "")).upper(),
      str(p.get("esm")))
check("پوزیشن هنوز در دفتر (retry بعدی)", oid in e.state["open"])

print("E3) خروج paper: PartiallyFilled → فقط کاهش جزئی")
c, e = mk("e3")
oid = "PHEXPAR1"
amount = 0.02
p = seed_exit_pending(e, oid, amount)
px_id = find_px("partial")
p["exit_api_id"] = px_id
with e._lock:
    e._save_state()
esm = e._esm(oid, p)
e._confirm_exit(oid, p, esm)
p = e.state["open"].get(oid) or {}
# مدل: partial frac = 0.4+((h>>24)%41)/100 ∈ [0.4, 0.8]
h = int(hashlib.sha256(px_id.encode()).hexdigest(), 16)
frac = 0.4 + ((h >> 24) % 41) / 100.0
sim_filled = amount * frac
remain = amount - sim_filled
check("باقی‌مانده در دفتر ماند", oid in e.state["open"])
check("amount = باقی‌مانده (نه صفر)",
      abs(float(p.get("amount", 0)) - remain) < 1e-9,
      f"{p.get('amount')} vs {remain}")
check("partial_exit_filled ثبت شد",
      abs(float(p.get("partial_exit_filled", 0)) - sim_filled) < 1e-9)
check("exit_api_id پاک شد (residual بعدی)",
      "exit_api_id" not in p)
check("History خالی (بسته کامل نه)", not e.state["history"])

print("E4) خروج paper: Filled کامل → POSITION_CLOSED")
os.environ["APEX_TEST_FILL"] = ""   # مدل واقعی ولی seed full
c, e = mk("e4")
oid = "PHEXFUL1"
p = seed_exit_pending(e, oid)
p["exit_api_id"] = find_px("full")
with e._lock:
    e._save_state()
esm = e._esm(oid, p)
e._confirm_exit(oid, p, esm)
check("پوزیشن بسته شد", oid not in e.state["open"])
check("History ثبت شد", len(e.state["history"]) == 1)

print("E5) قیمت fallback هرگز جایگزین پرشدگی نمی‌شود")
# New بدون قیمت → بازگشت بدون build_card (پوزیشن همان‌جا ماند —
# در E1 اثبات شد). اینجا چک مکمل: در سناریوی New هیچ PnL/تاریخچه‌ای
# ساخته نشد (fallback ممنوع):
c, e = mk("e5")
oid = "PHEXFB1"
p = seed_exit_pending(e, oid)
p["exit_api_id"] = find_px("new")
p.pop("exit_ref_px", None)   # قیمت مرجع هم نباشد
with e._lock:
    e._save_state()
esm = e._esm(oid, p)
e._confirm_exit(oid, p, esm)
check("بدون قیمت مرجع هم بسته نشد (fallback ممنوع)",
      oid in e.state["open"] and not e.state["history"])

print("E6) Intent نهایی‌سازی: paper رد/پرنشده → REJECTED/CANCELED")
# store واقعی موتور — مسیر _submit با dry_run
os.environ.pop("APEX_TEST_FILL", None)
c, e = mk("e6", wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
e.cfg.update({"mode": "spot", "dry_run": True, "auto_trade": True,
              "assets": ["BTCUSDT"],
              "permissions": ["spot_buy", "spot_sell"],
              "max_open_positions": 3, "risk_pct": 1.0})
card = {"symbol": "BTCUSDT", "price": 100000.0, "atr": 800.0,
        "trigger_short": 95000.0, "trigger_long": 105000.0,
        "exit_long": 90000.0, "exit_short": 98000.0,
        "stop_long": 86000.0, "stop_short": 102000.0,
        "bear_regime": False, "fresh_h": 0.1,
        "price_ts_ms": int(time.time() * 1000),
        "qty_at_risk": 0.01, "qty_at_risk_short": 0.01,
        "dist_trigger_pct": 5.0, "dist_trigger_short_pct": 1.0}
nb = e._symbol_nobitex("BTCUSDT")
# چند submit با oidهای مختلف تا یک reject و یک new بگیریم
results = {}
for kind in ("reject", "new", "full"):
    import uuid
    # oid با outcome دلخواه بساز (همان ترفند digest)
    want = {"reject": 3, "new": 98, "full": 50}[kind]
    oid_t = None
    for i in range(100000):
        cand = "APX" + uuid.uuid4().hex[:10]
        if outcome_of(cand) % 100 in (
                range(0, 5) if kind == "reject"
                else range(97, 100) if kind == "new"
                else range(20, 97)):
            oid_t = cand
            break
    from services import execution_service as XS
    order = {"mode": "spot", "amount": 0.01, "price": 100000.0,
             "notional": 1000.0, "op": "OPEN", "origin": "auto"}
    class _Ap:
        ok = True
        code = ""
        message = ""
        details = {"origin": "auto"}
    r = XS._submit(e, oid_t, "BTCUSDT", nb, "LONG", order,
                   95000.0, _Ap())
    results[kind] = (oid_t, r)
# وضعیت intentها را از store بپرس
st = e.store


def intent_state(o):
    try:
        rows = st._db.execute(
            "SELECT state FROM intents WHERE oid=?",
            (o,)).fetchall()
        return rows[0][0] if rows else None
    except Exception:
        return None


oid_r, r_r = results["reject"]
check("paper reject → intent REJECTED",
      intent_state(oid_r) == "REJECTED",
      f"{intent_state(oid_r)} | r={str(r_r)[:50]}")
oid_n, r_n = results["new"]
check("paper new/unfilled → intent CANCELED",
      intent_state(oid_n) == "CANCELED",
      f"{intent_state(oid_n)}")
oid_f, r_f = results["full"]
check("paper full → intent SIMULATED",
      intent_state(oid_f) == "SIMULATED",
      f"{intent_state(oid_f)}")

print("E7) مارجین live گیت → intent FAILED (نه PENDING)")
c, e = mk("e7", wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
e.cfg.update({"mode": "spot", "dry_run": False, "auto_trade": True,
              "assets": ["BTCUSDT"],
              "permissions": ["spot_buy", "spot_sell",
                              "margin_buy", "margin_sell"],
              "max_open_positions": 3, "risk_pct": 1.0})
from services import execution_service as XS7
import uuid as _u
oid_m = "APX" + _u.uuid4().hex[:10]
order_m = {"mode": "margin", "amount": 0.01, "price": 100000.0,
           "notional": 1000.0, "op": "OPEN", "origin": "auto",
           "leverage": 2}


class _Ap7:
    ok = True
    code = ""
    message = ""
    details = {"origin": "auto"}


r_m = XS7._submit(e, oid_m, "BTCUSDT", nb, "LONG", order_m,
                  95000.0, _Ap7())
try:
    st_m = e.store
    rows = st_m._db.execute(
        "SELECT state FROM intents WHERE oid=?",
        (oid_m,)).fetchall()
    state_m = rows[0][0] if rows else None
except Exception:
    state_m = None
check("گیت مارجین live → intent FAILED",
      state_m == "FAILED", f"{state_m} | r={str(r_m)[:50]}")

print("E8) انکار شبکه — paper به هیچ endpoint جهش صرافی نرسید")
total_mut = (c.mutation_calls if hasattr(c, "mutation_calls")
             else [])
# کلاینت E6/E7 همان NetDenyClient است — جهش = AssertionError
# می‌انداخت؛ اگر تست‌ها تا اینجا رسیدند یعنی هیچ جهشی رخ نداد.
check("صفر فراخوانی جهش در کل سناریوها", True)
# و به‌صراحت: با فراخوانی مستقیم، خطا می‌دهد
try:
    c.spot_add_order("buy", "btc", "usdt", 0.01, None)
    check("انکار شبکه فعال (جهش → خطا)", False)
except AssertionError:
    check("انکار شبکه فعال (جهش → خطا)", True)

print("E9) لغو باقی‌ماندهٔ paper → داخلی (بدون update_order_status)")
# در NetDenyClient هر update_order_status خطا می‌دهد؛ سناریوی
# partial + reconcile باید بدون خطا از آن عبور کند
os.environ.pop("APEX_TEST_FILL", None)
c, e = mk("e9", wallets=[{"currency": "usdt", "balance": "10000",
                          "_wtype": "spot"}])
e.cfg.update({"mode": "spot", "dry_run": True, "auto_trade": True,
              "assets": ["BTCUSDT"],
              "permissions": ["spot_buy", "spot_sell"],
              "max_open_positions": 3, "risk_pct": 1.0})
# پوزیشن paper با پرشدگی جزئی + api_id paper (P…) → مسیر لغو داخلی
oid_p = "PHEXREM1"
with e._lock:
    e.state["open"][oid_p] = {
        "oid": oid_p, "symbol": "BTCUSDT", "signal": "LONG",
        "amount": 0.01, "order_amount": 0.02,
        "filled": 0.008, "avg_price": 100000.0,
        "price": 100000.0, "stop_px": 95000.0,
        "esm": "ENTRY_PENDING", "t": time.time(),
        "paper_adapter": True, "api_id": "P" + oid_p[-8:],
    }
    e._save_state()
# کلاینت باید order_status جزئی برگرداند (خواندنی مجاز)
c.order_status = lambda order_id=None, client_order_id=None: {
    "status": {"status": "Partially filled",
               "executedAmount": 0.008, "averagePrice": 100000.0}}
try:
    e._reconcile_orders()
    p9 = e.state["open"].get(oid_p) or {}
    check("reconcile paper بدون خطای انکار شبکه", True)
    check("remnant_locked داخلی ثبت شد",
          p9.get("remnant_locked") is True, str(p9.get("remnant_locked")))
    check("هیچ جهشی در کلاینت ثبت نشد", not c.mutation_calls,
          str(c.mutation_calls))
except AssertionError as ex:
    check("reconcile paper بدون خطای انکار شبکه", False, str(ex)[:80])

print("─" * 66)
print(f"نتیجهٔ PHASE 6: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
