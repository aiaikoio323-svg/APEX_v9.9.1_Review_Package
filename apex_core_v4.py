#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""هستهٔ APEX v4 — مشترک بین اپ دسکتاپ و اندروید.

خودکفا (بدون وابستگی به اینترنت/کتابخانهٔ خارجی):
- موتور سیگنال دونچیان/ATR دوطرفه عین مشاور بیتکوین
- پارامترهای کالیبره‌شدهٔ per-asset (از بک‌تست train-only)
- حالت آفلاین کامل: دادهٔ جاسازی‌شدهٔ CSV اختیاری + دکمهٔ «به‌روزرسانی»
  (فقط با کلیک کاربر و اینترنت موجود؛ در غیابش اپ کامل کار می‌کند)
- گیت بازار تهران: تعطیلات پنجشنبه/جمعه + پنجرهٔ ساعت ۱۰–۱۹ تهران
"""
import bisect
import csv
import json
import math
import os
from datetime import datetime, timedelta, timezone

TEH_TZ = timezone(timedelta(hours=3, minutes=30))
TRIM = 24 * 3600 * 1000

# پارامترهای هر دارایی — v9.8 (پژوهش دوعاملی WFA + گواهی holdout)
# روش: گرید ۹۰ (ورود/خروج) → ۱۰۸ (استاپ/تریل) روی train تا ۲۰۲۵-۰۱؛
# انتخاب modal از پنجره‌های WFA؛ holdout قفل ۲۲ماهه (۲۰۲۵→۲۰۲۶)
# NEW: CAGR +14.1% / MDD 15.2% (max_open=2) در برابر پارامترهای v9.7
# منفی. جزئیات: RESEARCH_v98.md + research_v98_*.json
PARAMS = {
    "BTCUSDT":dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12,
                       stop_mult=3.0, trail_mult=4.0),
    "ETHUSDT":dict(entry_n=36, exit_n=12, s_entry_n=12, s_exit_n=12,
                       stop_mult=3.0, trail_mult=4.0),
    "BNBUSDT":dict(entry_n=24, exit_n=12, s_entry_n=12, s_exit_n=12,
                       stop_mult=3.0, trail_mult=4.0),
    "XRPUSDT":dict(entry_n=24, exit_n=24, s_entry_n=8, s_exit_n=16),
    "SOLUSDT":dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12,
                       stop_mult=3.0, trail_mult=4.0),
    "TRXUSDT":dict(entry_n=24, exit_n=24, s_entry_n=12, s_exit_n=8),
    "HYPEUSDT":dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12),
    "ZECUSDT":dict(entry_n=24, exit_n=12, s_entry_n=12, s_exit_n=12,
                       stop_mult=3.0, trail_mult=4.0),
    "DOGEUSDT":dict(entry_n=24, exit_n=12, s_entry_n=12, s_exit_n=12,
                       stop_mult=5.0, trail_mult=3.0),
    "ADAUSDT":dict(entry_n=48, exit_n=12, s_entry_n=12, s_exit_n=12,
                       stop_mult=3.0, trail_mult=3.0),
    "PAXGUSDT":dict(entry_n=36, exit_n=18, s_entry_n=12, s_exit_n=12),
    "USD_TMN":dict(entry_n=24, exit_n=18, s_entry_n=8, s_exit_n=12),
    "GOLD18_TMN":dict(entry_n=24, exit_n=18, s_entry_n=16, s_exit_n=8),
}
# v9.8 — نمادهایی که پژوهش v9.8 لبهٔ OOS مثبت و پایدار نشان داد؛
# بقیه (XRP/TRX/PAXG/HYPE/USD_TMN/GOLD18_TMN) OOS منفی/بدون داده کافی
# داشتند و پارامترهایشان دست‌نخورده ماند (v9.4). تصمیم فعال‌سازی هر
# نماد در پیکربندی auto (cfg assets) است، نه اینجا.
V98_VALIDATED = {"BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "ZECUSDT",
                 "DOGEUSDT", "ADAUSDT"}
BASE_STOPS = dict(stop_mult=4.0, trail_mult=4.0, s_stop_mult=2.5, s_trail_mult=3.0)
ASSET_META = {
    "BTCUSDT":    ("بیتکوین", "crypto", "4h", "$"),
    "ETHUSDT":    ("اتریوم", "crypto", "4h", "$"),
    "BNBUSDT":    ("بی‌ان‌بی", "crypto", "4h", "$"),
    "XRPUSDT":    ("ریپل", "crypto", "4h", "$"),
    "SOLUSDT":    ("سولانا", "crypto", "4h", "$"),
    "TRXUSDT":    ("ترون", "crypto", "4h", "$"),
    "HYPEUSDT":   ("هایپرلیکوئید", "crypto", "4h", "$"),
    "ZECUSDT":    ("زیکش", "crypto", "4h", "$"),
    "DOGEUSDT":   ("دوج‌کوین", "crypto", "4h", "$"),
    "ADAUSDT":    ("کاردانو", "crypto", "4h", "$"),
    "PAXGUSDT":   ("طلای جهانی (اونس)", "gold", "4h", "$"),
    "USD_TMN":    ("دلار آزاد تهران", "tehran", "1d", "تومان"),
    "GOLD18_TMN": ("طلای ۱۸ عیار تهران", "tehran", "1d", "تومان"),
}
RT_COST = {"crypto": 0.30, "gold": 0.30, "tehran": 0.60}


def ewm_alpha(xs, alpha):
    y = xs[0]
    out = [y]
    for x in xs[1:]:
        y += alpha * (x - y)
        out.append(y)
    return out


def ewm_span(xs, span):
    return ewm_alpha(xs, 2.0 / (span + 1.0))


# ── رژیم روزانهٔ علّی (APEX v9.9 · PHASE 2 ممیزی سوم P0-06) ──
# قبلاً هر مصرف‌کننده (موتور بک‌تست، analyze/replay زنده، WFA)
# EMA200 روزانه را جداگانه روی «برش داده‌ای خودش» می‌ساخت؛ برش‌های
# WFA با شمارش 4h بریده می‌شدند (۳۳/۲۰ روز به‌جای ≥۲۰۰ روز) →
# EMA200 روزانه با تاریخچهٔ ناکافی (ممیزی §P0-06).
#
# روش جدید (طبق مشخصات PHASE 2): سری EMA200 روزانه «یک‌بار روی کل
# تاریخ موجود» محاسبه می‌شود (initialize = اولین close؛ همگرایی
# نمایی alpha=2/201)، سپس مقدار «تکمیل‌شدهٔ آخر» به هر مهر 4h
# نگاشت می‌شود. کندل روزانهٔ در حال شکل‌گیری هرگز استفاده نمی‌شود
# (فقط dailyهای با close_ts <= t).
#
# min_daily_bars: حداقل سابقهٔ روزانه برای «اعتبار» رژیم؛ اگر
# تاریخچه < این مقدار باشد رژیم نامعلوم است (None) نه اینکه با
# EMA نیمه‌گرم حدس زده شود — فراخوان‌دهنده باید سیگنال را در این
# حالت محافظه‌کارانه رد کند.
EMA200_DAILY_MIN_BARS = 200


def daily_regime_series(df_daily, min_bars=EMA200_DAILY_MIN_BARS):
    """سری رژیم علّی از دادهٔ روزانهٔ کامل.

    خروجی: (close_ts, bull) که bull[j] = close[j] > EMA200[j] برای
    کندل روزانهٔ j — «بعد از بسته‌شدن» کندل j معتبر است.
    min_bars رعایت می‌شود: j < min_bars-1 → bull[j] = None.
    """
    if not df_daily or not df_daily.get("close"):
        return [], []
    closes = df_daily["close"]
    ema = ewm_span(closes, 200)
    close_ts = [t + TRIM for t in df_daily["ts"]]
    bull = [(closes[j] > ema[j]) if j >= min_bars - 1 else None
            for j in range(len(closes))]
    return close_ts, bull


def regime_at(close_ts, bull, t):
    """رژیم در زمان t: کندل روزانهٔ آخر که «بسته‌شده» باشد.

    None یعنی سابقهٔ روزانه کافی نیست → فراخوان‌دهنده محافظه‌کار.
    """
    import bisect
    j = bisect.bisect_right(close_ts, t) - 1
    if j < 0:
        return None
    return bull[j]


def atr_arr(h, l, c, n=14):
    tr = [h[0] - l[0]]
    for i in range(1, len(c)):
        pc = c[i - 1]
        tr.append(max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc)))
    return ewm_alpha(tr, 1.0 / n)


def donchian(xs, n, kind):
    out = [None] * len(xs)
    for i in range(n, len(xs)):
        w = xs[i - n:i]
        out[i] = max(w) if kind == "max" else min(w)
    return out


def read_csv_ohlcv(path):
    ts, o, h, l, c = [], [], [], [], []
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        for row in csv.reader(f):
            if not row or row[0] == "ts":
                continue
            try:
                ts.append(int(row[0]))
                o.append(float(row[1])); h.append(float(row[2]))
                l.append(float(row[3])); c.append(float(row[4]))
            except Exception:
                continue
    if not ts:
        return None
    return {"ts": ts, "open": o, "high": h, "low": l, "close": c}


def regime_bucket(close, ema200, runmax):
    """حکم چرخهٔ بیتکوین روی هر دارایی: گاوی تازه/ریکاوری، خرسی زودهنگام/عمیق."""
    bull = close > ema200
    dd = close / runmax - 1 if runmax else 0.0
    if bull:
        return ("bull_fresh" if dd > -0.20 else "bull_recover")
    return ("bear_early" if dd > -0.55 else "bear_deep")


BUCKET_FA = {"bull_fresh": "گاویِ تازه", "bull_recover": "گاویِ در حال ریکاوری",
             "bear_early": "خرسیِ زودهنگام", "bear_deep": "خرسیِ عمیق"}


def analyze(symbol, df, df_daily=None, risk_pct=2.0, equity=10000.0):
    """تحلیل کامل یک دارایی با دادهٔ OHLC. خروجی: کارت مشاوره (dict)."""
    if df is None or len(df["ts"]) < 60:
        return None
    p = dict(BASE_STOPS)
    p.update(PARAMS.get(symbol, {}))
    c, h, l = df["close"], df["high"], df["low"]
    n = len(c)
    hh = donchian(h, p["entry_n"], "max")
    ll = donchian(l, p["exit_n"], "min")
    ll_s = donchian(l, p["s_entry_n"], "min")
    hh_s = donchian(h, p["s_exit_n"], "max")
    a = atr_arr(h, l, c, 14)
    # رژیم از سری روزانه (اگر نبود: خود سری) — v9.9 PHASE 2:
    # سری علّی مرکزی با حداقل سابقه؛ None = سابقه ناکافی (نه حدس)
    dd = df_daily if df_daily else df
    close_ts_d, bull_d = daily_regime_series(dd)
    if not close_ts_d:            # دادهٔ روزانه خالی → fallback قدیم
        ema200_d = ewm_span(dd["close"], 200)
        bull_d = [dd["close"][j] > ema200_d[j]
                  for j in range(len(dd["close"]))]
        close_ts_d = [t + TRIM for t in dd["ts"]]
    bear_last = None if bull_d[-1] is None else not bull_d[-1]
    i = n - 1
    px = c[i]
    # حکم چرخه
    runmax = c[0]
    rmax = [runmax]
    for v in c[1:]:
        runmax = max(runmax, v)
        rmax.append(runmax)
    bucket = regime_bucket(px, ewm_span(c, 200)[-1], rmax[-1])
    # موقعیت در جریان (replay علّی)
    pos, trig, trig_s = replay(df, p, bull_d, close_ts_d)
    atr = a[i]
    hh_now, ll_now = hh[i], ll[i]
    ll_s_now, hh_s_now = ll_s[i], hh_s[i]
    # تریگر ورود بعدی = سقف/کف دونچیان فعلی
    # سایز و ریسک — v9.4 Phase14 (P1): محاسبهٔ نمایشی qty جهت‌دار شد
    # (قبلاً همیشه با stop_mult لانگ — شورت را غلط نشان می‌داد) و
    # منبع حقیقت اجرا compute_order موتور است (risk/dist واقعی)؛
    # اینجا فقط مقدار «اِعمال» هر جهت با مولتی‌پلایر همان جهت.
    stop_long = px - p["stop_mult"] * atr
    stop_short = px + p["s_stop_mult"] * atr
    dist_long = abs(px - stop_long) or 1e-12
    dist_short = abs(stop_short - px) or 1e-12
    qty_long = round(equity * risk_pct / 100.0 / dist_long, 6)
    qty_short = round(equity * risk_pct / 100.0 / dist_short, 6)
    card = {
        "symbol": symbol, "name_fa": ASSET_META[symbol][0], "tf": ASSET_META[symbol][2],
        "unit": ASSET_META[symbol][3], "family": ASSET_META[symbol][1],
        "price": px, "atr": atr, "atr_pct": round(atr / px * 100, 2),
        # v9.4 Phase22 (P0-2 ممیزی) — مهر زمانی قیمت: px = آخرین
        # close؛ زمانش close-time آخرین کندل است. مسیر اجرا از این
        # مهر price_age_sec واقعی می‌سازد (گیت تازگی قیمت در ریسک).
        "price_ts_ms": df["ts"][-1] + TRIM,
        "bucket": bucket, "bucket_fa": BUCKET_FA[bucket],
        "bear_regime": bear_last,
        "trigger_long": hh_now, "trigger_short": ll_s_now,
        "exit_long": ll_now, "exit_short": hh_s_now,
        "stop_long": stop_long, "stop_short": stop_short,
        "dist_trigger_pct": round((hh_now / px - 1) * 100, 2) if hh_now else None,
        "dist_trigger_short_pct": round((ll_s_now / px - 1) * 100, 2) if ll_s_now else None,
        "qty_at_risk": qty_long, "qty_at_risk_short": qty_short,
        "risk_pct": risk_pct, "equity": equity,
        "position": pos, "params": p,
        "bars": n, "last_ts": df["ts"][-1],
    }
    return card


def replay(df, p, bull_d, close_ts):
    """بازپخsci علّی — پوزیشن در جریان (عین مشاور بیتکوین)."""
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    n = len(c)
    hh = donchian(h, p["entry_n"], "max")
    ll = donchian(l, p["exit_n"], "min")
    ll_s = donchian(l, p["s_entry_n"], "min")
    hh_s = donchian(h, p["s_exit_n"], "max")
    a = atr_arr(h, l, c, 14)

    def bear_at(t):
        # v9.9 PHASE 2 — رژیم نامعلوم (سابقهٔ روزانه ناکافی) →
        # محافظه‌کارانه شورت مجاز نیست (گیت بسته)
        j = bisect.bisect_right(close_ts, t + 0) - 1
        if j < 0 or bull_d[j] is None:
            return False
        return not bull_d[j]
    events = sorted([(i, 1) for i in range(n) if hh[i] is not None and c[i] > hh[i]] +
                    [(i, -1) for i in range(n)
                     if ll_s[i] is not None and c[i] < ll_s[i]
                     and bear_at(df["ts"][i] + (4 * 3600 * 1000))])
    pos = None
    k = 0
    while k < len(events):
        si, side = events[k]
        ent = si + 1
        if ent >= n:
            break
        px_in = o[ent]
        a_e = a[si]
        sm = p["stop_mult"] if side == 1 else p["s_stop_mult"]
        tm = p["trail_mult"] if side == 1 else p["s_trail_mult"]
        if not (a_e and math.isfinite(a_e) and a_e > 0):
            k += 1
            continue
        stop0 = px_in - sm * a_e if side == 1 else px_in + sm * a_e
        if abs(px_in - stop0) <= 0:
            k += 1
            continue
        ext = h[ent] if side == 1 else l[ent]
        stop = stop0
        m, exit_i = ent, None
        while m < n:
            if m > ent:
                if side == 1:
                    ext = max(ext, h[m - 1])
                    stop = max(stop, ext - tm * a[m - 1])
                else:
                    ext = min(ext, l[m - 1])
                    stop = min(stop, ext + tm * a[m - 1])
            if (l[m] <= stop) if side == 1 else (h[m] >= stop):
                exit_i = m
                break
            xs = (ll[m] is not None and c[m] < ll[m]) if side == 1 else \
                 (hh_s[m] is not None and c[m] > hh_s[m])
            if xs and m > si:
                exit_i = min(m + 1, n - 1)
                break
            m += 1
        if exit_i is None:
            pos = {"side": ("LONG" if side == 1 else "SHORT"), "px_in": px_in,
                   "stop0": stop0, "stop": stop, "t_in": df["ts"][ent],
                   "bars_held": n - 1 - ent}
            break
        while k < len(events) and events[k][0] < exit_i:
            k += 1
    return pos, hh[-1], ll_s[-1]


def tehran_market_gate(now=None):
    """گیت بازار تهران: پنجشنبه/جمعه بسته؛ پنجرهٔ ۱۰–۱۹ تهران برای اسکن.

    v9.4 Phase14 (P0-2) — نگاشت weekday درست شد: پایتون Mon=0…
    Sun=6، پس پنجشنبه=3 و جمعه=4. مجموعهٔ قدیمی (3,6) عملاً
    پنجشنبه+یکشنبه را بسته و جمعه را باز می‌گرفت (باگ ممیزی بیرونی).
    """
    now = now or datetime.now(TEH_TZ)
    wd = now.weekday()          # Mon=0 Tue=1 Wed=2 Thu=3 Fri=4 Sat=5 Sun=6
    closed_day = wd in (3, 4)  # پنجشنبه و جمعه
    in_window = 10 <= now.hour < 19
    return {"closed_day": closed_day, "in_window": in_window,
            "open": (not closed_day) and in_window,
            "tehran_now": now.strftime("%Y-%m-%d %H:%M")}


def freshness(df, now_ms=None):
    """تازگی داده: ساعت از آخرین کندل."""
    if not df or not df["ts"]:
        return None
    now_ms = now_ms or int(datetime.now(timezone.utc).timestamp() * 1000)
    return round((now_ms - df["ts"][-1]) / 3.6e6, 1)
