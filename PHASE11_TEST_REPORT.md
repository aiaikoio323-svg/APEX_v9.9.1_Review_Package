# PHASE11_TEST_REPORT — APEX v9.4

تاریخ: ۲۰۲۶-۱۱-۲۱ | آفلاین؛ mock قطعی + fault-injection. **هیچ سفارش واقعی/کلید/تماس صرافی.**

## اجرا

```
cd APEX_v9_4_PHASE1
python3 test_v94_phase11_regression.py    # 20 چک R7
python3 soak_v94_phase11_long.py          # 10 seed × 1000 چرخه — 0 نقض
python3 fuzz_v94_phase10_soak.py           # 30 seed × 200 (با iv6) — 0 نقض
# و کل 20 suite (پایین)
```

## test_v94_phase11_regression — ۲۰ چک سبز

| بخش | چک‌ها | نتیجه |
|---|---|---|
| A) false-closure OPEN/0 | دفتر باز / History خالی / گارد سالم / بدون بازارسال کور (سفارش زنده) | 4/4 |
| B) partial نصف | amount=نصف / پرچم exit_partial / id قدیمی نه مرجع (id جدید residual) / partial_exit_filled انباشته / گارد residual به اندازهٔ remain / لغو گارد قدیم / بسته نه / بازارسال residual / id جدید ≠ قدیم / بسته شدن بعد پرشدگی کامل / History با پرچم partial | 11/11 |
| C) همگرا نشدن | RECOVERY_REQUIRED بعد سقف تلاش (نه حلقه) / recovery در state / tries ≤ ۶ | 3/3 |
| D) بدون ادعای بسته | 90٪ پر → residual باز در دفتر / History خالی | 2/2 |

## باگ شکارشده در این فاز (۲ مورد)

1. **باگ محصول (سه‌گانهٔ R7):** false-closure با id کهنه + residual
   بدون بازارسال + گارد stale — همه رفع شد (چک‌های B).
2. **باگ رگرسیون فاز ۱۰ (missing-return):** در شاخهٔ spot
   OPEN/filled=0 مسیر بدون return به «تأیید و بستن» می‌رسید —
   سویییت v9.3-D شکار کرد. درس: آن سناریو حالا چک A سویییت
   فاز ۱۱ است (coverage regression صریح).

## soak طولانی — ۱۰ seed × ۱۰۰۰ چرخه (۵× فاز ۱۰)

همان harness با invariant ششم جدید:
**iv6**: رکورد history با exit_partial=True ممنوع (بدون
بسته‌شدن کامل) — دیتکتور false-closure.
نتایج: **۰ نقض** (همهٔ ۶ invariant در ۱۰k چرخهٔ مدیریت).

## رگرسیون کامل — ۲۰ سویییت / ۴۷۶ چک / ۰ ناموفق

phase11(20) + phase10(35) + phase9(24) + phase8..1(126) +
v9.3(40) + v9.2 + ۸ suite قدیمی (231). + fuzz ۳۰×۲۰۰ با
iv6: ۰ نقض. تغییری در استراتژی/sizing/PnL/margin نیست.

## وضعیت قیدهای باز (پس از این فاز)

| قید | وضعیت |
|---|---|
| R7 سه‌گانهٔ partial spot | ✅ رفع + تست + soak |
| باگ فاز ۱۰ missing-return | ✅ رفع + چک A |
| soak طولانی (پیشنهاد فاز ۹) | ✅ ۱۰×۱۰۰۰ پاک |
| verify_live واقعی | ⛔ نیازمند کلید/اتصال زنده — آفلاین ناممکن؛ کد آماده |
| ادعای Live-Ready | ❌ همچنان هیچ |

## پذیرش از ZIP

نسخهٔ نهایی ZIP در download/؛ از ZIP تازه-extract: ۹ سویییت
فازهای v9.4 (۲۶۵ چک) سبز.
