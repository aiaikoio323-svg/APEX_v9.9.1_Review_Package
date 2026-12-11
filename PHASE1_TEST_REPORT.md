# PHASE1_TEST_REPORT — APEX v9.4 Phase 1 (F1 + F6)

تاریخ: ۲۰۲۶-۱۱-۲۰ | محیط: Linux sandbox، Python 3 | همهٔ تست‌ها **آفلاین** با mock قطعی (deterministic) و fault-injection. **هیچ سفارش واقعی به صرافی ارسال نشد؛ هیچ کلید واقعی استفاده نشد.**

## دستور اجرای دقیق

```
cd APEX_v9_4_PHASE1
python3 test_v94_phase1_regression.py      # فاز ۱ (F1+F6) — ۶۰ چک
python3 test_v93_regression.py             # رگرسیون v9.3 — ۴۰
python3 test_v92_regression.py             # رگرسیون v9.2 — ۳۷
python3 test_v9_engine_gates.py            # دروازه‌های v9 — ۲۳
python3 test_services.py                   # سرویس‌ها — ۳۲
python3 test_runner_events.py              # رویدادها — ۱۳
python3 test_v9_integration.py             # یکپارچگی — ۲۷
python3 test_data_hub_offline.py           # آفلاین — ۱۶
python3 test_daily_reporter_offline.py     # آفلاین — ۸
python3 test_advisor_card.py               # آفلاین — ۱۵
```

## نتایج دقیق (اجرای نهایی)

| Suite | exit | چک موفق | ناموفق |
|---|---|---|---|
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
| **جمع** | — | **271** | **0** |

## سناریوهای F1 (۸/۸)

| # | سناریو | تأیید |
|---|---|---|
| 1 | پذیرفته ولی pending — رکورد ماند؛ esm=EXIT_PENDING؛ History نه؛ قصد (qty/client_id) ثبت؛ آلارم submitted | ✔۵ |
| 2 | رد — رکورد ماند (PROTECTION_FAILED/EXIT_REJECTED)؛ آلارم rejected؛ چرخهٔ بعد بازتلاور ارسال؛ خودکار+دستی بلوکه | ✔۷ |
| 3 | تایم‌اوت/unknown — esm=EXIT_UNKNOWN؛ **صفر سفارش دوم**؛ آلارم unknown؛ بعد از تعیین وضعیت → بسته تأییدشده | ✔۶ |
| 4 | پرشدگی جزئی — filled=نصف ثبت؛ خروج با نصف؛ باقی سفارش لغو؛ خروج نیمه‌پر → باقی‌مانده در دفتر با amount>0؛ آلارم partial؛ بدون History | ✔۷ |
| 5 | پرشدگی کامل سفارش ≠ بسته — قبل از تأیید باز+EXIT_PENDING؛ فقط با تأیید → بسته+History | ✔۲ |
| 6 | تأیید صرافی → فقط حالا نهایی‌سازی — History با guard_fail_safe؛ PnL از قیمت واقعی خروج؛ قفل recovery پاک | ✔۳ |
| 7 | کرش بعد از ارسال — restart همان state؛ EXIT_PENDING بازیابی؛ **صفر سفارش تکراری**؛ تأیید بعد restart → بسته | ✔۳ |
| 8 | لغو گارد شکست خورد پس از تأیید بسته‌شدن — بسته با History؛ ژورنال cancel_error؛ شناسهٔ گاردِ حل‌نشده در History (پیگیری دستی) | ✔۳ |

## سناریوهای F6 (۱۰/۱۰)

| # | سناریو | تأیید |
|---|---|---|
| 1 | ورود margin بدون pid → RECOVERY_REQUIRED (نه OPEN)؛ گارد «وابسته به هیچ» نه؛ state lock؛ آلارم | ✔۴ |
| 2 | positions_list خالی → none → RECOVERY + action مرئی recovery-required | ✔۲ |
| 3 | یک تطبیق تک → pid ثبت (≠ api_id)؛ POSITION_OPEN؛ گارد با filled | ✔۳ |
| 4 | دو موقعیت هم‌مقدار → pid=None؛ RECOVERY؛ **صفر position_close**؛ گارد نه | ✔۴ |
| 5 | pid ثبت‌شده → تأیید مستقیم position_status؛ لیکویید → خروج با همان pid → بسته تأییدشده | ✔۲ |
| 6 | restart با حل‌نشده → قفل ماندگار؛ ورود بلوکه | ✔۳ |
| 7 | چرخه‌های تکراری → آلارم فقط ۱بار (idempotent)؛ رکورد ۱بار در recovery | ✔۲ |
| 8 | ۴ چرخه → همه recovery-required (هیچ hold خاموش) | ✔۱ |
| 9 | قفل ورود: خودکار skip + دستی «قفل بازیابی فعال» | ✔۲ |
| 10 | خروج فقط با pid واقعی؛ موقعیت دیگرِ هم‌نماد دست‌نخورده | ✔۲ |

## تست‌های fail-first (بازتولید پیش از پچ)

اسکریپت `/home/z/my-project/scripts/p1_fail_first.py` پیش از پچ اجرا شد و هر ۴ ایراد را قطعی کرد (F1-B بسته‌سازی بدون تأیید؛ F1 استثنا → پوزیشن بدون گارد بی‌آلارم؛ F6-A HOLD بی‌نهایت؛ F6-B انتخاب اولین کاندید). پس از پچ همان پروب‌ها رفتار امن نشان دادند.

## تست‌های ناموفق / skip

- `test_private_key_claim.py`: exit=2 — **روی v9.3 پرستین هم exit=2** (تست آنلاین نیازمند کلید واقعی API؛ خارج از scope این فاز). پیش/پس از پچ یکسان؛ regression نیست.
- تست‌های آنلاین (GUI/ALE/bale) در این محیط اجرا نشدند (نیازمند دسکتاپ/توکن) — همان وضعیت v9.3.

## عدم تغییر استراتژی (بازبینی مستقل diff)

- فقط ۴ فایل: `execution_sm.py`, `auto_trader.py`, `services/risk_engine.py` (+۱۰ خط گیت), `test_v93_regression.py` (سناریوی E مطابق رفتار جدید امن‌تر).
- توابع استراتژی/سایزینگ/PnL/تریل byte-identical: `compute_order`, `_signal_of`, `_perm_ok`, `_pnl_of`, `_trail_guard`, `build_card`.
- `apex_core_v4.py` (اندیکاتورها/سیگنال)، `wizard.py`، `apex_terminal_v7.py` (GUI)، `bale_bot.py`، `services/execution_service.py`، `persistence/store.py`: **بدون تغییر**.

## وضعیت: **PASS** (برای فاز ۱ — F1/F6)

هیچ ادعایی دربارهٔ Live-Readiness کل سیستم نمی‌شود؛ فازهای بعدی (F2 اکسپوژر/IRT، F5 تریل دوتایی، F7 بازیابی startup، F4 paper-ESM و…) طبق برنامهٔ مصوب باقی‌مانده‌اند.

## ریسک‌های باقی‌ماندهٔ مرتبط با این فاز

1. `resolve_recovery()` API دستی/رابط GUI برای بازیابی صریح هنوز فراخوانی‌گر ندارد (فاز بازیابی کامل F7 — برنامهٔ مصوب). تا آن زمان رکورد قفل‌شده فقط با بسته‌شدن تأییدشده آزاد می‌شود؛ عملگر باید state را دستی ویرایش کند (در RECOVERY_GUIDE مستقل شرح داده خواهد شد).
2. `EXIT_UNKNOWN` نامحدود می‌مانَد اگر صرافی دائماً خطا دهد — آلارم هر چرخه نیست (فقط گذار اول + ژورنال). فاز آلارم-تانشدگی F7/17.
3. پرشدگی جزئی خروجِ residual: گارد باقی‌مانده هنوز دوباره نصب نمی‌شود (فاز ۷ پرامپت — تریل/گارد)؛ رکورد می‌مانَد و مدیریت ادامه دارد ولی حفاظ residual کامل نیست.
4. آلارم `on_critical` callback در runner/GUI سیم‌کشی نشده (سیم‌کشی فاز آلارم — با `notify_all` موجود انجام می‌شود؛ این فاز فقط ژورنال + hook می‌گذارد).
