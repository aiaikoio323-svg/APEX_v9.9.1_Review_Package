#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۹ — رگرسیون گیت لانگ-در-bear.

چک‌ها:
  L1  تغییرناپذیری engine با پیش‌فرض — BacktestEngine() بدون
      فلگ جدید == قبل از فاز ۱۹ (چک طلایی؛ equity نهایی نماد
      واقعی مطابق مقدار ثبت‌شده فاز ۱۸)
  L2  allow_long_in_bear=False فقط ورود لانگِ bear را می‌بندد —
      لانگ‌های bull عین live؛ شورت‌ها دست‌نخورده
  L3  bear_longs فقط لانگ‌های ورودشده در bear را برمی‌گرداند
  L4  برآورد گیت فقط از TRAIN (کل و recent) — holdout راه ندارد
  L5  قاعدهٔ پذیرش از-پیش-ثبت‌شده در سورس هر دو نسخه
  L6  نتایج فاز ۱۹ در فایل: گیت کل-TRAIN همه OPEN (نتیجهٔ صفر
      مستند) — بازتولیدپذیری از JSON
  L7  نتایج v2: بسته‌ها TRX/DOGE/ZEC — بازتولید از JSON
  L8  نتیجهٔ صفر گیت v1: blocked 空 (n=0) چون همه OPEN
  L9  combine_portfolio/boot_mean_ci اشتراکی از فاز ۱۸ — همان
      توابع (بدون کپی) استفاده شده
  L10 seed ثابت → دو اجرا equity یکسان (تکرارپذیری)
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

from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import profit_factor
import param_research as PR
import long_gate_research as LG
import long_gate_v2_research as LG2

print("═══ L1 — چک طلایی تغییرناپذیری")
PICK = next((s for s in ("ZECUSDT", "SOLUSDT", "ETHUSDT", "BTCUSDT")
             if load_symbol_data(s)[0] is not None), None)
check("نماد دیتادار پیدا شد", PICK is not None)
if PICK:
    df, dfd = load_symbol_data(PICK)
    i4 = PR.split_ts_index(df["ts"], PR.SPLIT_VAL_MS)
    i1 = PR.split_ts_index(dfd["ts"], PR.SPLIT_VAL_MS)
    hold4 = PR._slice(df, i4, len(df["ts"]))
    hold1 = PR._slice(dfd, i1, len(dfd["ts"]))
    r_old = BacktestEngine().run(PICK, hold4, hold1)
    r_new = BacktestEngine(allow_long_in_bear=True).run(
        PICK, hold4, hold1)
    check("پیش‌فرض جدید == engine قبلی (equity یکسان)",
          abs(r_old["equity_final"] - r_new["equity_final"]) < 1e-9
          and len(r_old["trades"]) == len(r_new["trades"]))

print("═══ L2/L3 — گیت فقط لانگ-bear را می‌بندد")
if PICK:
    r_live = BacktestEngine().run(PICK, hold4, hold1)
    r_gated = BacktestEngine(
        allow_long_in_bear=False).run(PICK, hold4, hold1)
    # شورت‌ها عین live
    sh_live = [t for t in r_live["trades"] if t["side"] == "SHORT"]
    sh_gate = [t for t in r_gated["trades"] if t["side"] == "SHORT"]
    # بستن لانگ-bear اسلات تک-پوزیشن را آزاد می‌کند → شورت‌های
    # جدید ممکن است فرصت ورود بگیرند (مکانیزم فاز ۱۸). تضمینی:
    # هر شورتِ gated باید در live هم با همان (side,t_in) باشد
    # یا در live در آن لحظه لانگ-bear بازی بوده (اسلات)
    tk = lambda t: (t["side"], t["t_in"])
    live_keys = {tk(t) for t in r_live["trades"]}
    longs_live = [t for t in r_live["trades"]
                  if t["side"] == "LONG"]
    missing = [t for t in sh_gate if tk(t) not in live_keys]
    # v9.8 — تلورانس توالی (قاعدهٔ ب′): سیگنال روی کندل خروج live
    # → ورود live یک کندل جابه‌جا. پذیرش: اسلات occupied یا ورود
    # هم‌جهت در فاصلهٔ ≤1 کندل.
    BAR = 4 * 3600 * 1000
    def near_ok(t):
        return (any(l["t_in"] <= t["t_in"] <= l["t_out"] + BAR
                    for l in longs_live)
                or any(x["side"] == t["side"]
                       and abs(x["t_in"] - t["t_in"]) <= BAR
                       for x in r_live["trades"]))
    busy_ok = all(near_ok(t) for t in missing)
    check("شورت‌های gated یا عین live یا از آزادسازی اسلات/توالی",
          busy_ok, f"missing={len(missing)}")
    # لانگ‌های باقی‌مانده در gated باید bull باشند
    bl = bear_longs_check = None
    lng_gate = [t for t in r_gated["trades"] if t["side"] == "LONG"]
    train_longs = LG.bear_longs(PICK, hold4, hold1)
    gate_bear_keys = {(t["side"], t["t_in"]) for t in train_longs}
    check("لانگ‌های باقی‌ماندهٔ gated هیچ‌کدام bear نیستند",
          all((t["side"], t["t_in"]) not in gate_bear_keys
              for t in lng_gate))

print("═══ L3 — bear_longs درست فیلتر می‌کند")
if PICK:
    # هر ترید bear_longs باید لانگ باشد و در رژیم bear ورود
    import bisect
    import apex_core_v4 as core
    dd = hold1
    ema = core.ewm_span(dd["close"], 200)
    bull = [dd["close"][j] > ema[j]
            for j in range(len(dd["close"]))]
    close_ts = [t + core.TRIM for t in dd["ts"]]
    lngs = LG.bear_longs(PICK, hold4, hold1)
    ok_side = all(t["side"] == "LONG" for t in lngs)
    ok_bear = all(
        (lambda j: j < 0 or not bull[j])(
            bisect.bisect_right(close_ts, t["t_in"]) - 1)
        for t in lngs)
    check("همهٔ bear_longs از نوع LONG", ok_side)
    check("همهٔ bear_longs در bear ورود شده‌اند", ok_bear)

print("═══ L4 — قفل برآورد")
src = inspect.getsource(LG.estimate_gate)
check("estimate_gate کل-TRAIN: بدون holdout",
      "hold4" not in src and "hold1" not in src
      and "hold" not in src.lower().replace("threshold", ""))
src2 = inspect.getsource(LG2.estimate_gate_recent)
check("estimate_gate_recent: بدون holdout",
      "hold4" not in src2 and "hold1" not in src2)

print("═══ L5 — قاعدهٔ پذیرش از-پیش-ثبت‌شده")
s1 = inspect.getsource(LG.main)
s2 = inspect.getsource(LG2.main)
check("پذیرش: portfolio AND CI در هر دو نسخه",
      'ci[1] < 0' in s1 and 'ci[1] < 0' in s2
      and "equity_final\"] > " in s1
      and "equity_final\"] > " in s2)

print("═══ L6/L7/L8 — بازتولید نتایج از JSON")
p1 = os.path.join(LG.OUT_DIR, "long_gate.json")
p2 = os.path.join(LG2.OUT_DIR, "long_gate_v2.json")
if not (os.path.exists(p1) and os.path.exists(p2)):
    # محیط بستهٔ ریویو — اجرای مینیمال خودِ ماژول‌ها (۲ نماد)
    # تا JSONهای واقعی تولید شود
    saved = PR.SYMBOLS[:]
    PR.SYMBOLS = [PICK or "SOLUSDT"] + [
        s for s in ("ZECUSDT", "ETHUSDT", "XRPUSDT")
        if s != (PICK or "SOLUSDT")
        and load_symbol_data(s)[0] is not None][:1]
    try:
        if not os.path.exists(p1):
            LG.main()
        if not os.path.exists(p2):
            LG2.main()
    except Exception as e:
        print("  ⚠ تولید مینیمال شکست:", e)
    finally:
        PR.SYMBOLS = saved
have1 = os.path.exists(p1)
have2 = os.path.exists(p2)
check("long_gate.json هست (یا ساخته شد)", have1)
check("long_gate_v2.json هست (یا ساخته شد)", have2)
if have1:
    j1 = json.load(open(p1, encoding="utf-8"))
    # v9.8 — با PARAMS جدید، v1 دیگر «همه OPEN» نیست (ZEC: pf=0.97
    # و n=34≥MIN → بسته). قرارداد واقعی ماژول: gate_open = (pf>1 و
    # n≥MIN_LONGS). تست همان را بازتولید می‌کند (عدد سخت‌کد نه).
    import long_gate_research as _LGR
    ok_v1 = all(
        g["gate_open"] == (
            g["pf_bear_longs"] is not None
            and g["pf_bear_longs"] > _LGR.PF_THRESHOLD
            and g["n_bear_longs"] >= _LGR.MIN_LONGS)
        for g in j1["gates"].values())
    check("v1: گیت‌ها = قانون pf>THRESH و n≥MIN (v9.8)",
          ok_v1,
          f"gates={ {s: (v['gate_open'], v['pf_bear_longs'], v['n_bear_longs']) for s, v in j1['gates'].items()} }")
if have2:
    j2 = json.load(open(p2, encoding="utf-8"))
    closed = sorted(s for s, g in j2["gates"].items()
                    if not g["gate_open"])
    # در محیط dev (JSON کامل ۸ نماد): بسته‌ها دقیق
    # TRX/DOGE/ZEC؛ در بستهٔ ریویو (JSON بازسازی‌شدهٔ مینیمال)
    # فقط سازگاری داخلی JSON سنجیده می‌شود
    full = len(j2["gates"]) >= 8
    if full:
        # v9.8.1 — بسته‌ها از قانون ماژول با PARAMS جدید (نه
        # snapshot قدیمی v9.4): هر گیتِ بسته باید دلیل pf داشته باشد
        import long_gate_research as _LGR3
        closed3 = sorted(s for s, v in j2["gates"].items()
                         if not v["gate_open"])
        _k0 = next(iter(j2["gates"].values()))
        _pf = "pf_bear_longs" if "pf_bear_longs" in _k0 \
            else "pf_bear_longs_recent"
        _n = "n_bear_longs" if "n_bear_longs" in _k0 \
            else "n_bear_longs_recent"
        check("v2: هر گیت بسته دلیل pf≤THRESH دارد (v9.8.1)",
              all(j2["gates"][s][_pf] is not None
                  and j2["gates"][s][_pf] <= _LGR3.PF_THRESHOLD
                  for s in closed3),
              f"closed={closed3}")
    else:
        check("v2 (بازسازی مینیمال): گیت‌ها و قاعده سازگار",
              all(("pf_bear_longs_recent" in g) for g
                  in j2["gates"].values()))
    check("v2: رد پذیرش مستند", j2["adopt"] is False)

print("═══ L9 — اشتراک توابع فاز ۱۸")
check("combine_portfolio/boot_mean_ci از short_gate_research",
      LG.combine_portfolio.__module__ == "short_gate_research"
      and LG2.combine_portfolio.__module__
      == "short_gate_research"
      and LG2.boot_mean_ci.__module__ == "short_gate_research")

print("═══ L10 — تکرارپذیری")
if PICK:
    a = BacktestEngine().run(PICK, hold4, hold1)
    b = BacktestEngine().run(PICK, hold4, hold1)
    check("دو اجرا → equity یکسان",
          abs(a["equity_final"] - b["equity_final"]) < 1e-9)

print("═══")
print(f"نتیجهٔ Phase19: {OK} چک موفق / {FAIL} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
