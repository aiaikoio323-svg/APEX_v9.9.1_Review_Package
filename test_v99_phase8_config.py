"""test_v99_phase8_config — PHASE 8 ممیزی سوم (§۸).

Config Hash کامل + اعتبارسنجی سخت قبل از Start.

  §8.1: همهٔ کلیدهای مؤثر رفتاری در config_hash (نه فقط ۱۰ کلید)
  §8.2: تغییر هر کلید رفتاری → هش متفاوت (اثبات حساسیت)
  §8.3: کلیدهای غیررفتاری (نمایشی) → هش بی‌تغییر
  §8.4: validate سخت قبل از Start: خارج از محدوده/نوع → ValueError
  §8.5: مطابقت با قرارداد موجود (validate_struct پیش‌فرض = ok)
  §8.6: hash در TradeEngine ثبت و در state ماندگار است
"""

import os
import sys
import time
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ.setdefault("APEX_LIVE_ENABLED", "1")
os.environ.setdefault("APEX_SUITE_COLLECT", "0")

import apex_config as AC

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


print("═" * 66)
print("APEX v9.9 PHASE 8 — Config Hash کامل + اعتبارسنجی سخت")
print("═" * 66)

print("C1) پوشش کلیدهای رفتاری در hash")
h0 = AC.config_hash()
# هر کلید رفتاری: تغییر → هش متفاوت
behavioral = {
    "auto_trade": True, "dry_run": False, "mode": "margin",
    "risk_pct": 1.5, "max_open_positions": 1,
    "max_exposure_pct": 50.0, "max_order_pct": 20.0,
    "scan_interval_min": 15, "assets": ["BTCUSDT"],
    "market_pref": "USDT", "leverage": 2,
    "horizon": "weekly", "horizon_res": "W",
    "entry_n": 20, "exit_n": 10,
    "s_entry_n": 6, "s_exit_n": 8,
    "max_total_loss_pct": 5.0, "daily_loss_limit_pct": 3.0,
    "max_fresh_h": 12.0, "fee_pct": 0.0008,
    "funding_rate_hour": 0.0001,
    "permissions": ["spot_buy"],
    "budget_currency": "IRT", "budget_mode": "all",
    "budget_amount": 250.0,
}
non_effect = []
for k, v in behavioral.items():
    h = AC.config_hash({k: v})
    if h == h0:
        non_effect.append(k)
check("همهٔ ۲۷ کلید رفتاری حساس (هش تغییر کند)",
      not non_effect, str(non_effect))

print("C2) کلیدهای نمایشی/غیررفتاری → هش بی‌تغییر")
for k, v in {"ui_lang": "fa", "report_email": "x@y.z",
             "theme": "dark", "note": "whatever"}.items():
    # کلید ناشناخته «کنار پیش‌فرض‌ها» — نباید هش را عوض کند
    check(f"کلید غیررفتاری {k!r} اثری ندارد",
          AC.config_hash({**AC.DEFAULTS, k: v}) == h0)

print("C3) ترتیب کلیدها در هش بی‌اثر (sort_keys)")
ha = AC.config_hash({"risk_pct": 1.0, "entry_n": 24})
hb = AC.config_hash({"entry_n": 24, "risk_pct": 1.0})
check("هش مستقل از ترتیب کلیدها", ha == hb)

print("C4) اعتبارسنجی سخت — خارج از محدوده/نوع")
bads = [
    {"entry_n": 0}, {"entry_n": 501}, {"exit_n": -3},
    {"s_entry_n": "x"}, {"s_exit_n": 1.5},
    {"risk_pct": 0}, {"risk_pct": 150.0},
    {"max_order_pct": -1}, {"max_exposure_pct": 200.0},
    {"fee_pct": 0.5}, {"max_fresh_h": -2},
    {"daily_loss_limit_pct": 500.0},
    {"permissions": ["hack"]}, {"permissions": "spot_buy"},
]
rejected = []
for bad in bads:
    try:
        AC.validate_struct({**AC.DEFAULTS, **bad})
    except ValueError:
        rejected.append(list(bad)[0])
check(f"همهٔ {len(bads)} پیکربندی نامعتبر رد شدند",
      len(rejected) == len(bads),
      f"رد‌شده={len(rejected)}/{len(bads)}")
check("پیکربندی پیش‌فرض معتبر است",
      AC.validate_struct(AC.DEFAULTS) is True)

print("C5) TradeEngine: نامعتبر → fail-fast قبل از هر چرخه")
from auto_trader import TradeEngine


class C:
    def wallets_list(self, w="spot"):
        return {"wallets": []}

    def stats(self, s):
        return {"stats": {"last_price": None}}

    def normalize_order(self, m, p, a):
        return float(p), float(a)

    def min_order_value(self, c):
        return 10.0

    def margin_markets(self):
        return {"markets": []}


blocked = []
for bad in ({"entry_n": 0}, {"fee_pct": 0.9},
            {"permissions": ["nope"]}):
    try:
        TradeEngine(C(), tempfile.mkdtemp(prefix="p8x_"),
                     cfg={"market_pref": "USDT", **bad})
    except ValueError:
        blocked.append(list(bad)[0])
check("Engine با پیکربندی نامعتبر ساخته نمی‌شود (۳/۳)",
      len(blocked) == 3, str(blocked))

print("C6) hash در Engine ثبت و ماندگار است")
e = TradeEngine(C(), tempfile.mkdtemp(prefix="p8h_"),
                cfg={"market_pref": "USDT"})
h_engine = e._config_hash
h_cfg = AC.config_hash(e.cfg)
check("hash موتور == hash پیکربندی کاملش",
      h_engine == h_cfg,
      f"engine={h_engine[:10]} cfg={h_cfg[:10]}")
with e._lock:
    e._save_state()
import json as _j
st = _j.load(open(os.path.join(e.state_dir, "engine_state.json"),
                 encoding="utf-8"))
check("hash در state دیسک ماندگار",
      st.get("config_hash") == h_engine)

print("─" * 66)
print(f"نتیجهٔ PHASE 8: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
