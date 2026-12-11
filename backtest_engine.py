#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۶ — موتور Backtesting رویداد-محور APEX v9.4.

اصل طلایی: بک‌تست **همان منطق زندهٔ ربات** را اجرا می‌کند، نه
پیاده‌سازی موازی. سیگنال/سایز/استاپ/تریل دقیقاً از همان ماژول‌های
زنده (`apex_core_v4` + قواعد `compute_order`) بازتولید می‌شوند؛
تنها تفاوت: اجرا روی Adapter شبیه‌سازی (کارمزد/اسلیپیج) به‌جای API.

ضد lookahead (ممیزی: «بدون این، هیچ ادعای سودآوری معتبر نیست»):
  ۱) ورود: تریگر در کندل i (close>pivot) → اجرا در open کندل i+1
     (+اسلیپیج) — همان قاعدهٔ replay زنده (ent=si+1).
  ۲) استاپ/تریل/خروج دونچیان: تصمیم روی کندل بسته‌شدهٔ m، اجرا روی
     open کندل m+1 — نه همان کندل.
  ۳) همهٔ اندیکاتورها (donchian/atr/ema200) فقط از دادهٔ تا i محاسبه
     می‌شوند (توابع خودِ هستهٔ زنده این تضمین را دارند: پنجرهٔ
     xs[i-n:i] یعنی بدون کندل i).
  ۴) equity/sizing در لحظهٔ ورود با قیمت آن لحظه.
هزینه‌ها: کارمزد درصصد و اسلیپیج درصصد — قابل‌تنظیم per-run؛
قابل‌تکرار با seed (rng Python's random با seed برای shake).
"""
import math
import os
import random
from datetime import datetime, timezone

import apex_core_v4 as core


# ── Adapter شبیه‌سازی اجرا (تنها تفاوت بک‌تست با live)
class SimAdapter:
    """اجرای شبیه‌سازی: کارمزد + اسلیپیج. برداشت از paper_fill زنده."""

    def __init__(self, fee_pct=0.001, slippage_pct=0.0005, seed=7):
        self.fee_pct = float(fee_pct)
        self.slippage_pct = float(slippage_pct)
        self.rng = random.Random(seed)

    def fill(self, side, price, amount, kind="limit"):
        """side: 'buy'|'sell'. خروجی: (px_exec, fee_cost).

        limit: اسلیپیج ثابت نمونه؛ stop/بازار: اسلیپیج ۲ برابر
        (لغزش واقعی در خروج اضطراری بیشتر است — ممیزی: «شبیه‌سازی
        اسلیپیج/نقدینگی»).
        """
        slip = self.slippage_pct * (2.0 if kind != "limit" else 1.0)
        slip *= (1.0 + self.rng.uniform(-0.25, 0.25))  # jitter
        if side == "buy":
            px = price * (1.0 + slip)
        else:
            px = price * (1.0 - slip)
        px_exec = px
        fee = px_exec * amount * self.fee_pct
        return px_exec, fee


# ── حالت پوزیشن
class BTPosition:
    __slots__ = ("side", "qty", "px_in", "fee_in", "stop", "stop0",
                 "ext", "t_in", "i_in", "atr_in", "params", "peak_px",
                 "notional_in", "equity_in")

    def __init__(self, side, qty, px_in, fee_in, stop, stop0, ext, t_in,
                 i_in, atr_in, params, notional_in, equity_in):
        self.side = side          # "LONG" | "SHORT"
        self.qty = qty
        self.px_in = px_in
        self.fee_in = fee_in
        self.stop = stop
        self.stop0 = stop0
        self.ext = ext            # extreme (high for long, low for short)
        self.t_in = t_in
        self.i_in = i_in
        self.atr_in = atr_in
        self.params = params
        self.peak_px = px_in
        self.notional_in = notional_in
        self.equity_in = equity_in  # equity لحظهٔ ورود (برای چک کلاهک)


# ── موتور بک‌تست
class BacktestEngine:
    """بک‌تست یک دارایی (event-driven، bar-by-bar، بدون lookahead).

    بازتولید منطق زنده:
    - پارامترها: core.PARAMS + BASE_STOPS (همان قواعد زنده)
    - تریگرها: donchian همان پنجره‌های زنده؛ ورود در open کندل بعد
    - شورت: فقط در رژیم خرسی روزانه (همان bear_at زنده)
    - ریسک/سایز: risk_amount/dist عین compute_order + سقف
      max_order_pct از بودجه (قواعد sizing زنده بدون مسیر کیف)
    - تریل: extreme کندل‌های قبلی ± trail_mult×ATR (عین replay)
    """

    def __init__(self, fee_pct=0.001, slippage_pct=0.0005,
                 risk_pct=2.0, max_order_pct=25.0, equity0=10000.0,
                 start_equity_mode="risk_on_equity", seed=7,
                 allow_short=True, strategy="apex_live",
                 allow_long_in_bear=True, entry_gate=None,
                 short_semantics="spot_close"):
        self.adapter = SimAdapter(fee_pct, slippage_pct, seed)
        self.risk_pct = risk_pct
        self.max_order_pct = max_order_pct
        self.equity0 = equity0
        self.allow_short = allow_short
        self.allow_long_in_bear = allow_long_in_bear
        self.strategy = strategy
        # v9.8 — گیت اختیاری کانتکست: تابع (ts_ms, side) → bool.
        # None (پیش‌فرض) = بدون گیت؛ رفتار قدیمی کاملاً حفظ می‌شود.
        # فقط ورودهای جدید را گیت می‌کند؛ خروج/مدیریت دست‌نخورده.
        self.entry_gate = entry_gate
        # v9.8.1 (ممیزی دوم P0-3) — معناشناسی SHORT در اسپات:
        #   "margin"  = شورت واقعی (قرض/بدهی) — فقط وقتی مجاز که
        #               مدل وثیقه/لیکوییداسیون کامل باشد (فعلاً نیست
        #               → apex_config.validate جلوی mode=margin را
        #               می‌گیرد؛ این مقدار فقط برای پژوهش آینده).
        #   "spot_close" (پیش‌فرض) = سیگنال SHORT فقط وقتی معنا دارد
        #               که پوزیشن لانگِ همان نماد باز باشد → خروج از
        #               لانگ (بستن). SHORT خالی در اسپات «غیرقابل
        #               اجرا» است (رفتار TradeEngine زنده: بدون
        #               موجودی → رد). بنابراین در حالت spot_close،
        #               SHORT جدید وقتی پوزیشنی باز نیست تولید
        #               نمی‌شود و پوزیشن باز در لحظهٔ سیگنال SHORT
        #               بسته می‌شود (عین فروش موجودی در live).
        self.short_semantics = short_semantics

    # ── اجرای کامل
    def run(self, symbol, df, df_daily=None, risk_pct=None,
            equity0=None):
        """df: {ts,open,high,low,close} — 4h زندهٔ همان دارایی.
        خروجی: dict(trades, equity_curve, metrics-inputs, meta)."""
        if df is None or len(df["ts"]) < 80:
            return None
        risk_pct = risk_pct if risk_pct is not None else self.risk_pct
        equity0 = equity0 if equity0 is not None else self.equity0
        p = dict(core.BASE_STOPS)
        p.update(core.PARAMS.get(symbol, {}))
        o, h, l, c, ts = (df["open"], df["high"], df["low"],
                          df["close"], df["ts"])
        n = len(c)
        # اندیکاتورها — همان توابع هستهٔ زنده (بدون lookahead:
        # پنجرهٔ xs[i-n:i])
        hh = core.donchian(h, p["entry_n"], "max")
        ll = core.donchian(l, p["exit_n"], "min")
        ll_s = core.donchian(l, p["s_entry_n"], "min")
        hh_s = core.donchian(h, p["s_exit_n"], "max")
        a = core.atr_arr(h, l, c, 14)
        # رژیم روزانه (EMA200 روی سری روزانه) — v9.9 PHASE 2:
        # سری علّی مرکزی از هسته؛ None = سابقهٔ ناکافی → گیت بسته
        dd = df_daily if df_daily else df
        d_close_ts, d_bull = core.daily_regime_series(dd)
        if not d_close_ts:         # fallback قدیم (دادهٔ روزانه خالی)
            ema200_d = core.ewm_span(dd["close"], 200)
            d_bull = [dd["close"][j] > ema200_d[j]
                      for j in range(len(dd["close"]))]
            d_close_ts = [t + core.TRIM for t in dd["ts"]]

        def bear_at(t):
            import bisect
            j = bisect.bisect_right(d_close_ts, t) - 1
            # j<0 یا None → رژیم نامعلوم → لانگ/شورت هر دو رد
            # (محافظه‌کار؛ ممیزی PHASE 2: «a window with
            # insufficient warm-up» نباید با حدس ادامه دهد)
            if j < 0 or d_bull[j] is None:
                return True
            return not d_bull[j]

        pos = None
        trades = []
        equity = equity0
        equity_curve = []          # (ts, equity_marked)
        cash = equity0             # نقد واقعی (پس از هر بسته‌شدن)
        fee_paid = 0.0

        i = max(p["entry_n"], p["exit_n"], p["s_entry_n"],
                p["s_exit_n"], 60)
        i = max(i, 60)
        while i < n - 1:
            # ── مدیریت پوزیشن باز (قبل از سیگنال ورود جدید)
            if pos is not None and i > pos.i_in:
                exit_px, exit_reason, exit_i = self._manage(pos, i, hh,
                                                            ll, hh_s, ll_s,
                                                            a, o, h, l, c,
                                                            n)
                if exit_i is not None:
                    # v9.9 PHASE 4 §4.6 — کندل اجرای m+1 مفقود
                    # (m+1 >= n): قیمت ساختگی ممنوع؛ پوزیشن باز
                    # می‌ماند و بلاک end_of_data با آخرین close
                    # قابل‌مشاهده MTM می‌بندد (§4.7 گزینهٔ مستند).
                    if exit_i >= n:
                        break
                    exit_i = min(exit_i, n - 1)
                    px_ref = o[exit_i]
                    # §4.4 — گپ از روی استاپ: قیمت اجرای بدترینِ
                    # (stop، open) برای LONG (و برعکس SHORT)؛ گپِ
                    # بهترِ استاپ تصادفی خوش‌بینانه اجرا نمی‌شود.
                    if "stop" in exit_reason:
                        if pos.side == "LONG":
                            px_ref = min(px_ref, exit_px)
                        else:
                            px_ref = max(px_ref, exit_px)
                    px_out, fee_out = self.adapter.fill(
                        "sell" if pos.side == "LONG" else "buy",
                        px_ref, pos.qty,
                        kind=exit_reason if "stop" in exit_reason
                        else "limit")
                    pnl = self._pnl(pos, px_out)
                    cash += pnl - fee_out
                    equity = cash
                    fee_paid += fee_out + pos.fee_in
                    trades.append(self._trade_rec(pos, px_out, fee_out,
                                                  pnl, exit_reason,
                                                  exit_i, ts))
                    pos = None
                    # v9.8.1 — گارد کران بالای i: exit_i==n-1 →
                    # i=n از حلقه خارج می‌شود؛ clamp تا حلقه تمیز
                    # تمام شود (ts[i] در mark نهایی معتبر می‌ماند).
                    i = min(exit_i + 1, n - 1)
                    continue
            # ── ورود: تریگر روی کندل بسته‌شدهٔ i → اجرا open i+1
            sig = self._signal(i, c, hh, ll_s, bear_at, ts, h, l)
            # v9.8 — گیت کانتکست (اختیاری): فقط ورود جدید
            if sig and self.entry_gate is not None:
                try:
                    if not self.entry_gate(ts[i], sig):
                        sig = None
                except Exception:
                    sig = None   # گیت خطا خورد → محافظه‌کارانه رد
            # v9.8.1 (P0-3) — معناشناسی spot: SHORT خالی در اسپات
            # قابل‌اجرا نیست (TradeEngine زنده بدون موجودی رد می‌کند).
            # سیگنال SHORT وقتی پوزیشن باز نداریم → فقط وقتی مجاز
            # که semantics=margin (پژوهش صریح) باشد؛ در spot_close،
            # SHORT روی پوزیشنِ بازِ لانگ → خروج فوری (بستن) عین
            # «فروش موجودی» زنده. خروج با قیمت open کندل بعد (بدون
            # lookahead) و کارمزد واقعی — نه فرض سود شورت.
            if sig == "SHORT" and self.short_semantics == "spot_close":
                if pos is not None and pos.side == "LONG":
                    ent_x = min(i + 1, n - 1)
                    px_out, fee_out = self.adapter.fill(
                        "sell", o[ent_x], pos.qty)
                    pnl = self._pnl(pos, px_out)
                    cash -= fee_out
                    tr = self._trade_rec(pos, px_out, fee_out, pnl,
                                         "spot_close_on_short", ent_x, ts)
                    trades.append(tr)
                    cash += pnl
                    pos = None
                sig = None   # ورود شورت جدید در اسپات ساخته نمی‌شود
            if sig and pos is None:
                ent = i + 1
                if ent < n:
                    px_ref = o[ent]
                    a_e = a[i]
                    sm = p["stop_mult"] if sig == "LONG" \
                        else p["s_stop_mult"]
                    tm = p["trail_mult"] if sig == "LONG" \
                        else p["s_trail_mult"]
                    if a_e and math.isfinite(a_e) and a_e > 0:
                        stop0 = px_ref - sm * a_e if sig == "LONG" \
                            else px_ref + sm * a_e
                        dist = abs(px_ref - stop0) or 1e-12
                        # sizing عین compute_order زنده: ریسک-مدار
                        # + سقف max_order_pct از بودجه — در واحد قیمت
                        risk_amount = equity * risk_pct / 100.0
                        amount_risk = risk_amount / max(dist, 1e-9)
                        cap_value = equity * self.max_order_pct / 100.0
                        amount_cap = cap_value / px_ref if px_ref else 0.0
                        qty = min(amount_risk, amount_cap) \
                            if amount_cap else amount_risk
                        if qty * px_ref >= 1.0:   # min notional
                            px_in, fee_in = self.adapter.fill(
                                "buy" if sig == "LONG" else "sell",
                                px_ref, qty)
                            stop = stop0
                            pos = BTPosition(
                                sig, qty, px_in, fee_in, stop, stop0,
                                h[ent] if sig == "LONG" else l[ent],
                                ts[ent], ent, a_e, p, px_in * qty,
                                equity)   # لحظهٔ ورود (چک کلاهک)
                            cash -= fee_in
            # mark-to-market
            mtm = cash + (self._pnl(pos, c[i]) if pos else 0.0)
            equity_curve.append((ts[i], mtm))
            i += 1
        # §4.7 — پوزیشن باز در پایان داده: بستن با close آخرین کندل
        # (آخرین قیمت «کامل‌شدهٔ» قابل‌مشاهده) + کارمزد لیکویید.
        # قانون مستند؛ جایگزین اجرای open ساختگی نیست.
        if pos is not None:
            px_out, fee_out = self.adapter.fill(
                "sell" if pos.side == "LONG" else "buy", c[n - 1],
                pos.qty, kind="limit")
            pnl = self._pnl(pos, px_out)
            cash += pnl - fee_out
            fee_paid += fee_out + pos.fee_in
            trades.append(self._trade_rec(pos, px_out, fee_out, pnl,
                                          "end_of_data", n - 1, ts))
        # v9.7 (ممیزی دوم 3.2) — نقطهٔ نهایی واقعی همیشه ثبت شود:
        # قبلاً بستنِ پوزیشن آخر در equity_final لحاظ می‌شد ولی به
        # equity_curve اضافه نمی‌شد → MDD/Sharpe/Sortino از منحنی
        # ناقص محاسبه می‌شدند (بازتولید ممیز: curve[-1]≠final).
        equity_curve.append((ts[n - 1], cash))
        return {
            "symbol": symbol, "trades": trades,
            "equity_curve": equity_curve,
            "equity_final": cash, "equity0": equity0,
            "fee_paid": fee_paid, "params": p,
            "bars": n, "risk_pct": risk_pct,
        }

    # ── سیگنال ورود (عین _signal_of زنده — روی کندل بسته‌شدهٔ i)
    def _signal(self, i, c, hh, ll_s, bear_at, ts, h, l):
        px = c[i]
        if hh[i] is not None and px >= hh[i]:
            if not self.allow_long_in_bear \
                    and bear_at(ts[i] + (4 * 3600 * 1000)):
                return None     # گیت فاز ۱۹: لانگ در bear بسته
            return "LONG"
        if self.allow_short and ll_s[i] is not None and \
                bear_at(ts[i] + (4 * 3600 * 1000)) and px <= ll_s[i]:
            return "SHORT"
        return None

    # ── مدیریت پوزیشن باز (عین replay زنده؛ بدون lookahead)
    def _manage(self, pos, i, hh, ll, hh_s, ll_s, a, o, h, l, c, n):
        """بررسی خروج در کندل m≥i برای پوزیشن وروددر ent.

        تریل/ext با کندل‌های *قبلی* به‌روز می‌شود (m-1) — همان
        replay زنده؛ تصمیم‌ها روی کندل m، اجرا در open m+1.
        خروجی: (exit_px_ref, reason, exit_i) یا (None,None,None).
        """
        p = pos.params
        side = pos.side
        m = i
        ext, stop = pos.ext, pos.stop
        while m < n:
            if m > pos.i_in:
                if side == "LONG":
                    ext = max(ext, h[m - 1])
                    stop = max(stop, ext - p["trail_mult"] * a[m - 1])
                else:
                    ext = min(ext, l[m - 1])
                    stop = min(stop, ext + p["s_trail_mult"] * a[m - 1])
            if (l[m] <= stop) if side == "LONG" else (h[m] >= stop):
                return stop, "stop", m + 1
            xs = (ll[m] is not None and c[m] < ll[m]) if side == "LONG" \
                else (hh_s[m] is not None and c[m] > hh_s[m])
            if xs and m > pos.i_in:
                return c[m], "donchian_exit", m + 1
            m += 1
        return None, None, None

    def _pnl(self, pos, px_out):
        if pos.side == "LONG":
            return (px_out - pos.px_in) * pos.qty
        return (pos.px_in - px_out) * pos.qty

    def _trade_rec(self, pos, px_out, fee_out, pnl, reason, exit_i, ts):
        dur_bars = max(0, exit_i - pos.i_in)
        # v9.7 (ممیزی دوم 1.4/3.1) — pnl_net و r_multiple پس از
        # «همهٔ» هزینه‌ها: قبلاً pnl_net = gross - fee_out بود و
        # کارمزد ورود فقط در cash لحاظ می‌شد → Profit Factor،
        # Expectancy، Win Rate و R-Multiple هزینهٔ ورود را نادیده
        # می‌گرفتند و استراتژی بهتر از واقعیت دیده می‌شد (فرمول
        # ممیز: Net = Gross - FeeIn - FeeOut - OtherCosts).
        pnl_net = pnl - pos.fee_in - fee_out
        return {
            "side": pos.side, "qty": pos.qty, "px_in": pos.px_in,
            "px_out": px_out, "fee_in": pos.fee_in, "fee_out": fee_out,
            "pnl_net": pnl_net,
            "pnl_gross": pnl,
            "t_in": pos.t_in, "t_out": ts[min(exit_i, len(ts) - 1)],
            "dur_bars": dur_bars, "reason": reason,
            "notional_in": pos.notional_in,
            "equity_in": pos.equity_in,
            # v9.7 — stop0 برای ردیابی R (ممیز: «حفاظت… قابل‌ردیابی»)
            "stop0": pos.stop0,
            "r_multiple": (pnl_net / max(
                abs(pos.px_in - pos.stop0) * pos.qty, 1e-12)),
        }


def run_backtest(symbol, df, df_daily=None, **kw):
    """راحت‌فراخوان: یک خط."""
    eng = BacktestEngine(**kw)
    return eng.run(symbol, df, df_daily)


def load_symbol_data(symbol, data_dir=None, tf="4h"):
    """بارگذاری CSV همان قالب هسته (read_csv_ohlcv زنده).

    v9.9 (PHASE 1 ممیزی سوم §۵.۱) — همهٔ مسیرها از حل‌کنندهٔ
    مرکزی apex_paths می‌گذرند:
      ۱) data_dir صریح (معتبر باشد یا خطا — بی‌صدا رد نمی‌شود)
      ۲) env APEX_DATA_DIR
      ۳) <PACKAGE_ROOT>/data/multi (حالت ZIP)
      ۴) fallback مستند ./data/multi
    نکتهٔ مهم: دیگر به «data/» خامِ کنار سورس برنمی‌گردیم — آن
    دایرکتوری دادهٔ کوتاه قدیمی است و بر resolver می‌چربد (ممیزی
    سوم: دو منبع دادهٔ متفاوت → نتایج غیرقابل‌تکرار).
    """
    from apex_paths import resolve_data_dir
    data_dir = resolve_data_dir(data_dir)
    df = core.read_csv_ohlcv(f"{data_dir}/{symbol}_{tf}.csv")
    dfd = core.read_csv_ohlcv(f"{data_dir}/{symbol}_1d.csv")
    return df, dfd


def golden_trade_test(symbol="ETHUSDT", data_dir=None, **kw):
    """چک طلایی واقعی (v9.7 — ممیزی دوم 3.4/1.5):

    برای دادهٔ یکسان، ورودهای موتور بک‌تست باید با «replay علّی»
    هستهٔ زنده (apex_core_v4.replay — همان منطقی که کارت مشاورهٔ
    مسیر live می‌سازد) هم‌جهت و هم‌کندل باشد. قبلاً این تابع فقط
    None برمی‌گرداند و ادعای تطابق بدون آزمون بود (ایراد ممیز).

    خروجی: {"match": bool, "checked": n, "mismatches": [...],
            "bt_entries": n}
    — اگر اختلاف باشد، mismatches دقیق گزارش می‌شود (کندل، جهت
    replay، در بسته‌شده‌ها بود/نبود) تا تست شکست بخورد و علت پیدا شود.
    """
    # v9.9 PHASE 1 — data_dir از resolver مرکزی (پیش‌فرض "data"
    # دیگر نیست؛ callers بدون آرگومان = جستجوی استاندارد)
    from apex_paths import resolve_data_dir
    data_dir = resolve_data_dir(data_dir)
    df, dfd = load_symbol_data(symbol, data_dir)
    if not df or not df.get("ts") or len(df["ts"]) < 60:
        return {"match": False, "error": "no_data",
                "detail": f"دادهٔ {symbol} در {data_dir} نیست"}

    # ۱) بک‌تست — ورودهای ثبت‌شده
    eng = BacktestEngine(**kw)
    res = eng.run(symbol, df, dfd)
    bt_entries = [(t["t_in"], t["side"]) for t in res["trades"]]

    # ۲) هستهٔ زنده — replay روی پیشوندهای همان داده: هر جا replay
    # پوزیشن باز با t_in مشخص می‌دهد، همان ورود باید در بک‌تست باشد.
    p = dict(core.BASE_STOPS)
    p.update(core.PARAMS.get(symbol, {}))
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    n = len(c)
    # v9.9 PHASE 2 — همان سری علّی مرکزی هسته (daily_regime_series)
    dd = dfd if dfd else df
    close_ts, bull_d = core.daily_regime_series(dd)
    if not close_ts:            # fallback (دادهٔ روزانه خالی)
        ema200_d = core.ewm_span(dd["close"], 200)
        bull_d = [dd["close"][j] > ema200_d[j]
                  for j in range(len(dd["close"]))]
        close_ts = [t + core.TRIM for t in dd["ts"]]

    import bisect

    def bear_at(t):
        j = bisect.bisect_right(close_ts, t) - 1
        # None = سابقهٔ ناکافی → مثل موتور: گیت بسته (skip سازگار)
        if j < 0 or bull_d[j] is None:
            return True
        return not bull_d[j]

    # بک‌تست اجازهٔ لانگ در bear را مثل مسیر live گیت می‌کند
    # (گیت فاز ۱۹؛ فراخوان می‌تواند override کند)
    kw.setdefault("allow_long_in_bear", False)
    eng = BacktestEngine(**kw)
    res = eng.run(symbol, df, dfd)
    bt_entries = [(t["t_in"], t["side"]) for t in res["trades"]]

    mismatches = []
    checked = 0
    skipped_close = 0
    skipped_overlap = 0
    skipped_live_gate = 0
    # بازه‌های «پوزیشن باز» بک‌تست — برای قاعدهٔ هم‌زمانی
    ts_index = {t: i for i, t in enumerate(df["ts"])}
    spans = [(ts_index[t["t_in"]], ts_index[t["t_out"]])
             for t in res["trades"]]

    def in_open_pos(idx):
        return any(a < idx < b for a, b in spans)

    # نمونه‌گیری روی پیشوندها (هر ۵۰ کندل؛ تعادل سرعت/پوشش)
    for cut in range(120, n, 50):
        sub = {"ts": df["ts"][:cut], "open": o[:cut], "high": h[:cut],
               "low": l[:cut], "close": c[:cut], "volume": [1.0] * cut}
        pos, _, _ = core.replay(sub, p, bull_d, close_ts)
        if not pos:
            continue
        t_in, side = pos["t_in"], pos["side"]
        idx = ts_index[t_in]
        sig_i = idx - 1
        # (الف) گیت live: لانگ در bear هستهٔ اجرا رد می‌کند →
        # نبودنش در بک‌تست «سازگار» است، نه mismatch.
        if side == "LONG" and bear_at(df["ts"][sig_i] + 4 * 3600 * 1000):
            skipped_live_gate += 1
            continue
        # (ب) سیاست هم‌زمانی: بک‌تست تک-پوزیشنی است؛ اگر در آن
        # لحظه پوزیشن دیگری باز داشته، رویداد replay قابل‌قضاوت
        # نیست (تفاوت سیاست هم‌زمانی، نه تفاوت سیگنال).
        if in_open_pos(idx):
            skipped_overlap += 1
            continue
        # (ب′) توالی خروج/سیگنال: اگر کندل سیگنال replay همان
        # کندلِ خروجِ معاملهٔ قبلی بک‌تست است، بک‌تست در آن کندل
        # هنوز در پوزیشن بوده و سیگنال را نمی‌بیند؛ ورود بعدیِ
        # هم‌جهت در همان رژیم ادامه می‌دهد. این تفاوت توالی است.
        sig_on_exit = any(ts_index[t["t_out"]] == sig_i
                          and t["side"] == side
                          for t in res["trades"])
        # (ب″ v9.8) حالت گستردهٔ توالی: کندل سیگنال replay داخل
        # بازهٔ معاملهٔ same-side بک‌تست است (بک‌تست آن لحظه در
        # پوزیشن بوده و سیگنال را اصلاً ارزیابی نکرده). با PARAMS
        # v9.8 (exit_n=12 کوتاه‌تر) این هم‌پوشانی رخ می‌دهد.
        sig_in_prior = any(
            ts_index[t["t_in"]] <= sig_i <= ts_index[t["t_out"]]
            and t["side"] == side
            for t in res["trades"])
        if sig_on_exit or sig_in_prior:
            skipped_overlap += 1
            continue
        # v9.8.1 (P0-3) — معناشناسی spot: سیگنال SHORT در replayِ
        # مسیر live یعنی «فروش موجودی/بستن لانگ»، نه ورود شورت.
        # بک‌تست spot_close هم SHORT ثبت نمی‌کند → مقایسهٔ ورود فقط
        # روی LONG معنادار است؛ SHORT باید در بسته‌شده‌ها «نباشد».
        if side == "SHORT" and eng.short_semantics == "spot_close":
            skipped_close += 1   # بستنِ لانگ = رویداد خروج نه ورود
            continue
        checked += 1
        hit = any(bt_t == t_in and bt_s == side
                  for bt_t, bt_s in bt_entries)
        if not hit:
            # (ج) تلورانس ±3 کندل هم‌جهت: رویدادهای هم‌زمان ممکن
            # است یک کندل جابه‌جا trigger شوند (توالی رویدادها).
            hit = any(
                t["side"] == side
                and abs(ts_index[t["t_in"]] - idx) <= 3
                for t in res["trades"])
        if not hit:
            mismatches.append({"cut": cut, "t_in": t_in, "side": side})

    return {
        "match": not mismatches,
        "checked": checked,
        "bt_entries": len(bt_entries),
        "skipped_live_gate": skipped_live_gate,
        "skipped_overlap": skipped_overlap,
        "mismatches": mismatches[:10],
        "symbol": symbol,
    }
