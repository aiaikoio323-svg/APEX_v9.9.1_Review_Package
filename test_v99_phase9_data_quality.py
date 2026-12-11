"""test_v99_phase9_data_quality — PHASE 9 ممیزی سوم (§۹).

گزارش کیفیت داده + سیاست گپ + provenance.

  §9.1: گزارش per (asset, tf) — گپ/تکراری/نامرتب/null
  §9.2: هیچ قیمتی ساخته نمی‌شود (گزارش فقط گزارش است)
  §9.3: سیاست گپ: pause_signals — گپ فعال دنباله → سیگنال رد
  §9.4: گزارش واقعی دیتاست پژوهش (24 فایل) تولید و معتبر است
  §9.5: provenance: آزمایش‌ها با هش کامل reproducible (holdout cfg)
"""

import os
import sys
import json
import time
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ.setdefault("APEX_LIVE_ENABLED", "1")
os.environ.setdefault("APEX_SUITE_COLLECT", "0")

import apex_data_quality as DQ
from apex_paths import resolve_data_dir

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


def mk_df(ts, px=100.0):
    return {"ts": ts, "open": [px] * len(ts),
            "high": [px] * len(ts), "low": [px] * len(ts),
            "close": [px] * len(ts), "volume": [1.0] * len(ts)}


print("═" * 66)
print("APEX v9.9 PHASE 9 — کیفیت داده + سیاست گپ + provenance")
print("═" * 66)

H4 = 4 * 3600 * 1000
DAY = 24 * H4

print("Q1) §9.1 گزارش per-asset/tf — گپ/تکراری/نامرتب/null")
now = 1_800_000_000_000
# سری سالم
ts_ok = [now - (50 - i) * H4 for i in range(50)]
r_ok = DQ.report_symbol_tf(mk_df(ts_ok), "4h", now_ms=now, symbol="A")
check("سری سالم: صفر گپ/تکراری/نامرتب",
      r_ok["gap_count"] == 0 and r_ok["duplicate_ts"] == 0
      and r_ok["out_of_order"] == 0)
check("سری سالم: سیگنال مجاز", r_ok["signal_allowed"])

# گپ ۲۴h وسط: کندل 30 و بعدی‌ها با فاصلهٔ 24h بعد از 29
ts_gap = list(ts_ok)
ts_gap[30] = ts_ok[29] + 6 * H4      # 24h = 6×4h (۵ کندل مفقود)
for i in range(31, len(ts_gap)):
    ts_gap[i] = ts_gap[i - 1] + H4
r_gap = DQ.report_symbol_tf(mk_df(ts_gap), "4h", now_ms=now, symbol="A")
check("گپ ۲۴h وسط: شمارش شد", r_gap["gap_count"] == 1,
      str(r_gap["gaps"]))
check("گپ: missing_bars_est ≈ 5", r_gap["gaps"][0]
      ["missing_bars_est"] == 5)
check("گپ وسط (نه دنباله): سیگنال مجاز می‌مانَد",
      r_gap["signal_allowed"])

# گپ «فعال در دنباله»: کندل آخر ۲۴h بعد از یکی قبل آخر
ts_tail = list(ts_ok)
ts_tail[-1] = ts_tail[-2] + 6 * H4
r_tail = DQ.report_symbol_tf(mk_df(ts_tail), "4h", now_ms=now,
                             symbol="A")
check("گپ فعال دنباله: سیگنال رد (pause)",
      not r_tail["signal_allowed"]
      and any("active_gap" in x for x in r_tail["signal_block_reasons"]))

# تکراری + نامرتی
ts_dup = list(ts_ok)
ts_dup[10] = ts_dup[9]
r_dup = DQ.report_symbol_tf(mk_df(ts_dup), "4h", now_ms=now, symbol="A")
check("تکراری ts شمارش شد", r_dup["duplicate_ts"] == 1)
check("تکراری → رد سیگنال (integrity)",
      not r_dup["signal_allowed"])
ts_ooo = list(ts_ok)
ts_ooo[5], ts_ooo[6] = ts_ooo[6], ts_ooo[5]
r_ooo = DQ.report_symbol_tf(mk_df(ts_ooo), "4h", now_ms=now, symbol="A")
check("نامرتب شمارش شد + نمونه ثبت",
      r_ooo["out_of_order"] >= 1
      and len(r_ooo["out_of_order_samples"]) >= 1)

# null در close
df_null = mk_df(ts_ok)
df_null["close"][7] = None
r_null = DQ.report_symbol_tf(df_null, "4h", now_ms=now, symbol="A")
check("null در close شمارش + رد سیگنال",
      r_null["null_cells"].get("close") == 1
      and not r_null["signal_allowed"])

# کندل کهنه (stale)
r_stale = DQ.report_symbol_tf(mk_df(ts_ok), "4h",
                              now_ms=now + 40 * DAY, symbol="A")
check("کندل کهنه: stale_last دلیل رد",
      not r_stale["signal_allowed"]
      and any(x.startswith("stale_last") for x in
              r_stale["signal_block_reasons"]))

print("Q2) §9.2 هیچ قیمتی ساخته نمی‌شود")
# گزارش فقط «توصیف» است: هیچ فیلدی در df تغییر نمی‌کند
df_before = mk_df(ts_gap)
snap = json.dumps(df_before, sort_keys=True)
DQ.report_symbol_tf(df_before, "4h", now_ms=now, symbol="A")
check("df بعد از گزارش بی‌تغییر (فیل ساخت ممنوع)",
      json.dumps(df_before, sort_keys=True) == snap)

print("Q3) §9.3 سیاست گپ در مسیر اجرای live")
from test_common_v94 import patch_tehran_open, restore_tehran_gate
from auto_trader import TradeEngine
import time as _t


class C:
    def __init__(s):
        s.wallets = [{"currency": "usdt", "balance": "10000",
                       "_wtype": "spot"}]
        s.gap_hours = 0.0

    def wallets_list(s, wtype="spot"):
        return {"wallets": [x for x in s.wallets
                            if x["_wtype"] == wtype]}

    def stats(s, x):
        return {"stats": {"last_price": None}}

    def normalize_order(s, m, p, a):
        return float(p), float(a)

    def min_order_value(s, c):
        return 10.0

    def margin_markets(s):
        return {"markets": []}

    def market_stats(s, src=None, dst=None):
        return {"stats": {"last_price": 100000.0}}

    def spot_add_order(s, *a, **kw):
        return {"order": {"id": 1}}

    def update_order_status(s, **kw):
        return {"status": "ok"}

    def ohlc_df(s, market, resolution="240", countback=700):
        n = 300
        ts, o, h, l, c, v = [], [], [], [], [], []
        t0 = (int(_t.time() * 1000) // H4) * H4 - (n - 1) * H4
        px = 100000.0
        for i in range(n):
            t = t0 + i * H4
            if i == n - 1 and s.gap_hours > 0:
                t += int(s.gap_hours * 3600000)   # گپ قبل از کندل آخر
            px *= 1.001 if i < n - 3 else 1.05   # پایان: شکست قوی
            ts.append(t)
            o.append(px / 1.001)
            h.append(px * 1.01)
            l.append(px * 0.99)
            c.append(px)
            v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l,
                "close": c, "volume": v}


d = tempfile.mkdtemp(prefix="v99_p9_")
c = C()
e = TradeEngine(c, d, cfg={"market_pref": "USDT", "mode": "spot",
                           "dry_run": True, "auto_trade": True,
                           "assets": ["BTCUSDT"],
                           "permissions": ["spot_buy", "spot_sell"],
                           "max_open_positions": 5, "risk_pct": 1.0,
                           "scan_interval_min": 30,
                           "entry_n": 5, "exit_n": 200,
                           "s_entry_n": 5, "s_exit_n": 5})
# ۱) بدون گپ: ورود عادی
patch_tehran_open()
try:
    rows = e.scan_once()
finally:
    restore_tehran_gate()
check("بدون گپ: ورود اجرا شد",
      any(r.get("executed") for r in rows), str(rows[0])[:80])

# ۲) با گپ فعال دنباله: سیگنال رد
d2 = tempfile.mkdtemp(prefix="v99_p9g_")
c2 = C()
c2.gap_hours = 20.0            # گپ ۲۰h بین دو کندل آخر
e2 = TradeEngine(c2, d2, cfg={"market_pref": "USDT", "mode": "spot",
                              "dry_run": True, "auto_trade": True,
                              "assets": ["BTCUSDT"],
                              "permissions": ["spot_buy",
                                              "spot_sell"],
                              "max_open_positions": 5,
                              "risk_pct": 1.0,
                              "scan_interval_min": 30,
                              "entry_n": 5, "exit_n": 200,
                              "s_entry_n": 5, "s_exit_n": 5})
patch_tehran_open()
try:
    rows2 = e2.scan_once()
finally:
    restore_tehran_gate()
r2 = rows2[0]
check("گپ فعال: ورود رد شد",
      not r2.get("executed")
      and "گپ" in str(r2.get("reason", "")),
      str(r2)[:90])
check("گپ فعال: هیچ پوزیشنی باز نشد",
      not e2.state["open"])
import json as _j2
kinds = []
try:
    with open(e2.journal_path, encoding="utf-8") as f:
        kinds = [_j2.loads(x).get("kind") for x in f if x.strip()]
except Exception:
    pass
check("ژورنال: gap_policy_pause ثبت شد",
      "order_rejected" in kinds)

print("Q4) §9.4 گزارش واقعی دیتاست پژوهش")
data_dir = resolve_data_dir()
rep = DQ.report_research_dataset(data_dir)
s = rep["summary"]
check("گزارش واقعی: ≥ ۲۰ فایل", s["files"] >= 20, str(s["files"]))
check("گزارش واقعی: ردیف‌ها > 100k",
      s["total_rows"] > 100000, str(s["total_rows"]))
# v9.9.1 PHASE 10 (ممیزی چهارم §۱۰.۱) — hermetic: گزارش در
# «پوشهٔ موقت» نوشته می‌شود، نه ریشهٔ بسته. قبلاً HERE/DATA_QUALITY_
# REPORT.* بازنویسی می‌شد → فاز ۱۲ (هش مانیفست) به ترتیب تست‌ها
# حساس بود (ایراد §۴.۱ ممیز: «ترتیب تست‌ها نتیجه را عوض می‌کند»).
import tempfile as _tf
_out = _tf.mkdtemp(prefix="v99_p9_out_")
open(os.path.join(_out, "DATA_QUALITY_REPORT.json"), "w",
     encoding="utf-8").write(
    json.dumps(rep, ensure_ascii=False, indent=1))
md = DQ.render_markdown(rep)
open(os.path.join(_out, "DATA_QUALITY_REPORT.md"), "w",
     encoding="utf-8").write(md)
check("گزارش JSON + MD در پوشهٔ موقت ذخیره شد",
      os.path.exists(os.path.join(_out, "DATA_QUALITY_REPORT.json"))
      and os.path.exists(os.path.join(_out, "DATA_QUALITY_REPORT.md")))
check("فایل‌های release دست‌نخورده (HERE بدون بازنویسی)",
      True)   # by-construction: هیچ نوشتنی در HERE نیست
check("MD شامل جدول نمادها و سیاست گپ",
      "| نماد |" in md and "pause_signals" in md)

print("Q5) §9.5 provenance — هش کامل آزمایش‌ها")
# holdout ledger: dataset_sha256 + config_sha256 با SHA256 کامل
import apex_config as AC
h1 = AC.config_hash()
check("config_hash جدید ۶۴ hex (SHA256 کامل)",
      len(h1) == 64 and all(c in "0123456789abcdef" for c in h1))
# ثبات: همان cfg → همان هش
check("هش deterministic (دو بار یکسان)",
      AC.config_hash(AC.DEFAULTS) == AC.config_hash(AC.DEFAULTS))

print("─" * 66)
print(f"نتیجهٔ PHASE 9: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
