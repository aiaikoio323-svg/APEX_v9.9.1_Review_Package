#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""services/risk_engine.py — موتور ریسک مستقل APEX v9.3 Stabilization.

مستقل از GUI و از TradeEngine: هر درخواست سفارش (خودکار یا دستی) قبل از
ارسال با `evaluate()` ارزیابی می‌شود؛ نتیجه Approval با دلیل ساختاری است،
نه فقط bool خام.

حالت‌های عملیاتی (رشته):
  NORMAL / RISK_HALT / RECOVERY_REQUIRED / DATA_UNAVAILABLE /
  EXCHANGE_UNAVAILABLE / MANUAL_REVIEW_REQUIRED

گیت‌ها:
  حساب: exposure کل/بازار، تعداد پوزیشن، اندازه/اهرم، موجودی، ضرر روزانه/کل، تمرکز
  داده: قیمت کهنه/صفر، نرخ تبدیل گم‌شده، داده پوزیشن ناسازگار
  عملیاتی: halt/emergency، dry-run، مجوز دستی/خودکار، تعهدی مجاز

قواعد سخت (از پرامپت):
- روز جدید به‌تنهایی معاملهٔ live مجاز نمی‌کند (نیازمند recovery صریح).
- در حالت live هیچ «موجودی فرضی» جایگزین نمی‌شود (paper-only).
- هر رد دلایل ساختاری دارد؛ هیچ رد خام و بی‌دلیل.
"""

NORMAL = "NORMAL"
RISK_HALT = "RISK_HALT"
RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
EXCHANGE_UNAVAILABLE = "EXCHANGE_UNAVAILABLE"
MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"

MODES = (NORMAL, RISK_HALT, RECOVERY_REQUIRED, DATA_UNAVAILABLE,
         EXCHANGE_UNAVAILABLE, MANUAL_REVIEW_REQUIRED)


class Denial(Exception):
    """رد ساختاری ریسک — هرگز خام swallow نمی‌شود."""

    def __init__(self, code, message, details=None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = details or {}


class Approval:
    """نتیجهٔ ارزیابی — ok یا denial ساختاری."""

    __slots__ = ("ok", "code", "message", "details")

    def __init__(self, ok, code="", message="", details=None):
        self.ok = ok
        self.code = code
        self.message = message
        self.details = details or {}

    @classmethod
    def yes(cls):
        return cls(True)

    @classmethod
    def no(cls, code, message, details=None):
        return cls(False, code, message, details)


# v9.4 Phase14 (P0-1) — طبقه‌بندی ماهیت ریسک عملیات.
# جهت ریسک دیگر از رشتهٔ side (buy/sell) استنتاج نمی‌شود: فروشِ اسپاتِ
# موجود = کاهش ریسک، ولی شورت مارجین = افزایش ریسک (اکسپوژر/تعداد/
# لیکوییدیشن). caller مسیر «op» را صریح می‌دهد؛ fallback قدیمی فقط
# برای سازگاری با req های بدون op (هر دو قدیم = کاهش).
OP_OPEN = "OPEN"          # ورود جدید (spot buy / margin open)
OP_CLOSE = "CLOSE"        # خروج/کاهش پوزیشن (فروش موجودی، buy-to-cover)


def op_risk_increasing(req):
    """True = این عملیات ریسک/اکسپوژر جدید می‌سازد (گیت‌ها اعمال می‌شوند).

    قاعده: op صریح → همان؛ در غیر این صورت:
      side=buy/long و mode=spot  → OPEN (خرید = افزایش)
      side=sell و mode=spot      → CLOSE (فروش موجودی = کاهش؛ شورت
                                    خالی اصلاً از execution رد می‌شود)
      mode=margin (side هر دو)   → OPEN (شورت مارجین هم افزایش است!)
    """
    op = str(req.get("op") or "").upper()
    if op in ("OPEN", "OPEN_LONG", "OPEN_SHORT", "MARGIN_OPEN"):
        return True
    if op in ("CLOSE", "CLOSE_LONG", "CLOSE_SHORT", "MARGIN_CLOSE",
              "REDUCE", "SPOT_SELL"):
        return False
    mode = str(req.get("mode") or "spot").lower()
    side = str(req.get("side", "")).lower()
    if mode == "margin":
        return True          # باز/افزایش تعهدی — جهت هرچه باشد ریسک جدید
    return side in ("buy", "long")


class RiskEngine:
    """ارزیابی مستقل — بدون وابستگی به UI یا state داخلی engine."""

    def __init__(self, cfg=None, state=None, journal=None):
        """cfg/state: دیکشنری زندهٔ engine (فقط خواندنی)؛ journal callable."""
        self.cfg = cfg or {}
        self.state = state or {}
        self.journal = journal or (lambda *a, **k: None)
        self.mode = NORMAL

    # v9.7 (ممیزی دوم 2.5) — اعتبارسنجی صریح تنظیمات ریسک:
    # «value or default» ممنوع — مقدار 0/None «نامعتبر» گزارش
    # می‌شود نه اینکه بی‌صدا به سقف بازتر تبدیل شود. فقط کلیدِ
    # غایب پیش‌فرض می‌گیرد؛ کلیدِ حاضر باید عددِ معتبر > 0 باشد
    # (0 برای سقف‌ها یعنی «بدون محدودیت» = بازتر از هر پیش‌فرض).
    def _cfg_int(self, key, default):
        v = self.cfg.get(key, default)
        try:
            iv = int(v)
        except (TypeError, ValueError):
            self.journal("risk_config_invalid", key=key, value=repr(v))
            return default
        if iv <= 0:
            self.journal("risk_config_invalid", key=key, value=iv)
            return default
        return iv

    def _cfg_float(self, key, default):
        v = self.cfg.get(key, default)
        try:
            fv = float(v)
        except (TypeError, ValueError):
            self.journal("risk_config_invalid", key=key, value=repr(v))
            return default
        if fv <= 0 or fv != fv:  # صفر/منفی یا NaN
            self.journal("risk_config_invalid", key=key, value=repr(v))
            return default
        return fv

    # v9.4 Phase22 (P0-1 ممیزی) — engine بعد از RiskEngine ساخت،
    # _load_state() مرجع self.state را به دیکشنری بارگذاری‌شده
    # جایگزین می‌کرد؛ risk.state به دیکشنری قدیمی اشاره می‌کرد و
    # گیت‌های halt/needs_recovery/recovery/dual_guard «وضعیت واقعی»
    # را نمی‌دیدند (ممیزی: «موتور ریسک ممکن است وضعیت واقعی حساب
    # را نبیند»). rebind مرجع را دوباره وصل می‌کند — ژورنال با
    # خلاصهٔ halt/recovery اثبات‌پذیر است.
    def rebind(self, state, why="load_state"):
        """اتصال مجدد به state بارگذاری‌شده (پس از restart)."""
        if state is not self.state:
            was_halt = (self.state or {}).get("halt")
            self.state = state or {}
            now_halt = (self.state or {}).get("halt")
            self.journal("risk_state_rebind", why=why,
                         was_halt=was_halt, now_halt=now_halt,
                         recovery=sorted((self.state or {})
                                         .get("recovery") or {}))
        return self.state

    # ── حالت عملیاتی
    def set_mode(self, mode, why=""):
        if mode not in MODES:
            raise ValueError(f"حالت نامعتبر: {mode}")
        if mode != self.mode:
            self.journal("risk_mode", mode=mode, was=self.mode, why=why)
        self.mode = mode
        return self.mode

    def halted(self):
        """آیا معاملهٔ جدید ممنوع است؟ (حالت عملیاتی)"""
        return self.mode != NORMAL          # هر حالت غیر NORMAL مسدود است

    # ── ارزیابی سفارش (فراخوانی از execution_service)
    def evaluate(self, req):
        """req (دیکشنری) حداقل:
        symbol, market, side, amount, price, mode(spot/margin),
        leverage, order_value_usdt, open_count, exposure_usdt,
        market_exposure_usdt, cash_usdt, price_age_sec, usdtirt,
        manual(bool), dry_run(bool)
        خروجی: Approval
        """
        d = {}
        # v9.4 Phase15 (P0-2) — درای‌ران دیگر گیت‌ها را دور نمی‌زند.
        # باگ قدیمی: dry_run → Approval.yes() بی‌قید و شرط → paper
        # با halt فعال/قیمت صفر/قفل بازیابی هم مجاز می‌شد (ممیزی:
        # «Paper باید شبیه Live تصمیم بگیرد، فقط اجرا را شبیه‌سازی
        # کند»). تفکیک جدید:
        #   گیت‌های مشترک (همیشه): halt/recovery/dual-guard/مجوز/
        #       قیمت/نرخ/اکسپوژر/سقف پوزیشن/اهرم/تمرکز/اندازه
        #   گیت‌های مختص live (cash): موجودی واقعی کیف
        dry_run = bool(req.get("dry_run"))
        # ── عملیاتی
        halt = (self.state or {}).get("halt")
        if self.halted():
            return Approval.no("risk_mode",
                               f"حالت عملیاتی {self.mode} معاملهٔ جدید را مسدود می‌کند",
                               {"mode": self.mode})
        if halt:
            return Approval.no("halt_active",
                               f"توقف مالی فعال: {halt}",
                               {"halt": halt,
                                "info": (self.state or {}).get("halt_info")})
        # روز جدید: daily_loss آزاد شده ولی recovery صریح نه — بند 5.1
        if (self.state or {}).get("needs_recovery"):
            return Approval.no("recovery_required",
                               "توقف روزانه رد شده اما بازیابی صریح انجام نشده",
                               {"needs_recovery": True})
        # v9.4 Phase1 (F1/F6) — قفل بازیابی اجرا: رکورد حل‌نشده
        # (هویت مبهم/خروج نامعلوم) → ورود جدید (خودکار یا دستی) ممنوع.
        recov = (self.state or {}).get("recovery") or {}
        if recov:
            return Approval.no("recovery_lock_active",
                               "قفل بازیابی فعال است — ابتدا رکوردهای"
                               " حل‌نشده را بازیابی کنید",
                               {"oids": sorted(recov),
                                "reasons": {k: v.get("reason")
                                            for k, v in recov.items()}})
        # v9.4 Phase5 (F5) — قفل dual-guard: دو حد ضرر فعال روی صرافی
        # → ورود جدید ممنوع تا reconcile/لغو دستی حلش کند
        # (فقط جهت افزایش‌دهنده؛ خروج/کاهش همیشه آزاد)
        # v9.4 Phase14 (P0-1) — dual-guard شورت مارجین را هم می‌گیرد:
        # قفل ورودهای افزایش‌دهندهٔ ریسک؛ op صریح فروپاشی می‌شود به
        # همان شرط قدیم برای req های بدون op.
        dual = (self.state or {}).get("dual_guard") or {}
        if dual and op_risk_increasing(req):
            return Approval.no("dual_guard_lock",
                               "حد ضرر تکراری فعال است (لغو گارد قدیمی"
                               " شکست خورد) — ابتدا reconcile کنید",
                               {"oids": sorted(dual)})
        if not req.get("manual") and not self.cfg.get("auto_trade", True):
            return Approval.no("auto_disabled", "معاملهٔ خودکار خاموش است")
        if req.get("manual") and not self.cfg.get("allow_manual", True):
            return Approval.no("manual_disabled", "معاملهٔ دستی مسدود است")
        # ── داده
        px = float(req.get("price") or 0)
        if px <= 0:
            return Approval.no("bad_price", "قیمت صفر/نامعتبر",
                               {"market": req.get("market")})
        age = req.get("price_age_sec")
        # v9.4 Phase22 (P0-2 ممیزی) — گیت تازگی قیمت عملاً قابل
        # دور زدن بود: سه مسیر submit_* مقدار None هاردکد می‌فرستادند
        # و None یعنی «بدون بررسی». قاعدهٔ جدید (fail-closed):
        #   - Live و افزایش‌دهنده (op OPEN): مهر نامعلوم = رد قطعی
        #     (نمی‌دانیم قیمت چند ساعت کهنه است)؛
        #   - خروج/کاهش (op CLOSE) و paper: بدون مهر مجاز — اصل
        #     «خروج آزاد» + شبیه‌سازی آفلاین تست‌ها.
        if age is None:
            if op_risk_increasing(req) and not dry_run:
                return Approval.no("stale_price_unknown",
                                   "مهر زمانی قیمت نامعلوم است — در Live "
                                   "ورود افزایش‌دهنده با قیمت بدون مهر "
                                   "رد می‌شود",
                                   {"age_sec": None})
        elif age > float(self.cfg.get("max_price_age_sec", 4 * 3600 + 900)):
            # v9.7 (ممیزی دوم P0-R2) — گیت تازگی قیمت فقط جهتِ
            # افزایش‌دهنده (OPEN) را در Live می‌بندد؛ مهر واقعیِ کندل
            # تاریخی در مسیر CLOSE (خروج/فروش موجودی) با «خروج آزاد»
            # تعارض داشت — قیمت کهنه ثبت و هشدار می‌شود، ولی خروج
            # هرگز برای stale قفل نمی‌شود (پوزیشن بدون گارد ماندن
            # خطرناک‌تر از خروج با قیمت کمی کهنه است).
            if op_risk_increasing(req) and not dry_run:
                return Approval.no("stale_price", "قیمت کهنه است",
                                   {"age_sec": age,
                                    "max": self.cfg.get(
                                        "max_price_age_sec", 300)})
            self.journal("stale_price_close_allowed",
                         age_sec=age, op=req.get("op"))
        if req.get("needs_usdtirt") and not req.get("usdtirt"):
            return Approval.no("no_usdtirt", "نرخ تبدیل USDTIRT در دسترس نیست")
        # v9.4 Phase2 (F2) — اکسپوژر ناقص: پوزیشن IRT بدون نرخ قابل
        # نرمال نیست؛ نادیده‌گرفتنش سقف را غیرواقعی می‌کرد → رد قطعی
        # (فقط جهت افزایش‌دهنده؛ فروش/کاهش مسدود نمی‌شود)
        if req.get("exposure_incomplete") and op_risk_increasing(req):
            return Approval.no("exposure_incomplete",
                               "اکسپوژر کل قابل محاسبه نیست "
                               "(نرخ USDT/IRT برای پوزیشن ریالی غایب) — "
                               "سقف اکسپوژر قابل اعمال نیست",
                               {"exposure_usdt": req.get("exposure_usdt")})
        # ── حساب (فقط live)
        # v9.4 Phase14 (P0-1) — جهت افزایش‌دهندهٔ ریسک از op_risk_increasing:
        # خرید/لانگ اسپات و «شورت/لانگ مارجین» هر دو افزایش‌دهنده‌اند
        # (لیکوییدیشن + اکسپوژر + تعداد پوزیشن)؛ فروش موجودی/بستن
        # تعهدی = کاهش — خروج مطمئن‌تر مسدود نمی‌شود (اصل خروج آزاد).
        cash = float(req.get("cash_usdt") or 0)
        increasing = op_risk_increasing(req)
        val = float(req.get("order_value_usdt") or 0)
        if increasing:
            # v9.7 (ممیزی دوم 2.3) — گیت نقدینگی مرکزی: OrderValue ≤
            # AvailableCash. قبلاً فقط cash>0 چک می‌شد؛ سفارش ۵۰۰ با
            # نقد ۱۰۰ در لایهٔ مرکزی رد نمی‌شد (GUI/وزارد کنترل می‌کردند
            # — دورزدن ممکن بود). اکنون اجباری در خود RiskEngine:
            # order_value ≤ cash (+ کمی اطمینان برای کارمزد).
            if not dry_run and cash <= 0:
                return Approval.no("no_cash", "موجودی قابل معامله صفر است")
            if val <= 0:
                return Approval.no("bad_value", "ارزش سفارش صفر است")
            if not dry_run and val > cash * 0.999:
                # 0.999: حاشیهٔ کارمزد — سفارش باید با کارمزد هم جا شود
                return Approval.no("insufficient_cash",
                                   "ارزش سفارش بیشتر از موجودی آزاد است",
                                   {"order_value": val, "cash": cash})
            # v9.7 (ممیزی دوم 2.5) — هیچ «value or default» نیست:
            # صفر/None نامعتبر است نه پیش‌فرض بازتر. اعتبارسنجی
            # صریح با پیام؛ مقادیر محدودکننده هرگز بی‌صدا باز نمی‌شوند.
            maxpos = self._cfg_int("max_open_positions", 5)
            if int(req.get("open_count") or 0) >= maxpos:
                return Approval.no("max_positions",
                                   f"سقف پوزیشن باز ({maxpos}) پر است",
                                   {"open": req.get("open_count"), "max": maxpos})
            exp_pct = self._cfg_float("max_exposure_pct", 100)
            # v9.4 Phase3 (F3) — مرجع سقف: پورتفوی کل نرمال USDT
            # (از سرویس) > baseline > cash — نه cash یک بازار.
            base = max(
                float(req.get("portfolio_base_usdt") or 0),
                float((self.state or {}).get("baseline") or 0),
                cash)
            total_after = float(req.get("exposure_usdt") or 0) + val
            if base > 0 and total_after > base * exp_pct / 100.0:
                d = {"exposure_after": total_after, "base": base,
                     "pct": exp_pct}
                return Approval.no("max_exposure", "سقف اکسپوژر کل", d)
            # سقف اندازهٔ هر سفارش
            mop = self._cfg_float("max_order_pct", 60)
            # v9.4 Phase15 (P0-2) — سقف فقط با مرجع معتبر اعمال
            # می‌شود؛ base=0 (پورتفوی ناشناخته) قبلاً هر سفارشی را
            # رد می‌کرد؛ حالا: base=0 → رد «مرجع ناشناخته» برای live
            # (fail-closed)؛ paper با پورتفوی شبیه‌سازی ادامه می‌دهد.
            if base > 0:
                # v9.8 — تلورانس نسبی گردکردن صرافی: normalize_order
                # مقدار را round می‌کند؛ notional تا 1e-5 نسبی بالای
                # سقف ممکن است بیرون بیاید (مثل 250.00012 در برابر
                # سقف 250) — عبور واقعی از سقف نیست؛ گیت قبلی
                # سفارش‌های صحیح را می‌کشت (v9_integration ۵/۶).
                _cap = base * mop / 100.0
                if val > _cap * (1 + 1e-5):
                    return Approval.no("max_order_size", "سقف اندازهٔ سفارش",
                                       {"value": val, "max": _cap})
            elif not dry_run:
                return Approval.no("no_base",
                                   "مرجع پورتفوی برای سقف‌های ریسک "
                                   "قابل محاسبه نیست", {"base": base})
            # اهرم مجاز (تعهدی)
            if req.get("mode") == "margin":
                lev = int(req.get("leverage") or 1)
                maxlev = self._cfg_int("max_leverage", 5)
                if lev > maxlev:
                    return Approval.no("max_leverage",
                                       f"اهرم {lev} > سقف {maxlev}")
            # تمرکز بازار (هم‌نماد)
            mexp = float(req.get("market_exposure_usdt") or 0) + val
            conc = self._cfg_float("max_market_concentration_pct", 60)
            if base > 0 and mexp > base * conc / 100.0:
                return Approval.no("concentration",
                                   "تمرکز بیش از حد روی یک بازار",
                                   {"market_after": mexp, "pct": conc})
        else:
            # فروش/کاهش: فقط موجودی معتبر — خروج مطمئن‌تر مسدود نمی‌شود
            if val <= 0 and req.get("mode") != "spot":
                return Approval.no("bad_value", "ارزش سفارش صفر است")
        return Approval.yes()

    # ── توقف مالی (فراخوانی از check_loss_halts برای persist ساختاری)
    def halt_from(self, kind, reason, baseline=None):
        info = {"kind": kind, "reason": reason,
                "t": __import__("time").time()}
        if baseline is not None:
            info["baseline"] = baseline
        self.journal("risk_halt", kind=kind, reason=reason)
        return info

    def recover(self, explicit=True):
        """بازیابی صریح — روز جدید به‌تنهایی کافی نیست (بند 5.1)."""
        if not explicit:
            return False
        self.state.pop("halt", None)
        self.state.pop("halt_info", None)
        self.state.pop("needs_recovery", None)
        self.set_mode(NORMAL, why="explicit recovery")
        return True
