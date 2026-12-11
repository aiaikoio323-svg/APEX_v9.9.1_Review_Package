#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research_v981_montecarlo.py — v9.9.1 PHASE 7 (ممیزی چهارم §7).

اصلاحات ریاضی این نسخه (هر یک بازتولید ایراد ممیز):
  §7.1 portfolio_returns: بازده‌های «غیرهم‌پوشان» freq_bars=6 کندلی
      (روش A) — قبلاً پنجره‌های هم‌پوشان i−6..i مستقل فرض می‌شدند
      و n مؤثر متورم می‌شد. نتیجه: n_nonoverlap = floor((N−f)/f)+1.
  §7.2 DSR: فرمول مرجع Bailey & López de Prado 2014:
      PSR = Φ( (SR* − SR₀)·sqrt(n−1) / sqrt(1 − g3·SR + (g4−3)/4·SR²) )
      با g3=skew, g4=raw kurtosis (نه excess)؛ DSR با آستانهٔ
      SR₀ = z_inv((1−1/T),(1−1/T·e^{−γ}))·(1/(n−1)) هم‌مرجع.
      سقفclip ممنوع؛ UNVERIFIED اگر trials نامشخص.
  §7.3 شمارش آزمون‌ها: از رجیستری JSON واقعی (پنجره‌های
      انتخاب‌شده) + گریدهای مستند در متادیتای خود فایل — بدون
      ۹۰/۱۰۸/۱۰ هاردکد؛ اگر رجیستری ناقص → UNVERIFIED نه عدد.
  §7.4 barrierها: per-path flag (هر مسیر حداکثر یک‌بار per
      barrier)؛ تفکیک terminal-below / intraperiod-hit (از HWM
      مسیر، نه فقط equity0) / max-drawdown.
  §7.5 استرس هزینه ×2/×3: «همان روش» پایه — موتور پرتفوی با
      fee×mult اجرا، بازده‌های هم‌فرکانس همان تابع، همان
      bootstrap. دیگر به r معاملات مستقل برنمی‌گردیم.
  §7.6 تست‌های رگرسیون آماری: test_v991_phase7_stats.py.
"""
import json
import math
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

HOLDOUT_START = 1735689600000
FREQ_BARS = 6                     # §7.1 — فرکانس مستند ۶ کندل

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT",
           "ADAUSDT", "DOGEUSDT", "ZECUSDT"]


def load_holdout_trades():
    """Rها و کسرهای ریسک معاملات holdout از موتور MTM."""
    import portfolio_engine as PE
    r = PE.run_portfolio(SYMBOLS, train_end_ms=None, max_open=2,
                         holdout_start_ms=HOLDOUT_START,
                         carry_positions=False)
    trades = sorted(r["trades"], key=lambda t: t["t_in"])
    return [(t["r_multiple"],
             min(abs(t["px_exec_in"] - t["stop0"]) * t["qty"] /
                 max(t["equity_at_entry"], 1e-9), 0.02))
            for t in trades if t["side"] == "LONG"], r


def portfolio_returns(port, freq_bars=FREQ_BARS, overlap=False):
    """§7.1 — بازده‌های پرتفوی.

    پیش‌فرض overlap=False (روش A): پنجره‌های «غیرهم‌پوشان»
    freq_bars کندلی — مشاهدات مستقل؛ n_eff = n (بدون تورم).
    overlap=True فقط برای مقایسه/تحلیل سریع — مصرف DSR/bootstrap
    ممنوع (تست §7.6 این را assert می‌کند).
    """
    curve = port.get("curve") or []
    if len(curve) < freq_bars + 1:
        return [], 0
    rets = []
    if overlap:
        for i in range(freq_bars, len(curve)):
            e0, e1 = curve[i - freq_bars][1], curve[i][1]
            if e0 > 0:
                rets.append((e1 - e0) / e0)
    else:
        # غیرهم‌پوشان: پلهٔ freq_bars — هیچ کندلی دوباره نیست
        i = freq_bars
        n_avail = 0
        while i < len(curve):
            e0, e1 = curve[i - freq_bars][1], curve[i][1]
            if e0 > 0:
                rets.append((e1 - e0) / e0)
                n_avail += 1
            i += freq_bars
    return rets, len(rets)


def count_effective_trials():
    """§7.3 — شمارش آزمون‌ها از رجیستری واقعی پژوهش.

    منابع: research_v98_stage1.json/stage2.json — پنجره‌های
    «انتخاب‌شده» (هر انتخاب بهترینِ گرید = یک آزمون مؤثر) +
    متادیتای گرید ثبت‌شده در خود فایل (اگر باشد). ثابت‌های دستی
    ۹۰/۱۰۸/۱۰ حذف شدند. اگر فایل/فیلد ناقص باشد → None (caller
    باید UNVERIFIED گزارش کند؛ عدد جایگزین نه).
    """
    total = 0
    detail = {}
    ok = True
    for name in ("research_v98_stage1.json",
                 "research_v98_stage2.json"):
        p = os.path.join(HERE, name)
        if not os.path.exists(p):
            ok = False
            continue
        try:
            data = json.load(open(p, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            ok = False
            continue
        n_sel = 0
        for sym, v in (data or {}).items():
            wins = v.get("windows") or []
            n_sel += len(wins)      # هر پنجره یک «انتخاب» مؤثر
        # گریدهای مستند در متادیتای خود فایل (سطر first، اگر ثبت
        # شده باشد) — نه ثابت کد:
        meta_grid = None
        if isinstance(data, dict):
            meta = data.get("_meta") or data.get("meta") or {}
            meta_grid = meta.get("grid_size") or meta.get(
                "n_grid") or None
        detail[name] = {"selected_windows": n_sel,
                        "grid_from_meta": meta_grid}
        total += n_sel + (meta_grid or 0)
    # آزمون‌های مستقل مؤثر: پنجره‌های انتخاب‌شده؛ بدون دادهٔ
    # همبستگی بین تنظیمات، تخمین کاهشی نمیم‌توان — همین گزارش
    # «انتخاب‌ها» مبنای T است (ممیزی: بین tried/valid/independent
    # تمایز صریح).
    if not ok or total <= 0:
        return None, detail
    return total, detail


def _z_inv(p):
    """z⁻¹(p) — تقریب Acklam ( همان v9.8؛ مرجع مستقل در تست)."""
    a = [-3.969683028665376e+01, 2.209460984245205e+02,
         -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02,
         -1.556989798598866e+02, 6.680131845776747e+01,
         -1.328068155281572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01,
         -2.400758277161838e+00, -2.549732539347334e+00,
         4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01,
         2.445134187187288e+00, 3.754408661907416e+00]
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


def portfolio_dsr(rets, n_trials, freq_bars_per_year=None):
    """§7.2 — DSR با فرمول مرجع Bailey & López de Prado (2014).

    ورودی: rets = بازده‌های «غیرهم‌پوشان» هم‌فرکانس (§7.1).
    n_trials=None → (None, None, 'UNVERIFIED') — عدد جایگزین نه
    (ممیزی §7.2: «Do not silently substitute an arbitrary trial
    count when registry access fails»).

    فرمول:
      SR (non-annualized, همان فرکانس مشاهدات)
      g3 = skewness, g4 = raw kurtosis (g4 − 3 = excess)
      PSR(SR*) = Φ( (SR − SR*)·sqrt(n−1) /
                    sqrt(1 − g3·SR + (g4−3)/4·SR²) )
      SR* (آستانهٔ DSR) = sqrt(1/(n−1)) · z_inv((1−1/T),(1−1/(T·e)))
      ترکیب خطی Euler-Mascheroni γ همان مرجع:
      z*_T = (1−γ)·z_{1−1/T} + γ·z_{1−1/(T·e)}  →  SR* = z*_T/sqrt(n−1)
    """
    n = len(rets)
    if n < 20 or n_trials is None or n_trials < 1:
        return None, None, ("UNVERIFIED"
                           if n_trials is None else "insufficient_n")
    mu = statistics.fmean(rets)
    sd = statistics.stdev(rets)
    if sd == 0:
        return None, None, "zero_variance"
    sr = mu / sd                      # همان فرکانس مشاهدات
    g3 = sum((x - mu) ** 3 for x in rets) / n / sd ** 3
    g4 = sum((x - mu) ** 4 for x in rets) / n / sd ** 4  # raw
    # آستانهٔ DSR از T آزمون (مرجع):
    gamma = 0.5772156649015329
    z1 = _z_inv(1.0 - 1.0 / n_trials)
    z2 = _z_inv(1.0 - 1.0 / (n_trials * math.e))
    z_star = (1.0 - gamma) * z1 + gamma * z2
    sr_star = z_star / math.sqrt(n - 1)
    denom = math.sqrt(max(1e-12, 1.0 - g3 * sr
                        + (g4 - 3.0) / 4.0 * sr * sr))
    t_stat = (sr - sr_star) * math.sqrt(n - 1) / denom
    dsr = 0.5 * (1.0 + math.erf(t_stat / math.sqrt(2.0)))
    return dsr, {"sr": sr, "sr_star": sr_star, "t_stat": t_stat,
                 "skew": g3, "kurtosis_raw": g4, "n": n,
                 "n_trials": n_trials}, None


def block_bootstrap(rets, n_paths=2000, block_len=None, seed=7,
                   equity0=10000.0, barriers=(0.50, 0.60, 0.70)):
    """§7.4/§7.5 — bootstrap از بازده‌های «هم‌فرکانس» پرتفوی.

    per-path flags: هر barrier در هر مسیر «حداکثر یک‌بار» شمرده
    می‌شود (flag)؛ تفکیک صریح:
      prob_terminal_below_X% — equity نهایی < آستانه
      prob_hit_X%           — عبور «درون‌دوره‌ای» از HWM مسیر
                              (drawdown تا آستانه؛ نه فقط equity0)
      mdd_*                 — حداکثر افت از قلهٔ همان مسیر
    block_len = floor(sqrt(n)) حداقل ۴ (توالی/خوشگی حفظ).
    """
    rets = list(rets)
    n = len(rets)
    if n < 10:
        return None
    if block_len is None:
        block_len = max(4, int(math.sqrt(n)))
    rng = random.Random(seed)          # §7.5 — seed/reproducible
    finals, mdds, underwater = [], [], []
    term_below = {b: 0 for b in barriers}
    intraperiod = {b: 0 for b in barriers}
    for _ in range(n_paths):
        eq, peak, mdd = equity0, equity0, 0.0
        hit = {b: False for b in barriers}   # per-path flag (§7.4)
        uw = uw_max = 0
        taken = 0
        while taken < n:
            b0 = rng.randrange(n)
            for k in range(block_len):
                r_ = rets[(b0 + k) % n]
                eq *= (1.0 + r_)
                peak = max(peak, eq)
                if peak > 0:
                    dd = (peak - eq) / peak
                    mdd = max(mdd, dd)
                    # §7.4 — از «قلهٔ همین مسیر» (HWM)؛ نه فقط e0
                    for b in hit:
                        if dd >= (1.0 - b):
                            hit[b] = True
                if eq < peak:
                    uw += 1
                    uw_max = max(uw_max, uw)
                else:
                    uw = 0
                taken += 1
                if taken >= n:
                    break
        finals.append(eq)
        mdds.append(mdd)
        underwater.append(uw_max)
        # terminal-below: مقایسهٔ equity «نهایی» با آستانه
        for b in barriers:
            if eq < equity0 * b:
                term_below[b] += 1
        # intraperiod-hit: هر مسیر حداکثر یک‌بار (flag)
        for b in barriers:
            if hit[b]:
                intraperiod[b] += 1
    finals.sort()
    mdds.sort()

    def pct(a, q):
        return a[min(len(a) - 1, int(q * len(a)))]

    es5 = statistics.fmean(
        sorted(finals)[:max(1, len(finals) // 20)])
    out = {
        "n_paths": n_paths, "block_len": block_len,
        "n_input_returns": n,
        "mode": "portfolio_nonoverlapping_returns",
        "final_p5": pct(finals, 0.05),
        "final_p50": pct(finals, 0.5),
        "final_p95": pct(finals, 0.95),
        "expected_shortfall_5pct": es5,
        "prob_loss_pct": 100.0 * sum(1 for f in finals
                                     if f < equity0) / n_paths,
        "mdd_p50_pct": 100.0 * pct(mdds, 0.5),
        "mdd_p95_pct": 100.0 * pct(mdds, 0.95),
        "underwater_p50_steps": pct(sorted(underwater), 0.5),
        "underwater_p95_steps": pct(sorted(underwater), 0.95),
    }
    # §7.4 — نام‌گذاری دقیق/تفکیک دو مفهوم:
    for b in barriers:
        out[f"prob_terminal_below_{int(b*100)}pct"] = \
            100.0 * term_below[b] / n_paths
        out[f"prob_intraperiod_ddhit_{int(b*100)}pct"] = \
            100.0 * intraperiod[b] / n_paths
    return out


def main():
    t0 = time.time()
    r_effs, port = load_holdout_trades()
    print(f"معاملات holdout: {len(r_effs)} | "
          f"میانگین R={statistics.fmean(r[0] for r in r_effs):+.3f}")
    # §7.1 — بازده‌های غیرهم‌پوشان:
    prets, n_eff = portfolio_returns(port, FREQ_BARS, overlap=False)
    print(f"بازده‌های غیرهم‌پوشان {FREQ_BARS}کندلی: {n_eff} مشاهده "
          f"(هم‌پوشان قدیمی: ~{len(port.get('curve') or [])} متورم)")
    # §7.3 — trials از رجیستری:
    trials, trials_detail = count_effective_trials()
    if trials is None:
        print("⚠ رجیستری آزمون‌ها ناقص → DSR=UNVERIFIED (عدد نه)")
    else:
        print(f"آزمون‌های مؤثر از رجیستری: {trials} — {trials_detail}")
    # §7.2 — DSR مرجع:
    dsr, stat, note = portfolio_dsr(prets, trials)
    if dsr is None:
        print(f"DSR: UNVERIFIED ({note})")
    else:
        print(f"DSR={dsr:.4f} | SR={stat['sr']:.4f} "
              f"SR*={stat['sr_star']:.4f} "
              f"skew={stat['skew']:.3f} "
              f"kurt_raw={stat['kurtosis_raw']:.3f} n={stat['n']}")
    # §7.4 — bootstrap با barrierهای per-path:
    base = block_bootstrap(prets, n_paths=2000)
    print("Block-Bootstrap 2000 مسیر (بازده‌های پرتفوی):")
    print(json.dumps(base, indent=1, ensure_ascii=False))
    out = {"base": base,
           "returns": {"freq_bars": FREQ_BARS, "overlap": False,
                       "n_obs": n_eff},
           "dsr": {"value": dsr, "stat": stat, "note": note,
                   "n_trials": trials,
                   "trials_detail": trials_detail}}
    # §7.5 — استرس هزینه: «همان روش» پایه (موتور پرتفوی جدید با
    # fee×mult → همان portfolio_returns → همان bootstrap)؛ دیگر
    # fallback به r معاملات مستقل نیست (ایراد ممیز §۳.۴/§7.5).
    import portfolio_engine as PE
    for mult, lbl in ((2, "cost2x"), (3, "cost3x")):
        rs = PE.run_portfolio(
            SYMBOLS, train_end_ms=None, max_open=2,
            holdout_start_ms=HOLDOUT_START, carry_positions=False,
            fee_pct=0.001 * mult, slippage_pct=0.0005 * mult)
        srets, _ = portfolio_returns(rs, FREQ_BARS, overlap=False)
        b = block_bootstrap(srets, n_paths=2000)
        out[lbl] = b
        print(f"هزینه ×{mult} (همان روش): "
              f"P50={b['final_p50']:,.0f} "
              f"زیان%={b['prob_loss_pct']:.1f} "
              f"terminal<50%={b['prob_terminal_below_50pct']:.2f}")
    with open(os.path.join(HERE, "research_v981_montecarlo.json"),
              "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"✓ research_v981_montecarlo.json ({time.time()-t0:.0f}s)")


if __name__ == "__main__":
    main()
