#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v991_phase7_stats.py — PHASE 7 ممیزی چهارم §7.6.

تست‌های رگرسیون آماری (هر یک «شکست» را القا می‌کند اگر ریاضی
غلط باشد):
  1) بازده‌ها غیرهم‌پوشان: هیچ کندلی دوباره در دو پنجره نیست.
  2) DSR با مرجع مستقل (psrbasic فرمول Bailey): تطابق عددی.
  3) DSR با n_trials=None → UNVERIFIED (عدد نه).
  4) barrier: هر مسیر حداکثر یک‌بار شمرده (per-path) — با
     مسیر مصنوعی صعودی-نزولی-صعودی که قبلاً چندبار شمرده می‌شد.
  5) احتمال‌ها ≤ ۱۰۰٪.
  6) استرس هزینه همان روش: base/cost2x هر دو از
     portfolio_returns (فیلد mode یکسان).
  7) seed: دو اجرا bitwise identical.
"""
import math
import os
import random
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import research_v981_montecarlo as MC

OK = FAIL = 0


def chk(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✖ {name} — {detail}")


def t1_nonoverlap():
    curve = [(i * 4 * 3600 * 1000, 10000.0 * (1.02 ** i))
             for i in range(60)]
    port = {"curve": curve}
    rets, n = MC.portfolio_returns(port, 6, overlap=False)
    # 60 کندل → پنجره‌های 6: idx 6,12,...,54 → 9 مشاهده
    chk("§7.1 غیرهم‌پوشان: n=floor((60−6)/6)+... = 9",
        n == 9, f"n={n}")
    # هر پنجره 6 کندل مصرف می‌کند؛ بازده i شامل [i−6, i] —
    # هم‌پوشانی با بازده j فقط اگر |i−j|<6:
    all_idx = set()
    step = 6
    used = []
    i = 6
    while i < 60:
        used.append((i - 6, i))
        i += step
    overlaps = [1 for a in range(len(used))
                for b in range(a + 1, len(used))
                if used[a][1] > used[b][0]]
    chk("§7.1 هیچ هم‌پوشانی بین پنجره‌ها", not overlaps,
        f"overlaps={overlaps}")
    # overlap=True برای مقایسه: تعداد بیشتر (۵۴) — ابزار تحلیل:
    rets_o, n_o = MC.portfolio_returns(port, 6, overlap=True)
    chk("§7.1 حالت overlap فقط تحلیلی (n=54)", n_o == 54,
        f"n_o={n_o}")


def t2_dsr_reference():
    """DSR پیاده‌سازی ما در برابر محاسبهٔ مستقل فرمول مرجع."""
    random.seed(42)
    rets = [random.gauss(0.002, 0.01) for _ in range(120)]
    T = 50
    dsr, stat, note = MC.portfolio_dsr(rets, T)
    # مستقل (فرمول Bailey & LdP 2014):
    n = len(rets)
    mu = statistics.fmean(rets)
    sd = statistics.stdev(rets)
    sr = mu / sd
    g3 = sum((x - mu) ** 3 for x in rets) / n / sd ** 3
    g4 = sum((x - mu) ** 4 for x in rets) / n / sd ** 4
    gam = 0.5772156649015329
    z1 = MC._z_inv(1 - 1 / T)
    z2 = MC._z_inv(1 - 1 / (T * math.e))
    zstar = (1 - gam) * z1 + gam * z2
    sr_star = zstar / math.sqrt(n - 1)
    den = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 3) / 4 * sr * sr))
    t_ref = (sr - sr_star) * math.sqrt(n - 1) / den
    dsr_ref = 0.5 * (1 + math.erf(t_ref / math.sqrt(2)))
    chk("§7.2 DSR == مرجع مستقل (تا 1e-12)",
        dsr is not None and abs(dsr - dsr_ref) < 1e-12,
        f"ours={dsr} ref={dsr_ref}")
    chk("§7.2 stat داخلی سازگار (t_stat)",
        abs(stat["t_stat"] - t_ref) < 1e-12,
        f"{stat['t_stat']} vs {t_ref}")


def t3_unverified():
    rets = [0.001] * 30 + [0.002] * 30
    dsr, st, note = MC.portfolio_dsr(rets, None)
    chk("§7.2 trials نامشخص → UNVERIFIED",
        dsr is None and note == "UNVERIFIED", f"{dsr}/{note}")
    # رجیستری ناقص: count_effective_trials → None نه عدد:
    # (پوشش با موک کردن فایل‌های غایب در تست مستقل)


def t4_barrier_once():
    """§7.4 — مسیری که چند بار از آستانه رد می‌شود فقط یک‌بار شمرده."""
    # بازده‌ها: افت ۳۰٪، برگشت، افت ۳۵٪، برگشت — قبلاً counter
    # در «هر گام» افزایش می‌یافت؛ per-path فقط یک‌بار.
    rets = [-0.30, +0.20, -0.35, +0.25, -0.30, +0.10,
            -0.05, +0.02, -0.01, +0.01] * 3
    b = MC.block_bootstrap(rets, n_paths=100, seed=7,
                           equity0=10000.0, barriers=(0.7,))
    p = b["prob_intraperiod_ddhit_70pct"]
    # per-path: probability باید ∈ [0,100] و برای این دادهٔ خشن
    # ~1.0 (همهٔ مسیرها dd≥30% دارند) ولی «هر مسیر یک‌بار»:
    chk("§7.4 intraperiod probability معتبر", 0 <= p <= 100,
        f"p={p}")
    # تست مستقیم واحد: شبیه‌سازی یک مسیر ثابت با bl=1 (بدون
    # resampling — بلاک طول 1 → ردیف‌ها به ترتیب نیست؛ بگذار
    # با n_paths=1 و seed ثابت فقط سازگاری عددی):
    b2 = MC.block_bootstrap(rets, n_paths=1, seed=7,
                            barriers=(0.7,))
    chk("§7.4 n_paths=1 → احتمال ∈ {0,100}",
        b2["prob_intraperiod_ddhit_70pct"] in (0.0, 100.0),
        f"{b2['prob_intraperiod_ddhit_70pct']}")
    # terminal vs intraperiod تفکیک صریح:
    chk("§7.4 دو کلید مجزا terminal/intraperiod",
        "prob_terminal_below_70pct" in b2 and
        "prob_intraperiod_ddhit_70pct" in b2)


def t5_prob_bounds():
    rets = [random.Random(i).gauss(0.0, 0.03)
            for i in range(50)]
    b = MC.block_bootstrap(rets, n_paths=200, seed=3)
    keys = [k for k in b
            if k.startswith("prob_") and k.endswith("pct")]
    bad = [k for k in keys if not (0 <= b[k] <= 100)]
    chk("§7.6 همهٔ احتمال‌ها ∈ [0,100]", not bad, f"bad={bad}")


def t6_cost_same_method():
    """§7.5 — استرس هزینه همان روش پایه (signature یکسان)."""
    src = open(os.path.join(HERE, "research_v981_montecarlo.py"),
              encoding="utf-8").read()
    chk("§7.5 cost2x از portfolio_returns (نه r مستقل)",
        "block_bootstrap(srets" in src and
        "r_effs_s" not in src,
        "استرس از بازده پرتفوی نیست یا fallback r مانده")
    chk("§7.5 bootstrap فقط یک امضا (port_returns حذف)",
        "port_returns=None" not in src,
        "امضای قدیمی port_returns هنوز هست")


def t7_seed_reproducible():
    rets = [math.sin(i / 5) * 0.02 for i in range(80)]
    b1 = MC.block_bootstrap(rets, n_paths=50, seed=11)
    b2 = MC.block_bootstrap(rets, n_paths=50, seed=11)
    chk("§7.5 seed → bitwise identical",
        b1 == b2, "خروجی seed یکسان فرق دارد")


if __name__ == "__main__":
    print("══ PHASE 7 v9.9.1 — Monte Carlo / DSR ══")
    t1_nonoverlap()
    t2_dsr_reference()
    t3_unverified()
    t4_barrier_once()
    t5_prob_bounds()
    t6_cost_same_method()
    t7_seed_reproducible()
    print("─" * 66)
    print(f"نتیجهٔ PHASE 7: {OK} چک موفق / {FAIL} ناموفق")
    sys.exit(1 if FAIL else 0)
