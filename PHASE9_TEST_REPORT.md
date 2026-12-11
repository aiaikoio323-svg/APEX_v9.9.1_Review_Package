# PHASE9_TEST_REPORT — APEX v9.4

تاریخ: ۲۰۲۶-۱۱-۲۰ | آفلاین؛ mock قطعی + fault-injection. **هیچ سفارش واقعی/کلید واقعی/تماس صرافی.**

## اجرا

```
cd APEX_v9_4_PHASE1
python3 test_v94_phase9_regression.py     # R1/R3/R5/re-mark/F8 (۲۴ چک)
# سپس کل ۱۸ suite (فازهای ۱-۹ + ۹ suite قدیمی)
```

## بازتولید fail-first (پیش از هر پچ)

| یافته | بازتولید عددی |
|---|---|
| R1 | pid=555 موجود، exit_api_id=556 → position_status(556) (موجودیت غلط)؛ close_calls=0 — رکورد EXIT_PENDING |
| R3 | سه حالت error/unknown/empty ×۱۰ چرخه → همه ENTRY_SUBMITTED، alerts=0، recovery=False (سکوت ابدی) |
| R5 | close نصفِ نصف → ۱۲ چرخه → closed=0.009998/0.01، esm=EXIT_PENDING بی‌پایان |
| re-mark | value=1000 (ورود) + mark=150k → snapshot=1000.0 (باید 1500) |
| F8 | stats fail → price=None → رد bad_price (رفع ضمنی فازهای قبلی؛ قفل‌شده در تست) |

## نتایج نهایی

| Suite | ✔ | ✖ |
|---|---|---|
| phase9 (R1/R3/R5/re-mark/F8) | 24 | 0 |
| phase8 (R4+R2) | 15 | 0 |
| phase7 (F7) | 13 | 0 |
| phase6 (F6) | 14 | 0 |
| phase5 (F5) | 19 | 0 |
| phase4 (F4) | 26 | 0 |
| phase3 (F3) | 19 | 0 |
| phase2 (F2) | 20 | 0 |
| phase1 (F1) | 60 | 0 |
| ۹ suite قدیمی (v9.3/9.2/…) | 111 | 0 |
| **جمع (۱۸ suite)** | **421** | **0** |

همهٔ exit=0. `test_private_key_claim.py` آنلاین است (exit=2 روی پرستین هم) — خارج از رگرسیون.

## پوشش فاز ۹ (شهود تست‌ها)

- **R1-1:** بدون pid → هویت از positions_list (555)؛ **R1-2:** هیچ تطبیق → RECOVERY + «777 هرگز به‌عنوان pid استفاده نشد».
- **R3-1/2/3:** خطا/Unknown ×۳ → RECOVERY+آلارم+قفل؛ blank → شمارنده ۱→۲؛ Filled بعدش → استقرار POSITION_OPEN (شمارنده صفر).
- **R5-1:** residual → ≥۵ re-close idempotent → dust → RECOVERY (نه حلقه، نه بسته‌سازی خوش‌بینانه)؛ **R5-2:** بستهٔ کامل → POSITION_CLOSED + History.
- **re-mark-1..4:** mark×filled=1500؛ mark غایب → incomplete+fallback؛ گیت incomplete → رد `exposure_incomplete`؛ filled≠amount → 500 نه 2000.
- **F8-1:** stats fail + price None → رد (بدون سفارش live).

## بازبینی مستقل diff (فاز ۹)
کد: `auto_trader.py` (_confirm_exit/_reconcile_orders/_entry_stale_bump), `services/execution_service.py` (exposure_snapshot). تست‌های فاز ۲/۳ فقط mock+اعداد re-mark سازگار شدند. استراتژی byte-identical.

## وضعیت نهایی ممیزی v9.3

| یافتهٔ ممیزی | وضعیت |
|---|---|
| F1-F9, R2, R4 (تأییدشده) | ✅ همه رفع + رگرسیون |
| R1, R3, R5 (candidate) | ✅ این فاز — رفع + رگرسیون (R1 با قید راستی‌آزمایی زندهٔ endpoint) |
| re-mark اکسپوژر (§25) | ✅ این فاز |
| F9 (dows ثبت ردیابی) | بدون تأثیر — مستند در ممیزی |

**بدون ادعای Live-Ready.** تنها قید باز: رفتار endpointهای واقعی صرافی (R1) نیازمند راستی‌آزمایی زنده — کد عمداً هیچ فرض مستندنشده‌ای ندارد.
