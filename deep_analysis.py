#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۷ — عمیق‌سازی تحلیل نتایج (قسمت دوم کار).

سه تحلیل جدید روی نتایج گرید/holdout:
  ۱) regime_breakdown: عملکرد استراتژی تفکیک رژیم گاوی/خرسی —
     پاسخ به «مشکل رژیم است یا پارامتر؟»
  ۲) portfolio_holdout: پرتفوی هم‌وزن ۸ نماد با پارامتر زنده در
     holdout — پراکندگی معاملات + MDD پرتفوی vs تک‌دارایی
  ۳) portfolio monte-carlo: bootstrap مشترک Rهای پرتفوی

خروجی JSON + جدول فارسی MD (در گزارش نهایی).
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import apex_core_v4 as core
from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import (compute_all, max_drawdown,
                              profit_factor, win_rate)
from monte_carlo import simulate
import param_research as PR

SPLIT_VAL_MS = PR.SPLIT_VAL_MS


def slice_at(df, cut_ms):
    i = PR.split_ts_index(df["ts"], cut_ms)
    return PR._slice(df, i, len(df["ts"]))


def regime_breakdown(symbol, df4, df1):
    """تریدهای holdout تفکیک رژیم روزانه (EMA200)."""
    ema = core.ewm_span(df1["close"], 200)
    ts1 = df1["ts"]
    close_ts = [t + core.TRIM for t in ts1]
    import bisect
    r = BacktestEngine().run(symbol, df4, df1)
    if r is None:
        return None
    bull, bear = [], []
    for t in r["trades"]:
        j = bisect.bisect_right(close_ts, t["t_in"]) - 1
        is_bull = (j >= 0 and df1["close"][j] > ema[j])
        (bull if is_bull else bear).append(t)
    agg = lambda ts_: {
        "n": len(ts_),
        "win_pct": round(win_rate(ts_), 1),
        "pf": round(profit_factor(ts_), 2),
        "sum_pnl": round(sum(t["pnl_net"] for t in ts_), 1),
        "avg_r": round(sum(t["r_multiple"] for t in ts_) /
                       len(ts_), 2) if ts_ else 0.0,
    }
    return {"symbol": symbol, "bull": agg(bull), "bear": agg(bear)}


def portfolio_holdout(symbols, weights=None):
    """پرتفوی هم‌وزن holdout — Rهای معاملات زمان‌مرتبِ ترکیبی.

    equity هر نماد مستقل با 1/8 سرمایه شروع می‌شود؛ منحنی پرتفوی =
    جمع منحنی‌های متمایک‌شده. MDD پرتفوی vs میانگین MDD تک — اثر
    همبستگی مشخص می‌شود.
    """
    weights = weights or {s: 1.0 / len(symbols) for s in symbols}
    curves = {}
    trs = {}
    for s in symbols:
        df, dfd = load_symbol_data(s)
        if df is None:
            continue
        h4 = slice_at(df, SPLIT_VAL_MS)
        h1 = slice_at(dfd, SPLIT_VAL_MS)
        r = BacktestEngine().run(s, h4, h1)
        if r is None:
            continue
        cap0 = 10000.0 * weights[s]
        scale = cap0 / r["equity0"]
        curves[s] = [(ts, e * scale) for ts, e in r["equity_curve"]]
        trs[s] = r["trades"]
    # منحنی پرتفوی: هر ts مشترک، جمع (مجاورت‌ها ساده)
    all_ts = sorted({ts for c in curves.values() for ts, _ in c})
    last = {s: curves[s][0][1] for s in curves if curves[s]}
    port = []
    total0 = sum(last.values())
    for t in all_ts:
        for s in curves:
            # آخرین مقدار ≤ t برای هر نماد (step-function mark)
            pass
        port.append((t, None))    # پر می‌شود در حلقهٔ بعدی
    # سریع‌تر: بازسازی step-function هر نماد به‌صورت جفت‌رشد
    import bisect
    series = {s: [c[0] for c in curves[s]] for s in curves}
    vals = {s: [c[1] for c in curves[s]] for s in curves}
    port_curve = []
    for t in all_ts:
        tot = 0.0
        for s in curves:
            j = bisect.bisect_right(series[s], t) - 1
            if j >= 0:
                tot += vals[s][j]
        port_curve.append((t, tot))
    mdd, _, _ = max_drawdown(port_curve)
    all_tr = [t for s in trs for t in trs[s]]
    return {
        "symbols": list(curves.keys()),
        "equity0": total0,
        "equity_final": port_curve[-1][1],
        "mdd_pct": round(mdd, 1),
        "trades": len(all_tr),
        "win_pct": round(win_rate(all_tr), 1),
        "pf": round(profit_factor(all_tr), 2),
        "sum_pnl": round(sum(t["pnl_net"] for t in all_tr), 1),
        "port_curve": port_curve,
        "trades_list": all_tr,
    }


def portfolio_monte_carlo(port, n_paths=2000, seed=7):
    """bootstrap پرتفوی: Rهای ترکیبی، ریسک مؤثر هر معامله ۲٪×وزن."""
    rs = [t["r_multiple"] for t in port["trades_list"]]
    # ریسک مؤثر پرتفوی: وزن نماد × ۲٪ — R معامله × وزن
    w = 1.0 / max(1, len(port["symbols"]))
    rs_adj = [r * w for r in rs]
    mc = simulate(rs_adj, 2.0, equity0=10000.0, n_paths=n_paths,
                  seed=seed, ruin_threshold_pct=50.0)
    return mc


if __name__ == "__main__":
    out = {}
    SYMS = PR.SYMBOLS
    print("── رژیم breakdown (holdout ۲۰۲۵+) ──")
    regimes = {}
    for s in SYMS:
        df, dfd = load_symbol_data(s)
        if df is None:
            continue
        h4 = slice_at(df, SPLIT_VAL_MS)
        h1 = slice_at(dfd, SPLIT_VAL_MS)
        rb = regime_breakdown(s, h4, h1)
        if rb:
            regimes[s] = rb
            print(f"{s}: bull n={rb['bull']['n']} "
                  f"pf={rb['bull']['pf']} | bear n={rb['bear']['n']} "
                  f"pf={rb['bear']['pf']}")
    out["regimes"] = regimes

    print("── پرتفوی holdout (هم‌وزن ۸ نماد) ──")
    port = portfolio_holdout(SYMS)
    print(f"equity: {port['equity0']:.0f} → {port['equity_final']:.0f} "
          f"({(port['equity_final']/port['equity0']-1)*100:.1f}%) | "
          f"MDD={port['mdd_pct']}% | trades={port['trades']} "
          f"PF={port['pf']} win%={port['win_pct']}")
    out["portfolio"] = {k: v for k, v in port.items()
                        if k not in ("port_curve", "trades_list")}

    print("── مونت‌کارلو پرتفوی ──")
    mc = portfolio_monte_carlo(port)
    print(f"RoR={mc['risk_of_ruin_pct']}% | MDD95={mc['mdd_p95_pct']:.1f}% "
          f"| P5={mc['final_equity_p5']:.0f} "
          f"P50={mc['final_equity_p50']:.0f} "
          f"P95={mc['final_equity_p95']:.0f}")
    out["mc"] = {k: (round(v, 2) if isinstance(v, float) else v)
                 for k, v in mc.items()}

    import json
    with open(os.path.join(PR.OUT_DIR, "deep_analysis.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    print("saved → param_research_out/deep_analysis.json")
