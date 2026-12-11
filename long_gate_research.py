#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۹ — آزمون گیت لانگ-در-رژیم-خرسی (Long-in-Bear Gate).

انگیزهٔ عددی (تجزیهٔ holdout فاز ۱۸→۱۹):
    BEAR_LONG  n=204  pnl=-1842  pf=0.87   ← بزرگ‌ترین زیان
    BEAR_SHORT n=417  pnl= -489  pf=0.98
    BULL_LONG  n=124  pnl=+3498  pf=1.55   ← تمام لبه

فرضیه: اگر ورود لانگ در رژیم خرسیِ (برآورد از TRAIN) ضعیفِ هر
نماد بسته شود، holdout بهبود می‌یابد.

  گیت (از-پیش-ثبت‌شده): لانگ نماد در bear مجاز iff
      PF لانگ-در-bear در TRAIN > 1.0 و n ≥ 30
  پذیرش در کانفیگ زنده iff
      پرتفوی holdout گیت > پرتفوی زنده
      AND CI بالای ۹۵٪ میانگین R لانگ‌های مسدودشده < ۰

همان انضباط: برآورد فقط TRAIN، holdout قفل و یک‌باره.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import bisect

import numpy as np

import apex_core_v4 as core
from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all, profit_factor
import param_research as PR
from short_gate_research import combine_portfolio, boot_mean_ci

OUT_DIR = os.path.join(_HERE, "long_gate_out")
PF_THRESHOLD = 1.0
MIN_LONGS = 30


def bear_longs(symbol, df, dfd):
    """تریدهای لانگِ ورودشده در رژیم خرسی (EMA200 روزانه)."""
    r = BacktestEngine().run(symbol, df, dfd)
    if r is None:
        return []
    dd = dfd if dfd else df
    ema = core.ewm_span(dd["close"], 200)
    bull = [dd["close"][j] > ema[j] for j in range(len(dd["close"]))]
    close_ts = [t + core.TRIM for t in dd["ts"]]
    out = []
    for t in r["trades"]:
        if t["side"] != "LONG":
            continue
        j = bisect.bisect_right(close_ts, t["t_in"]) - 1
        if j < 0 or not bull[j]:      # bear در ورود
            out.append(t)
    return out


def estimate_gate(symbol, train4, train1):
    """برآورد گیت — فقط TRAIN."""
    lng = bear_longs(symbol, train4, train1)
    n = len(lng)
    pf = profit_factor(lng)
    open_ = bool(pf is not None and pf > PF_THRESHOLD
                 and n >= MIN_LONGS)
    return {"n_bear_longs": n,
            "pf_bear_longs": round(pf, 2) if pf else None,
            "gate_open": open_}


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    gates, rows = {}, []
    curves_live, curves_gated = {}, {}
    blocked_longs = []
    for s in PR.SYMBOLS:
        df, dfd = load_symbol_data(s)
        if df is None or len(df["ts"]) < 1000:
            continue
        i4 = PR.split_ts_index(df["ts"], PR.SPLIT_VAL_MS)
        i1 = PR.split_ts_index(dfd["ts"], PR.SPLIT_VAL_MS)
        train4 = PR._slice(df, 0, i4)
        train1 = PR._slice(dfd, 0, i1)
        hold4 = PR._slice(df, i4, len(df["ts"]))
        hold1 = PR._slice(dfd, i1, len(dfd["ts"]))
        g = estimate_gate(s, train4, train1)
        gates[s] = g
        # ── HOLDOUT: زنده vs گیت (لانگ در bear iff گیت باز)
        r_live = BacktestEngine().run(s, hold4, hold1)
        r_gate = BacktestEngine(
            allow_long_in_bear=g["gate_open"]).run(s, hold4, hold1)
        m_live = compute_all(r_live)
        m_gate = compute_all(r_gate)
        if not g["gate_open"]:
            blocked_longs += [t for t in r_live["trades"]
                              if t["side"] == "LONG"]
        curves_live[s] = r_live["equity_curve"]
        curves_gated[s] = r_gate["equity_curve"]
        rows.append({
            "symbol": s,
            "n_bear_longs_train": g["n_bear_longs"],
            "pf_bear_longs_train": g["pf_bear_longs"],
            "gate_open": g["gate_open"],
            "hold_live_cagr": round(m_live["cagr_pct"], 1),
            "hold_gate_cagr": round(m_gate["cagr_pct"], 1),
            "hold_live_mdd": round(m_live["max_drawdown_pct"], 1),
            "hold_gate_mdd": round(m_gate["max_drawdown_pct"], 1),
            "hold_live_pf": round(m_live["profit_factor"], 2),
            "hold_gate_pf": round(m_gate["profit_factor"], 2),
            "hold_live_trades": m_live["trades"],
            "hold_gate_trades": m_gate["trades"],
        })
        print(f"{s}: train_bear_longs n={g['n_bear_longs']} "
              f"pf={g['pf_bear_longs']} "
              f"gate={'OPEN' if g['gate_open'] else 'CLOSED'} | "
              f"HOLD live={m_live['cagr_pct']:.1f}%/"
              f"{m_live['max_drawdown_pct']:.1f}% "
              f"gate={m_gate['cagr_pct']:.1f}%/"
              f"{m_gate['max_drawdown_pct']:.1f}%")

    port_live = combine_portfolio(curves_live)
    port_gate = combine_portfolio(curves_gated)
    print(f"\nپرتفوی holdout live: final={port_live['equity_final']:.0f} "
          f"MDD={port_live['mdd_pct']}%")
    print(f"پرتفوی holdout gate: final={port_gate['equity_final']:.0f} "
          f"MDD={port_gate['mdd_pct']}%")

    n_blocked = len(blocked_longs)
    pnl_blocked = sum(t["pnl_net"] for t in blocked_longs)
    rs_blocked = [t["r_multiple"] for t in blocked_longs]
    ci = boot_mean_ci(rs_blocked)
    print(f"\nلانگ‌های مسدودشده در holdout: n={n_blocked} "
          f"pnl={pnl_blocked:.0f} "
          f"meanR={np.mean(rs_blocked) if rs_blocked else 0:.2f} "
          f"CI={ci}")

    adopt = (port_gate["equity_final"] > port_live["equity_final"]
             and ci is not None and ci[1] < 0)
    print(f"\nتصمیم پذیرش گیت لانگ-bear در کانفیگ زنده: "
          f"{'✅ پذیرش' if adopt else '❌ رد (فقط یافتهٔ پژوهشی)'}")

    out = {
        "rule": f"PF لانگ-در-bear TRAIN > {PF_THRESHOLD} و "
                f"n ≥ {MIN_LONGS}",
        "gates": gates, "per_symbol": rows,
        "portfolio_live": {k: v for k, v in port_live.items()
                           if k != "curve"},
        "portfolio_gate": {k: v for k, v in port_gate.items()
                           if k != "curve"},
        "blocked": {"n": n_blocked,
                    "pnl_net": round(pnl_blocked, 1),
                    "mean_r": round(float(np.mean(rs_blocked)), 3)
                    if rs_blocked else None,
                    "ci95_mean_r": ci},
        "adopt": adopt,
    }
    import json
    with open(os.path.join(OUT_DIR, "long_gate.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved → long_gate_out/long_gate.json")
    return out


if __name__ == "__main__":
    main()
