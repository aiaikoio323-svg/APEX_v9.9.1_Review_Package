# PHASES_3-8_TEST_REPORT — APEX v9.4

تاریخ: ۲۰۲۶-۱۱-۲۰ | همهٔ تست‌ها **آفلاین** با mock قطعی + fault-injection. **هیچ سفارش واقعی / کلید واقعی / تماس صرافی.**

## اجرای دقیق

```
cd APEX_v9_4_PHASE1
python3 test_v94_phase8_regression.py   # R4+R2
python3 test_v94_phase7_regression.py    # F7
python3 test_v94_phase6_regression.py    # F6
python3 test_v94_phase5_regression.py    # F5
python3 test_v94_phase4_regression.py    # F4
python3 test_v94_phase3_regression.py    # F3
python3 test_v94_phase2_regression.py    # F2
python3 test_v94_phase1_regression.py    # F1/F6 (پایه)
python3 test_v93_regression.py test_v92_regression.py test_v9_engine_gates.py \
        test_services.py test_runner_events.py test_v9_integration.py \
        test_data_hub_offline.py test_daily_reporter_offline.py test_advisor_card.py
```

## نتایج نهایی (اجرای جمع‌بندی)

| Suite | ✔ | ✖ | بازتولید fail-first (پیش از پچ) |
|---|---|---|---|
| phase8 (R4+R2) | 15 | 0 | R4: دو thread→۲ سفارش live (باید ۱) |
| phase7 (F7) | 13 | 0 | recover پیاده ولی startup صدا نمی‌زد |
| phase6 (F6) | 14 | 0 | (کد سخت‌گیر از فاز۱ — رگرسیون لبه‌ها) |
| phase5 (F5) | 19 | 0 | dual-guard: دفتر فقط id جدید |
| phase4 (F4) | 26 | 0 | paper بدون esm/filled/order_amount |
| phase3 (F3) | 17 | 0 | order_value ریالی خام به ریسک |
| phase2 (F2) | 20 | 0 | ورود ۴ روی سقف ok=True |
| phase1 (F1) | 60 | 0 | خروج اضطراری بدون تأیید |
| v9.3/9.2/… (9 suite قدیمی) | 211 | 0 | — |
| **جمع (۱۷ suite)** | **395** | **0** | — |

`test_private_key_claim.py`: exit=2 روی پرستین هم (تست آنلاین کلید واقعی) — رگرسیون نیست.

## پوشش سناریوهای ممیزی (نگاشت مستقیم)

| ممیزی | فاز | وضعیت | تست‌شاهد |
|---|---|---|---|
| F2 (اکسپوژر دستی خاموش) | 2 | ✅ رفع | ۳ پوزیشن=سقف→ورود ۴ رد + mixed IRT/USDT |
| F3 (IRT نرمال نمی‌شود) | 3 | ✅ رفع | req USDT در هر دو بازار؛ stale/no_rate رد buy، sell آزاد |
| F4 (paper بدون ESM) | 4 | ✅ رفع | چرخهٔ کامل ENTRY→PENDING→OPEN→EXIT→CLOSED در paper |
| F5 (dual-guard) | 5 | ✅ رفع | cancel-fail→هر دو id+آلارم+قفل buy؛ resolve→پاک |
| F6 (pid مبهم→hold بی‌نهایت) | 6 | ✅ رفع(فاز۱)+رگرسیون | ambiguous/none/unverified→RECOVERY |
| F7 (startup recovery اجرا نشده) | 7 | ✅ رفع | یتیم Filled→استقرار؛ نامعلوم→RECOVERY |
| R4 (قفل مشترک) | 8 | ✅ رفع | رقابت thread→۱ عبور؛ کرش→آزاد |
| R2 (remnant تا TTL) | 8 | ✅ رفع | partial active→لغو فوری+فلگ |

## بازبینی مستقل diff (تحویل)
- فقط ۴ فایل کد نسبت به v9.3 پرستین: `auto_trader.py`, `execution_sm.py`, `services/execution_service.py`, `services/risk_engine.py` + `test_v93_regression.py` (سناریوی E فاز۱).
- توابع استراتژی byte-identical: `compute_order/_signal_of/_perm_ok/_pnl_of/_position_value/budget_usdt/_equity`.
- ۸ suite جدید (۲۰۴ چک) + مستندات.
- فایل data بازنویسی‌شدهٔ اتفاقی از پرستین بازیابی شد؛ state/ledger پاک.

## وضعیت: PASS برای فازهای ۳-۸ (F3, F4, F5, F6, F7, R4, R2)
بدون ادعای Live-Ready. باقی‌ماندهٔ صادقانه در CHANGELOG (R1/R3/R5/re-mark) — قبل از هر live باید تعیین تکلیف شوند.
