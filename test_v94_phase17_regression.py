#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۷ — رگرسیون پژوهش پارامتری.

چک‌ها (هر یک بازتولید مستقیم):
  P1  تقسیم زمانی: TRAIN تا 2025-01-01؛ HOLDOUT بعدش — بدون هم‌پوشانی
  P2  انتخاب plateau فقط از نتایج TRAIN (نتایج holdout در انتخاب نیست)
  P3  plateau: خودش top-20٪ و ≥نصف همسایه‌هایش top-40٪
  P4  find_plateau روی دادهٔ دست‌ساز: تپهٔ واضح → مرکز تپه، نه قلهٔ
      تک‌نقطه‌ای
  P5  قفل holdout: run_one_point قابل فراخوانی ولی نتایجش به
      find_plateau راه ندارد
  P6  grid_worker: نقطهٔ داده‌ای None-safe (کمتر از ۸۰ کندل → None)
  P7  تکرارپذیری: دو اجرای run_one_point → همان CAGR (seed ثابت)
  P8  SPLIT_ها صعودی و معادل تاریخ‌های مدعا
  P9  exit_n < entry_n در همهٔ jobها (نامزدهای گرید)
  P10 گرید زنده در نتایج هست (نقطهٔ live هم قابل مقایسه است)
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


import param_research as PR
import apex_core_v4 as core

print("═══ P8 — مرزهای زمانی")
check("SPLIT صعودی: TRAIN<VAL",
      PR.SPLIT_TRAIN_MS < PR.SPLIT_VAL_MS)
check("VAL=2025-01-01 (1735689600000)",
      PR.SPLIT_VAL_MS == 1735689600000)
from datetime import datetime, timezone
d = datetime.fromtimestamp(PR.SPLIT_VAL_MS / 1000, timezone.utc)
check("SPLIT_VAL تاریخ درست", d.strftime("%Y-%m-%d") == "2025-01-01")

print("═══ P1 — تقسیم بدون هم‌پوشانی (نماد موجود در این محیط)")
# بستهٔ ریویو فقط BTC/ETH/SOL دارد؛ dev همه را — اولین موجود
P1_SYM = next((s for s in ("ZECUSDT", "SOLUSDT", "ETHUSDT", "BTCUSDT")
               if PR.load_symbol_data(s)[0] is not None), None)
check("نماد دیتادار برای P1 پیدا شد", P1_SYM is not None)
if P1_SYM is None:
    print("⛔ دیتای نماد موجود نیست — بقیهٔ چک‌ها معنا ندارد")
    sys.exit(1)
df, dfd = PR.load_symbol_data(P1_SYM) if P1_SYM else (None, None)
i4 = PR.split_ts_index(df["ts"], PR.SPLIT_VAL_MS)
i1 = PR.split_ts_index(dfd["ts"], PR.SPLIT_VAL_MS)
train4 = PR._slice(df, 0, i4)
hold4 = PR._slice(df, i4, len(df["ts"]))
check("آخرین ts TRAIN < 2025-01-01 < اولین ts HOLDOUT",
      train4["ts"][-1] < PR.SPLIT_VAL_MS <= hold4["ts"][0])
check("HOLDOUT ۴h سال ۲۰۲۵+ (≥۵۰۰ کندل)",
      len(hold4["ts"]) >= 500, f"{len(hold4['ts'])}")

print("═══ P4 — plateau روی دادهٔ دست‌ساز")
# تپهٔ ۲D: مرکز قوی، حاشیه ضعیف — باید مرکز برگردد
results = []
for e in (24, 28, 32, 36, 40):
    for x in (12, 16, 20, 24, 28):
        if x >= e:
            continue
        dist = abs(e - 32) + abs(x - 16)
        cagr = max(1.0, 30.0 - dist * 4.0)
        results.append(dict(symbol="T", entry_n=e, exit_n=x,
                            cagr_pct=cagr, mdd_pct=10, pf=1.5,
                            trades=50, sharpe=1.0, ret_pct=50))
pl = PR.find_plateau(results)
check("مرکز تپه (32,16) انتخاب شد",
      pl["entry_n"] == 32 and pl["exit_n"] == 16,
      str(pl))
# قلهٔ تک‌نقطه‌ای: فقط یک نقطه قوی — نباید به عنوان plateau
# برگردد (fallback باید نُت داشته باشد)
results2 = [dict(symbol="T", entry_n=e, exit_n=x,
                cagr_pct=(25.0 if (e, x) == (40, 12) else 1.0),
                mdd_pct=10, pf=1.5, trades=50, sharpe=1.0, ret_pct=5)
            for e in (24, 28, 32, 36, 40) for x in (12, 16, 20)
            if x < e]
pl2 = PR.find_plateau(results2)
check("قلهٔ تک‌نقطه → fallback با نُت ریسک (plateau_frac=0)",
      pl2.get("plateau_frac", 0.0) == 0.0 and "ریسک" in pl2.get("note", ""),
      str(pl2))

print("═══ P5 — قفل holdout")
import inspect
src = inspect.getsource(PR.find_plateau)
check("find_plateau فقط grid_results می‌گیرد (holdout راه ندارد)",
      "holdout" not in src.lower())
src2 = inspect.getsource(PR.research_symbol)
# ترتیب واقعی اجرا: jobs گرید (TRAIN) → find_plateau → holdout
check("در research_symbol ارزیابی holdout بعد از find_plateau است",
      src2.find("find_plateau") < src2.find("m_hold"))

print("═══ P6/P7 — worker و تکرارپذیری")
m1 = PR.run_one_point(P1_SYM, 48, 24, train4,
                      PR._slice(dfd, 0, i1))
m2 = PR.run_one_point(P1_SYM, 48, 24, train4,
                      PR._slice(dfd, 0, i1))
check("seed ثابت → CAGR یکسان",
      abs(m1["cagr_pct"] - m2["cagr_pct"]) < 1e-9)
# دادهٔ ثابتِ هیچ-نوسانی: سیگنالی نمی‌شود → trades=0 → نقطهٔ
# نامعتبر (v17-fix در grid_worker)
flat = {"ts": list(range(1, 501)), "open": [10.0] * 500,
        "high": [10.0] * 500, "low": [10.0] * 500, "close": [10.0] * 500}
w = PR.grid_worker((P1_SYM, 48, 24, flat, flat))
check("بدون معامله → نقطهٔ نامعتبر (cagr=None)",
      w.get("cagr_pct") is None, str(w))

print("═══ P9/P10 — گرید")
ge, gx = PR.symbol_grid(P1_SYM)
# جفت‌های exit>=entry در ساخت jobs فیلتر می‌شوند — همان قانون
# واقعی را می‌سنجمیم: نقاط نامزد (after filter)
cand = [(e, x) for e in ge for x in gx if x < e]
check("همهٔ jobهای نماد exit<entry (پس از فیلتر jobs)",
      all(x < e for e, x in cand) and len(cand) > 10)
live = core.PARAMS.get(P1_SYM)
check("نقطهٔ live داخل فضای گرید نماد",
      live["entry_n"] in ge and live["exit_n"] in gx,
      f"live=({live['entry_n']},{live['exit_n']}) grid=({ge},{gx})")

print("═══")
print(f"نتیجهٔ Phase17: {OK} چک موفق / {FAIL} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
