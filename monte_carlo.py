#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۶ — Monte Carlo bootstrap + Risk of Ruin.

روش (استاندارد حوزه، مطابق خواستهٔ ممیز):
  ۱) بازده R هر معامله از بک‌تست واقعی برداشته می‌شود.
  ۲) N مسیر تصادفی (با جای‌گذاری) شبیه‌سازی می‌شود: هر مسیر
     ترتیب تصادفی همان R ها است (فرض معقول: استقلال نسبی —
     محدودیتش در گزارش ذکر می‌شود).
  ۳) توزیع نهایی اکویتی، بازده سالانه، MDD و احتمال سقوط به
     آستانهٔ ruin (مثلاً 50% سرمایه) محاسبه می‌شود.
  ۴) Risk of Ruin = سهم مسیرهایی که به آستانه رسیده‌اند.

خروجی با seed ثابت کاملاً قابل بازتولید است.
"""
import math
import random


def simulate(r_multiples, risk_pct, equity0=10000.0, n_paths=2000,
             ruin_threshold_pct=50.0, seed=7, max_trades=None):
    """مسیرهای مونت‌کارلو از R های واقعی بک‌تست.

    هر معامله سود/زیانش = risk_pct% سرمایه × R (تعریف R از هسته).
    خروجی: dict(percentiles, risk_of_ruin, mdd_dist, cagr_dist).
    """
    if not r_multiples:
        return None
    rng = random.Random(seed)
    ruin_level = equity0 * (1.0 - ruin_threshold_pct / 100.0)
    finals, mdds, ruined_n = [], [], 0
    k = max_trades or len(r_multiples)
    rs = list(r_multiples)
    for _ in range(n_paths):
        e = equity0
        peak = e
        mdd = 0.0
        hit_ruin = False
        path = rng.choices(rs, k=k)
        for r in path:
            e *= (1.0 + risk_pct / 100.0 * r)
            if e > peak:
                peak = e
            dd = (peak - e) / peak if peak > 0 else 0.0
            if dd > mdd:
                mdd = dd
            if e <= ruin_level:
                hit_ruin = True
                break
        finals.append(e)
        mdds.append(mdd)
        ruined_n += int(hit_ruin)
    finals.sort()
    mdds.sort()
    pct = lambda q: finals[int(q * (len(finals) - 1))]
    return {
        "n_paths": n_paths,
        "trades_per_path": k,
        "risk_pct": risk_pct,
        "ruin_threshold_pct": ruin_threshold_pct,
        "risk_of_ruin_pct": 100.0 * ruined_n / n_paths,
        "final_equity_p5": pct(0.05), "final_equity_p50": pct(0.50),
        "final_equity_p95": pct(0.95),
        "mdd_p50_pct": 100.0 * mdds[len(mdds) // 2],
        "mdd_p95_pct": 100.0 * mdds[int(0.95 * (len(mdds) - 1))],
        "median_final": finals[len(finals) // 2],
        "prob_loss_pct": 100.0 * sum(1 for f in finals
                                     if f < equity0) / len(finals),
    }


def from_backtest(bt_result, risk_pct=None, **kw):
    """راحت‌فراخوان: R ها از نتیجهٔ BacktestEngine.run()."""
    risk_pct = risk_pct if risk_pct is not None \
        else bt_result.get("risk_pct", 2.0)
    rs = [t["r_multiple"] for t in bt_result["trades"]]
    return simulate(rs, risk_pct, **kw)
