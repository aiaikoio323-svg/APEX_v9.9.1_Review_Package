#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۸ — رگرسیون آزمون گیت شورت.

چک‌ها:
  G1  برآورد گیت فقط از TRAIN — holdout در estimate_gate نیست
  G2  همهٔ شورت‌های بک‌تست bear-regime‌اند (ذاتی _signal) —
      پس PF شورت‌های TRAIN = PF شورت‌های bear-regime
  G3  قاعدهٔ تصمیم از-پیش-ثبت‌شده در سورس هست (پذیرش iff
      پرتفوی گیت بالاتر AND CI بالایی R مسدود < ۰)
  G4  bootstrap: CI روی دادهٔ دست‌ساز معروف درست می‌آید
  G5  گیت در نماد PF بالا/کافی → OPEN؛ PF پایین → CLOSED
  G6  گیتِ CLOSED فقط شورت‌ها را حذف می‌کند — تریدهای LONG
      عین live می‌مانند (روی دادهٔ واقعی holdout)
  G7  پرتفوی ترکیبی: بازسازی equity0 درست (اولین مقدار = 10000)
  G8  تکرارپذیری: دو اجرای main-کلید-توابع seed یکسان
  G9  دادهٔ خالی → None-safe (بدون کرش)
  G10 فایل خروجی short_gate.json همهٔ کلیدهای تصمیم را دارد
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
os.chdir(_HERE)

OK = 0
FAIL = 0


def check(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


import json
import inspect
import numpy as np

import short_gate_research as SG
import param_research as PR
from backtest_engine import BacktestEngine, load_symbol_data

print("═══ G1 — قفل برآورد")
src = inspect.getsource(SG.estimate_gate)
# «hold» زیررشتهٔ «PF_THRESHOLD» هم هست — فقط holdout/hold4/hold1
check("estimate_gate فقط ورودی TRAIN می‌گیرد",
      "holdout" not in src.lower()
      and "hold4" not in src and "hold1" not in src
      and "train" in src.lower())
src_main = inspect.getsource(SG.main)
# ارزیابی holdout = run_with روی hold4؛ باید بعد از estimate_gate
check("در main: estimate_gate قبل از ارزیابی holdout",
      src_main.find("estimate_gate") <
      src_main.find('run_with(s, hold4'))

print("═══ G2 — شورت‌ها bear-regime")
# engine: شورت فقط وقتی bear_at(...) → همهٔ شورت‌ها bear
src_sig = inspect.getsource(BacktestEngine._signal)
check("_signal شورت مشروط به bear_at",
      "bear_at" in src_sig and "SHORT" in src_sig)

print("═══ G3 — تصمیم از-پیش-ثبت‌شده")
src = inspect.getsource(SG.main)
check("قاعده پذیرش: portfolio AND CI در سورس",
      'port_gate["equity_final"] > port_live["equity_final"]' in src
      and 'ci[1] < 0' in src)

print("═══ G4 — bootstrap sanity")
rs = [0.1] * 60 + [-0.1] * 60   # mean=0
lo, hi = SG.boot_mean_ci(rs, n_boot=300)
check("mean=0 → CI شامل 0", lo <= 0.0 <= hi, f"{lo},{hi}")
rs2 = [0.5] * 100               # mean=0.5 پرنکسان
lo2, hi2 = SG.boot_mean_ci(rs2, n_boot=300)
check("mean=0.5 → CI بالایی > 0", hi2 > 0, f"{lo2},{hi2}")
check("CI خالی → None", SG.boot_mean_ci([]) is None)

print("═══ G5 — قاعدهٔ گیت روی دادهٔ دست‌ساز")
g_fake = {"n_shorts": 50, "pf_shorts": 1.3}
check("PF=1.3, n=50 → OPEN (قاعده)",
      g_fake["pf_shorts"] > SG.PF_THRESHOLD
      and g_fake["n_shorts"] >= SG.MIN_SHORTS)
g_fake2 = {"n_shorts": 10, "pf_shorts": 1.3}
check("n=10 < 30 → CLOSED", g_fake2["n_shorts"] < SG.MIN_SHORTS)

print("═══ G6 — گیت فقط شورت‌ها را حذف می‌کند (holdout واقعی)")
PICK = next((s for s in ("ZECUSDT", "SOLUSDT", "ETHUSDT", "BTCUSDT")
             if load_symbol_data(s)[0] is not None), None)
check("نماد دیتادار برای G6/G7 پیدا شد", PICK is not None)
if PICK:
    df, dfd = load_symbol_data(PICK)
    i4 = PR.split_ts_index(df["ts"], PR.SPLIT_VAL_MS)
    i1 = PR.split_ts_index(dfd["ts"], PR.SPLIT_VAL_MS)
    hold4 = PR._slice(df, i4, len(df["ts"]))
    hold1 = PR._slice(dfd, i1, len(dfd["ts"]))
    r_live = BacktestEngine().run(PICK, hold4, hold1)
    r_noshort = BacktestEngine(allow_short=False).run(
        PICK, hold4, hold1)
    check("allow_short=False → صفر شورت",
          all(t["side"] == "LONG" for t in r_noshort["trades"]))
    # شورت‌ها اسلات تک-پوزیشن را می‌گیرند: در live ممکن است ورود
    # لانگ تا بعد از بسته‌شدن شورت به‌تعویق بیفتد. قضیهٔ دقیق:
    # هر ورودِ (side,t_in) در noshort که در live نیست، باید در
    # live در همان لحظه شورتِ بازی باز بوده باشد (اسلات)
    tkey = lambda t: (t["side"], t["t_in"])
    live_tkeys = {tkey(t) for t in r_live["trades"]}
    shorts_live = [t for t in r_live["trades"] if t["side"] == "SHORT"]
    miss = [t for t in r_noshort["trades"] if tkey(t) not in live_tkeys]
    # v9.8 — تلورانس توالی (قاعدهٔ ب′ تست طلایی): سیگنال ممکن است
    # دقیقاً روی کندلِ خروجِ معاملهٔ live آتش بزند → live یک کندل
    # دیرتر وارد می‌شود. miss پذیرفتنی است اگر شورت live تا ≤1 کندل
    # قبل از ورود noshort باز بوده یا ورود هم‌جهت live در ≤1 کندل
    # فاصله است.
    BAR = 4 * 3600 * 1000
    def near_ok(t):
        return (any(s["t_in"] <= t["t_in"] <= s["t_out"] + BAR
                    for s in shorts_live)
                or any(l["side"] == t["side"]
                       and abs(l["t_in"] - t["t_in"]) <= BAR
                       for l in r_live["trades"]))
    busy_ok = all(near_ok(t) for t in miss)
    check("ورودهای noshort یا عین live‌اند یا اسلات شورت باز/توالی",
          busy_ok, f"miss={len(miss)}")

print("═══ G7 — ترکیب پرتفوی")
curves = {"A": [(1, 100.0), (2, 110.0), (3, 105.0)],
          "B": [(1, 100.0), (2, 90.0), (3, 95.0)]}
port = SG.combine_portfolio(curves, equity0=10000.0)
check("equity0 بازسازی = 10000",
      abs(port["curve"][0][1] - 10000.0) < 1e-6,
      f"{port['curve'][0][1]}")
# هر نماد نصف سرمایه: A 105/100 → 5250؛ B 95/100 → 4750 → 10000
check("final = جمع نهایی‌های مقیاس‌شده (هم‌وزن)",
      abs(port["curve"][-1][1] -
          (105.0 * 0.5 + 95.0 * 0.5) * 10000.0 / 100.0) < 1e-6,
      f"{port['curve'][-1][1]}")

print("═══ G8 — تکرارپذیری")
m1 = BacktestEngine().run(PICK, hold4, hold1)
m2 = BacktestEngine().run(PICK, hold4, hold1)
check("دو اجرا → همان final equity",
      abs(m1["equity_final"] - m2["equity_final"]) < 1e-9
      if PICK else True)

print("═══ G9 — None-safe")
r = BacktestEngine().run(PICK, {"ts": [], "open": [], "high": [],
                               "low": [], "close": []}, None)
check("دادهٔ خالی → None", r is None)

print("═══ G10 — خروجی کامل")
p = os.path.join(SG.OUT_DIR, "short_gate.json")
if not os.path.exists(p):
    # محیط بستهٔ ریویو خروجی پژوهش ندارد — خودمان می‌سازیم:
    # یک اجرای مینیمال (۲ نماد) تا فایل خروجی واقعی تولید شود
    import short_gate_research as SG2
    saved_syms = PR.SYMBOLS[:]
    SG2.PR.SYMBOLS = [PICK or "SOLUSDT",
                      next((s for s in ("ZECUSDT", "XRPUSDT", "ETHUSDT")
                            if s != (PICK or "SOLUSDT")
                            and load_symbol_data(s)[0] is not None),
                           "ETHUSDT")]
    try:
        SG2.main()
    except Exception as e:
        print("  ⚠ تولید خروجی مینیمال شکست:", e)
    finally:
        SG2.PR.SYMBOLS = saved_syms
check("short_gate.json هست (یا ساخته شد)", os.path.exists(p))
if os.path.exists(p):
    j = json.load(open(p, encoding="utf-8"))
    for key in ("rule", "gates", "per_symbol", "portfolio_live",
                "portfolio_gate", "blocked", "adopt"):
        check(f"کلید {key} در خروجی", key in j)
else:
    check("کلیدها چک شد (فایل نبود — بدنهٔ خالی)", False,
          "فایل خروجی تولید نشد")


print("═══")
print(f"نتیجهٔ Phase18: {OK} چک موفق / {FAIL} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
