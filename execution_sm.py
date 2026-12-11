#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""execution_sm.py — ماشین حالت اجرای معاملات APEX v9.4 Phase1.

لایهٔ مستقل و مرجع قطعی وضعیت هر معامله (Entry/Position/Exit) که
موتور معاملات (auto_trader) فقط آن را drive می‌کند.

حالت‌ها:
  SIGNAL_CREATED   → سیگنال ساخته شد؛ سفارش هنوز ارسال نشده
  ENTRY_SUBMITTED  → سفارش ورود به صرافی رفت؛ تأیید پرشدن نیامده
  ENTRY_PENDING    → order_status: Active با پرشدگی < مقدار سفارش
  POSITION_OPEN    → پرشدگی کامل (یا partial قفل‌شده) + گارد تأییدشده
  EXIT_SUBMITTED   → درخواست خروج ارسال شد (position_close / market)
  EXIT_PENDING     → خروج ارسال شد؛ تأیید بسته‌شدن هنوز نیامده
  POSITION_CLOSED  → تأیید بسته‌شدن از صرافی / PnL نهایی ثبت شد
  CLOSED           → مسیرهای شکست (Cancelled/Rejected بدون پرشدگی)

v9.4 Phase1 (F1/F6) — حالت‌های شکست/بازیابی:
  PROTECTION_FAILED         → پرشدگی هست؛ ثبت گارد شکست خورد (بدون حفاظ)
  EMERGENCY_EXIT_SUBMITTED  → خروج اضطراری ارسال شد؛ تأیید هنوز نه
  EXIT_REJECTED             → صرافی خروج را رد کرد (پوزیشن زنده است)
  EXIT_UNKNOWN              → وضعیت سفارش خروج قابل تعیین نیست
  RECOVERY_REQUIRED         → هویت/وضعیت مبهم؛ فقط بازیابی صریح ادامه می‌دهد

قواعد سخت:
  - فقط یک شناسهٔ «وضعیت» برای هر معامله وجود دارد؛ همهٔ توابع
    موتور از ESM می‌پرسند، نه اینکه هر کدام برداشت خودش را داشته باشد.
  - پوزیشن فقط در POSITION_OPEN مدیریت می‌شود (استاپ/تریل/خروج)؛
    سفارش Pending («در انتظار») هرگز به‌عنوان پوزیشن فعال مدیریت نمی‌شود.
  - گارد حد ضرر روی صرافی فقط پس از پرشدن (کامل یا قفل partial)
    ثبت می‌شود و مقدارش با پرشدگی واقعی هماهنگ است.
  - لغو گارد/حذف دفتر/ثبت History فقط پس از تأییدِ خروج نهایی.
  - POSITION_CLOSED فقط از مسیر تأیید صرافی می‌آید؛ هیچ مسیری
    (از جمله خروج اضطراری) بدون تأیید نمی‌تواند بسته کند (F1).
  - RECOVERY_REQUIRED پایان‌ناپذیر است تا بازیابی صریح؛ تنها خروجش
    resolve_recovery است (F6).

رخدادها با `ESM.journal()` در ژورنال موتور ثبت می‌شوند (kind="esm_*").
"""
import time

# حالت‌های مجاز ماشین
SIGNAL_CREATED = "SIGNAL_CREATED"
ENTRY_SUBMITTED = "ENTRY_SUBMITTED"
ENTRY_PENDING = "ENTRY_PENDING"
POSITION_OPEN = "POSITION_OPEN"
EXIT_SUBMITTED = "EXIT_SUBMITTED"
EXIT_PENDING = "EXIT_PENDING"
POSITION_CLOSED = "POSITION_CLOSED"
CLOSED = "CLOSED"
# v9.4 Phase1 — شکست/بازیابی
PROTECTION_FAILED = "PROTECTION_FAILED"
EMERGENCY_EXIT_SUBMITTED = "EMERGENCY_EXIT_SUBMITTED"
EXIT_REJECTED = "EXIT_REJECTED"
EXIT_UNKNOWN = "EXIT_UNKNOWN"
RECOVERY_REQUIRED = "RECOVERY_REQUIRED"

STATES = (SIGNAL_CREATED, ENTRY_SUBMITTED, ENTRY_PENDING, POSITION_OPEN,
          EXIT_SUBMITTED, EXIT_PENDING, POSITION_CLOSED, CLOSED,
          PROTECTION_FAILED, EMERGENCY_EXIT_SUBMITTED, EXIT_REJECTED,
          EXIT_UNKNOWN, RECOVERY_REQUIRED)

# گذارهای مجاز — منبع唯一 صحت
_TRANSITIONS = {
    # مهاجرت legacy v9.2: رکورد باز بدون esm مستقیم POSITION_OPEN می‌شود
    SIGNAL_CREATED: (ENTRY_SUBMITTED, POSITION_OPEN, CLOSED,
                     RECOVERY_REQUIRED),
    ENTRY_SUBMITTED: (ENTRY_PENDING, POSITION_OPEN, CLOSED,
                     PROTECTION_FAILED, RECOVERY_REQUIRED),
    ENTRY_PENDING: (POSITION_OPEN, CLOSED, PROTECTION_FAILED,
                    RECOVERY_REQUIRED),
    POSITION_OPEN: (EXIT_SUBMITTED, POSITION_CLOSED,
                    PROTECTION_FAILED, RECOVERY_REQUIRED),
    EXIT_SUBMITTED: (EXIT_PENDING, POSITION_CLOSED, EXIT_REJECTED,
                     EXIT_UNKNOWN, RECOVERY_REQUIRED),
    EXIT_PENDING: (EXIT_SUBMITTED, POSITION_CLOSED, EXIT_UNKNOWN,
                   # v9.9 PHASE 6 — ردِ تأییدشدهٔ adapter خروج:
                   # پوزیشن زنده؛ بازتلاور چرخهٔ بعد
                   EXIT_REJECTED,
                   RECOVERY_REQUIRED),
    POSITION_CLOSED: (CLOSED,),               # فقط نهایی‌سازی ledger
    CLOSED: (),
    # ── v9.4 Phase1 (F1): چرخهٔ گارد/خروج اضطراری — همان ESM، بدون مسیر جدا
    PROTECTION_FAILED: (EMERGENCY_EXIT_SUBMITTED, EXIT_REJECTED,
                        EXIT_UNKNOWN, RECOVERY_REQUIRED),
    EMERGENCY_EXIT_SUBMITTED: (EXIT_PENDING, EXIT_REJECTED,
                               EXIT_UNKNOWN, RECOVERY_REQUIRED),
    # ── v9.4 Phase1 (F1): شکست خروج — ادامهٔ امن: بازتلاور/بازیابی
    EXIT_REJECTED: (EMERGENCY_EXIT_SUBMITTED, RECOVERY_REQUIRED),
    EXIT_UNKNOWN: (EXIT_PENDING, POSITION_CLOSED, RECOVERY_REQUIRED),
    # ── v9.4 Phase1 (F6): هویت/وضعیت مبهم — قفل تا بازیابی صریح
    RECOVERY_REQUIRED: (),
}


class TransitionError(Exception):
    pass


class ExecutionSM:
    """ماشین حالت یک معامله — تمام گذارها اعتبارسنجی و ژورنال می‌شوند."""

    def __init__(self, oid, rec, journal):
        """oid: شناسه دفتر؛ rec: دیکشنری پوزیشن در دفتر موتور؛
        journal: تابع (kind, **fields) برای ثبت رخداد."""
        self.oid = oid
        self.rec = rec          # مرجع زندهٔ dict داخل state["open"]
        self.journal = journal
        self.state = rec.get("esm") or SIGNAL_CREATED
        if self.state not in STATES:
            self.state = SIGNAL_CREATED

    # ── پایه
    def _set(self, new, **ev):
        if new not in _TRANSITIONS.get(self.state, ()):
            raise TransitionError(
                f"گذار نامعتبر {self.state} → {new} (oid={self.oid})")
        old = self.state
        self.state = new
        self.rec["esm"] = new
        self.rec["esm_t"] = time.time()
        self.journal("esm_transition", oid=self.oid, esm=new, was=old, **ev)
        return new

    def sync(self):
        """بازخوانی حالت از دفتر (پس از بارگذاری state از دیسک)."""
        self.state = self.rec.get("esm") or self.state
        if self.state not in STATES:
            # مقدار ناشناخته (رکورد آلوده/قدیمی) → محافظانه بازیابی می‌خواهد
            self.state = RECOVERY_REQUIRED
            self.rec["esm"] = RECOVERY_REQUIRED
        return self.state

    # ── گذارهای ورود
    def entry_submitted(self, api_id, order_amount, price, mode, leverage,
                        dst, stop_px, client_order_id):
        self.rec.update({
            "api_id": api_id,               # شناسهٔ «سفارش» ورود
            "order_amount": order_amount,   # مقدار سفارش‌شده (پیش از پرشدن)
            "filled": 0.0,                  # مقدار واقعاً پرشده
            "price": price, "mode": mode, "dst": dst, "stop_px": stop_px,
        })
        if leverage and mode == "margin":
            self.rec["leverage"] = leverage
        return self._set(ENTRY_SUBMITTED, api_id=api_id, price=price,
                         mode=mode)

    def entry_pending(self):
        return self._set(ENTRY_PENDING)

    def fill_update(self, filled, avg_price):
        """به‌روزرسانی پرشدگی (جزئی یا کامل) بدون تغییر حالت نامعتبر."""
        self.rec["filled"] = float(filled or 0)
        if avg_price:
            self.rec["avg_price"] = float(avg_price)

    def position_open(self, filled, avg_price, position_id=None,
                      guard_id=None):
        """پرشدگی تأییدشده → POSITION_OPEN.

        position_id: شناسهٔ «موقعیت» صرافی (≠ api_id سفارش) — برای margin
        از positions_list/status استخراج می‌شود؛ در spot NULL.
        گارد فقط این‌جا و با مقدار filled ثبت شده است.
        """
        self.rec["filled"] = float(filled or 0)
        if avg_price:
            self.rec["avg_price"] = float(avg_price)
        # مقدار مؤثر پوزیشن = پرشدگی واقعی (نه مقدار سفارش)
        px = float(avg_price or self.rec.get("price") or 0)
        self.rec["amount"] = float(filled or 0)
        self.rec["price"] = px
        self.rec["value"] = px * float(filled or 0)
        if position_id is not None:
            self.rec["position_id"] = position_id   # شناسهٔ موقعیت، مستقل از api_id
        if guard_id is not None:
            self.rec["stop_guard_id"] = guard_id
        self.journal("esm_position_open", oid=self.oid,
                     filled=self.rec["filled"], avg_price=px,
                     position_id=self.rec.get("position_id"),
                     guard_id=self.rec.get("stop_guard_id"))
        return self._set(POSITION_OPEN)

    def entry_canceled(self, reason=""):
        """لغو/رد سفارش ورود (بدون پرشدگی) → CLOSED."""
        self.rec["filled"] = 0.0
        return self._set(CLOSED, reason=reason)

    # ── v9.4 Phase1 (F1) — چرخهٔ گارد/خروج اضطراری
    def protection_failed(self, reason=""):
        """ثبت گارد پس از پرشدگی شکست خورد → بدون حفاظ روی صرافی.

        از ENTRY_* (پرشدگی تأییدشده ولی گارد نشده) یا POSITION_OPEN
        (گارد در جای دیگر از دست رفت) مجاز است. هیچ مسیری از این حالت
        به POSITION_OPEN برنمی‌گردد؛ تنها ادامه: خروج اضطراری یا بازیابی.
        """
        self.rec["guard_fail_reason"] = reason
        if self.state == PROTECTION_FAILED:
            return PROTECTION_FAILED
        # اگر حالت فعلی اجازهٔ گذار مستقیم نمی‌دهد (مثل CLOSED)،
        # TransitionError همان‌جا رد می‌شود — caller باید آن را ببیند.
        return self._set(PROTECTION_FAILED, reason=reason)

    def emergency_exit_submitted(self, exit_api_id=None,
                                 client_order_id=None, qty=None):
        """خروج اضطراری ارسال شد — مثل exit_submitted ولی قصد خروج
        (مقدار/شناسهٔ کلاینت) جدا ثبت می‌شود تا کرش/تکرار قابل
        تشخیص باشد (F1-A: قصد قبل از ارسال ماندگار)."""
        self.rec["exit_api_id"] = exit_api_id
        self.rec["exit_client_order_id"] = client_order_id
        self.rec["exit_qty_requested"] = float(qty or
                                              self.rec.get("filled") or 0)
        self.rec["exit_reason"] = self.rec.get("exit_reason") or \
            "guard_fail_safe"
        # اگر هنوز PROTECTION_FAILED نشده (فراخوانی مستقیم از ENTRY_*)
        # اول آن را طی کن — پرشدگی هست و گارد نیست.
        if self.state in (ENTRY_SUBMITTED, ENTRY_PENDING, POSITION_OPEN):
            self.protection_failed(reason="guard_missing")
        return self._set(EMERGENCY_EXIT_SUBMITTED,
                         exit_api_id=exit_api_id,
                         client_order_id=client_order_id)

    def exit_rejected(self, reason=""):
        """صرافی خروج را رد کرد → پوزیشن زنده است (بدون حفاظ اگر از
        PROTECTION_FAILED آمده). ادامهٔ امن: بازتلاور خروج یا بازیابی."""
        self.rec["exit_reject_reason"] = reason
        return self._set(EXIT_REJECTED, reason=reason)

    def exit_unknown(self, reason=""):
        """وضعیت سفارش خروج قابل تعیین نیست (تایم‌اوت/خطای وضعیت).
        رکورد می‌مانَد؛ reconcile بعدی تعیین‌کننده است."""
        self.rec["exit_unknown_reason"] = reason
        return self._set(EXIT_UNKNOWN, reason=reason)

    def recovery_required(self, reason=""):
        """هویت/وضعیت مبهم (F6) یا حل‌نشده (F1) → قفل عملیاتی.

        بلوک ورود جدید توسط موتور (state["recovery"]) اعمال می‌شود؛
        این گذار idempotent است (تکرار درخواست بازیابی → همان حالت).
        """
        if self.state == RECOVERY_REQUIRED:
            return RECOVERY_REQUIRED
        self.rec["recovery_reason"] = reason
        return self._set(RECOVERY_REQUIRED, reason=reason)

    def resolve_recovery(self, new_state, **ev):
        """بازیابی صریح — تنها راه خروج از RECOVERY_REQUIRED.

        new_state فقط حالت‌های پیوستهٔ معتبر پس از بازیابی است:
        POSITION_OPEN (هویت تأیید/گارد نصب شد)، EXIT_PENDING (خروج
        نیمه‌تمام دوباره درایو می‌شود) یا حالت‌های پایانی تأییدشده.
        """
        allowed = (POSITION_OPEN, EXIT_PENDING, EXIT_UNKNOWN,
                   POSITION_CLOSED, CLOSED)
        if new_state not in allowed:
            raise TransitionError(
                f"resolve_recovery به {new_state} مجاز نیست (oid={self.oid})")
        old = self.state
        self.state = new_state
        self.rec["esm"] = new_state
        self.rec["esm_t"] = time.time()
        self.rec.pop("recovery_reason", None)
        self.journal("esm_recovery_resolved", oid=self.oid, esm=new_state,
                     was=old, **ev)
        return new_state

    # ── گذارهای خروج
    def exit_submitted(self, exit_api_id=None, partial=False):
        self.rec["exit_api_id"] = exit_api_id
        self.rec["exit_partial"] = partial
        return self._set(EXIT_SUBMITTED, exit_api_id=exit_api_id)

    def exit_pending(self):
        return self._set(EXIT_PENDING)

    def position_closed(self, pnl):
        """تأیید بسته‌شدن از صرافی → POSITION_CLOSED + PnL نهایی.

        فقط این‌جا caller مجاز است دفتر را ببندد و History بنویسد."""
        self.rec["pnl_net"] = pnl.get("net")
        self.rec["exit_fee"] = pnl.get("fee")
        self.rec["exit_slippage"] = pnl.get("slippage")
        self.rec["exit_funding"] = pnl.get("funding")
        return self._set(POSITION_CLOSED, pnl_net=pnl.get("net"))

    def finalized(self):
        return self._set(CLOSED)
