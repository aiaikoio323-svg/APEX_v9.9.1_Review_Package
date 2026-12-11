#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""پایشگر شواهد — پیاده‌سازی عملیاتیِ بند «بازگشایی آزمون‌ها»
سند تصمیم نهایی ۱۷→۲۰ (APEX v9.4).

منطق (از-پیش-ثبت‌شده، هیچ کانفیگ زنده‌ای عوض نمی‌کند):

  WINDOW «روزهای تازه» = بازهٔ [HOLDOUT_END_FROZEN, اکنون)
  — HOLDOUT_END_FROZEN = آخرین ts دادهٔ منجمد در فاز ۲۰
    (regime_corr.json مهر تاریخ دارد؛ اگر نبود، از آخرین
    ts مشترک داده‌ها).

  سه پرسش، سه شاخص:
  W1 روز تازه: ≥ ۶۰ روز مشترک؟ وگرنه حکم WAIT.
  W2 الگوی فاز ۲۰ در پنجرهٔ تازه: rho_gap = ρ̄خرسی − ρ̄گاوی
     و N_eff خرسی. الگوی TRAIN فروپاشی: gap ≥ ۰.۰۵ و
     N_eff خرسی ≤ ۱.۵.
  W3 پروکسی دو گیت ردشده (بدون تغییر کانفیگ؛ فقط «اگر
     امروز از نو می‌آزمودیم، همان قواعد از-پیش-ثبت‌شده چه
     می‌گفتند؟»):
       گیت شورت: PF شورت نماد در [TRAIN ∪ تازه] > ۱ و n≥۳۰
       گیت لانگ: PF لانگ-bear نیمهٔ اخیر [TRAIN ∪ تازه] > ۱
     رأی «بازگشایی» وقتی است که CI بالایی میانگین R
     دستهٔ مسدودشدهٔ تازه < ۰ (همان قاعدهٔ adopt فازها).

  حکم‌ها:
    WAIT               روز تازه < ۶۰
    UNCHANGED          شواهد تازه الگوی منفی را تقویت/تکرار
                       نمی‌کند؛ هیچ پروکسی حد نصاب نرسید
    REVIEW_CANDIDATE   ≥ ۱ پروکسی حد نصاب CI را رد کرد و
                       روز ≥ ۶۰ — «بازگشایی آزمون از-پیش-ثبت‌شده
                       با HOLDOUT تازه» را توصیه می‌کند (نه
                       تغییر کانفیگ!)

خروجی: watchdog_out/watchdog.json + چاپ خلاصه.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import bisect
import json
import time

import numpy as np

import apex_core_v4 as core
from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import profit_factor
import param_research as PR
from short_gate_research import boot_mean_ci, combine_portfolio
from long_gate_research import bear_longs

OUT_DIR = os.path.join(_HERE, "watchdog_out")
MIN_NEW_DAYS = 60          # W1
RHO_GAP_MIN = 0.05        # W2 — همان آستانهٔ فاز ۲۰
N_EFF_BEAR_MAX = 1.5      # W2 — سطح فروپاشی TRAIN
PF_T = 1.0                # W3 — همان قواعد فاز ۱۸/۱۹
N_SHORTS_MIN = 30
N_LONGS_MIN = 15


FROZEN_END_MS = 1794527999999     # 2026-11-14 آخرین روز منجمد فاز ۲۰


def _frozen_end_ms():
    """مهر انجماد — ۲۰۲۶-۱۱-۱۴ (آخرین روز مشترک داده در فاز ۲۰).

    اگر regime_corr.json مهر frozen_end_ms داشت بر آن ترجیح
    داده می‌شود؛ وگرنه ثابت منجمد از-پیش-ثبت‌شده.
    """
    p = os.path.join(_HERE, "regime_corr_out", "regime_corr.json")
    if os.path.exists(p):
        try:
            j = json.load(open(p, encoding="utf-8"))
            v = j.get("frozen_end_ms") or j.get("data_end_ms")
            if v:
                return int(v)
        except Exception:
            pass
    return FROZEN_END_MS


def daily_log_returns(dfd, from_ts=None):
    c = np.asarray(dfd["close"], dtype=float)
    ts = np.asarray(dfd["ts"], dtype=np.int64) + core.TRIM
    r = np.diff(np.log(c))
    if from_ts is not None:
        m = ts[1:] >= from_ts
        return ts[1:][m], r[m]
    return ts[1:], r


def corr_block(rows, n):
    """mean_rho + N_eff از ماتریس همبستگی ستون‌ها (نمادها)."""
    R = np.asarray(rows)
    if len(rows) < 2:
        return None, None
    C = np.corrcoef(R, rowvar=False)
    iu = np.triu_indices(n, 1)
    mean_rho = float(C[iu].mean())
    return mean_rho, n / (1.0 + (n - 1) * mean_rho)


def regime_split(dfds, syms, from_ts):
    """روزهای مشترکِ تازه؛ تفکیک گاوی/خرسی با رأی اکثریت
    EMA200 (همان روش فاز ۲۰)."""
    flags = {s: _bull_flags(dfds[s]) for s in syms}
    rr = {}
    for s in syms:
        t, r = daily_log_returns(dfds[s], from_ts)
        rr[s] = dict(zip(t.tolist(), r.tolist()))
    common = sorted(set.intersection(*[set(rr[s]) for s in syms]))
    bull_rows, bear_rows = [], []
    close_ts = {s: [int(u) + core.TRIM for u in dfds[s]["ts"]]
                for s in syms}
    for t in common:
        votes = 0
        for s in syms:
            j = bisect.bisect_right(close_ts[s], t) - 1
            votes += 1 if flags[s][j] else 0
        row = [rr[s][t] for s in syms]
        (bull_rows if votes >= len(syms) / 2.0 else bear_rows).append(row)
    return len(common), bull_rows, bear_rows


def _bull_flags(dfd):
    ema = core.ewm_span(dfd["close"], 200)
    return [dfd["close"][j] > ema[j]
            for j in range(len(dfd["close"]))]


def gate_short_proxy(symbol, df, dfd, cut_ms):
    """گیت شورت فاز ۱۸ روی [TRAIN ∪ تازه] — فقط برای نمادهایی
    که در فاز ۱۸ بسته بودند (بقیه آزمون بی‌معنی است)."""
    r = BacktestEngine(allow_short=True).run(symbol, df, dfd)
    if r is None:
        return None
    shorts = [t for t in r["trades"]
              if t["side"] == "SHORT"
              and int(t["t_in"]) < cut_ms]
    n = len(shorts)
    pf = profit_factor(shorts)
    return {"n": n, "pf": round(pf, 2) if pf else None,
            "gate_open": bool(pf and pf > PF_T and n >= N_SHORTS_MIN)}


def gate_long_proxy(symbol, df, dfd):
    """گیت لانگ فاز ۱۹-ب روی [TRAIN ∪ تازه] — نیمهٔ اخیر."""
    lng = bear_longs(symbol, df, dfd)
    if not lng:
        return {"n": 0, "pf": None, "gate_open": True}
    mid = (int(lng[0]["t_in"]) + int(lng[-1]["t_in"])) / 2
    recent = [t for t in lng if int(t["t_in"]) >= mid]
    pf = profit_factor(recent)
    return {"n": len(recent), "pf": round(pf, 2) if pf else None,
            "gate_open": bool(pf and pf > PF_T
                              and len(recent) >= N_LONGS_MIN)}


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    t_now = int(time.time() * 1000)

    dfds, dfs = {}, {}
    for s in PR.SYMBOLS:
        df, dfd = load_symbol_data(s)
        if df is not None and len(df["ts"]) >= 1000:
            dfs[s], dfds[s] = df, dfd
    syms = sorted(dfds.keys())
    n_syms = len(syms)

    frozen_end = _frozen_end_ms()
    # پنجرهٔ تازه = بعد از آخرین روز منجمد تا آخرین دادهٔ فعلی
    cur_end = max(int(dfd["ts"][-1]) + core.TRIM
                  for dfd in dfds.values())
    from_ts = frozen_end + 1
    new_days, bull_rows, bear_rows = regime_split(
        dfds, syms, from_ts)

    print(f"نمادها: {n_syms} | منجمد تا "
          f"{time.strftime('%Y-%m-%d', time.gmtime(frozen_end/1000))}"
          f" | داده تا "
          f"{time.strftime('%Y-%m-%d', time.gmtime(cur_end/1000))}"
          f" | روز تازه مشترک: {new_days}")

    W2 = None
    if new_days >= 5:
        rho_bull, neff_bull = corr_block(bull_rows, n_syms) \
            if bull_rows else (None, None)
        rho_bear, neff_bear = corr_block(bear_rows, n_syms) \
            if bear_rows else (None, None)
        if None not in (rho_bull, rho_bear):
            W2 = {"rho_bull": round(rho_bull, 3),
                  "rho_bear": round(rho_bear, 3),
                  "rho_gap": round(rho_bear - rho_bull, 3),
                  "n_eff_bear": round(neff_bear, 2),
                  "pattern_holds": bool(
                      rho_bear - rho_bull >= RHO_GAP_MIN
                      and neff_bear <= N_EFF_BEAR_MAX)}
        elif rho_bear is not None:
            # پنجرهٔ تک‌رژیم (مثلاً همه-خرسی): فقط سوی bear قابل
            # سنجش است؛ الگوی TRAIN فروپاشی در bear را در
            # معیار N_eff لحاظ می‌کنیم، نه مقایسهٔ درون‌پنجره‌ای.
            W2 = {"rho_bull": None,
                  "rho_bear": round(rho_bear, 3),
                  "rho_gap": None,
                  "n_eff_bear": round(neff_bear, 2),
                  "single_regime": True,
                  "pattern_holds": bool(
                      neff_bear <= N_EFF_BEAR_MAX)}
        elif rho_bull is not None:
            W2 = {"rho_bull": round(rho_bull, 3),
                  "rho_bear": None, "rho_gap": None,
                  "n_eff_bear": None,
                  "single_regime": True,
                  "pattern_holds": False}

    # W3 — پروکسی‌ها فقط روی نمادهای مسدودشدهٔ منجمد
    frozen_short = ["XRPUSDT", "BNBUSDT", "DOGEUSDT"]
    frozen_long = ["TRXUSDT", "DOGEUSDT", "ZECUSDT"]
    # cut برای گیت شورت: ورودهای شورت فقط تا frozen_end (خارج
    # پنجرهٔ تازه شمرده نمی‌شوند — آزمون «تازه» است)
    proxies, votes = [], []
    for s in syms:
        if s in frozen_short:
            g = gate_short_proxy(s, dfs[s], dfds[s], t_now)
            if g and not g["gate_open"]:
                # معیار «بازگشایی»: CI بالایی R شورت‌های تازهٔ s
                r_new = BacktestEngine(allow_short=True).run(
                    s, dfs[s], dfds[s])
                rs = [t["r_multiple"] for t in r_new["trades"]
                      if t["side"] == "SHORT"
                      and int(t["t_in"]) >= from_ts]
                ci = boot_mean_ci(rs) if rs else None
                ok = bool(ci and ci[1] < 0)
                proxies.append({"gate": "short", "symbol": s,
                                "n": g["n"], "pf": g["pf"],
                                "new_rs": len(rs),
                                "ci95": ci, "reopen_vote": ok})
                votes.append(ok)
        if s in frozen_long:
            g = gate_long_proxy(s, dfs[s], dfds[s])
            if g and not g["gate_open"]:
                r_new = BacktestEngine().run(s, dfs[s], dfds[s])
                rs = [t["r_multiple"] for t in r_new["trades"]
                      if t["side"] == "LONG"
                      and int(t["t_in"]) >= from_ts]
                ci = boot_mean_ci(rs) if rs else None
                ok = bool(ci and ci[1] < 0)
                proxies.append({"gate": "long-bear", "symbol": s,
                                "n": g["n"], "pf": g["pf"],
                                "new_rs": len(rs),
                                "ci95": ci, "reopen_vote": ok})
                votes.append(ok)

    if new_days < MIN_NEW_DAYS:
        verdict = "WAIT"
    elif any(votes):
        verdict = "REVIEW_CANDIDATE"
    else:
        verdict = "UNCHANGED"

    out = {
        "frozen_end_ms": frozen_end, "cur_end_ms": cur_end,
        "new_days": int(new_days), "n_symbols": n_syms,
        "regime_corr": W2,
        "proxies": proxies,
        "reopen_votes": int(sum(votes)),
        "verdict": verdict,
        "policy": ("WAIT تا ≥۶۰ روز تازه؛ UNCHANGED = شواهد الگوی"
                   " منفی را تکرار نمی‌کند؛ REVIEW_CANDIDATE = بازگشایی"
                   " آزمون از-پیش-ثبت‌شده با HOLDOUT تازه توصیه"
                   " می‌شود — هیچ تغییر کانفیگی خودکار نیست"),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                       time.gmtime()),
    }
    with open(os.path.join(OUT_DIR, "watchdog.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    print(f"W2 الگو: {W2}")
    for p in proxies:
        print(f"  proxy {p['gate']} {p['symbol']}: pf={p['pf']} "
              f"n={p['n']} new_rs={p['new_rs']} ci={p['ci95']} "
              f"vote={p['reopen_vote']}")
    print(f"روز تازه={new_days} | آرا={sum(votes)} | "
          f"حکم: {verdict}")
    print("saved → watchdog_out/watchdog.json")
    return out


if __name__ == "__main__":
    main()
