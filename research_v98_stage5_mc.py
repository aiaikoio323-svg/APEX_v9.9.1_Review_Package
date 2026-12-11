#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""مرحلهٔ ۵ — مونت‌کارلو پیکربندی نهایی v9.8 (NEW، max_open=2).

۱) bootstrap Rهای holdout (معامله‌محور): توزیع نتیجهٔ آینده
۲) استرس‌تست: ضریب هزینه‌ها ×2 و ×3 (کارمزد/اسلیپیج بدبینانه)
۳) گزارش خلاصهٔ فارسی + JSON
"""
import json
import os
import random
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import portfolio_engine as PE

TRAIN_END = 1735689600000
cfg = json.load(open(os.path.join(HERE, "research_v98_final_cfg.json")))
WINNERS = list(cfg.keys())


def run_holdout_trades(fee_mult=1.0, slip_mult=1.0):
    r = PE.run_portfolio(
        WINNERS, params_by_symbol=cfg, train_end_ms=None, max_open=2,
        fee_pct=0.001 * fee_mult, slippage_pct=0.0005 * slip_mult)
    return [t for t in r["trades"] if t["t_in"] >= TRAIN_END]


def bootstrap(rs, effs, n_paths=2000, seed=7, months=None):
    """مسیرهای bootstrap: resample جفت‌های (r, eff) با ترتیب تصادفی.

    months: اگر داده شود، هر مسیر فقط n معاملهٔ اول (برش زمانی
    ~ماهانه براساس نرخ واقعی) را می‌سازد — برای افق ۶/۱۲ ماهه.
    """
    rng = random.Random(seed)
    n = len(rs)
    if n < 5:
        return None
    per_month = n / 22.0   # holdout ~22 ماه
    finals, mdds = [], []
    n_take = int(per_month * months) if months else n
    for _ in range(n_paths):
        eq, peak, mdd = 10000.0, 10000.0, 0.0
        for _ in range(n_take):
            i = rng.randrange(n)
            eq *= 1.0 + rs[i] * effs[i]
            peak = max(peak, eq)
            mdd = max(mdd, (peak - eq) / peak)
        finals.append(eq)
        mdds.append(mdd)
    finals.sort()
    mdds.sort()

    def pct(a, q):
        return a[min(len(a) - 1, int(q * len(a)))]

    return {
        "n_paths": n_paths,
        "final_p5": pct(finals, 0.05), "final_p50": pct(finals, 0.5),
        "final_p95": pct(finals, 0.95),
        "prob_loss_pct": 100.0 * sum(1 for f in finals if f < 10000) / n_paths,
        "prob_ruin50_pct": 100.0 * sum(1 for f in finals if f < 5000) / n_paths,
        "mdd_p50_pct": 100.0 * pct(mdds, 0.5),
        "mdd_p95_pct": 100.0 * pct(mdds, 0.95),
    }


def main():
    out = {}
    # پایه: هزینهٔ واقعی
    tr = run_holdout_trades()
    rs = [t["r"] for t in tr]
    effs = [min(t["risk_amt"] / max(t["equity_in"], 1e-9), 0.02)
            for t in tr]
    print(f"معاملات holdout: {len(tr)} | میانگین R={statistics.fmean(rs):+.3f}")
    base = bootstrap(rs, effs, n_paths=2000)
    out["base_22m"] = base
    print("۲۲ ماه bootstrap:", json.dumps(base, indent=1))
    # افق‌های کوتاه‌تر
    for mo in (6, 12):
        b = bootstrap(rs, effs, n_paths=2000, months=mo)
        out[f"{mo}m"] = b
        print(f"{mo}ماه: P5={b['final_p5']:.0f} P50={b['final_p50']:.0f} "
              f"P95={b['final_p95']:.0f} | زیان%={b['prob_loss_pct']:.1f} "
              f"| MDD95={b['mdd_p95_pct']:.1f}%")
    # استرس‌تست هزینه‌ها
    for fm, sm, label in ((2, 2, "cost2x"), (3, 3, "cost3x")):
        tr_s = run_holdout_trades(fee_mult=fm, slip_mult=sm)
        rs_s = [t["r"] for t in tr_s]
        effs_s = [min(t["risk_amt"] / max(t["equity_in"], 1e-9), 0.02)
                  for t in tr_s]
        b = bootstrap(rs_s, effs_s, n_paths=2000)
        out[label] = b
        print(f"هزینه ×{fm}: میانگینR={statistics.fmean(rs_s):+.3f} | "
              f"P50={b['final_p50']:.0f} زیان%={b['prob_loss_pct']:.1f} "
              f"| MDD95={b['mdd_p95_pct']:.1f}%")
    with open(os.path.join(HERE, "research_v98_montecarlo.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("✓ research_v98_montecarlo.json")


if __name__ == "__main__":
    main()
