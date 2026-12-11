#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""مرحلهٔ ۳ — آزمون گیت کانتکست FNG در WFA.

فرضیه از تحلیل train: شورت فقط در FNG میانی (۲۵≤FNG≤۶۰) مجاز؛
لانگ آزاد (در ترس بهتر بود ولی هر دو مثبت‌اند؛ ساده نگه می‌داریم).
WFA تصمیم می‌گیرد: هر پنجرهٔ IS بین {باگیت، بی‌گیت} انتخاب می‌کند؛
گزارش OOS جدا برای هر دو حالتِ ثابت هم می‌دهیم (مقایسهٔ منصفانه).
"""
import bisect
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import research_v98_harness as H

from apex_paths import resolve_ctx_dir
_CTX = resolve_ctx_dir()
assert _CTX is not None, (
    "دادهٔ کانتکست (context_v6) یافت نشد — APEX_CTX_DIR را تنظیم "
    "کنید یا data/context_v6 را کنار بسته بگذارید")
FNG = {}
with open(os.path.join(_CTX, "FNG_1d.csv")) as f:
    for row in csv.DictReader(f):
        FNG[int(row["ts"])] = float(row["fng"])
FNG_TS = sorted(FNG)


def fng_at(t_ms):
    j = bisect.bisect_right(FNG_TS, t_ms) - 1
    return FNG[FNG_TS[j]] if j >= 0 else None


def gate_short_mid(ts_ms, side):
    """شورت فقط در FNG میانی؛ لانگ آزاد. خطا/نبود داده → اجازه."""
    if side != "SHORT":
        return True
    f = fng_at(ts_ms)
    if f is None:
        return True
    return 25.0 <= f <= 60.0


def main():
    winners = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "ADAUSDT",
               "DOGEUSDT", "ZECUSDT"]
    out = {}
    for sym in winners:
        # گرید کوچک مشترک (برنده‌های متداول مرحلهٔ ۲) × {بی‌گیت، باگیت}
        base_grid = [
            dict(entry_n=24, exit_n=12, s_entry_n=12, s_exit_n=12,
                 stop_mult=4.0, trail_mult=4.0),
            dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12,
                 stop_mult=4.0, trail_mult=4.0),
            dict(entry_n=48, exit_n=24, s_entry_n=12, s_exit_n=12,
                 stop_mult=4.0, trail_mult=4.0),
            dict(entry_n=24, exit_n=18, s_entry_n=12, s_exit_n=12,
                 stop_mult=3.0, trail_mult=3.0),
            dict(entry_n=36, exit_n=24, s_entry_n=12, s_exit_n=12,
                 stop_mult=5.0, trail_mult=4.0),
        ]
        grid = []
        for g in base_grid:
            grid.append((g, None))                       # بی‌گیت
            grid.append((g, {"entry_gate": gate_short_mid}))  # با گیت
        res = H.wfa_one(sym, grid)
        if res and res.get("oos_metrics"):
            m = res["oos_metrics"]
            n_gate = sum(1 for w in res["windows"]
                         if w.get("chosen_engine_kw"))
            print(f"  {sym:9s} OOS: trades={m['trades']:3d} "
                  f"CAGR={m['cagr_pct']:+6.1f}% MDD={m['max_drawdown_pct']:5.1f}% "
                  f"PF={m['profit_factor']:.2f} | گیت در {n_gate}/{len(res['windows'])} پنجره انتخاب شد")
            out[sym] = {
                "oos_metrics": m, "windows": res["windows"],
                "gate_chosen": n_gate,
            }
        else:
            print(f"  {sym:9s} —")
            out[sym] = None
    with open(os.path.join(HERE, "research_v98_stage3.json"), "w",
              encoding="utf-8") as f:
        json.dump({s: ({"oos_metrics": v["oos_metrics"],
                        "gate_chosen": v["gate_chosen"],
                        "windows": [{"chosen": w["chosen"],
                                     "chosen_engine_kw":
                                         bool(w["chosen_engine_kw"])}
                                    for w in v["windows"]]}
                   if v else None) for s, v in out.items()},
                  f, ensure_ascii=False, indent=1)
    print("✓ research_v98_stage3.json")


if __name__ == "__main__":
    main()
