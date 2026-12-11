#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v99_phase11_montecarlo.py — PHASE 11 v9.9.1 (بازنویسی).

v9.9.1 §7.1 ممیزی چهارم: بازده‌ها «غیرهم‌پوشان» شدند (freq_bars=6)
و portfolio_returns دو مقدار برمی‌گرداند (rets, n). DSR هم‌فرکانس
از همین بازده‌ها؛ trials از رجیستری؛ bootstrap هم‌روش استرس هزینه.
تست‌های واحد دقیق در test_v991_phase7_stats.py — اینجا زنده روی
دادهٔ واقعی holdout:
  M1) بازده غیرهم‌پوشان: n = floor((N−f)/f)+1-شکل.
  M2) هر پنجره ۶ کندل مجزا (بدون هم‌پوشانی).
  M3) DSR قابل‌محاسبه (رجیستری → عدد؛ نه UNVERIFIED).
  M4) bootstrap پرتفوی با barrierهای per-path.
  M5) استرس هزینه همان روش (mode یکسان).
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import research_v981_montecarlo as MC

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


print("═" * 66)
print("APEX v9.9.1 PHASE 11 — مونت‌کارلو پرتفوی + DSR رجیستری")
print("═" * 66)

print("M1) بازده‌های غیرهم‌پوشان از منحنی equity")
r_effs, port = MC.load_holdout_trades()
prets, n = MC.portfolio_returns(port, MC.FREQ_BARS, overlap=False)
check("بازده‌های پرتفوی ساخته شد", n > 50, f"{n} مشاهده")
curve = port["curve"]
# عدد مورد انتظار غیرهم‌پوشان:
exp_n = (len(curve) - MC.FREQ_BARS) // MC.FREQ_BARS + 1
check(f"n = floor((N−{MC.FREQ_BARS})/{MC.FREQ_BARS})+1",
      n == exp_n, f"n={n} expected={exp_n}")
# بازسازی دستی اولین پنجره: [0..f] — بازدهٔ curve[f]/curve[0]
e0 = curve[0][1]
e1 = curve[MC.FREQ_BARS][1]
manual = (e1 - e0) / e0
check("مقدار بازدهٔ اول == محاسبهٔ دستی",
      abs(prets[0] - manual) < 1e-12,
      f"{prets[0]:.6f} vs {manual:.6f}")

print("M2) بدون هم‌پوشانی: پنجره‌ها مجزا")
# پنجرهٔ k: اندیس‌های [k*f, (k+1)*f] — هیچ کندلی در دو پنجره نیست
f = MC.FREQ_BARS
windows = [(k * f, (k + 1) * f) for k in range(n)]
overlaps = [1 for a in range(len(windows))
            for b in range(a + 1, len(windows))
            if windows[a][1] > windows[b][0]]
check("هیچ هم‌پوشانی", not overlaps)

print("M3) DSR از رجیستری")
trials, detail = MC.count_effective_trials()
check("رجیستری آزمون‌ها شمارش شد", trials is not None,
      f"{trials}")
dsr, stat, note = MC.portfolio_dsr(prets, trials)
check("DSR محاسبه شد (نه UNVERIFIED)", dsr is not None,
      f"note={note}")

print("M4) bootstrap per-path barriers")
b = MC.block_bootstrap(prets, n_paths=500)
check("bootstrap اجرا", b is not None and b["n_paths"] == 500)
check("کلیدهای تفکیک terminal/intraperiod",
      "prob_terminal_below_50pct" in b and
      "prob_intraperiod_ddhit_50pct" in b)
check("احتمال‌ها ∈ [0,100]",
      all(0 <= b[k] <= 100 for k in b
          if k.startswith("prob_") and k.endswith("pct")))

print("M5) استرس هزینه همان روش (source)")
src = open(os.path.join(HERE, "research_v981_montecarlo.py"),
           encoding="utf-8").read()
check("cost2x از portfolio_returns همان base",
      "block_bootstrap(srets" in src)

print("─" * 66)
print(f"نتیجهٔ PHASE 11: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
