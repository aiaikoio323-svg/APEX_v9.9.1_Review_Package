#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۲۰ (v2 — بازنگری پس از ممیزی) — رژیم × همبستگی.

پرسش توصیفی (بدون تصمیم کانفیگ): آیا همبستگی بازدهی روزانهٔ
۸ نماد در رژیم خرسی بالاتر می‌رود و شاخص تقریبی N_eff پایین
می‌آید؟

**اصلاحات نسخهٔ ۲ (پاسخ به ممیزی بیرونی):**

  A) EMA200 علّی روی «تاریخچهٔ کامل» هر نماد محاسبه می‌شود و
     سری پرچم رژیم در مرز HOLDOUT بریده می‌شود — دیگر EMA200
     HOLDOUT از صفرِ همان برش ساخته نمی‌شود (ایراد warm-up).
     روزهای ابتدایی هر نماد که EMA200 هنوز «گرم» نیست
     (j < WARMUP=200 از ابتدای تاریخچهٔ همان نماد) از محاسبهٔ
     آمار کنار گذاشته می‌شوند، نه اینکه با برچسب ناپایدار بشمارند.

  B) قاعدهٔ تساوی رأی‌گیری صریح شد: رژیم بازار = bull اگر تعداد
     رأی bull «اکیداً بیشتر از نصف» باشد (votes > N/2)؛ تساوی
     دقیقاً N/2 → bear (نیم‌بند محافظه‌کارانه؛ در تساوی، جهت
     «صعودی» ادعا نمی‌شود). این قاعده در TEST_R5 واقعاً آزموده
     می‌شود (نه شرط always-true).

  C) دامنهٔ نمادها صریحاً assert می‌شود: تحلیل فقط با هر ۸ نمادِ
     تعریف‌شده اجرا می‌شود (n_symbols == 8)؛ کمتر → خطای صریح،
     نه تحلیلِ بی‌سند روی زیرمجموعه.

  D) hash فایل دادهٔ هر نماد (sha256، ۱۶ نویسهٔ اول) در خروجی
     ثبت می‌شود تا اعداد به منبع دادهٔ مشخص قفل شوند.

  E) تفسیر N_eff در خروجی/سند تعدیل شد: «شاخص تقریبی مبتنی بر
     همبستگی متوسط» — نه «تعداد دارایی مستقل واقعی» (وزن برابر
     و ساختار کوواریانسِ متوسط‌پذیر فرض است).

هیچ قاعده/گیت/کانفیگی از این فاز استخراج نمی‌شود.
"""
import bisect
import hashlib
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import numpy as np

import apex_core_v4 as core
from backtest_engine import load_symbol_data
import param_research as PR

OUT_DIR = os.path.join(_HERE, "regime_corr_out")
MIN_DAYS = 60
WARMUP = 200          # حداقل کندل برای گرم‌شدن EMA200 (همان span)
N_SYMBOLS_REQUIRED = 8


def daily_log_returns(dfd):
    c = np.asarray(dfd["close"], dtype=float)
    ts = np.asarray(dfd["ts"], dtype=np.int64)
    r = np.diff(np.log(c))
    return ts[1:], r


def regime_flags(dfd):
    """پرچم bull هر روز — همان تعریف EMA200 هسته.

    v2: پارامتر dfd باید «تاریخچهٔ کامل» نماد باشد؛ پرچمِ روز j
    فقط برای j >= WARMUP معتبر است (فراخوان‌ها باید فیلتر کنند).
    """
    ema = core.ewm_span(dfd["close"], 200)
    return [dfd["close"][j] > ema[j]
            for j in range(len(dfd["close"]))]


def market_vote(votes):
    """قاعدهٔ صریح رأی‌گیری رژیم بازار (v2 — اصلاح B).

    bull فقط با اکثر «اکید»: sum(votes) > N/2.
    تساوی دقیق N/2 → bear (محافظه‌کارانه: در تساوی جهت صعودی
    ادعا نمی‌شود). این قرارداد با متن تست R5 هم‌اکنون یکی است.
    """
    return 1 if sum(votes) > (len(votes) / 2.0) else 0


def data_hash(path):
    """sha256 فایل داده (۱۶ نویسه) — قفل اعداد به منبع (اصلاح D)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def analyze(name, dfds, from_ms=None, to_ms=None, hashes=None):
    """v2 — EMA200 علّی روی تاریخچهٔ کامل؛ برش با from_ms/to_ms.

    dfds: {sym: dfd} با «تاریخچهٔ کامل» (نه برش HOLDOUT).
    from_ms/to_ms: پنجرهٔ زمانی روزهای مشترک (شامل مرز).
    روز j از نماد s فقط اگر j >= WARMUP (EMA گرم) وَ تَس نزدیک‌ترین
    کندل <= from_ms هست → در پنجره است؛ روزهای warm-up داخل پنجره
    هم حذف می‌شوند (پرچم ناپایدار ≠ داده).
    """
    syms = sorted(dfds.keys())
    if len(syms) != N_SYMBOLS_REQUIRED:
        raise ValueError(
            f"فاز ۲۰: تحلیل فقط با {N_SYMBOLS_REQUIRED} نماد معتبر"
            f" است؛ {len(syms)} نماد بارگذاری شد ({syms}) — دادهٔ"
            " ناقص، نتیجهٔ بی‌سند")
    flags = {s: regime_flags(dfds[s]) for s in syms}
    rr = {}
    for s in syms:
        t, r = daily_log_returns(dfds[s])
        rr[s] = dict(zip(t.tolist(), r.tolist()))
    common = set.intersection(*[set(rr[s].keys()) for s in syms])
    if from_ms is not None:
        common = {t for t in common if t >= from_ms}
    if to_ms is not None:
        common = {t for t in common if t <= to_ms}
    common = sorted(common)
    close_ts = {s: [u + core.TRIM for u in dfds[s]["ts"]]
                for s in syms}
    rows_bull, rows_bear = [], []
    skipped_warmup = 0
    for t in common:
        votes = []
        ok_warm = True
        for s in syms:
            j = bisect.bisect_right(close_ts[s], t) - 1
            if j < WARMUP:                 # EMA200 هنوز گرم نشده
                ok_warm = False
                break
            votes.append(1 if flags[s][j] else 0)
        if not ok_warm:
            skipped_warmup += 1
            continue
        mkt = market_vote(votes)
        row = [rr[s][t] for s in syms]
        (rows_bull if mkt else rows_bear).append(row)
    out = {"days": len(common) - skipped_warmup,
           "skipped_warmup": skipped_warmup,
           "n_symbols": len(syms)}
    for label, rows in (("bull", rows_bull), ("bear", rows_bear)):
        if len(rows) < MIN_DAYS:
            out[label] = None
            continue
        R = np.asarray(rows)          # سطرها=روزها، ستون‌ها=نمادها
        C = np.corrcoef(R, rowvar=False)   # همبستگی بین نمادها
        n = len(syms)
        iu = np.triu_indices(n, 1)
        mean_rho = float(C[iu].mean())
        n_eff = n / (1.0 + (n - 1) * mean_rho)
        out[label] = {"days": int(len(rows)),
                      "mean_rho": round(mean_rho, 3),
                      "n_eff_index": round(n_eff, 2)}
    if hashes:
        out["data_hashes"] = hashes
    return out


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    dfds, hashes = {}, {}
    # v9.9.1 — مسیر داده از resolver مرکزی (data/multi؛ نه
    # HERE/data قدیمی که در بسته وجود ندارد):
    from apex_paths import resolve_data_dir as _rdd
    _data_dir = _rdd()
    for s in PR.SYMBOLS:
        path = os.path.join(_data_dir, f"{s}_1d.csv")
        _, dfd = load_symbol_data(s)
        if dfd is None or len(dfd["ts"]) <= 400:
            raise SystemExit(
                f"فاز ۲۰: دادهٔ {s} ناقص/غایب — تحلیل ۸ نماد قابل"
                " اجرا نیست (اصلاح C ممیزی)")
        if os.path.exists(path):
            hashes[s] = data_hash(path)
        dfds[s] = dfd
    # v2 — هر دو بازه از «همان» سری رژیم علّیِ گرم‌شده بریده
    # می‌شوند؛ دیگر HOLDOUT جدا از ابتدا محاسبه نمی‌شود.
    train = analyze("TRAIN", dfds, to_ms=PR.SPLIT_VAL_MS - 1,
                    hashes=hashes)
    hold = analyze("HOLDOUT", dfds, from_ms=PR.SPLIT_VAL_MS,
                   hashes=hashes)
    print("TRAIN:", {k: train[k] for k in ("days", "skipped_warmup",
                                           "n_symbols")})
    for lbl in ("bull", "bear"):
        print(f"  {lbl}:", train[lbl])
    print("HOLDOUT:", {k: hold[k] for k in ("days", "skipped_warmup",
                                            "n_symbols")})
    for lbl in ("bull", "bear"):
        print(f"  {lbl}:", hold[lbl])

    tr_bull, tr_bear = train["bull"], train["bear"]
    ho_bull, ho_bear = hold["bull"], hold["bear"]
    # الگوی اعلام‌شده از TRAIN + تأیید/عدم‌تأیید در HOLDOUT
    pattern = (tr_bear["mean_rho"] > tr_bull["mean_rho"] + 0.05)
    confirm = None
    if ho_bear and ho_bull:
        confirm = bool(ho_bear["mean_rho"] > ho_bull["mean_rho"] + 0.05)
    print(f"\nالگوی TRAIN (ρ در bear بالاتر): {pattern}")
    print(f"تأیید در HOLDOUT (اختلاف > 0.05): {confirm}")

    out = {"version": "phase20-v2-warmup",
           "train": train, "holdout": hold,
           "pattern_in_train": pattern,
           "confirmed_in_holdout": confirm,
           "notes": ("EMA200 علّی روی تاریخچهٔ کامل؛ تساوی رأی → bear؛"
                     " N_eff شاخص تقریبی مبتنی بر همبستگی متوسط است،"
                     " نه تعداد دارایی مستقل واقعی")}
    with open(os.path.join(OUT_DIR, "regime_corr.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved → regime_corr_out/regime_corr.json")
    return out


if __name__ == "__main__":
    main()
