#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۶ — معیارهای Backtesting (۱۲+ معیار الزامی ممیز GPT Astra).

همهٔ محاسبات از دادهٔ معاملات/اکویتی خود بک‌تست — بدون هیچ عدد
فرضی. هر تابع خالص و قابل تست واحد است (تست فاز ۱۶ ریاضی هر
معیار را با مقادیر دست‌ساز بازبینی می‌کند).

جدول الزامی ممیز: CAGR، Max Drawdown، Sharpe، Sortino، Calmar،
Profit Factor، Expectancy، Win Rate، Average R، Risk of Ruin
(مونت‌کارلو)، Exposure Time، Turnover + (افزوده): Median R،
Longest DD duration، Best/Worst trade.
"""
import math
from datetime import datetime, timezone


def _dt(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, timezone.utc)


def total_return_pct(equity0, equity_final):
    return (equity_final / equity0 - 1.0) * 100.0


def cagr(equity0, equity_final, years):
    if equity0 <= 0 or years <= 0 or equity_final <= 0:
        return 0.0
    return ((equity_final / equity0) ** (1.0 / years) - 1.0) * 100.0


def years_between(ts_start_ms, ts_end_ms):
    return max((ts_end_ms - ts_start_ms) / (365.25 * 24 * 3600 * 1000),
               1e-9)


def equity_curve_returns(equity_curve):
    """بازدهٔ گام‌به‌گام از منحنی اکویتی [(ts, equity), ...]."""
    rets = []
    for i in range(1, len(equity_curve)):
        e0 = equity_curve[i - 1][1]
        e1 = equity_curve[i][1]
        if e0 > 0:
            rets.append(e1 / e0 - 1.0)
    return rets


def periods_per_year_from_curve(equity_curve):
    """v9.7 (ممیزی دوم 3.3) — فرکانس واقعی داده از خود منحنی.

    قبلاً sharpe/sortino همیشه 6*365 (فرض کندل ۴h) می‌گرفتند؛
    برای دادهٔ روزانه یا هر تایم‌فریم دیگر غلط بود. اکنون فاصلهٔ
    میانهٔ گام‌های منحنی (ms) → دوره در سال. در گپ/تعطیلی، میانه
    مقاوم است. خروجی پیش‌فرض 6*365 اگر منحنی قابل‌استنباط نبود.
    """
    if not equity_curve or len(equity_curve) < 2:
        return 6 * 365
    gaps = sorted(equity_curve[i][0] - equity_curve[i - 1][0]
                  for i in range(1, len(equity_curve)))
    med = gaps[len(gaps) // 2]
    if med <= 0:
        return 6 * 365
    ms_per_year = 365.25 * 24 * 3600 * 1000
    return max(1, int(round(ms_per_year / med)))


def sharpe(rets, periods_per_year=None):
    """v9.7 — periods_per_year اگر داده نشود از rets قابل استنباط
    نیست؛ caller باید از periods_per_year_from_curve بدهد. مقدار
    پیش‌فرض None → 6*365 (سازگاری قدیمی) فقط برای فراخوان‌های بدون
    منحنی؛ مستندات می‌گویند عدد زنده از منحنی محاسبه می‌شود."""
    if periods_per_year is None:
        periods_per_year = 6 * 365
    if len(rets) < 2:
        return 0.0
    mu = sum(rets) / len(rets)
    var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return 0.0
    return (mu / sd) * math.sqrt(periods_per_year)


def sortino(rets, periods_per_year=None):
    if periods_per_year is None:
        periods_per_year = 6 * 365
    if len(rets) < 2:
        return 0.0
    mu = sum(rets) / len(rets)
    downs = [r for r in rets if r < 0]
    if not downs:
        return float("inf") if mu > 0 else 0.0
    dd_sd = math.sqrt(sum(r * r for r in downs) / len(downs))
    if dd_sd == 0:
        return 0.0
    return (mu / dd_sd) * math.sqrt(periods_per_year)


def max_drawdown(equity_curve):
    """(mdd_pct, peak_ts, trough_ts, recovery?) — مبتنی بر منحنی متمایز."""
    peak = -1.0
    peak_ts = None
    mdd = 0.0
    mdd_peak_ts = mdd_trough_ts = None
    for ts, e in equity_curve:
        if e > peak:
            peak = e
            peak_ts = ts
        dd = (peak - e) / peak if peak > 0 else 0.0
        if dd > mdd:
            mdd = dd
            mdd_peak_ts = peak_ts
            mdd_trough_ts = ts
    return (mdd * 100.0, mdd_peak_ts, mdd_trough_ts)


def calmar(cagr_pct, mdd_pct):
    return (cagr_pct / mdd_pct) if mdd_pct > 0 else 0.0


def profit_factor(trades):
    gp = sum(max(t["pnl_net"], 0.0) for t in trades)
    gl = sum(max(-t["pnl_net"], 0.0) for t in trades)
    return (gp / gl) if gl > 0 else float("inf")


def expectancy(trades):
    if not trades:
        return 0.0
    return sum(t["pnl_net"] for t in trades) / len(trades)


def win_rate(trades):
    if not trades:
        return 0.0
    return 100.0 * sum(1 for t in trades if t["pnl_net"] > 0) / len(trades)


def average_r(trades):
    rs = [t["r_multiple"] for t in trades]
    return (sum(rs) / len(rs)) if rs else 0.0


def median_r(trades):
    rs = sorted(t["r_multiple"] for t in trades)
    n = len(rs)
    if not n:
        return 0.0
    return rs[n // 2] if n % 2 else (rs[n // 2 - 1] + rs[n // 2]) / 2.0


def exposure_time(trades, total_bars):
    """درصد کندل‌هایی که پوزیشن باز بود."""
    held = sum(t["dur_bars"] for t in trades)
    return 100.0 * held / total_bars if total_bars else 0.0


def turnover(trades, equity0):
    """گردش = مجموع ناتینال ورود / سرمایهٔ اولیه (multiple)."""
    if equity0 <= 0:
        return 0.0
    return sum(t["notional_in"] for t in trades) / equity0


def longest_dd_duration(equity_curve):
    """طولانی‌ترین دورهٔ زیر آب (کندل). بازگشت به peak ملاک پایان است."""
    peak = -1.0
    underwater_since = None
    longest = 0
    for ts, e in equity_curve:
        if e >= peak:
            peak = e
            if underwater_since is not None:
                longest = max(longest, ts - underwater_since)
                underwater_since = None
        else:
            if underwater_since is None:
                underwater_since = ts
    if underwater_since is not None and equity_curve:
        longest = max(longest, equity_curve[-1][0] - underwater_since)
    return longest / 3.6e6   # ساعت


def best_worst(trades):
    if not trades:
        return 0.0, 0.0
    pnls = [t["pnl_net"] for t in trades]
    return max(pnls), min(pnls)


def compute_all(bt_result):
    """محاسبهٔ کل جدول از خروجی BacktestEngine.run()."""
    trades = bt_result["trades"]
    ec = bt_result["equity_curve"]
    e0 = bt_result["equity0"]
    ef = bt_result["equity_final"]
    rets = equity_curve_returns(ec)
    yrs = years_between(ec[0][0], ec[-1][0]) if ec else 0.0
    mdd, mdd_pk, mdd_tr = max_drawdown(ec)
    cagr_pct = cagr(e0, ef, yrs) if yrs > 0 else 0.0
    best, worst = best_worst(trades)
    # v9.7 (ممیزی دوم 3.3) — سالانه‌سازی از فرکانس واقعی منحنی
    # (میانهٔ گام‌ها)، نه فرض ثابت 6*365 برای هر تایم‌فریمی.
    ppy = periods_per_year_from_curve(ec)
    return {
        "symbol": bt_result["symbol"],
        "bars": bt_result["bars"],
        "trades": len(trades),
        "equity0": e0,
        "equity_final": ef,
        "total_return_pct": total_return_pct(e0, ef),
        "years": yrs,
        "cagr_pct": cagr_pct,
        "max_drawdown_pct": mdd,
        "mdd_peak_ts": mdd_pk,
        "mdd_trough_ts": mdd_tr,
        "periods_per_year": ppy,
        "sharpe": sharpe(rets, ppy),
        "sortino": sortino(rets, ppy),
        "calmar": calmar(cagr_pct, mdd),
        "profit_factor": profit_factor(trades),
        "expectancy": expectancy(trades),
        "win_rate_pct": win_rate(trades),
        "avg_r": average_r(trades),
        "median_r": median_r(trades),
        "exposure_pct": exposure_time(trades, bt_result["bars"]),
        "turnover_x": turnover(trades, e0),
        "fee_paid": bt_result["fee_paid"],
        "longest_dd_hours": longest_dd_duration(ec),
        "best_trade": best,
        "worst_trade": worst,
        "period_start": _dt(ec[0][0]).strftime("%Y-%m-%d") if ec else "",
        "period_end": _dt(ec[-1][0]).strftime("%Y-%m-%d") if ec else "",
    }
