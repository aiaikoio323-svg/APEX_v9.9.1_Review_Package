#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۸ — آزمون گیت شورت (Short Gate Research).

فرضیهٔ فاز ۱۷: زیان holdout در شورت‌های رژیم خرسی متمرکز است
(bear −۲۳۳۱$ در برابر bull +۳۴۹۸$). آزمون:

  گیت: شورت نماد مجاز فقط اگر PF شورت‌های همان نماد در TRAIN
       (که همگی bear-regime‌اند، چون _signal شورت را فقط در bear
       می‌دهد) > ۱.۰ و n ≥ ۳۰ باشد — قاعدهٔ از-پیش-ثبت‌شده.
  ارزیابی: یک‌بار روی HOLDOUT (۲۰۲۵→اکنون) — گیت خاموش/روشن.

  تصمیم پذیرش گیت در کانفیگ زنده (از-پیش-ثبت‌شده):
    پذیرش iff  CAGR پرتفوی holdout (گیت) > CAGR پرتفوی (زنده)
            AND  CI بالایی میانگین R شورت‌های مسدودشده < ۰
    در غیر این صورت: فقط یافتهٔ پژوهشی، بدون تغییر کانفیگ.

همهٔ ارزیابی‌ها با همان انضباط فاز ۱۷: برآورد فقط از TRAIN،
HOLDOUT قفل و یک‌باره.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import numpy as np

import apex_core_v4 as core
from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all, max_drawdown, profit_factor
import param_research as PR

OUT_DIR = os.path.join(_HERE, "short_gate_out")
PF_THRESHOLD = 1.0
MIN_SHORTS = 30


def run_with(symbol, df, dfd, allow_short=True):
    eng = BacktestEngine(allow_short=allow_short)
    return eng.run(symbol, df, dfd)


def estimate_gate(symbol, train4, train1):
    """برآورد گیت — فقط TRAIN (همهٔ شورت‌ها bear-regime‌اند)."""
    r = run_with(symbol, train4, train1, True)
    if r is None:
        return None
    shorts = [t for t in r["trades"] if t["side"] == "SHORT"]
    n = len(shorts)
    pf = profit_factor(shorts)
    open_ = bool(pf is not None and pf > PF_THRESHOLD
                  and n >= MIN_SHORTS)
    return {"n_shorts": n, "pf_shorts": round(pf, 2) if pf else None,
            "gate_open": open_}


def combine_portfolio(curves, equity0=10000.0):
    """پرتفوی هم‌وزن از منحنی‌های equity (step-combine)."""
    import bisect
    w = 1.0 / len(curves)
    scaled = {}
    for s, curve in curves.items():
        if not curve:
            continue
        e0 = curve[0][1]
        scaled[s] = [(t, e * (equity0 * w / e0)) for t, e in curve]
    all_ts = sorted({t for c in scaled.values() for t, _ in c})
    ts_of = {s: [t for t, _ in c] for s, c in scaled.items()}
    v_of = {s: [e for _, e in c] for s, c in scaled.items()}
    port = []
    for t in all_ts:
        tot = 0.0
        for s in scaled:
            j = bisect.bisect_right(ts_of[s], t) - 1
            if j >= 0:
                tot += v_of[s][j]
        port.append((t, tot))
    mdd, _, _ = max_drawdown(port)
    return {"equity_final": port[-1][1], "equity0": equity0,
            "mdd_pct": round(mdd, 1), "curve": port}


def boot_mean_ci(rs, n_boot=2000, seed=7, alpha=0.05):
    """CI bootstrap میانگین R."""
    if not rs:
        return None
    rng = np.random.default_rng(seed)
    arr = np.asarray(rs, dtype=float)
    means = np.empty(n_boot)
    for b in range(n_boot):
        idx = rng.integers(0, len(arr), len(arr))
        means[b] = arr[idx].mean()
    lo, hi = np.percentile(means, [alpha * 50, 100 - alpha * 50])
    return round(float(lo), 3), round(float(hi), 3)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    gates, rows = {}, []
    curves_live, curves_gated = {}, {}
    blocked_shorts = []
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
        # ── HOLDOUT: زنده (شورت همیشه) vs گیت (شورت iff گیت باز)
        r_live = run_with(s, hold4, hold1, True)
        r_gate = run_with(s, hold4, hold1, g["gate_open"])
        m_live = compute_all(r_live)
        m_gate = compute_all(r_gate)
        if not g["gate_open"]:
            blocked_shorts += [t for t in r_live["trades"]
                               if t["side"] == "SHORT"]
        curves_live[s] = r_live["equity_curve"]
        curves_gated[s] = r_gate["equity_curve"]
        rows.append({
            "symbol": s, "n_shorts_train": g["n_shorts"],
            "pf_shorts_train": g["pf_shorts"],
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
        print(f"{s}: train_shorts n={g['n_shorts']} "
              f"pf={g['pf_shorts']} gate={'OPEN' if g['gate_open'] else 'CLOSED'} | "
              f"HOLD live={m_live['cagr_pct']:.1f}%/"
              f"{m_live['max_drawdown_pct']:.1f}% "
              f"gate={m_gate['cagr_pct']:.1f}%/"
              f"{m_gate['max_drawdown_pct']:.1f}%")

    port_live = combine_portfolio(curves_live)
    port_gate = combine_portfolio(curves_gated)
    print(f"\nپرتفوی holdout live: final={port_live['equity_final']:.0f} "
          f"({(port_live['equity_final']/port_live['equity0']-1)*100:.1f}%) "
          f"MDD={port_live['mdd_pct']}%")
    print(f"پرتفوی holdout gate: final={port_gate['equity_final']:.0f} "
          f"({(port_gate['equity_final']/port_gate['equity0']-1)*100:.1f}%) "
          f"MDD={port_gate['mdd_pct']}%")

    # شورت‌های مسدودشده: چه چیزی گیت جلویش را گرفت؟
    n_blocked = len(blocked_shorts)
    pnl_blocked = sum(t["pnl_net"] for t in blocked_shorts)
    rs_blocked = [t["r_multiple"] for t in blocked_shorts]
    ci = boot_mean_ci(rs_blocked)
    print(f"\nشورت‌های مسدودشده در holdout: n={n_blocked} "
          f"pnl={pnl_blocked:.0f} meanR="
          f"{np.mean(rs_blocked) if rs_blocked else 0:.2f} CI={ci}")

    # ── تصمیم از-پیش-ثبت‌شده
    adopt = (port_gate["equity_final"] > port_live["equity_final"]
             and ci is not None and ci[1] < 0)
    print(f"\nتصمیم پذیرش گیت در کانفیگ زنده: "
          f"{'✅ پذیرش' if adopt else '❌ رد (فقط یافتهٔ پژوهشی)'}")

    out = {
        "rule": f"PF شورت TRAIN > {PF_THRESHOLD} و n ≥ {MIN_SHORTS}",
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
    with open(os.path.join(OUT_DIR, "short_gate.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved → short_gate_out/short_gate.json")
    return out


if __name__ == "__main__":
    main()
