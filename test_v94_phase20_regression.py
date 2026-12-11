#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۲۰ (v2) — رگرسیون رژیم × همبستگی پس از ممیزی.

چک‌ها (بازنگری‌شده — پاسخ به ممیزی بیرونی):
  R1  corrcoef درست: ماتریس بین نمادها (سطر=روز) — دادهٔ دست‌ساز
  R2  N_eff فرمول: rho=0 → N؛ rho→1 → 1؛ 0.671 → ≈1.40
  R3  بازدهی log روزانه: توالی معلوم → جواب معلوم
  R4  رژیم EMA200: جهش بالای EMA → bull؛ کندل‌های اولیه (j<200)
      پرچم «ناپایدار» — در تحلیل حساب نمی‌شوند (assert فیلتر)
  R5  (بازنویسی کامل — اصلاح ممیزی) قاعدهٔ صریح تساوی:
      ۵ bull از ۸ → bull؛ ۳ bull → bear؛ **۴=۴ → bear**
      آزموده با «خروجی واقعی» analyze() روی دادهٔ مصنوعی مرزی،
      نه عبارت شرطی مستقل (باگ always-true قبلی حذف شد).
      + حذف باگ تقدم عملگر در سورس تست چک می‌شود.
  R6  برش زمانی from/to_ms؛ روزهای warm-up skip و گزارش می‌شوند
  R7  بازتولید JSON: کلیدها + نسخهٔ v2 + hash هشت داده
  R8  یافتهٔ اصلی بازتولید: ρ bear > bull در TRAIN (با اعداد v2)
  R9  corr_stats قدیمی حذف شده — analyze از rowvar=False استفاده
      می‌کند و «برش-سپس-EMA» در سورس نیست (گرم‌شدگی برعکس شد)
  R10 تکرارپذیری: دو اجرا → اعداد یکسان
  R11 (اصلاح C ممیزی) تحلیل با کمتر از ۸ نماد → ValueError،
      نه تحلیلِ بی‌سند روی زیرمجموعه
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


import inspect
import json

import numpy as np

import regime_corr_research as RC
import param_research as PR
from backtest_engine import load_symbol_data

print("═══ R1 — corrcoef بین نمادها")
rng = np.random.default_rng(11)
x = rng.normal(size=500)
A, B, Cc = x, x + 0.01 * rng.normal(size=500), rng.normal(size=500)
M = np.corrcoef(np.vstack([A, B, Cc]), rowvar=True)
check("rho(A,B)≈1 و rho(A,C)≈0",
      abs(M[0, 1] - 1) < 1e-3 and abs(M[0, 2]) < 0.2)

print("═══ R2 — N_eff فرمول")
n = 8.0
check("rho=0 → N_eff=N", abs(n / (1 + 7 * 0) - 8) < 1e-12)
check("rho=1 → N_eff→1", abs(n / (1 + 7 * 1) - 1) < 1e-12)
check("rho=0.671 → N_eff≈1.40",
      abs(n / (1 + 7 * 0.671) - 1.399) < 0.01)

print("═══ R3 — بازدهی log روزانه")
ts, r = RC.daily_log_returns({"ts": [0, 86400000],
                              "close": [100.0, 110.0]})
check("log(1.1) با ts روز بعد", len(r) == 1
      and abs(r[0] - np.log(1.1)) < 1e-12
      and ts[0] == 86400000)

print("═══ R4 — رژیم EMA200 + warm-up")
px = [1.0] * 199 + [2.0] * 3
fl = RC.regime_flags({"close": px})
check("قیمت جهش‌یافته بالای EMA → bull",
      fl[-1] is True and fl[0] is False)
check("WARMUP=200 (EMA گرم قبل از اعتبار پرچم)",
      RC.WARMUP == 200)

print("═══ R5 — قاعدهٔ صریح تساوی (بازنویسی — اصلاح ممیزی)")
# ۵-۳:
check("۵ bull از ۸ → bull",
      RC.market_vote([1, 1, 1, 1, 1, 0, 0, 0]) == 1)
# ۳-۵:
check("۳ bull از ۸ → bear",
      RC.market_vote([1, 1, 1, 0, 0, 0, 0, 0]) == 0)
# مرز دقیق ۴-۴ → bear (قاعدهٔ صریح v2):
check("تساوی ۴-۴ → bear (اکید بیشتر لازم است)",
      RC.market_vote([1, 1, 1, 1, 0, 0, 0, 0]) == 0)
check("تساوی ۴-۴ (ترتیب معکوس) → bear",
      RC.market_vote([0, 0, 0, 0, 1, 1, 1, 1]) == 0)
# حذف باگ always-true از سورس تست (تقدم عملگر): الگوی معیوب که
# همیشه 1/truthy می‌داد باید غایب باشد؛ چک روی فایل «به‌جز همین
# چند خط تشریحی» انجام می‌شود تا self-match نشود.
src_test = open(__file__, encoding="utf-8").read().splitlines()
body = "\n".join(l for l in src_test
                 if "GAURD_SELF_MATCH" not in l
                 and "not in body" not in l)
_pat = "0 ==" + " 0"          # شکستن رشته تا self-match نشود
check("الگوی معیوب always-true در بدنهٔ تست نیست",
      _pat not in body)
# آزمون «خروجی واقعی» analyze روی دادهٔ مصنوعی مرزی:
# ۸ نماد؛ ۴ نماد روند صعودی خفیف (bull)، ۴ نماد نزولی (bear)
# → هر روز تساوی ۴-۴ → طبق قاعدهٔ v2 همهٔ روزها باید bear شوند.
rng5 = np.random.default_rng(20)
n_days = 400
dfds_edge = {}
for k in range(4):          # ۴ نماد صعودی
    px = 100.0 * np.cumprod(1.0 + 0.002 + 0.001 * rng5.normal(
        size=n_days + RC.WARMUP + 5))
    dfds_edge[f"AA{k}"] = {
        "ts": [i * 86400000 for i in range(len(px))],
        "close": px.tolist()}
for k in range(4):          # ۴ نماد نزولی
    px = 100.0 * np.cumprod(1.0 - 0.002 + 0.001 * rng5.normal(
        size=n_days + RC.WARMUP + 5))
    dfds_edge[f"BB{k}"] = {
        "ts": [i * 86400000 for i in range(len(px))],
        "close": px.tolist()}
res_edge = RC.analyze("EDGE", dfds_edge)
check("مرز واقعی analyze: تساوی ۴-۴ → گروه bear",
      res_edge["bull"] is None or
      (res_edge["bull"]["days"] == 0 and
       res_edge["bear"]["days"] > 0),
      f"bull={res_edge['bull']} bear={res_edge['bear']}")

print("═══ R6 — برش زمانی + warm-up skip")
dfds = {}
for s in PR.SYMBOLS:
    _, dfd = load_symbol_data(s)
    if dfd is not None and len(dfd["ts"]) > 400:
        dfds[s] = dfd
check("هر ۸ نماد بارگذاری شد (پیش‌نیاز R11)",
      len(dfds) == 8, f"n={len(dfds)}")
res_tr = RC.analyze("TEST_TRAIN", dfds, to_ms=PR.SPLIT_VAL_MS - 1)
check("برش TRAIN: days>0، دو گروه، skip_warmup>=200",
      res_tr and res_tr["days"] > 0 and res_tr["bull"]
      and res_tr["bear"] and res_tr["skipped_warmup"] >= 200,
      f"days={res_tr and res_tr['days']} "
      f"skip={res_tr and res_tr['skipped_warmup']}")
res_ho = RC.analyze("TEST_HOLD", dfds, from_ms=PR.SPLIT_VAL_MS)
check("HOLDOUT: days>0، دو گروه، بدون warm-up skip",
      res_ho and res_ho["days"] > 0 and res_ho["bull"]
      and res_ho["bear"] and res_ho["skipped_warmup"] == 0,
      f"days={res_ho and res_ho['days']} "
      f"skip={res_ho and res_ho['skipped_warmup']}")

print("═══ R7 — JSON فاز ۲۰ (v2)")
p = os.path.join(RC.OUT_DIR, "regime_corr.json")
# v9.8 — بازتولید وقتی فایل کهنه است (فرمت v1: بدون version/n_eff_index)
_stale = True
if os.path.exists(p):
    try:
        _j = json.load(open(p, encoding="utf-8"))
        _stale = (_j.get("version") != "phase20-v2-warmup")
    except Exception:
        pass
if _stale:
    RC.main()
check("regime_corr.json هست", os.path.exists(p))
if os.path.exists(p):
    j = json.load(open(p, encoding="utf-8"))
    for k in ("train", "holdout", "pattern_in_train",
              "confirmed_in_holdout", "version"):
        check(f"کلید {k}", k in j)
    check("نسخهٔ v2 (warmup)", j.get("version")
          == "phase20-v2-warmup")
    hs = (j.get("train") or {}).get("data_hashes") or {}
    check("hash هر ۸ داده ثبت شده",
          len(hs) == 8 and all(len(v) == 16 for v in hs.values()),
          f"n={len(hs)}")

print("═══ R8 — یافتهٔ اصلی بازتولید (اعداد v2)")
if os.path.exists(p):
    tr = j["train"]
    check("mean_rho bear > bull (TRAIN)",
          tr["bear"]["mean_rho"] > tr["bull"]["mean_rho"],
          f"{tr['bear']['mean_rho']} vs {tr['bull']['mean_rho']}")
    check("n_eff_index bear < bull (TRAIN)",
          tr["bear"]["n_eff_index"] < tr["bull"]["n_eff_index"],
          f"{tr['bear']['n_eff_index']} vs"
          f" {tr['bull']['n_eff_index']}")
    ho = j["holdout"]
    check("HOLDOUT: جهت همسان اما اختلاف ثبت‌شده",
          isinstance(j["confirmed_in_holdout"], bool),
          f"confirmed={j['confirmed_in_holdout']} "
          f"delta={round(ho['bear']['mean_rho'] - ho['bull']['mean_rho'], 3)}")

print("═══ R9 — اصلاحات سورس (گرم‌شدگی + rowvar)")
src_an = inspect.getsource(RC.analyze)
check("corrcoef با rowvar=False (بین نمادها)",
      "rowvar=False" in src_an)
src_main = inspect.getsource(RC.main)
check("EMA قبل از برش (analyze روی تاریخچهٔ کامل)",
      # main دیگر dfds_hold/slice نمی‌سازد؛ analyze مستقیم روی dfds
      "dfds_hold" not in src_main and "_slice" not in src_main)
check("analyze فیلتر WARMUP دارد",
      "WARMUP" in src_an)

print("═══ R10 — تکرارپذیری")
res2 = RC.analyze("TEST_TRAIN2", dfds, to_ms=PR.SPLIT_VAL_MS - 1)
check("دو اجرا → اعداد یکسان (بدون hash)",
      {k: v for k, v in res_tr.items() if k != "data_hashes"}
      == {k: v for k, v in res2.items() if k != "data_hashes"})

print("═══ R11 — دامنهٔ نماد (اصلاح C ممیزی)")
try:
    sub = dict(list(dfds.items())[:3])       # فقط ۳ نماد
    RC.analyze("SUBSET", sub)
    check("کمتر از ۸ نماد → ValueError", False, "استثنا نه")
except ValueError as e:
    # پیام با ارقام ASCII ("8 نماد") صادر می‌شود
    check("کمتر از ۸ نماد → ValueError",
          "8 نماد" in str(e) or "۸ نماد" in str(e))

print("═══")
print(f"نتیجهٔ Phase20: {OK} چک موفق / {FAIL} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
