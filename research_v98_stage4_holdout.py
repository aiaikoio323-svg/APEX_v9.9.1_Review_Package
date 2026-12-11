#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""مرحلهٔ ۴ — آزمون holdout قفل‌شده (یک‌بار consumption).

holdout: 2025-01-01 → 2026-11-13 (۲۲ ماه) — در هیچ مرحلهٔ پژوهشی
دیده نشد (همهٔ گریدها/WFA فقط تا TRAIN_END اجرا شدند).

مقایسهٔ منصفانهٔ سه پیکربندی روی همان holdout:
  A) پارامترهای live فعلی (v9.7) — baseline
  B) پیکربندی modal از WFA مرحلهٔ ۲
هر دو با max_open ∈ {2,3} و با موتور پرتفوی واحد.

+ Deflated Sharpe Ratio (Bailey & López de Prado 2014) برای
تصحیح چند-آزمونی (تعداد آزمون‌های مؤثر از مراحل ۱-۳).
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import portfolio_engine as PE

TRAIN_END = 1735689600000   # 2025-01-01 — قفل

cfg = json.load(open(os.path.join(HERE, "research_v98_final_cfg.json")))
WINNERS = list(cfg.keys())


def holdout_portfolio(params_by_symbol, max_open, symbols):
    return PE.run_portfolio(symbols, params_by_symbol=params_by_symbol,
                            train_end_ms=None,   # کل داده
                            # فقط معاملات ورود در holdout:
                            )


def filter_holdout(res, start_ms=TRAIN_END):
    """فقط معاملاتی که ورودشان در holdout است + بازسازی equity."""
    trades = [t for t in res["trades"] if t["t_in"] >= start_ms]
    if not trades:
        return None
    return trades


def equity_from_trades(trades, equity0=10000.0, risk_pct=2.0):
    eq = equity0
    curve = [(trades[0]["t_in"], eq)]
    for t in trades:
        eff = min(t["risk_amt"] / max(t["equity_in"], 1e-9),
                  risk_pct / 100.0)
        eq += t["r"] * eff * eq
        curve.append((t["t_out"], eq))
    return eq, curve


def sharpe_from_curve(curve):
    rets = []
    for i in range(1, len(curve)):
        e0, e1 = curve[i - 1][1], curve[i][1]
        if e0 > 0:
            rets.append(e1 / e0 - 1.0)
    if len(rets) < 2:
        return 0.0, 0.0
    mu = sum(rets) / len(rets)
    var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
    sd = math.sqrt(var)
    # سالانه‌سازی: میانگین فاصلهٔ رویدادها
    gaps = sorted(curve[i][0] - curve[i - 1][0]
                  for i in range(1, len(curve)))
    med = gaps[len(gaps) // 2] or 1
    ppy = max(1, int(round(365.25 * 24 * 3600 * 1000 / med)))
    sr = (mu / sd) * math.sqrt(ppy) if sd > 0 else 0.0
    return sr, ppy


def deflated_sharpe(r_list, n_trials):
    """DSR (Bailey & López de Prado 2014) روی R-multiple معاملات.

    t-stat = SR_trade·sqrt(n-1)؛ آستانهٔ چند-آزمونی:
      E[max z | N trial] = (1-γ)·Φ⁻¹(1-1/N) + γ·Φ⁻¹(1-1/(N·e))
    DSR = Φ( (t - E[max]) / adj ) با تصحیح skew/kurt.
    """
    import statistics
    n = len(r_list)
    if n < 5 or n_trials < 2:
        return None, None

    def z_inv(p):
        a = [-3.969683028665376e+01, 2.209460984245205e+02,
             -2.759285104469687e+02, 1.383577518672690e+02,
             -3.066479806614716e+01, 2.506628277459239e+00]
        b = [-5.447609879822406e+01, 1.615858368580409e+02,
             -1.556989798598866e+02, 6.680131188771972e+01,
             -1.328068155288572e+01]
        c = [-7.784894002430293e-03, -3.223964580411365e-01,
             -2.400758277161838e+00, -2.549732539343734e+00,
             4.374664141464968e+00, 2.938163982698783e+00]
        d = [7.784695709041462e-03, 3.224671290700398e-01,
             2.445134137142996e+00, 3.754408661907416e+00]
        p_low, p_high = 0.02425, 1 - 0.02425
        if p < p_low:
            q = math.sqrt(-2 * math.log(p))
            return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
                   ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
        if p <= p_high:
            q = p - 0.5
            r = q * q
            return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / \
                   (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / \
                ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)

    mu = statistics.fmean(r_list)
    sd = statistics.stdev(r_list)
    if sd == 0:
        return None, None
    sr = mu / sd
    g1 = sum((x - mu) ** 3 for x in r_list) / n / sd ** 3
    g2 = sum((x - mu) ** 4 for x in r_list) / n / sd ** 4 - 3.0
    t_stat = sr * math.sqrt(n - 1)
    gamma = 0.5772156649015329
    z_max = ((1 - gamma) * z_inv(1.0 - 1.0 / n_trials)
             + gamma * z_inv(1.0 - 1.0 / (n_trials * math.e)))
    adj = math.sqrt(max(1e-9, 1.0 - g1 * sr + max(g2, 0.0) / 4.0 * sr * sr))
    dsr = 0.5 * (1 + math.erf((t_stat - z_max) / (adj * math.sqrt(2))))
    return dsr, t_stat


def main():
    results = {}
    for label, params in (("LIVE_v97", None), ("NEW_v98", cfg)):
        for mo in (2, 3):
            r = PE.run_portfolio(WINNERS, params_by_symbol=params,
                                 train_end_ms=None, max_open=mo)
            trades = filter_holdout(r)
            if not trades:
                print(f"{label} max_open={mo}: هیچ معامله‌ای در holdout")
                continue
            eq, curve = equity_from_trades(trades)
            # metrics سبک
            from backtest_metrics import compute_all
            res = {"symbol": "HOLDOUT", "trades": trades,
                   "equity_curve": curve, "equity0": 10000.0,
                   "equity_final": eq,
                   "fee_paid": sum(t["fee_in"] + t["fee_out"]
                                   for t in trades),
                   "bars": len(curve), "params": {}}
            m = compute_all(res)
            sr_ann, ppy = sharpe_from_curve(curve)
            # DSR: تعداد آزمون مؤثر ≈ 108 (مرحلهٔ ۲) + 90 (۱) + 10 (گیت) ≈ 208
            dsr, t_stat = deflated_sharpe([t["r"] for t in trades],
                                          n_trials=208)
            dsr_s = f"{dsr:.3f}" if dsr is not None else "n/a"
            print(f"{label:8s} mo={mo}: trades={m['trades']:3d} "
                  f"CAGR={m['cagr_pct']:+6.1f}% MDD={m['max_drawdown_pct']:5.1f}% "
                  f"PF={m['profit_factor']:.2f} Sharpe={sr_ann:.2f} "
                  f"t={t_stat:.2f} | DSR={dsr_s}")
            results[f"{label}_mo{mo}"] = {
                "trades": m["trades"], "cagr_pct": m["cagr_pct"],
                "mdd_pct": m["max_drawdown_pct"],
                "pf": m["profit_factor"], "sharpe_ann": sr_ann,
                "dsr": dsr, "t_stat": t_stat, "win_rate": m["win_rate_pct"],
                "avg_r": m["avg_r"],
            }
    with open(os.path.join(HERE, "research_v98_holdout.json"), "w",
              encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print("✓ research_v98_holdout.json")


if __name__ == "__main__":
    main()
