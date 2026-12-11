#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۷ — پژوهش پارامتری گسترده (Strategy Research Lab).

روش (پاسخ مستقیم به نتیجهٔ فاز ۱۶: «شکاف IS→OOS ≈ ۱۶٪»):

  ۱) گرید entry_n × exit_n روی ۸ نماد با دیتای عمیق (۱۶–۲۰k کندل ۴h)
  ۲) تقسیم سه‌بخشی: TRAIN (تا 2024-01-01) / VAL (2024→2025-01-01) /
     HOLDOUT (2025-01-01→اکنون — قفل، فقط ارزیابی نهایی)
  ۳) انتخاب: نه بهترین تک-نقطه (overfit) بلکه **plateau** —
     پنجرهٔ پارامتری که همسایه‌هایش هم قوی‌اند
  ۴) اعتبارسنجی: منتخب plateau روی VAL → مقایسه با پارامتر زنده
  ۵) حکم نهایی فقط از HOLDOUT (یک‌بار، قفل)

خروجی CSV/MD فارسی + تصمیم مستند: «تعویض/نگه‌داشتن» هر نماد.
"""
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import apex_core_v4 as core
from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all

# ── تقسیم زمانی (تاریخ‌ها از ممیزی هسته: train تا ۲۰۲۵-۰۱-۰۱)
SPLIT_TRAIN_MS = 1704067200000      # 2024-01-01 UTC
SPLIT_VAL_MS = 1735689600000        # 2025-01-01 UTC
SPLIT_HOLD_MS = 1767225600000       # 2026-01-01 (مرز شروع holdout)

SYMBOLS = ["ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
           "ADAUSDT", "TRXUSDT", "DOGEUSDT", "ZECUSDT"]

# گرید حول مقادیر زنده ±۸ گام (۵×۵=۲۵ نقطه؛ کافی برای plateau)
GRID_ENTRY = [24, 28, 32, 36, 40]
GRID_EXIT = [12, 16, 20, 24, 28]
# با entry>exit (روند): سهم عمده؛ شورت هم همین پنجره‌ها را استفاده
# می‌کند (s_entry=entry-شبکهٔ فشرده‌تر) — ثابت نگه‌داشته می‌شود تا
# فضای جست‌وجو ۲D بماند.

OUT_DIR = os.path.join(_HERE, "param_research_out")


def _slice(df, a, b):
    return {k: v[a:b] for k, v in df.items()}


def split_ts_index(ts_list, cut_ms):
    """اولین اندیسی که ts>=cut."""
    import bisect
    return bisect.bisect_left(ts_list, cut_ms)


def run_one_point(symbol, entry_n, exit_n, df, dfd):
    """اجرای یک نقطهٔ گرید روی بازهٔ از-قبل-بریده (df/dfd هم‌دوره)."""
    p = dict(core.BASE_STOPS)
    p.update(core.PARAMS.get(symbol, {}))
    p["entry_n"] = entry_n
    p["exit_n"] = exit_n
    saved = core.PARAMS.get(symbol)
    core.PARAMS[symbol] = p
    try:
        r = BacktestEngine().run(symbol, df, dfd)
    finally:
        if saved is None:
            core.PARAMS.pop(symbol, None)
        else:
            core.PARAMS[symbol] = saved
    if r is None:
        return None
    return compute_all(r)


def grid_worker(args):
    """worker فرایند جدا (parallel). df/dfd از-قبل-بریده شده‌اند."""
    (symbol, entry_n, exit_n, df, dfd) = args
    try:
        m = run_one_point(symbol, entry_n, exit_n, df, dfd)
    except Exception:
        return dict(symbol=symbol, entry_n=entry_n, exit_n=exit_n,
                    error=True, cagr_pct=None)
    if m is None:
        return dict(symbol=symbol, entry_n=entry_n, exit_n=exit_n,
                    cagr_pct=None)
    # نقطهٔ بدون معامله نامعتبر است (قابل اتکا نیست) — v17-fix
    if not m["trades"]:
        return dict(symbol=symbol, entry_n=entry_n, exit_n=exit_n,
                    cagr_pct=None)
    return dict(symbol=symbol, entry_n=entry_n, exit_n=exit_n,
                cagr_pct=m["cagr_pct"], mdd_pct=m["max_drawdown_pct"],
                pf=m["profit_factor"], trades=m["trades"],
                sharpe=m["sharpe"], ret_pct=m["total_return_pct"])


def find_plateau(results, radius=1):
    """plateau: نقطه‌ای که خودش top-20٪ «مقداری» باشد و میانگین
    همسایه‌های فوری (±radius) هم top-40٪ — پایداری محلی.

    v17-fix: آستانه رتبه‌ای (top-k) روی بردارهای tie نقطه‌های
    ضعیف را هم top-20 می‌کرد؛ آستانهٔ مقداری (≥۸۰٪/۶۰٪ بهترین
    CAGR) این را قطعی می‌کند.
    """
    pts = [r for r in results if r.get("cagr_pct") is not None]
    if not pts:
        return None
    mx = max(r["cagr_pct"] for r in pts)
    top20v = mx * 0.8 if mx > 0 else mx * 1.2    # مقداری نه رتبه‌ای
    top40v = mx * 0.6 if mx > 0 else mx * 1.4
    best = None
    for r in pts:
        if r["cagr_pct"] < top20v:
            continue
        nb = [q for q in pts
              if q is not r
              and abs(q["entry_n"] - r["entry_n"]) <= radius * 4
              and abs(q["exit_n"] - r["exit_n"]) <= radius * 4]
        if not nb:
            continue
        strong = sum(1 for q in nb if q["cagr_pct"] >= top40v) / len(nb)
        if strong >= 0.5:      # ≥نیم همسایه قوی
            score = r["cagr_pct"] * strong
            if best is None or score > best[0]:
                best = (score, r, strong)
    if best is None:
        # fallback: بهترین نقطه — بدون تپهٔ قابل اتکا
        r = max(pts, key=lambda q: q["cagr_pct"])
        return {"entry_n": r["entry_n"], "exit_n": r["exit_n"],
                "plateau_frac": 0.0,
                "note": "plateau نیافت؛ نقطهٔ برتر (ریسک overfit)"}
    _, r, strong = best
    return {"entry_n": r["entry_n"], "exit_n": r["exit_n"],
            "plateau_frac": round(strong, 2),
            "cagr_train": r["cagr_pct"]}


def symbol_grid(symbol):
    """گرید per-symbol: پایه ± نقطهٔ زنده — تا پارامتر live هم
    مستقیماً در مقایسه باشد (نه بیرون فضای جست‌وجو)."""
    live = core.PARAMS.get(symbol, {})
    e0 = live.get("entry_n", 36)
    x0 = live.get("exit_n", 18)
    ge = sorted(set(GRID_ENTRY + [e0 - 4, e0, e0 + 4]))
    gx = sorted(set(GRID_EXIT + [x0 - 4, x0, x0 + 4]))
    return ge, gx


def research_symbol(symbol, grid_e=None, grid_x=None):
    """کل خط پژوهش یک نماد. خروجی: dict کامل."""
    df, dfd = load_symbol_data(symbol)
    if df is None or len(df["ts"]) < 1000:
        return None
    grid_e = grid_e or GRID_ENTRY
    grid_x = grid_x or GRID_EXIT
    # v17: گرید per-symbol — نقطهٔ زنده هم داخل فضای جست‌وجو
    if grid_e is GRID_ENTRY and grid_x is GRID_EXIT:
        grid_e, grid_x = symbol_grid(symbol)
    # تقسیم اندیس‌ها به‌تفکیک سری: ۴h و ۱d طول‌های متفاوت دارند
    i_va_4 = split_ts_index(df["ts"], SPLIT_VAL_MS)
    i_va_1 = split_ts_index(dfd["ts"], SPLIT_VAL_MS)
    train4 = _slice(df, 0, i_va_4)          # تا 2025-01-01
    train1 = _slice(dfd, 0, i_va_1)
    val4 = _slice(df, i_va_4, i_va_4)       # placeholder — VAL داخل TRAIN نیست
    # در این طراحی VAL مستقل جدا نمی‌کنیم (TRAIN تا 2025 برای
    # plateau)؛ HOLDOUT = از 2025-01-01 به بعد، قفل.
    hold4 = _slice(df, i_va_4, len(df["ts"]))
    hold1 = _slice(dfd, i_va_1, len(dfd["ts"]))
    jobs = []
    for e_n in grid_e:
        for x_n in grid_x:
            if x_n >= e_n:
                continue        # exit باید فشرده‌تر از entry باشد
            jobs.append((symbol, e_n, x_n, train4, train1))
    t0 = time.time()
    results = []
    with ProcessPoolExecutor(max_workers=4) as ex:
        for res in ex.map(grid_worker, jobs):
            results.append(res)
    el = time.time() - t0
    plateau = find_plateau(results)
    # ── HOLDOUT (از 2025-01-01) — یک‌بار، قفل: منتخب plateau و
    # پارامتر زنده، هر دو، فقط ارزیابی
    m_hold = run_one_point(symbol, plateau["entry_n"],
                           plateau["exit_n"], hold4, hold1)
    live_p = core.PARAMS.get(symbol, {})
    live_hold = run_one_point(symbol, live_p.get("entry_n", 36),
                              live_p.get("exit_n", 18), hold4, hold1)
    live_train = run_one_point(symbol, live_p.get("entry_n", 36),
                               live_p.get("exit_n", 18), train4, train1)
    return {
        "symbol": symbol, "grid_results": results,
        "plateau": plateau,
        "holdout_plateau": m_hold, "holdout_live": live_hold,
        "train_live": live_train,
        "elapsed_s": round(el, 1),
    }


if __name__ == "__main__":
    os.makedirs(OUT_DIR, exist_ok=True)
    import json
    summary = []
    for s in SYMBOLS:
        r = research_symbol(s)
        if r is None:
            print(f"⛔ {s}: دیتا کافی نیست")
            continue
        pl = r["plateau"]
        hp = r["holdout_plateau"]
        hl = r["holdout_live"]
        tl = r["train_live"]
        row = {
            "symbol": s,
            "entry_n": pl["entry_n"], "exit_n": pl["exit_n"],
            "plateau_frac": pl.get("plateau_frac"),
            "train_live_cagr": tl["cagr_pct"] if tl else None,
            "holdout_plateau_cagr": hp["cagr_pct"] if hp else None,
            "holdout_live_cagr": hl["cagr_pct"] if hl else None,
            "holdout_plateau_mdd": hp["max_drawdown_pct"] if hp else None,
            "holdout_live_mdd": hl["max_drawdown_pct"] if hl else None,
            "holdout_plateau_pf": hp["profit_factor"] if hp else None,
            "holdout_live_pf": hl["profit_factor"] if hl else None,
            "elapsed_s": r["elapsed_s"],
        }
        summary.append(row)
        print(f"{s}: plateau e={pl['entry_n']} x={pl['exit_n']} "
              f"(p={pl.get('plateau_frac')}) | "
              f"TRAINlive={tl['cagr_pct'] if tl else None:.1f}% | "
              f"HOLD pl={hp['cagr_pct'] if hp else None:.1f}% "
              f"live={hl['cagr_pct'] if hl else None:.1f}% "
              f"({r['elapsed_s']}s)")
    with open(os.path.join(OUT_DIR, "summary.json"), "w",
              encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("saved → param_research_out/summary.json")
