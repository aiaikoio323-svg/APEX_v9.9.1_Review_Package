# PHASE2_TEST_REPORT — APEX v9.4 Phase 2 (F2)

تاریخ: ۲۰۲۶-۱۱-۲۰ | همهٔ تست‌ها **آفلاین** با mock قطعی + fault-injection (نرخ USDT/IRT قابل‌قطع). **هیچ سفارش واقعی، هیچ کلید واقعی.**

## دستور اجرای دقیق

```
cd APEX_v9_4_PHASE1
python3 test_v94_phase2_regression.py     # فاز ۲ — ۲۰ چک
python3 test_v94_phase1_regression.py     # فاز ۱ — ۶۰
python3 test_v93_regression.py            # ۴۰
python3 test_v92_regression.py            # ۳۷
python3 test_v9_engine_gates.py           # ۲۳
python3 test_services.py                  # ۳۲
python3 test_runner_events.py             # ۱۳
python3 test_v9_integration.py             # ۲۷
python3 test_data_hub_offline.py          # ۱۶
python3 test_daily_reporter_offline.py     # ۸
python3 test_advisor_card.py              # ۱۵
```

## نتایج (اجرای نهایی)

| Suite | exit | ✔ | ✖ |
|---|---|---|---|
| **test_v94_phase2_regression (جدید)** | **0** | **20** | **0** |
| test_v94_phase1_regression | 0 | 60 | 0 |
| test_v93_regression | 0 | 40 | 0 |
| test_v92_regression | 0 | 37 | 0 |
| test_v9_engine_gates | 0 | 23 | 0 |
| test_services | 0 | 32 | 0 |
| test_runner_events | 0 | 13 | 0 |
| test_v9_integration | 0 | 27 | 0 |
| test_data_hub_offline | 0 | 16 | 0 |
| test_daily_reporter_offline | 0 | 8 | 0 |
| test_advisor_card | 0 | 15 | 0 |
| **جمع (فاز ۱+۲ + رگرسیون)** | — | **291** | **0** |

`test_private_key_claim.py`: exit=2 — روی v9.3 پرستین هم exit=2 (تست آنلاینِ کلید واقعی)؛ regression نیست.

## سناریوهای فاز ۲ (۱۴ گروه / ۲۰ چک)

| # | سناریو | نتیجه |
|---|---|---|
| 1 | snapshot خالی=۰؛ تک‌پوزیشن USDT=۱۰۰۰ | ✔ |
| 2 | IRT نرخ‌دار → ۱۰۰۰ معادل؛ **نرخ غایب → incomplete=True (نه صفر ساده)** | ✔ |
| 3 | مخلوط USDT+IRT → کل ۲۵۰۰؛ تفکیک بازار ۱۵۰۰/۱۰۰۰ | ✔ |
| 4 | **سناریوی ممیزی**: ۳ پوزیشن=سقف → ورود ۴ دستی رد `max_exposure`؛ صفر سفارش | ✔ |
| 5 | همان در مسیر خودکار `risk:max_exposure` | ✔ |
| 6 | زیر سقف → مجاز (گیت بیش‌حد نمی‌بندد) | ✔ |
| 7 | تمرکز بازار مسیر دستی فعال (۲۹۰۰→۳۹۰۰>۶۰٪) رد `concentration` | ✔ |
| 8 | سفارش IRT بدون نرخ → رد `no_usdtirt` | ✔ |
| 9 | اکسپوژر ناقص (پوزیشن ریالی، نرخ غایب) + خرید → رد `exposure_incomplete` | ✔ |
| 10 | فروش با incomplete مسدود **نمی‌شود** (کاهش ریسک آزاد) | ✔ |
| 11 | paper در سقف شمرده شد → رد | ✔ |
| 12 | رکورد RECOVERY در اکسپوژر شمرده (محافظه‌کار) + قفل فاز ۱ | ✔ |
| 13 | رکورد بدون value → fallback price×amount | ✔ |
| 14 | بستن پوزیشن → آزاد شدن سقف (رفتار live) | ✔ |

## بازتولید پیش از پچ (fail-first)

`scripts/p2_fail_first.py`: F2-A ورود چهارم **ok=True** (باید رد)؛ F2-B اکسپوژر صفر با مخلوط IRT. بعد از پچ هر دو correct.

## بازبینی مستقل diff

- فقط ۲ فایل کد این فاز: `services/execution_service.py` (+۲ تابع، rewiring)، `services/risk_engine.py` (+۱ گیت).
- `auto_trader.py` بدون تغییر جدید؛ توابع استراتژی/سایزینگ/PnL byte-identical.
- `data/EW_INDEX_1d.csv` (بازنویسی‌شدهٔ اتفاقی توسط sync تست‌ها) → از پرستین بازیابی شد؛ diff نهایی نسبت به v9.3 = فقط: `auto_trader.py`, `execution_sm.py`, `execution_service.py`, `risk_engine.py`, `test_v93_regression.py` (سناریوی E) + فایل‌های جدید تست/مستندات.

## وضعیت: **PASS** (برای فاز ۲ — F2)

بدون ادعای Live-Ready. فاز بعدی طبق برنامهٔ مصوب: **F3 — تبدیل IRT→USDT و گیت نرخ** (لایهٔ نرمال‌سازی ارز در risk، کامل‌تر از seed همین فاز) یا طبق اولویت‌بندی شما: F8 سپس قفل مشترک ورود.
