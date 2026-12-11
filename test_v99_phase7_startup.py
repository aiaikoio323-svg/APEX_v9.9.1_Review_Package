"""test_v99_phase7_startup — PHASE 7 ممیزی سوم (P0-08).

آشتی‌سازی فوری در Start + ایزوله‌سازی خطای هر پوزیشن.

  §7.1: چرخهٔ اول قبل از wait (GUI==CLI) — پوزیشن باز بلافاصله
         مدیریت می‌شود؛ نه بعد از scan_interval کامل
  §7.2: خطای داده/شبکهٔ یک پوزیشن، مدیریت بقیه را نمی‌کشد؛
         رکورد همان پوزیشن دست‌نخورده می‌مانَد + آلارم
  §7.3: بدون pass بی‌صدا — هر مرز exception ثبت/آلارم دارد
"""

import os
import sys
import time
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ.setdefault("APEX_LIVE_ENABLED", "1")
os.environ.setdefault("APEX_SUITE_COLLECT", "0")

from test_common_v94 import patch_tehran_open, restore_tehran_gate
from auto_trader import TradeEngine, ESM

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


class Client:
    """mock با خراب‌سازی هدفمند (نماد/فراخوانی انتخابی)."""

    def __init__(self):
        self.wallets = [{"currency": "usdt", "balance": "10000",
                         "_wtype": "spot"}]
        self.calls = {"spot": 0}
        self.fail_build_card_for = set()

    def wallets_list(self, wtype="spot"):
        return {"wallets": [w for w in self.wallets
                            if w["_wtype"] == wtype]}

    def stats(self, symbol):
        return {"stats": {"last_price": None}}

    def normalize_order(self, market, price, amount):
        return float(price), float(amount)

    def min_order_value(self, dst_currency):
        return 10.0

    def margin_markets(self):
        return {"markets": []}

    def market_stats(self, src=None, dst=None):
        return {"stats": {"last_price": 100000.0}}

    def spot_add_order(self, *a, **kw):
        self.calls["spot"] += 1
        return {"order": {"id": 111 + self.calls["spot"]}}

    def update_order_status(self, **kw):
        return {"status": "ok"}

    def order_status(self, order_id=None, client_order_id=None):
        return {"status": {"status": "Filled", "executedAmount": 1.0,
                           "averagePrice": 1.0}}

    def ohlc_df(self, market, resolution="240", countback=700):
        if market in self.fail_build_card_for:
            raise ValueError("دادهٔ خراب شبیه‌سازی‌شده")
        n = 300
        ts, o, h, l, c, v = [], [], [], [], [], []
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        px = 100000.0
        for i in range(n):
            t = t0 + i * 14400000
            px *= 1.001
            ts.append(t)
            o.append(px / 1.001)
            h.append(px * 1.01)
            l.append(px * 0.99)
            c.append(px)
            v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l,
                "close": c, "volume": v}


def mk(sub, assets=("BTCUSDT",), fail=()):
    d = tempfile.mkdtemp(prefix=f"v99_p7_{sub}_")
    c = Client()
    c.fail_build_card_for = set(fail)
    e = TradeEngine(c, d, cfg={
        "market_pref": "USDT", "mode": "spot", "dry_run": True,
        "auto_trade": True, "assets": list(assets),
        "permissions": ["spot_buy", "spot_sell"],
        "max_open_positions": 5, "risk_pct": 1.0,
        "scan_interval_min": 30,
        "entry_n": 5, "exit_n": 200, "s_entry_n": 5, "s_exit_n": 5})
    return c, e


print("═" * 66)
print("APEX v9.9 PHASE 7 — Startup فوری + ایزوله‌سازی خطا")
print("═" * 66)

print("S1) §7.2 — خطای یک نماد، اسکن بقیه را نمی‌کشد")
c, e = mk("s1", assets=("BTCUSDT", "ETHUSDT"), fail=("BTCUSDT",))
patch_tehran_open()
try:
    rows = e.scan_once()
finally:
    restore_tehran_gate()
errs = [r for r in rows if r.get("error")]
ok_rows = [r for r in rows if not r.get("error")]
check("نماد خراب: خطا در خروجی با نماد", len(errs) == 1
      and errs[0]["symbol"] == "BTCUSDT", str(errs))
check("نماد سالم: کارت ساخته شد (اسکن ادامه یافت)",
      any(r.get("symbol") == "ETHUSDT" and r.get("price") for r in rows),
      str(ok_rows)[:80])

print("S2) §7.2 — خطای manage یک پوزیشن، بقیه را نمی‌کشد")
c, e = mk("s2", assets=("BTCUSDT", "ETHUSDT"))
# دو پوزیشن باز دست‌ساز؛ اولی با symbol خراب که build_card خطا بدهد
with e._lock:
    e.state["open"]["BAD01"] = {
        "oid": "BAD01", "symbol": "BTCUSDT", "signal": "LONG",
        "amount": 0.01, "filled": 0.01, "price": 100000.0,
        "stop_px": 95000.0, "esm": "POSITION_OPEN",
        "paper_adapter": True, "api_id": "P1",
        "t_open": time.time(), "dst": "usdt",
        "market": "BTCUSDT"}
    e.state["open"]["GOOD1"] = {
        "oid": "GOOD1", "symbol": "ETHUSDT", "signal": "LONG",
        "amount": 0.01, "filled": 0.01, "price": 3000.0,
        "stop_px": 2850.0, "esm": "POSITION_OPEN",
        "paper_adapter": True, "api_id": "P2",
        "t_open": time.time(), "dst": "usdt",
        "market": "ETHUSDT"}
    e._save_state()
c.fail_build_card_for = {"BTCUSDT"}   # دادهٔ BTC خراب
acts = e.manage_positions()
check("manage بدون crash برگشت (لیست actions)",
      isinstance(acts, list))
check("پوزیشن خراب در دفتر ماند (دست‌نخورده)",
      "BAD01" in e.state["open"])
check("پوزیشن سالم مدیریت شد (در دفتر یا بسته)",
      "GOOD1" in e.state["open"]
      or any(h.get("oid") == "GOOD1" for h in e.state["history"]))
# ژورنال موتور JSONL است (نه events DB):
import json as _j
kinds = []
try:
    with open(e.journal_path, encoding="utf-8") as f:
        kinds = [_j.loads(l).get("kind") for l in f if l.strip()]
except Exception:
    pass
check("ژورنال: manage_position_error ثبت شد",
      "manage_position_error" in kinds, str(kinds[:8]))

print("S3) §7.1 — startup فوری: چرخهٔ اول قبل از wait")
c, e = mk("s3")
# شمارنده: بعد از start()، چرخهٔ اول باید «بلافاصله» اجرا شود.
# شناور: _loop daemon است؛ با scan_interval=30min اگر چرخهٔ اول
# نبود، هیچ scan_done در ۲ ثانیه ثبت نمی‌شد.
import threading
started = threading.Event()
scan_done = threading.Event()
orig_scan = TradeEngine.scan_once


def scan_spy(self):
    r = orig_scan(self)
    if threading.current_thread().daemon:
        scan_done.set()
    return r


TradeEngine.scan_once = scan_spy
try:
    e.start()
    t0 = time.time()
    got = scan_done.wait(timeout=5.0)
    dt = time.time() - t0
    e.stop()
finally:
    TradeEngine.scan_once = orig_scan
check("چرخهٔ اول در < ۵s اجرا شد (نه بعد از 30min)",
      got and dt < 5.0, f"got={got} dt={dt:.1f}s")

print("S4) §7.3 — هیچ pass بی‌صدا؛ مرزها ثبت می‌کنند")
# مرزهای موجود را در سورس بشمار (static):
src = open(os.path.join(HERE, "auto_trader.py"),
           encoding="utf-8").read()
# هر «except ...: pass» خام ممنوع (تأییدی):
import re
raw_pass = re.findall(r'except[^\n]*:\s*\n\s*pass\s*\n', src)
check("صفر «except: pass» خام در auto_trader", not raw_pass,
      str(len(raw_pass)))
# مرزهای ثبت‌شده:
n_borders = len(re.findall(r'self\.log\("(manage_position_error|'
                           r'startup_scan_error|scan_error_global|'
                           r'scan_error_unexpected|manage_positions_error)"',
                           src))
check("مرزهای exception ثبت‌شده ≥ ۵", n_borders >= 5, str(n_borders))

print("S5) §7.1 — startup با دادهٔ خراب هم crash نمی‌کند")
c, e = mk("s5", fail=("BTCUSDT",))
try:
    e.start()
    time.sleep(1.2)
    alive = e._thread.is_alive() if e._thread else False
    e.stop()
except Exception as ex:
    alive = False
    print("   exc:", type(ex).__name__)
check("thread پس از خطای startup زنده ماند", alive)

print("─" * 66)
print(f"نتیجهٔ PHASE 7: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
