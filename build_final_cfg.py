#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_final_cfg.py — P0-4 (ممیزی دوم): استخراج تکرارپذیر پیکربندی نهایی.

ورودی:  research_v98_stage2.json (خروجی WFA — chosen هر پنجره)
خروجی: research_v98_final_cfg.json + گزارش انشا (provenance)

قواعد (ممیزی §۳.۲):
  - modal «به‌ازای هر پارامتر جداگانه» — نه modal کل dict (قبلاً
    dict کامل پرتکرار گرفته می‌شد که با مقادیر پرتکرارِ هر
    پارامتر ناسازگار بود: BTC entry_n=48 در حالی که 24/36 مساوی
    و پرتکرارتر بودند).
  - Tie-Breaking مستند: (۱) مقدار زندهٔ v9.7 اگر در تساوی باشد؛
    (۲) در غیر این صورت مقدار کوچک‌ترِ ریسک (entry/exit بزرگ‌تر =
    محافظه‌کارانه‌تر نیست؛ برای استاپ/تریل: مقدار بزرگ‌تر محافظه‌
    کارانه‌تر). قاعدهٔ ثانویهٔ نهایی: مقداری که در پنجرهٔ اخیر
    (OOS جدیدترین) انتخاب شده — بهترین پیش‌بین رژیم فعلی.
  - engine kwargs (allow_short) هم استخراج و منتقل می‌شود.
  - هر نمادی که انتخاب پنجره‌هایش «ناپایدار» باشد (هیچ مقداری
    اکثریت نداشته باشد) با هشدار ثبت می‌شود ولی استخراج ادامه
    می‌یابد (قاعده از پیش تعریف‌شده — نه تصمیم after-the-fact).

خروجی JSON شامل: params + engine_kwargs + provenance (شمارش هر
مقدار + tie-break استفاده‌شده) تا انتخاب هر عدد قابل‌ممیزی باشد.
"""
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
IN_PATH = os.path.join(HERE, "research_v98_stage2.json")
OUT_PATH = os.path.join(HERE, "research_v98_final_cfg.json")

# مقادیر زندهٔ v9.7 برای tie-break (سند پژوهش v9.4؛ نه انتخاب جدید)
LIVE_V97 = {
    "BTCUSDT":  dict(entry_n=36, exit_n=18, s_entry_n=16, s_exit_n=12,
                     stop_mult=4.0, trail_mult=4.0),
    "ETHUSDT":  dict(entry_n=36, exit_n=12, s_entry_n=16, s_exit_n=12,
                     stop_mult=4.0, trail_mult=4.0),
    "BNBUSDT":  dict(entry_n=24, exit_n=24, s_entry_n=16, s_exit_n=8,
                     stop_mult=4.0, trail_mult=4.0),
    "SOLUSDT":  dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12,
                     stop_mult=4.0, trail_mult=4.0),
    "ADAUSDT":  dict(entry_n=48, exit_n=18, s_entry_n=16, s_exit_n=16,
                     stop_mult=4.0, trail_mult=4.0),
    "DOGEUSDT": dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12,
                     stop_mult=4.0, trail_mult=4.0),
    "ZECUSDT":  dict(entry_n=48, exit_n=24, s_entry_n=8, s_exit_n=8,
                     stop_mult=4.0, trail_mult=4.0),
}
PARAM_KEYS = ("entry_n", "exit_n", "s_entry_n", "s_exit_n",
              "stop_mult", "trail_mult")


def extract_symbol(windows, live_defaults):
    """استخراج modal per-param + tie-break + kwargs. خروجی قابل‌ممیزی."""
    prov = {}
    params = {}
    for key in PARAM_KEYS:
        vals = [w["chosen"].get(key) for w in windows
                if w["chosen"].get(key) is not None]
        if not vals:
            prov[key] = {"counts": {}, "tie_break": "no_data→live"}
            params[key] = live_defaults.get(key)
            continue
        cnt = Counter(vals)
        top_n = cnt.most_common()
        best_val, best_count = top_n[0]
        ties = [v for v, c in top_n if c == best_count]
        if len(ties) == 1:
            tb = "clear_modal"
            chosen = best_val
        else:
            # tie-break ۱: مقدار زندهٔ v9.7 اگر در تساوی باشد
            lv = live_defaults.get(key)
            if lv in ties:
                tb = f"tie→live_v97({lv})"
                chosen = lv
            else:
                # tie-break ۲: انتخاب پنجرهٔ آخر (تازه‌ترین OOS)
                tb = "tie→most_recent_window"
                chosen = vals[-1]
        params[key] = chosen
        prov[key] = {"counts": dict(cnt), "tie_break": tb,
                     "chosen": chosen}
    # engine kwargs: allow_short=False فقط اگر اکثریت پنجره‌ها
    # (>= نصف) آن را انتخاب کرده باشند
    n_noshort = sum(1 for w in windows if w.get("chosen_engine_kw")
                    and w["chosen_engine_kw"].get("allow_short") is False)
    kw = {}
    if n_noshort * 2 > len(windows):
        kw["allow_short"] = False
    prov["_allow_short"] = {
        "n_windows_noshort": n_noshort,
        "n_windows": len(windows),
        "rule": "majority(>50%) → allow_short=False",
        "result": kw.get("allow_short", True)}
    return params, kw, prov


def main():
    stage2 = json.load(open(IN_PATH, encoding="utf-8"))
    out = {}
    provenance = {}
    for sym, v in stage2.items():
        if not v or not v.get("windows"):
            continue
        params, kw, prov = extract_symbol(
            v["windows"], LIVE_V97.get(sym, {}))
        out[sym] = params
        if kw:
            out[sym]["_engine_kwargs"] = kw
        provenance[sym] = prov
        # چک ناپایداری: هیچ مقدار اکثریت ندارد؟
        entry_counts = prov["entry_n"]["counts"]
        if entry_counts and max(entry_counts.values()) * 2 <= \
                sum(entry_counts.values()):
            print(f"  ⚠ {sym}: entry_n بدون اکثریت قوی "
                  f"({entry_counts}) — tie-break قاعده‌مند اعمال شد")
    payload = {
        "params": out,
        "provenance": provenance,
        "source": "research_v98_stage2.json",
        "rules": [
            "modal per-parameter (نه dict کامل)",
            "tie-break 1: مقدار live v9.7 اگر در تساوی",
            "tie-break 2: انتخاب پنجرهٔ آخر (most recent OOS)",
            "allow_short=False فقط با اکثریت >50% پنجره‌ها",
        ],
        "schema": "v981-p0-4",
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"✓ {OUT_PATH}")
    for sym, p in out.items():
        print(f"  {sym:9s} {p}")


if __name__ == "__main__":
    main()
