#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۶ — Walk-Forward Analysis (WFA).

روش (استاندارد حوزه — همان چیزی که ممیز الزام کرد):
  - داده به پنجره‌های زمانی متوالی تقسیم می‌شود.
  - در هر پنجرهٔ IS (in-sample) پارامتر دونچیان کاندید گرد می‌شود
    (گرید کوچک حول مقادیر زنده) و بهترین CAGR و β انتخاب می‌شود.
  - همان پارامتر «بدون دیدن» روی پنجرهٔ OOS (out-of-sample) بعدی
    بلافاصله اجرا می‌شود.
  - گزارش نهایی فقط OOS — چون انتخاب پارامتر با OOS انجام نشده.
    شکاف OOS→live کارایی = overfitting مستند می‌شود.

لاگ Everythaing قابل بازتولید: seed ثابت؛ بدون این آزمون، هیچ
ادعای سودآوری معتبر نیست (ممیزی فاز ۱۵/۱۶).
"""
import copy

import apex_core_v4 as core
from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all


def _split_indices(ts, n_windows, train_frac=0.7):
    """اندیس‌های IS/OOS متوالی (walk-forward rolling)."""
    n = len(ts)
    w = n // n_windows
    out = []
    for k in range(n_windows - 1):
        i0 = k * w
        i1 = i0 + w
        cut = i0 + int(w * train_frac)
        out.append((i0, cut, cut, i1))     # (is_start, is_end, oos..)
    return out


def _slice_df(df, a, b):
    return {k: v[a:b] for k, v in df.items()}


def walk_forward(symbol, df, df_daily=None, n_windows=6,
                 grid=None, seed=7, base_params=None):
    """خروجی: {windows: [...], oos_merged: dict, summary: {...}}.

    grid: dict(entry_n=[...], exit_n=[...]) — حول مقادیر زنده؛
    پیش‌فرض ±۲ گام. بقیه پارامترها ثابتِ زنده (stop/trail).
    """
    if df is None or len(df["ts"]) < 500:
        return None
    if base_params is None:
        base_params = dict(core.BASE_STOPS)
        base_params.update(core.PARAMS.get(symbol, {}))
    if grid is None:
        e0 = core.PARAMS.get(symbol, {}).get(
            "entry_n", 36)
        grid = {"entry_n": sorted({e0 - 4, e0 - 2, e0, e0 + 2, e0 + 4})}
    ts = df["ts"]
    wins = []
    oos_trades_all, oos_curve = [], []
    for (i0, cut, _, i1) in _split_indices(ts, n_windows):
        is_df = _slice_df(df, i0, cut)
        oos_df = _slice_df(df, cut, i1)
        # ── IS: انتخاب بهترین entry_n
        best = (None, -1e18)
        for e_n in grid["entry_n"]:
            p_try = dict(base_params)
            p_try["entry_n"] = e_n
            saved = core.PARAMS.get(symbol)
            core.PARAMS[symbol] = p_try
            try:
                r_is = BacktestEngine(seed=seed).run(
                    symbol, is_df, None,
                    risk_pct=2.0)
            finally:
                if saved is None:
                    core.PARAMS.pop(symbol, None)
                else:
                    core.PARAMS[symbol] = saved
            m = compute_all(r_is) if r_is else None
            score = (m["cagr_pct"] if m else -1e9)
            if score > best[1]:
                best = (e_n, score)
        # ── OOS: همان پارامترِ منتخب، روی دادهٔ بعدی
        e_star = best[0] if best[0] is not None \
            else base_params["entry_n"]
        p_oos = dict(base_params)
        p_oos["entry_n"] = e_star
        saved = core.PARAMS.get(symbol)
        core.PARAMS[symbol] = p_oos
        try:
            r_oos = BacktestEngine(seed=seed).run(
                symbol, oos_df, None, risk_pct=2.0)
        finally:
            if saved is None:
                core.PARAMS.pop(symbol, None)
            else:
                core.PARAMS[symbol] = saved
        m_oos = compute_all(r_oos) if r_oos else None
        wins.append({
            "is_range": (is_df["ts"][0], is_df["ts"][-1]),
            "oos_range": (oos_df["ts"][0], oos_df["ts"][-1]),
            "entry_n_chosen": e_star, "entry_n_live": base_params[
                "entry_n"],
            "is_cagr_pct": best[1], "oos": m_oos,
        })
        if r_oos:
            oos_trades_all.extend(r_oos["trades"])
            oos_curve.extend(r_oos["equity_curve"])
    # ── OOS تجمیعی (پارامتر وابستهٔ زمان — واقعی‌تر از تصاحب ثابت)
    if oos_curve:
        merged = {
            "symbol": symbol, "trades": oos_trades_all,
            "equity_curve": oos_curve,
            "equity0": 10000.0, "equity_final": oos_curve[-1][1],
            "fee_paid": sum(t["fee_in"] + t["fee_out"]
                            for t in oos_trades_all),
            "bars": len(oos_curve), "params": base_params,
        }
        m_all = compute_all(merged)
    else:
        m_all = None
    return {"windows": wins, "oos_merged": m_all,
            "n_windows": len(wins)}


def overfit_gap(wf):
    """شکاف CAGR: IS میانگین − OOS تجمیعی (٪ سالانه)."""
    if not wf or not wf["oos_merged"]:
        return None
    is_avg = sum(w["is_cagr_pct"] for w in wf["windows"]) / \
        len(wf["windows"])
    return {"is_cagr_avg": is_avg,
            "oos_cagr": wf["oos_merged"]["cagr_pct"],
            "gap_pct": is_avg - wf["oos_merged"]["cagr_pct"]}
