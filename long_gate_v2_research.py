#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۹-ب — گیت لانگ-bear با برآورد «نیمهٔ اخیر TRAIN».

یافتهٔ ریشه‌ای فاز ۱۹: PF لانگ-در-bear در نیمهٔ دوم TRAIN
به‌طور سیستماتیک ضعیف‌تر است (XRP 2.03→1.17، ZEC 3.35→0.50،
DOGE 3.09→0.76). برآورد کل-TRAIN این تضعیف را پنهان می‌کرد و
گیت هیچ نمادی را نبست (نتیجهٔ صفر).

  گیت v2 (از-پیش-ثبت‌شده): لانگ در bear مجاز iff
      PF لانگ-در-bear در «نیمهٔ اخیر TRAIN» > 1.0 و n ≥ 15
  پذیرش iff  پرتفوی گیت > پرتفوی زنده AND CI بالای R مسدود < ۰
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import numpy as np

from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all, profit_factor
from long_gate_research import bear_longs
from short_gate_research import combine_portfolio, boot_mean_ci
import param_research as PR

OUT_DIR = os.path.join(_HERE, "long_gate_out")
PF_THRESHOLD = 1.0
MIN_LONGS = 15


def estimate_gate_recent(symbol, train4, train1):
    """برآورد گیت از نیمهٔ اخیر TRAIN — فقط."""
    lng = bear_longs(symbol, train4, train1)
    if not lng:
        return {"n_bear_longs_recent": 0,
                "pf_bear_longs_recent": None, "gate_open": True}
    mid = train4["ts"][len(train4["ts"]) // 2]
    recent = [t for t in lng if t["t_in"] >= mid]
    n = len(recent)
    pf = profit_factor(recent)
    open_ = bool(pf is not None and pf > PF_THRESHOLD
                 and n >= MIN_LONGS)
    return {"n_bear_longs_recent": n,
            "pf_bear_longs_recent": round(pf, 2) if pf else None,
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
        g = estimate_gate_recent(s, train4, train1)
        gates[s] = g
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
            "n_bear_longs_recent": g["n_bear_longs_recent"],
            "pf_bear_longs_recent": g["pf_bear_longs_recent"],
            "gate_open": g["gate_open"],
            "hold_live_cagr": round(m_live["cagr_pct"], 1),
            "hold_gate_cagr": round(m_gate["cagr_pct"], 1),
            "hold_live_mdd": round(m_live["max_drawdown_pct"], 1),
            "hold_gate_mdd": round(m_gate["max_drawdown_pct"], 1),
            "hold_live_pf": round(m_live["profit_factor"], 2),
            "hold_gate_pf": round(m_gate["profit_factor"], 2),
        })
        print(f"{s}: recent n={g['n_bear_longs_recent']} "
              f"pf={g['pf_bear_longs_recent']} "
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
    print(f"\nلانگ‌های مسدودشده: n={n_blocked} pnl={pnl_blocked:.0f} "
          f"meanR={np.mean(rs_blocked) if rs_blocked else 0:.2f} CI={ci}")

    adopt = (port_gate["equity_final"] > port_live["equity_final"]
             and ci is not None and ci[1] < 0)
    print(f"\nتصمیم پذیرش گیت v2: "
          f"{'✅ پذیرش' if adopt else '❌ رد (فقط یافتهٔ پژوهشی)'}")

    out = {
        "rule": f"PF لانگ-در-bear در نیمهٔ اخیر TRAIN > "
                f"{PF_THRESHOLD} و n ≥ {MIN_LONGS}",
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
    with open(os.path.join(OUT_DIR, "long_gate_v2.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved → long_gate_out/long_gate_v2.json")
    return out


if __name__ == "__main__":
    main()
