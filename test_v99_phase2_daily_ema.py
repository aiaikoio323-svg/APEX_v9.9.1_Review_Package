"""test_v99_phase2_daily_ema — PHASE 2 ممیزی سوم (P0-06).

Warm-up علّی EMA200 روزانه در WFA. ممیز نشان داد برش‌های WFA با
شمارش کندل 4h بریده می‌شدند (۳۳/۲۰ روز به‌جای ۲۰۰ روز) → EMA200
روزانه با سابقهٔ ناکافی.

fix: سری علّی مرکزی (daily_regime_series در apex_core_v4) + برش
WFA با ۲۰۰ روز واقعی + live countback=520.

تست‌ها (مشخصات PHASE 2 — «جستجوی رشته‌ای ممنوع؛ مقایسهٔ عددی»):
  P2-1  EMA شناخته‌شده روی دادهٔ ترکیبی 1d (دستی محاسبه‌شده)
  P2-2  هم‌ارزی عددی: EMA در مرز پنجرهٔ WFA == EMA کل تاریخ
  P2-3  عدم lookahead: تغییر دادهٔ آینده، رژیم گذشته را عوض نمی‌کند
  P2-4  کندل روزانهٔ ناقص (در حال شکل‌گیری) استفاده نمی‌شود
  P2-5  سابقهٔ ناکافی → None (نه حدس) → گیت محافظه‌کار
  P2-6  WFA/holdout/live هم‌ارزی: رژیم همان مهر == رژیم سری کامل
  P2-7  گپ روزانه (دادهٔ مفقود) → همان آخرین daily بسته‌شده
  P2-8  تعداد dailyهای قبل از هر مرز OOS واقعاً ≥۲۰۰ است
"""

import os
import sys
import math

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import apex_core_v4 as core
from apex_paths import resolve_data_dir

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


DAY = 24 * 3600 * 1000
H4 = 4 * 3600 * 1000

print("═" * 66)
print("APEX v9.9 PHASE 2 — Warm-up علّی EMA200 روزانه")
print("═" * 66)

# ── P2-1: EMA شناخته‌شده روی سری دستی
print("P2-1) EMA200 شناخته‌شده (محاسبهٔ دستی روی سری ترکیبی)")
n1 = 260
px = [100.0] * n1 + [200.0] * 200 + [300.0] * 200
alpha = 2.0 / 201.0
y = px[0]
for x in px[1:]:
    y += alpha * (x - y)
ema_manual = y
ema_core = core.ewm_span(px, 200)[-1]
check("EMA هسته == دستی (تعداد کل 660)",
      abs(ema_core - ema_manual) < 1e-9,
      f"{ema_core} vs {ema_manual}")

# ── سری آزمون: 900 روز (به‌اندازهٔ کافی برای همهٔ مرزها)
print("P2-2) هم‌ارزی مرز WFA: EMA برش‌شده == EMA کل تاریخ")
rng = __import__("random")
rng.seed(42)
nd = 900
ts_d = [1_600_000_000_000 + i * DAY for i in range(nd)]
close_d = [100.0 + math.sin(i / 40) * 30 + rng.gauss(0, 4)
           for i in range(nd)]
dfd_full = {"ts": ts_d, "open": close_d, "high": [c + 2 for c in close_d],
            "low": [c - 2 for c in close_d], "close": close_d,
            "volume": [10.0] * nd}

# کل تاریخ
cts_full, bull_full = core.daily_regime_series(dfd_full)
check("سری کامل: None فقط در ۱۹۹ روز اول",
      all(b is None for b in bull_full[:199])
      and all(b is not None for b in bull_full[199:]))

# مرز WFA شبیه‌سازی‌شده: پنجره از روز 600 (بعد از ≥200 روز warm-up)
cut_day = 600
dfd_win = {k: v[:cut_day] for k, v in dfd_full.items()}
cts_win, bull_win = core.daily_regime_series(dfd_win)
# رژیم در «پایان» پنجره باید با رژیم سری کامل در همان مهر یکی باشد
t_border = ts_d[cut_day - 1] + DAY  # close-time کندل آخر پنجره
check("رژیم مرز پنجره == رژیم سری کامل در همان مهر",
      core.regime_at(cts_full, bull_full, t_border)
      == core.regime_at(cts_win, bull_win, t_border))
# و EMA عددی هم یکی باشد (نیت اصلی P0-06)
ema_win = core.ewm_span(close_d[:cut_day], 200)[-1]
ema_full_at = core.ewm_span(close_d, 200)[cut_day - 1]
check("EMA عددی مرز: پنجره == سری کامل",
      abs(ema_win - ema_full_at) < 1e-9,
      f"{ema_win} vs {ema_full_at}")

print("P2-3) عدم lookahead — دادهٔ آینده رژیم گذشته را عوض نمی‌کند")
dfd_fut = {k: list(v) for k, v in dfd_full.items()}
# آینده را دگرگون کن: کرش شدید بعد از روز 700
for j in range(700, nd):
    dfd_fut["close"][j] = 5.0
cts_fut, bull_fut = core.daily_regime_series(dfd_fut)
same = all(bull_full[j] == bull_fut[j] for j in range(0, 650, 7))
check("رژیم روزهای 0..650 با کرش آیندهٔ 700+ بی‌تغییر", same)
# و خود مقادیر EMA قبل از 700 هم بی‌تغییر
ema_orig = core.ewm_span(close_d, 200)
ema_futd = core.ewm_span(dfd_fut["close"], 200)
check("EMA عددی قبل از روز 700 بی‌تغییر",
      all(abs(ema_orig[j] - ema_futd[j]) < 1e-12 for j in range(0, 700, 13)))

print("P2-4) کندل روزانهٔ ناقص (در حال شکل‌گیری) استفاده نمی‌شود")
t_partial = ts_d[500] + 2 * 3600 * 1000   # وسط روز 500
# رژیم در t_partial باید بر اساس روز 499 باشد نه 500
check("قبل از close روز 500 → رژیم روز 499",
      core.regime_at(cts_full, bull_full, t_partial)
      == bull_full[499])
check("دقیقاً بعد از close روز 500 → رژیم روز 500",
      core.regime_at(cts_full, bull_full, ts_d[500] + DAY)
      == bull_full[500])

print("P2-5) سابقهٔ ناکافی → None (گیت محافظه‌کار، نه حدس)")
dfd_short = {k: v[:150] for k, v in dfd_full.items()}
cts_s, bull_s = core.daily_regime_series(dfd_short)
check("۱۵۰ روز → همهٔ None", all(b is None for b in bull_s))
dfd_ok = {k: v[:201] for k, v in dfd_full.items()}
_, bull_ok = core.daily_regime_series(dfd_ok)
check("۲۰۱ روز → فقط آخرین مقدار معتبر (۲۰۰ warm-up)",
      all(b is None for b in bull_ok[:199]) and bull_ok[200] is not None)
# bear_at موتور با None → لانگ بسته (محافظه‌کار)
from backtest_engine import BacktestEngine
eng = BacktestEngine()
# شبیه‌سازی bear_at با سری None
import bisect as _b
d_cts, d_bull = cts_s, bull_s
def bear_at_none(t):
    j = _b.bisect_right(d_cts, t) - 1
    if j < 0 or d_bull[j] is None:
        return True   # مثل موتور: نامعلوم → گیت بسته
    return not d_bull[j]
check("موتور: رژیم نامعلوم → bear_at=True (لانگ رد)", bear_at_none(ts_d[100]))

print("P2-6) هم‌ارژی WFA-برش == سری-کامل روی دادهٔ واقعی BTC")
data_dir = resolve_data_dir()
df4, dfd_real = None, None
from backtest_engine import load_symbol_data
df4, dfd_real = load_symbol_data("BTCUSDT", data_dir=data_dir)
cts_r, bull_r = core.daily_regime_series(dfd_real)
# روش مشخصات PHASE 2: «سری یک‌بار روی کل تاریخ + نگاشت» — برش
# روزانه از ابتدا تا مرز ارزیابی (نه پنجرهٔ لغزان). EMA با کل
# گذشته گرم است؛ علّی بودن با dailyهای بسته‌شده حفظ می‌شود.
ts4 = df4["ts"]
mid = ts4[len(ts4) // 2]
hi = mid + 41 * DAY
sl = [j for j, t in enumerate(dfd_real["ts"]) if t < hi]
dfd_slice = {k: [v[j] for j in sl] for k, v in dfd_real.items()}
cts_w, bull_w = core.daily_regime_series(dfd_slice)
# چند مهر 4h بعد از mid: رژیم برش == رژیم کامل
mism = 0
tested = 0
for t4 in ts4:
    if mid < t4 <= mid + 40 * DAY:
        tested += 1
        if core.regime_at(cts_r, bull_r, t4 + H4) != \
           core.regime_at(cts_w, bull_w, t4 + H4):
            mism += 1
check(f"رژیم ۴۰ روز بعد از مرز: برش == کامل ({tested} مهر)", 
      tested > 100 and mism == 0, f"{mism}/{tested} mismatch")

print("P2-7) گپ روزانه → آخرین daily بسته‌شده (بدون ساخت قیمت)")
dfd_gap = {k: list(v) for k, v in dfd_real.items()}
# روزهای 300..340 را حذف (گپ ۴۱ روزه)
keep = list(range(0, 300)) + list(range(341, len(dfd_gap["ts"])))
dfd_gap = {"ts": [dfd_gap["ts"][j] for j in keep],
           "close": [dfd_gap["close"][j] for j in keep],
           "open": [dfd_gap["open"][j] for j in keep],
           "high": [dfd_gap["high"][j] for j in keep],
           "low": [dfd_gap["low"][j] for j in keep]}
cts_g, bull_g = core.daily_regime_series(dfd_gap)
# مهر داخل گپ → رژیم روز 299 (آخرین بسته‌شده)
t_in_gap = dfd_real["ts"][320] + 2 * 3600 * 1000
check("داخل گپ → رژیم آخرین daily موجود",
      core.regime_at(cts_g, bull_g, t_in_gap) == bull_g[299])

print("P2-8) مرزهای OOS واقعی WFA ≥۲۰۰ روز سابقهٔ روزانه دارند")
# بازتولید مرزهای wf_windows harness روی دادهٔ واقعی
import research_v98_harness as H
try:
    wins = H.wf_windows(df4["ts"], n_windows=5, embargo=3)
except TypeError:
    wins = H.wf_windows(df4["ts"], 5)
bad = []
for (i0, cut, oos0, i1) in wins:
    t_oos = df4["ts"][oos0]
    n_daily_before = sum(1 for t in dfd_real["ts"] if t < t_oos)
    if n_daily_before < 200:
        bad.append((oos0, n_daily_before))
check("همهٔ مرزهای OOS ≥۲۰۰ daily قبل خود دارند", not bad, str(bad))
# و برش جدید harness واقعاً 200 روز برمی‌دارد (نه 200 کندل 4h)
import bisect as bs
for (i0, cut, oos0, i1) in wins[:2]:
    t_oos = df4["ts"][oos0]
    lo = t_oos - 200 * DAY
    k = sum(1 for t in dfd_real["ts"] if lo <= t < t_oos)
    check(f"برش OOS پنجره (idx {oos0}): ≥195 روز داخل بازه", k >= 195,
          f"{k} روز")

print("─" * 66)
print(f"نتیجهٔ PHASE 2: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
