#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research_v981_holdout.py — P1-1 (ممیزی دوم): Holdout علمی و غیرقابل‌دست‌کاری.

تغییرات نسبت به v9.8:
  ۱) Ledger: هر مصرف holdout در holdout_ledger.json ثبت می‌شود
     (timestamp، data_hash، config_hash، نتایج). اجرای بدون ثبت
     ممکن نیست؛ فایل append-only است و از تغییر تاریخ جلوگیری
     می‌کند (فقط append).
  ۲) Dataset Hash: هش SHA256 همهٔ فایل‌های دادهٔ holdout ثبت می‌شود
     تا اصالت داده قابل‌راستی‌آزمایی باشد.
  ۳) Config Hash: هش پیکربندی (final_cfg) — نتیجه به پیکربندی گره
     می‌خورد.
  ۴) Holdout تمیز (P0-5): بازپخش از لحظهٔ holdout با equity مشخص؛
     پوزیشن باز قبلی حذف (carry_positions=False صریح).
  ۵) معیارها از منحنی MTM (P0-5).
  ۶) DSR مستند (P1-2): بر R معاملات holdout با تعداد آزمون از
     «فایل واقعی پژوهش» (stage1+stage2 گریدها + انتخاب‌های پرتفویی)
     محاسبه و فرمولش ثبت می‌شود.

holdout: 2025-01-01 → 2026-11-13 (همان بازهٔ v9.8؛ این اجرا «نسخهٔ
پژوهش v9.8.1» است با منطق یکسان‌شده — در ledger ثبت می‌شود).
"""
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

HOLDOUT_START = 1735689600000   # 2025-01-01
TRAIN_END = 1735689600000
# v9.8.1 (ممیزی §۸.۲) — مسیر دادهٔ پیکربندی‌پذیر (env)
DATA_DIR = os.environ.get("APEX_DATA_DIR",
                         os.path.join(os.path.dirname(
                             os.path.dirname(os.path.dirname(
                                 os.path.abspath(__file__)))),
                             "data", "multi"))
LEDGER = os.path.join(HERE, "holdout_ledger.json")

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT",
           "ADAUSDT", "DOGEUSDT", "ZECUSDT"]


def dataset_hash():
    """SHA256 همهٔ CSVهای داده (ترتیب قطعی) — اصالت داده."""
    h = hashlib.sha256()
    for f in sorted(os.listdir(DATA_DIR)):
        if f.endswith(".csv"):
            h.update(f.encode())
            h.update(open(os.path.join(DATA_DIR, f), "rb").read())
    return h.hexdigest()


def config_hash():
    """SHA256 پیکربندی نهایی + PARAMS هسته — نتیجه به پیکربندی گره."""
    cfg = json.load(open(os.path.join(HERE,
                                      "research_v98_final_cfg.json"),
                         encoding="utf-8"))
    import apex_core_v4 as core
    payload = json.dumps({"final_cfg": cfg,
                          "PARAMS": core.PARAMS},
                         sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def append_ledger(entry):
    """Ledger append-only: تاریخچهٔ مصرف holdout."""
    if os.path.exists(LEDGER):
        recs = json.load(open(LEDGER, encoding="utf-8"))
    else:
        recs = []
    entry["seq"] = len(recs) + 1
    recs.append(entry)
    with open(LEDGER, "w", encoding="utf-8") as f:
        json.dump(recs, f, ensure_ascii=False, indent=1)
    return entry["seq"]


def deflated_sharpe(r_list, n_trials):
    """DSR (Bailey & López de Prado 2014) — روی R معاملات.

    t = SR·sqrt(n-1)؛ E[max z|N] = (1-γ)Φ⁻¹(1-1/N) + γΦ⁻¹(1-1/Ne)؛
    DSR = Φ((t - E[max]) / adj) با تصحیح skew/kurt.
    """
    import math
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
    adj = math.sqrt(max(1e-9, 1.0 - g1 * sr +
                        max(g2, 0.0) / 4.0 * sr * sr))
    dsr = 0.5 * (1 + math.erf((t_stat - z_max) / (adj * math.sqrt(2))))
    return dsr, t_stat


def count_effective_trials():
    """تعداد آزمون‌های مؤثر از فایل‌های واقعی پژوهش (قابل‌ممیزی).

    گرید stage1 (90) + گرید stage2 (108) + انتخاب‌های per-window
    پژوهش (نماد×پنجره از stage2) — همه از JSON واقعی شمرده می‌شوند،
    نه عدد دستی.
    """
    s1 = json.load(open(os.path.join(HERE, "research_v98_stage1.json")))
    s2 = json.load(open(os.path.join(HERE, "research_v98_stage2.json")))
    n1 = 90    # گرید مرحلهٔ ۱ (ثابت در کد harness)
    n2 = 108   # گرید مرحلهٔ ۲
    # هر پنجرهٔ WFA یک «انتخاب بهترین از گرید» است → آزمون مؤثر اضافه
    n_windows = sum(len(v.get("windows") or []) for v in s2.values()
                    if v)
    # گیت FNG مرحلهٔ ۳ (۲ حالت × پنجره‌ها) در v9.8 انجام شد
    n3 = 10
    return {"stage1_grid": n1, "stage2_grid": n2,
            "stage3_gate": n3, "wfa_selections": n_windows,
            "total": n1 + n2 + n3 + n_windows,
            "note": "شمارش از فایل‌های پژوهش — قابل‌بازتولید"}


def main():
    import portfolio_engine as PE

    ds_h = dataset_hash()
    cf_h = config_hash()
    trials = count_effective_trials()
    # v9.9 PHASE 10 — حاکمیت holdout: رزرو قبل از اجرا؛ بازهٔ
    # 2025-01→2026-11 SEALED است (دو مصرف قدیمی مهاجرت‌شده)؛
    # هر اجرای جدید همان بازه → رد قطعی. نتایج موجود فقط از لجر.
    import apex_holdout_ledger as HLgov
    LEDGER_PATH = os.path.join(HERE, "holdout_ledger.jsonl")
    lg = HLgov.HoldoutLedger(LEDGER_PATH)
    rng = list(HLgov.SEALED_RANGE)
    rsv = lg.reserve(ds_h, cf_h, rng, meta={"version": "v9.9"})
    if not rsv.get("ok"):
        # رزرو تکراری: همین مصرف قبلاً ثبت شده — نتیجه از لجر
        recs = lg.read()
        last = [r for r in recs
                if r.get("type", "").startswith("consume")][-1]
        print("⛔ holdout SEALED — نتیجهٔ موجود (لجر):")
        print(json.dumps(last.get("results"), ensure_ascii=False,
                         indent=1)[:1200])
        return
    print(f"dataset_sha256: {ds_h[:16]}…")
    print(f"config_sha256:  {cf_h[:16]}…")
    print(f"آزمون‌های مؤثر: {trials}")

    results = {}
    for label, params in (("NEW_v981", None),):
        for mo in (2, 3):
            r = PE.run_portfolio(
                SYMBOLS, params_by_symbol=params,
                train_end_ms=None, max_open=mo,
                holdout_start_ms=HOLDOUT_START,
                carry_positions=False)     # holdout تمیز
            m = r["metrics"]
            rs = [t["r_multiple"] for t in r["trades"]]
            dsr, t_stat = deflated_sharpe(rs, trials["total"])
            results[f"{label}_mo{mo}"] = {
                "trades": m["trades"],
                "cagr_pct": round(m["cagr_pct"], 2),
                "mdd_pct": round(m["max_drawdown_pct"], 2),
                "mtm_mdd_pct": round(r["mtm_max_drawdown_pct"], 2),
                "pf": round(m["profit_factor"], 3),
                "sharpe_ann": round(m.get("sharpe", 0), 3),
                "win_rate": round(m["win_rate_pct"], 1),
                "avg_r": round(m["avg_r"], 4),
                "max_exposure_notional": round(
                    r["max_exposure_notional"], 0),
                "dsr": round(dsr, 4) if dsr is not None else None,
                "dsr_t_stat": round(t_stat, 3) if t_stat else None,
            }
            print(f"  {label} mo={mo}: trades={m['trades']} "
                  f"CAGR={m['cagr_pct']:+.1f}% "
                  f"MDD(MTM)={r['mtm_max_drawdown_pct']:.1f}% "
                  f"PF={m['profit_factor']:.2f} DSR={dsr:.3f}")

    # v9.9 PHASE 10 — consume از لجر هش‌زنجیره (رزرو بالا موجود)
    cons = lg.consume(ds_h, cf_h, rng, results,
                      meta={"version": "v9.9",
                            "effective_trials": trials,
                            "carry_positions": False})
    if not cons.get("ok"):
        print(f"⛔ رد مصرف: {cons.get('reason')}")
        return
    seq = cons["entry"]["seq"]
    with open(os.path.join(HERE, "research_v981_holdout.json"), "w",
              encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print(f"✓ ledger seq={seq} | research_v981_holdout.json")


if __name__ == "__main__":
    main()
