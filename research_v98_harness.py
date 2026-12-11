#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""هارنس تحقیقاتی v9.8 — گسترش حرفه‌ای استراتژی APEX.

روش (استاندارد پژوهش کمّی):
  ۱) داده‌ها تا ۲۰۲۵-۰۱-۰۱ (train) — holdout ۲۰۲۵-۰۱→۲۰۲۶-۱۱ قفل است و
     فقط یک بار در پایان خوانده می‌شود.
  ۲) Walk-Forward با embargo: انتخاب پارامتر روی پنجرهٔ IS، آزمون روی
     OOS بعدی؛ gap پارامتری (embargo) که استاپ/تریل برای جلوگیری از
     نشت از آخر پنجره.
  ۳) گرید گسترده: entry/exit لانگ و شورت + مولتی‌پلایرهای استاپ/تریل.
  ۴) فیلترهای کانتکست (اختیاری): FNG، فاندینگ — اگر OOS را بهتر کنند.
  ۵) انتخاب نهایی: امتیاز = CAGR_OOS جریمه‌شده برای MDD + شرط حداقل
     تعداد معامله. Deflated Sharpe برای تصحیح چند-آزمونی.

خروجی: JSON کامل نتایج برای تحلیل.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# v9.9 (ممیزی سوم PHASE 1) — حل‌کنندهٔ مرکزی؛ CTX نیز از همان
# ریشه (data/context_v6) — بدون مسیر مطلق
from apex_paths import resolve_data_dir, resolve_ctx_dir
DATA = resolve_data_dir()
CTX = resolve_ctx_dir() or os.path.dirname(DATA)

from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all
import apex_core_v4 as core

TRAIN_END_MS = 1735689600000  # 2025-01-01 00:00 UTC

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
           "ADAUSDT", "DOGEUSDT", "TRXUSDT", "ZECUSDT", "PAXGUSDT"]


def load(symbol, train_only=True):
    df, dfd = load_symbol_data(symbol, data_dir=DATA)
    if df is None:
        return None, None
    if train_only:
        k = max(i for i, t in enumerate(df["ts"]) if t < TRAIN_END_MS)
        kd = max(i for i, t in enumerate(dfd["ts"]) if t < TRAIN_END_MS) if dfd else None
        df = {key: v[:k + 1] for key, v in df.items()}
        dfd = {key: v[:kd + 1] for key, v in dfd.items()} if dfd else None
    return df, dfd


def slice_df(df, a, b):
    return {k: v[a:b] for k, v in df.items()}


def run_with_params(symbol, df, dfd, params, engine_kw=None, **kw):
    """اجرا با override پارامتر (بدون monkey-patch جهانی).

    params: dict پارامترهای استراتژی؛ engine_kw: kwargs موتور
    (allow_short و …). هر دو None/خالی → مقادیر زنده.
    """
    merged = dict(kw)
    if engine_kw:
        merged.update(engine_kw)
    saved = core.PARAMS.get(symbol)
    p = dict(core.BASE_STOPS)
    p.update(saved or {})
    if params:
        p.update(params)
    core.PARAMS[symbol] = p
    try:
        eng = BacktestEngine(**merged)
        return eng.run(symbol, df, dfd)
    finally:
        if saved is None:
            core.PARAMS.pop(symbol, None)
        else:
            core.PARAMS[symbol] = saved


def score_of(m):
    """امتیاز پژوهشی: CAGR جریمه‌شده (MDD>20% جریمه)؛ None → -inf."""
    if m is None or m["trades"] < 8:
        return -1e9
    pen = max(0.0, m["max_drawdown_pct"] - 20.0) * 0.5
    return m["cagr_pct"] - pen


def wf_windows(ts, n_windows=6, train_frac=0.70, embargo=6):
    """پنجره‌های walk-forward با embargo (کندل) بین IS و OOS."""
    n = len(ts)
    w = n // n_windows
    out = []
    for k in range(n_windows - 1):
        i0 = k * w
        i1 = i0 + w
        cut = i0 + int(w * train_frac)
        out.append((i0, cut, min(cut + embargo, i1), i1))
    return out


def wfa_one(symbol, grid, n_windows=6, embargo=6, ctx_filter=None,
            seed=7):
    """WFA یک نماد روی یک گرید. برمی‌گرداند OOS merged metrics + جزئیات.

    grid: لیست (params, engine_kw) یا dict params (kw خالی).
    ctx_filter: تابع (df_slice) → df_slice فیلترشده یا None برای رد ورود.
    """
    grid = [g if isinstance(g, tuple) else (g, None) for g in grid]
    df, dfd = load(symbol)
    if df is None or len(df["ts"]) < 800 or not dfd:
        return None
    # v9.8.1 (P0-2 ممیزی دوم) — رژیم روزانه (EMA200 روی کندل 1d)
    # باید در IS و OOS و Holdout و Live «یکسان» محاسبه شود. قبلاً
    # None پاس می‌شد → موتور fallback به EMA200 روی 4h می‌کرد؛
    # یعنی انتخاب WFA با رژیم 4h و ارزیابی Holdout با رژیم 1d
    # بود (ممیزی §۳.۱). اکنون dfd در همهٔ مسیرها برش می‌خورد و
    # پاس می‌شود؛ مرز برش با همان ts پنجرهٔ 4h منطبق است.
    import bisect as _bis

    def slice_daily(dfd_full, ts_lo, ts_hi):
        """برش dfd روی بازهٔ [ts_lo, ts_hi) — مرز با ts واقعی."""
        if not dfd_full or not dfd_full.get("ts"):
            return None
        a = _bis.bisect_left(dfd_full["ts"], ts_lo)
        b = _bis.bisect_right(dfd_full["ts"], ts_hi)
        return {k: v[a:b] for k, v in dfd_full.items()}

    oos_trades, oos_curve = [], []
    wins = []
    for (i0, cut, oos0, i1) in wf_windows(df["ts"], n_windows, embargo=embargo):
        is_df = slice_df(df, i0, cut)
        oos_df = slice_df(df, oos0, i1)
        # warmup: برش OOS باید اندیکاتورها را از قبل بسازد →
        # OOS را با ۱۲۰ کندل پیش‌بخش اجرا می‌کنیم و فقط معاملاتی که
        # ورودشان داخل OOS است را نگه می‌داریم (استاندارد WFA).
        pre = max(0, oos0 - 120)
        oos_run_df = slice_df(df, pre, i1)
        # رژیم روزانه — v9.9 PHASE 2 (روش توصیه‌شدهٔ مشخصات):
        # «سری EMA علّی یک‌بار روی کل تاریخ موجود، سپس نگاشت مقدار
        # تکمیل‌شدهٔ آخر به هر مهر 4H». برش dfd از ابتدای تاریخ تا
        # مرز پنجره است (نه پنجرهٔ لغزان ۲۰۰ روزه — برش کوتاه EMA
        # نیمه‌گرم می‌دهد و رژیم مرزی جابه‌جا می‌شود؛ تست P2-6
        # اثبات کرد برش ۲۰۰ روزه با سری کامل ۶ ناهم‌خوانی دارد).
        # علّی بودن: موتور فقط dailyهای با close_ts <= t استفاده
        # می‌کند (daily_regime_series در هسته)؛ دادهٔ آینده دیده
        # نمی‌شود و scored trades فقط داخل پنجره نگه داشته می‌شوند.
        DAY_MS = 24 * 3600 * 1000
        is_dfd = slice_daily(dfd, 0, df["ts"][cut - 1] + 1)
        oos_dfd = slice_daily(dfd, 0, df["ts"][i1 - 1] + 1)
        best, best_sc = None, -1e18
        for g, ekw in grid:
            r = run_with_params(symbol, is_df, is_dfd, g,
                                engine_kw=ekw, seed=seed)
            m = compute_all(r) if r else None
            sc = score_of(m)
            if sc > best_sc:
                best, best_sc = (g, ekw), sc
        if best is None:
            continue
        g, ekw = best
        r_oos = run_with_params(symbol, oos_run_df, oos_dfd, g,
                                engine_kw=ekw, seed=seed)
        t_cut = df["ts"][oos0]
        if r_oos:
            for t in r_oos["trades"]:
                if t["t_in"] >= t_cut:
                    oos_trades.append(t)
            # منحنی OOS: از ts>=t_cut
            oos_curve.extend([p for p in r_oos["equity_curve"]
                              if p[0] >= t_cut])
        wins.append({"is_score": best_sc,
                     "chosen": g, "chosen_engine_kw": ekw,
                     "oos_range": (df["ts"][oos0], df["ts"][i1 - 1])})
    if not oos_trades:
        return {"symbol": symbol, "oos_trades": 0, "windows": wins}
    # OOS merged بر پایهٔ R (v9.8-fix): هر معامله با کسر ریسکِ مؤثرِ
    # خودش (≤2%) به equity compounding اضافه می‌شود — مثل پرتفوی؛
    # این با پنجره‌های با equity متفاوت سازگار است.
    eq = 10000.0
    curve = [(oos_trades[0]["t_in"], eq)]
    for t in oos_trades:
        risk_amt = abs(t["px_in"] - t["stop0"]) * t["qty"]
        eff = min(risk_amt / max(t["equity_in"], 1e-9), 0.02)
        eq += t["r_multiple"] * eff * eq
        curve.append((t["t_out"], eq))
    merged = {
        "symbol": symbol, "trades": oos_trades,
        "equity_curve": curve, "equity0": 10000.0,
        "equity_final": eq, "fee_paid": sum(
            t["fee_in"] + t["fee_out"] for t in oos_trades),
        "bars": len(curve), "params": {},
    }
    m = compute_all(merged)
    return {"symbol": symbol, "oos_trades": len(oos_trades),
            "oos_metrics": m, "windows": wins}


def main_stage1():
    """مرحلهٔ ۱ (v9.8.1 rerun): گرید ورود/خروج روی ۱۰ نماد."""
    import time
    grid = []
    for entry in (24, 30, 36, 42, 48):
        for exit_n in (12, 18, 24):
            for s_entry in (8, 12, 16):
                for s_exit in (8, 12):
                    grid.append(dict(entry_n=entry, exit_n=exit_n,
                                     s_entry_n=s_entry, s_exit_n=s_exit))
    print(f"مرحلهٔ ۱ (rerun v9.8.1): {len(grid)} ترکیب × {len(SYMBOLS)} نماد × WFA")
    results = {}
    for sym in SYMBOLS:
        t0 = time.time()
        res = wfa_one(sym, grid)
        dt = time.time() - t0
        if res and res.get("oos_metrics"):
            m = res["oos_metrics"]
            print(f"  {sym:9s} OOS: trades={m['trades']:3d} "
                  f"CAGR={m['cagr_pct']:+6.1f}% MDD={m['max_drawdown_pct']:5.1f}% "
                  f"PF={m['profit_factor']:.2f} ({dt:.0f}s)")
        else:
            print(f"  {sym:9s} داده/معامله کافی نیست ({dt:.0f}s)")
        results[sym] = res
    out = os.path.join(HERE, "research_v98_stage1.json")
    with open(out, "w", encoding="utf-8") as f:
        slim = {}
        for sym, res in results.items():
            if not res:
                slim[sym] = None
                continue
            slim[sym] = {
                "oos_trades": res["oos_trades"],
                "oos_metrics": res.get("oos_metrics"),
                "windows": [{"is_score": w["is_score"],
                             "chosen": w["chosen"],
                             "chosen_engine_kw": w["chosen_engine_kw"]}
                            for w in res["windows"]],
            }
        json.dump(slim, f, ensure_ascii=False, indent=1)
    print(f"✓ ذخیره: {out}")


def main():
    import time
    # مرحلهٔ ۲: برنده‌های مرحلهٔ ۱ را با گرید استاپ/تریل + گیت شورت
    # بازتنظیم می‌کنیم. دامنه براساس BASE_STOPS زنده (4/4 و 2.5/3).
    winners = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "ADAUSDT",
               "DOGEUSDT", "ZECUSDT"]
    grid2 = []
    for entry in (24, 36, 48):
        for exit_n in (12, 18, 24):
            for stop_m in (3.0, 4.0, 5.0):
                for trail_m in (3.0, 4.0):
                    for s_gate in (True, False):
                        g = dict(entry_n=entry, exit_n=exit_n,
                                 s_entry_n=12, s_exit_n=12,
                                 stop_mult=stop_m, trail_mult=trail_m)
                        ekw = ({"allow_short": s_gate}
                               if s_gate is False else None)
                        grid2.append((g, ekw))
    print(f"مرحلهٔ ۲: {len(grid2)} ترکیب × {len(winners)} نماد × WFA")
    results = {}
    for sym in winners:
        t0 = time.time()
        res = wfa_one(sym, grid2)
        dt = time.time() - t0
        if res and res.get("oos_metrics"):
            m = res["oos_metrics"]
            print(f"  {sym:9s} OOS: trades={m['trades']:3d} "
                  f"CAGR={m['cagr_pct']:+6.1f}% MDD={m['max_drawdown_pct']:5.1f}% "
                  f"PF={m['profit_factor']:.2f} ({dt:.0f}s)")
        else:
            print(f"  {sym:9s} داده/معامله کافی نیست ({dt:.0f}s)")
        results[sym] = res
    out = os.path.join(HERE, "research_v98_stage2.json")
    with open(out, "w", encoding="utf-8") as f:
        slim = {}
        for sym, res in results.items():
            if not res:
                slim[sym] = None
                continue
            slim[sym] = {
                "oos_trades": res["oos_trades"],
                "oos_metrics": res.get("oos_metrics"),
                "windows": [{"is_score": w["is_score"],
                             "chosen": w["chosen"],
                             "chosen_engine_kw": w["chosen_engine_kw"]}
                            for w in res["windows"]],
            }
        json.dump(slim, f, ensure_ascii=False, indent=1)
    print(f"✓ ذخیره: {out}")


if __name__ == "__main__":
    import sys as _s
    if len(_s.argv) > 1 and _s.argv[1] == "stage1":
        main_stage1()
    else:
        main()
