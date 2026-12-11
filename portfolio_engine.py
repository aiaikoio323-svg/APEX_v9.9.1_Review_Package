#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""portfolio_engine.py — v9.8.1 (ممیزی دوم P0-5): بازطراحی کامل.

تغییرات بنیادی نسبت به v9.8:
  ۱) Mark-to-Market هر کندل: equity در «هر کندل 4h» با قیمت close
     همهٔ پوزیشن‌های باز ارزش‌گذاری می‌شود — نه فقط در خروج.
     → زیان/سود شناور در منحنی دیده می‌شود؛ MDD واقعی است
     (ممیزی §۴.۱).
  ۲) Holdout تمیز: پوزیشن بازِ قبل از holdout با تصمیم صریح
     carry_positions منتقل یا حذف می‌شود؛ سرمایهٔ اولیهٔ holdout
     مشخص است؛ هیچ پوزیشن مخفی ظرفیت نمی‌گیرد (ممیزی §۵.۱).
  ۳) Exposure واقعی: جمع notional باز در هر کندل + سقف
     max_exposure_pct قبل از ورود جدید (ممیزی §۴.۲).
  ۴) ترتیب قطعی نمادها: مرتب‌سازی الفبایی — مستقل از ترتیب
     فایل/JSON (ممیزی §۴.۳).
  ۵) معناشناسی spot (P0-3): شورت خالی ممنوع؛ SHORT=بستن لانگ
     (موتور تک‌نمادی این را اعمال می‌کند).
  ۶) سقف notional هر سفارش (max_order_pct) و حداقل ۱ دلار.

ساختار: مرحلهٔ ۱ معاملات تک‌نمادی با موتور رویداد-محور؛ مرحلهٔ ۲
بازپخش روی خط زمانی واحد با MTM هر کندل و sizing از equity لحظه‌ای.
"""
import bisect
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all
import apex_core_v4 as core

# v9.9 (ممیزی سوم PHASE 1) — حل‌کنندهٔ مرکزی مسیر داده؛
# دیگر هیچ dirname زنجیره‌ای/مطلقی اینجا نیست
from apex_paths import resolve_data_dir, DataDirNotFoundError
DATA = resolve_data_dir()


def run_portfolio(symbols, params_by_symbol=None, risk_pct=2.0,
                  max_open=2, equity0=10000.0, train_end_ms=None,
                  max_order_pct=25.0, max_exposure_pct=60.0, seed=7,
                  fee_pct=0.001, slippage_pct=0.0005,
                  holdout_start_ms=None, carry_positions=False):
    """اجرای پرتفوی MTM.

    holdout_start_ms: شروع بازپخش از این لحظه؛ پوزیشن بازِ قبل از
    آن با carry_positions تصمیم صریح می‌گیرد (پیش‌فرض: حذف).
    """
    # ── مرحلهٔ ۱: معاملات تک-نمادی + سری قیمت هر نماد
    trades = []
    price_series = {}
    for sym in sorted(symbols):        # ترتیب قطعی (§۴.۳)
        df, dfd = load_symbol_data(sym, data_dir=DATA)
        if df is None or len(df["ts"]) < 200:
            continue
        if train_end_ms:
            k = max(i for i, t in enumerate(df["ts"])
                    if t < train_end_ms)
            df = {key: v[:k + 1] for key, v in df.items()}
            if dfd:
                kd = max(i for i, t in enumerate(dfd["ts"])
                         if t < train_end_ms)
                dfd = {key: v[:kd + 1] for key, v in dfd.items()}
        # v9.9 PHASE 3 — سری کامل: ts + open (اجرا) + close (MTM)
        price_series[sym] = (list(df["ts"]), list(df["open"]),
                             list(df["close"]))
        saved = core.PARAMS.get(sym)
        p = dict(core.BASE_STOPS)
        p.update(saved or {})
        engine_kw = {}
        if params_by_symbol and sym in params_by_symbol:
            spec = dict(params_by_symbol[sym])
            ekw = spec.pop("_engine_kwargs", None)
            if ekw:
                engine_kw = dict(ekw)
            p.update(spec)
        core.PARAMS[sym] = p
        try:
            eng = BacktestEngine(
                fee_pct=fee_pct, slippage_pct=slippage_pct,
                risk_pct=risk_pct, max_order_pct=max_order_pct,
                equity0=equity0, seed=seed, **engine_kw)
            r = eng.run(sym, df, dfd)
        finally:
            if saved is None:
                core.PARAMS.pop(sym, None)
            else:
                core.PARAMS[sym] = saved
        if not r:
            continue
        for t in r["trades"]:
            t = dict(t)
            t["symbol"] = sym
            if t["side"] == "LONG":
                risk_amt = abs(t["px_in"] - t["stop0"]) * t["qty"]
                t["risk_amt"] = risk_amt if risk_amt > 0 else 1e-9
            else:   # spot_close: بستن لانگ — risk_amt مرجع لانگ اصلی
                t["risk_amt"] = max(abs(t["px_in"] - t.get("stop0", t["px_in"]))
                                    * t["qty"], 1e-9)
            trades.append(t)
    if not trades:
        return None
    trades.sort(key=lambda t: t["t_in"])

    # ── مرحلهٔ ۲: بازپخش MTM
    start_ms = holdout_start_ms or trades[0]["t_in"]
    equity = float(equity0)          # نقد (realized)
    open_pos = {}                    # sym → pos
    curve, exposure_series = [], []
    # ══ v9.9 PHASE 3 — شبیه‌ساز رویداد علّی پرتفوی ══
    # تفکیک سه مفهوم (ممیزی P0-01/P0-02):
    #   قیمت اجرا  = open کندل اجرا + اسلیپیج (قابل‌مشاهده در لحظه)
    #   قیمت MTM   = close کندل «تکمیل‌شده» (ts + 4h)
    #   زمان دیدن  = فقط کندل‌های بسته‌شدهٔ قبل از تصمیم
    ts_index = {s: v[0] for s, v in price_series.items()}
    op_index = {s: v[1] for s, v in price_series.items()}
    cl_index = {s: v[2] for s, v in price_series.items()}
    H4MS = 4 * 3600 * 1000

    def open_at(sym, t):
        """قیمت اجرای ورود/خروج: open کندلی که مهر t در آن است.

        این همان مرجعی است که موتور تک‌نمادی با آن پر کرده (o[ent]
        / o[exit_i]) — در لحظهٔ اجرا قابل‌مشاهده است (شروع کندل).
        """
        ts_l, o_l = ts_index.get(sym, []), op_index.get(sym, [])
        j = bisect.bisect_right(ts_l, t) - 1
        return o_l[j] if j >= 0 else None

    def close_done_at(sym, t):
        """قیمت MTM: close آخرین کندل «کامل‌شده» قبل از t.

        کندل 4h با ts شروع می‌شود؛ در ts+4h بسته شده و close آن
        قابل‌مشاهده است. close «همان» کندل در زمان open آن هنوز
        معلوم نیست (ممیزی P0-01) — پس MTM فقط از کندل‌های
        تکمیل‌شدهٔ قبل از t می‌آید.
        """
        ts_l, c_l = ts_index.get(sym, []), cl_index.get(sym, [])
        # آخرین کندلی که ts + 4h <= t
        j = bisect.bisect_right(ts_l, t - H4MS) - 1
        return c_l[j] if j >= 0 else None

    # صف رویداد — فقط معاملات مرتبط با بازهٔ بازپخش
    events = []
    for t in trades:
        if t["t_out"] < start_ms:
            continue                    # کاملاً قبل از بازه — هیچ اثری
        if t["t_in"] < start_ms <= t["t_out"] and not carry_positions:
            continue                    # بازِ قدیمی بدون carry → حذف
        events.append((t["t_in"], 1, t))
        if t["t_out"] >= start_ms:
            events.append((t["t_out"], 0, t))
    events.sort(key=lambda e: (e[0], e[1]))

    # ── دفتر معاملات پرتفوی (PHASE 3 §3.2) — همهٔ فیلدها
    pf_trades = []       # رکورد نهایی هر معاملهٔ پرتفوی
    rejections = []      # هر ورود ردشده + دلیل (حذف بی‌صدا ممنوع)
    open_pos = {}        # sym → پوزیشن جاری پرتفوی
    fee_ledger = []      # (ts, kind, amount) همهٔ هزینه‌ها
    slip_ledger = []     # (ts, amount) هزینهٔ اسلیپیج تجمعی
    pf_id = 0

    # v9.9.1 PHASE 8 (ممیزی چهارم §۸) — سیاست کهنگی Mark:
    # Mark باید timestamp داشته باشد؛ سن > max_mark_age_h (پیش‌فرض
    # 24h = 6 کندل 4h) → stale: ورود جدید ممنوع (ریسک نامعلوم)؛
    # مدیریت پوزیشن موجود ادامه دارد (حذف نمی‌شود).
    MAX_MARK_AGE_H = 24.0
    STALE_BARS = max(1, int(MAX_MARK_AGE_H / 4.0))
    stale_marks = []          # [(sym, age_bars)] گزارش صریح

    def mark(ts):
        """equity = cash + Σ ارزش باز (close کندل تکمیل‌شده).

        §3.4: همهٔ پوزیشن‌های باز در «همان» مهر ارزش‌گذاری می‌شوند؛
        هزینهٔ نقدشوندگی (کارمزد بستن) کسر می‌شود.
        v9.9.1 PHASE 8 — سن Mark محاسبه/ثبت؛ Mark کهنه هرگز بی‌صدا
        «current» تلقی نمی‌شود (ممیزی §۸).
        """
        unreal, notional = 0.0, 0.0
        for sym, pos in open_pos.items():
            ts_l = ts_index.get(sym, [])
            px = close_done_at(sym, ts) or pos["px_exec_in"]
            # سن مرجع: چند کندل از آخرین close مشاهده‌شده گذشته:
            if ts_l:
                j = bisect.bisect_right(ts_l, ts + H4MS) - 1
                age_bars = len(ts_l) - 1 - max(j, 0)
            else:
                age_bars = 10**9
            pos["mark_age_bars"] = age_bars
            if age_bars > STALE_BARS:
                stale_marks.append((sym, age_bars))
            unreal += (px - pos["px_exec_in"]) * pos["qty"] \
                - px * pos["qty"] * fee_pct
            notional += px * pos["qty"]
        return equity + unreal, unreal, notional

    if carry_positions and holdout_start_ms:
        for t in trades:
            if t["t_in"] < start_ms <= t["t_out"]:
                sym = t["symbol"]
                px0 = open_at(sym, start_ms) or t["px_in"]
                risk_per_unit = abs(t["px_in"] - t.get("stop0",
                                                        t["px_in"]))
                qty = (equity0 * risk_pct / 100.0) / \
                    max(risk_per_unit, 1e-9)
                qty = min(qty, equity0 * max_order_pct / 100.0
                          / max(px0, 1e-9))
                fee0 = px0 * qty * fee_pct
                equity -= fee0
                fee_ledger.append((start_ms, "entry_carry", fee0))
                open_pos[sym] = {
                    "pf_id": None, "symbol": sym, "side": "LONG",
                    "signal_ts": t["t_in"] - H4MS,
                    "exec_ts": start_ms, "px_exec_in": px0,
                    "qty": qty, "fee_in": fee0, "stop0": t["stop0"],
                    "equity_at_entry": equity, "src": t,
                }
                events = [e for e in events
                          if not (e[1] == 1 and e[2] is t)]
        events.sort(key=lambda e: (e[0], e[1]))

    all_ts = sorted({t for sym in ts_index for t in ts_index[sym]
                     if t >= start_ms})
    ei, n_ev = 0, len(events)
    for ts in all_ts:
        # رویدادهای این کندل: خروج‌ها (kind=0) قبل از ورودها
        while ei < n_ev and events[ei][0] <= ts:
            t_ev, kind, t = events[ei]
            ei += 1
            sym = t["symbol"]
            if kind == 0:
                pos = open_pos.get(sym)
                if pos is not None and pos.get("src") is t:
                    # v9.9.1 PHASE 4 (P0-4 ممیز) — قیمت اجرای خروج:
                    #   • خروج عادی → open کندل t_out + اسلیپیج
                    #     (مرجع قابل‌مشاهده در لحظهٔ اجرا)؛
                    #   • خروجِ reason=end_of_data (پوزیشنی که موتور
                    #     تک‌نمادی در پایان داده بسته) → «سیاست EOD»:
                    #     close آخرین کندل کامل‌شده — همان §4.7
                    #     backtest_engine (fill با c[n-1]). قبلاً این
                    #     مسیر هم open_at می‌گرفت → اختلاف PnL بین دو
                    #     موتور (بازتولید ممیز: 126.9 vs 121.9).
                    reason_ = str(t.get("reason", ""))
                    if reason_ == "end_of_data":
                        cl_l2 = cl_index.get(sym, [])
                        px_ref = cl_l2[-1] if cl_l2 else None
                    else:
                        px_ref = open_at(sym, t["t_out"])
                    if px_ref is None:
                        # مرجع اجرا ناموجود → MTM نهایی بعد از حلقه
                        continue
                    slip = slippage_pct * (
                        2.0 if "stop" in reason_ else 1.0)
                    px_out = px_ref * (1.0 - slip)   # فروش: پایین‌تر
                    qty = pos["qty"]
                    gross = (px_out - pos["px_exec_in"]) * qty
                    fee_out = px_out * qty * fee_pct
                    equity += gross - fee_out
                    fee_ledger.append((ts, "exit", fee_out))
                    slip_ledger.append(
                        (ts, (px_ref - px_out) * qty))
                    # رکورد کامل دفتر پرتفوی (§3.2)
                    risk_amt = abs(pos["px_exec_in"] - pos["stop0"]) \
                        * qty if pos.get("stop0") else None
                    pf_trades.append({
                        "pf_id": pos["pf_id"], "symbol": sym,
                        "side": "LONG",
                        "signal_ts": pos["signal_ts"],
                        "order_ts": pos["exec_ts"] - H4MS,
                        "exec_ts_in": pos["exec_ts"],
                        "exec_ts_out": ts,
                        "px_exec_in": pos["px_exec_in"],
                        "px_exec_out": px_out, "qty": qty,
                        "fee_in": pos["fee_in"], "fee_out": fee_out,
                        "slippage_cost": (pos["px_ref_in"] -
                                          pos["px_exec_in"]) * qty
                        if pos.get("px_ref_in") else 0.0,
                        "pnl_gross": gross,
                        "pnl_net": gross - fee_out - pos["fee_in"],
                        "stop0": pos.get("stop0"),
                        "risk_amt": risk_amt,
                        "r_multiple": ((gross - fee_out - pos["fee_in"])
                                       / risk_amt)
                        if risk_amt and risk_amt > 0 else None,
                        "equity_at_entry": pos["equity_at_entry"],
                        "equity_at_exit": equity,
                        "duration_bars": max(
                            0, (ts - pos["exec_ts"]) // H4MS),
                        "exit_reason": t.get("reason"),
                        "src_trade": t,
                    })
                    open_pos.pop(sym, None)
            else:
                rej = None
                if sym in open_pos:
                    rej = "duplicate_symbol_open"
                elif len(open_pos) >= max_open:
                    rej = "max_open_positions"
                elif t["side"] != "LONG":
                    rej = "spot_long_only"
                else:
                    # قیمت اجرای ورود: open کندل t_in + اسلیپیج خرید
                    px_ref = open_at(sym, t["t_in"])
                    if px_ref is None:
                        rej = "no_exec_price"
                    elif open_pos and any(
                            p.get("mark_age_bars", 0) > STALE_BARS
                            for p in open_pos.values()):
                        # v9.9.1 PHASE 8 (ممیزی چهارم §۸) — Mark
                        # کهنه: ورود جدید ممنوع (ریسک نامعلوم)؛
                        # پوزیشن موجود مدیریت می‌شود، حذف نمی‌شود.
                        rej = "valuation_stale_no_new_entry"
                    else:
                        slip = slippage_pct
                        px_entry = px_ref * (1.0 + slip)
                        eq_now, _, notional_now = mark(ts)
                        # فاصلهٔ ریسک از «قیمت اجرای پرتفوی»
                        stop_pf = t.get("stop0")
                        if stop_pf is not None:
                            # جابجایی استاپ با نسبت اجرا حفظ شود:
                            # فاصلهٔ نسبی استاپ موتور تک‌نمادی
                            dist_frac = abs(t["px_in"] - t["stop0"]) \
                                / max(t["px_in"], 1e-9)
                            risk_per_unit = px_entry * dist_frac
                        else:
                            risk_per_unit = 1e-9
                        qty_plan = (eq_now * risk_pct / 100.0) / \
                            max(risk_per_unit, 1e-9)
                        qty_cap = (eq_now * max_order_pct / 100.0) \
                            / max(px_entry, 1e-9)
                        qty = min(qty_plan, qty_cap)
                        if qty * px_entry < 1.0:
                            rej = "below_min_notional"
                        elif notional_now + qty * px_entry > \
                                eq_now * max_exposure_pct / 100.0:
                            rej = "max_exposure"
                        else:
                            fee_in = px_entry * qty * fee_pct
                            equity -= fee_in
                            fee_ledger.append((ts, "entry", fee_in))
                            slip_ledger.append(
                                (ts, (px_entry - px_ref) * qty))
                            pf_id += 1
                            open_pos[sym] = {
                                "pf_id": f"PF-{pf_id:04d}",
                                "symbol": sym, "side": "LONG",
                                "signal_ts": t["t_in"] - H4MS,
                                "exec_ts": t["t_in"],
                                "px_exec_in": px_entry,
                                "px_ref_in": px_ref,
                                "qty": qty, "fee_in": fee_in,
                                "stop0": (px_entry - risk_per_unit)
                                if t.get("stop0") is not None else None,
                                "equity_at_entry": equity,
                                "src": t,
                            }
                if rej:
                    rejections.append({
                        "ts": ts, "symbol": sym, "reason": rej,
                        "side": t["side"],
                    })
        eq_marked, unreal, notional = mark(ts)
        curve.append((ts, eq_marked))
        exposure_series.append((ts, notional))

    # v9.9.1 PHASE 4 (ممیزی چهارم P0-4) — سیاست EOD مستند و «همسان
    # موتور تک‌نمادی»: بستن پوزیشن بازِ انتهای داده با close آخرین
    # کندلِ کامل‌شده (همان §4.7 backtest_engine: fill با c[n-1]،
    # kind=limit) + کارمزد لیکوییداسیون. مسیر قبلی fallback به
    # open (open_at) حذف شد — Open/Close هرگز جای هم استفاده
    # نمی‌شوند؛ قیمت مرجع صریح: close کندل آخر (آخرین قیمت
    # «کامل‌شدهٔ» قابل‌مشاهده).
    eod_fills = []                  # (sym, px_used, src) برای شفافیت
    for sym, pos in list(open_pos.items()):
        ts_l = ts_index.get(sym, [])
        cl_l = cl_index.get(sym, [])
        if ts_l and cl_l:
            px_out = cl_l[-1]      # سیاست EOD = Close آخرین کندل
            eod_ts = ts_l[-1] + H4MS   # مهر تکمیل کندل آخر
        else:
            # نباید رخ دهد (سری نماد موجود)؛ صریح ثبت می‌شود:
            px_out = pos["px_exec_in"]
            eod_ts = pos["exec_ts"]
        eod_fills.append((sym, px_out, "close_last_completed"))
        qty = pos["qty"]
        gross = (px_out - pos["px_exec_in"]) * qty
        fee_out = px_out * qty * fee_pct
        equity += gross - fee_out
        fee_ledger.append((eod_ts, "exit_eod", fee_out))
        risk_amt = abs(pos["px_exec_in"] - pos["stop0"]) * qty \
            if pos.get("stop0") else None
        pf_trades.append({
            "pf_id": pos["pf_id"], "symbol": sym, "side": "LONG",
            "signal_ts": pos["signal_ts"],
            "order_ts": pos["exec_ts"] - H4MS,
            "exec_ts_in": pos["exec_ts"],
            "exec_ts_out": eod_ts,
            "px_exec_in": pos["px_exec_in"], "px_exec_out": px_out,
            "qty": qty, "fee_in": pos["fee_in"], "fee_out": fee_out,
            "slippage_cost": (pos["px_ref_in"] - pos["px_exec_in"])
            * qty if pos.get("px_ref_in") else 0.0,
            "pnl_gross": gross,
            "pnl_net": gross - fee_out - pos["fee_in"],
            "stop0": pos.get("stop0"), "risk_amt": risk_amt,
            "r_multiple": ((gross - fee_out - pos["fee_in"])
                           / risk_amt)
            if risk_amt and risk_amt > 0 else None,
            "equity_at_entry": pos["equity_at_entry"],
            "equity_at_exit": equity,
            "duration_bars": max(0, (eod_ts - pos["exec_ts"]) // H4MS),
            "exit_reason": "end_of_data",
            "exit_px_source": "close_last_completed_candle",
            "src_trade": pos["src"],
        })
    open_pos.clear()
    if not curve:
        curve = [(start_ms, equity0)]
    # v9.9.1 PHASE 4 (P0-5 ممیز) — اینوارینت سه‌گانه:
    #   curve[-1] == equity_final_cash == metrics.final_equity
    # تسویهٔ EOD نقد را تغییر می‌دهد → نقطهٔ نهایی منحنی «همین
    # تسویه» ثبت می‌شود (قبلاً فقط cash آپدیت می‌شد و آخرین نقطهٔ
    # curve با آن برابر نبود — بازتولید ممیز: اختلاف 0.999).
    # مهر نهایی = آخرین ts منحنی (کندل آخر) — تسویه EOD روی همان
    # کندل انجام شده؛ فقط اگر eod_fills ts بزرگتری داشت (نظری) از
    # آن استفاده می‌شود.
    final_ts = curve[-1][0]
    if eod_fills and ts_index:
        max_sym_ts = max(
            (ts_index[s][-1] + H4MS) for s in ts_index)
        final_ts = max(final_ts, max_sym_ts)
    curve.append((final_ts, equity))
    # v9.9.1 — نقطهٔ پایانی exposure هم (پوزیشن‌های EOD بسته
    # شده‌اند → notional صفر) ثبت می‌شود تا len == len(curve) بمانَد
    # (مصرف‌کننده‌های v9.8.1 این invariant را تست می‌کنند).
    exposure_series.append((final_ts, 0.0))

    # ── §3.3 یک منبع حقیقت: همهٔ معیارها از همین دفتر + همین منحنی
    # compute_all فیلدهای استاندارد می‌خواهد؛ دفتر پرتفوی همان
    # فیلدها را با نام استاندارد هم دارد (dur_bars، qty، px_in…)
    for tr_ in pf_trades:
        tr_["dur_bars"] = tr_["duration_bars"]
        tr_["px_in"] = tr_["px_exec_in"]
        tr_["px_out"] = tr_["px_exec_out"]
        tr_["t_in"] = tr_["exec_ts_in"]
        tr_["t_out"] = tr_["exec_ts_out"]
        tr_["notional_in"] = tr_["px_exec_in"] * tr_["qty"]
        if tr_.get("r_multiple") is None:
            tr_["r_multiple"] = 0.0
    res = {
        "symbol": "PORTFOLIO",
        "trades": pf_trades,            # دفتر پرتفوی — نه تک‌نمادی
        "equity_curve": curve, "equity0": equity0,
        "equity_final": curve[-1][1],
        "fee_paid": sum(a for _, _, a in fee_ledger),
        "bars": len(curve), "params": {},
    }
    m = compute_all(res)
    eqs = [e for _, e in curve]
    peak, mdd = eqs[0], 0.0
    for e in eqs:
        peak = max(peak, e)
        if peak > 0:
            mdd = max(mdd, (peak - e) / peak)
    expo_vals = [v for _, v in exposure_series]

    # ── v9.9.1 PHASE 4/5 (P0-5 ممیز) — اینوارینت سه‌گانه سخت:
    #   equity_curve[-1] == equity_final_cash == metrics.final_equity
    # قبلاً فقط «cash == equity0+Σrealized» چک می‌شد که با وجود
    # ناسازگاری curve[-1]≠cash (اختلاف 0.999 ممیز) PASS می‌ماند.
    # tol مستند: 1e-6 نسبی (دقت float64 هم‌تراز sizing).
    realized = sum(tr_["pnl_net"] for tr_ in pf_trades)
    inv_err = abs(equity - (equity0 + realized))
    inv_ok = inv_err < 1e-6 * max(1.0, abs(equity0))
    tol = 1e-6 * max(1.0, abs(equity))
    curve_final_err = abs(curve[-1][1] - equity)
    metrics_final_err = abs(float(m.get("equity_final") or 0.0)
                            - equity)
    triple_ok = (curve_final_err < tol and
                 metrics_final_err < tol and inv_ok)
    invariant_detail = {
        "curve_last": curve[-1][1], "cash_final": equity,
        "metrics_final_equity": float(m.get("equity_final") or 0.0),
        "equity0_plus_realized": equity0 + realized,
        "curve_final_err": curve_final_err,
        "metrics_final_err": metrics_final_err,
        "realized_pnl": realized,
        "tolerance": tol,
    }
    if not triple_ok:
        raise RuntimeError(
            "PORTFOLIO INVARIANT FAILED (P0-5): curve[-1]="
            f"{curve[-1][1]} != cash={equity} != metrics.final="
            f"{m.get('equity_final')} — {invariant_detail}")

    return {
        "metrics": m, "trades": pf_trades, "curve": curve,
        "exposure_series": exposure_series,
        "mtm_max_drawdown_pct": 100.0 * mdd,
        "max_exposure_notional": max(expo_vals) if expo_vals else 0.0,
        "equity_final_cash": equity,
        "rejections": rejections,
        "fee_ledger": fee_ledger,
        "slippage_cost_total": sum(a for _, a in slip_ledger),
        "invariant_equity_ok": inv_ok,
        "invariant_equity_err": inv_err,
        # v9.9.1 — گزارش سه‌گانه + منبع قیمت EOD (P0-4/P0-5)
        "invariant_triple_ok": triple_ok,
        "invariant_detail": invariant_detail,
        "eod_fills": eod_fills,
        "eod_px_source": "close_last_completed_candle",
        # v9.9.1 PHASE 8 — گزارش کهنگی Mark:
        "stale_mark_events": len(stale_marks),
        "stale_mark_examples": stale_marks[:5],
        "max_mark_age_h": MAX_MARK_AGE_H,
    }
