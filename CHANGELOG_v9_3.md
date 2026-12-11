# APEX v9.3 — تغییرنامهٔ Execution State Machine

تاریخ: ۲۰۲۶-۱۸-۱۱ — پاسخ به ممیزی مستقل v9.2 (۴ ایراد P0 + ۲ تکمیلی + پیشنهاد معماری ESM).

## معماری جدید: `execution_sm.py` (پیشنهاد ممیز — عیناً پیاده شد)

لایهٔ مستقل **Execution State Machine** به‌عنوان مرجع قطعی وضعیت هر معامله:

```
SIGNAL_CREATED → ENTRY_SUBMITTED → ENTRY_PENDING → POSITION_OPEN
                     │                                   │
                     └─ Canceled ──→ CLOSED    EXIT_SUBMITTED → EXIT_PENDING
                                                        │
                                              POSITION_CLOSED → (ledger)
```

- هر رکورد دفتر فیلد `esm` دارد؛ همهٔ توابع موتور از ESM می‌پرسند.
- گذار نامعتبر → `TransitionError` (تست H با ۳۹-تایی: رد شد و رد رفت).
- همهٔ رخدادها در ژورنال (`esm_transition`, `esm_position_open`, …).
- مهاجرت legacy: رکوردهای v9.2 (بدون esm) در اولین اسکن به چرخهٔ ESM
  می‌آیند (`_migrate_legacy`): با api_id → ENTRY_SUBMITTED (پرشدگی از
  صرافی پرسیده می‌شود)، دستی/بدون api_id → مستقیم POSITION_OPEN.

## P0 — اجرا

### P0-الف) تفکیک Order ID و Position ID
ورود margin: `api_id` (سفارش) ثبت می‌شود؛ پس از پرشدنِ تأییدشده،
`_establish_position` شناسهٔ واقعی **موقعیت** را از `positions_list` (هم‌نماد،
مقدارِ نزدیک) استخراج و در `position_id` جدا از `api_id` ذخیره می‌کند.
خروج فقط با `position_id` بسته می‌شود — هرگز api_id سفارش.
**تست §A:** ورود با api=900 → position_id=1300 → خروج با 1300 (نه 900).

### P0-ب) شناسهٔ پوزیشن پس از پرشدن ورود
همان P0-الف — استخراج فقط پس از Filled/قفل partial؛ قبل از آن position_id
وجود ندارد چون موقعیت هنوز ساخته نشده.

### P0-ج) Pending به‌عنوان پوزیشن مدیریت نمی‌شود
`manage_positions` فقط رکوردهای `POSITION_OPEN` را مدیریت می‌کند؛
ENTRY_* فقط «awaiting-entry» برمی‌گردانَد (تست §C: صفر سفارش مدیریت).
`order_amount` (سفارش‌شده) جدا از `filled` (پرشده) ثبت می‌شود.

### P0-د) Stop Guard هماهنگ با Partial Fill
گارد **فقط پس از پرشدنِ تأییدشده** ثبت می‌شود — با مقدار `filled` واقعی
(باگ v9.2: گاردِ مقدار کامل روی سفارش اجرا‌نشده).
Partial + TTL (`pending_ttl_min`): باقی سفارش لغو → «قفل» پرشدگی → گارد
فقط همان مقدار.
**تست §B:** سفارش 0.015 → پرشدگی 0.003 → گارد 0.003 → باقی لغو → خروج فقط 0.003.

### P0-هـ) تأیید اجرای واقعی خروج
خروج دو مرحله‌ای: ارسال → `EXIT_PENDING` → `_confirm_exit` با پرسش
`position_status` (margin: status≠active) یا `order_status` (spot:
Filled+پرشدگی کامل). دفتر/History/PnL **فقط پس از تأیید** بسته می‌شوند.
تأیید نشد → EXIT_PENDING می‌مانَد و اسکن بعدی دوباره می‌پرسد.
**تست §D:** خروج ناتمام → دفتر باز، History خالی، گارد دست‌نخورده.

### P0-و) لغو استاپ فقط پس از تأیید
`_cancel_order_safe(guard)` حالا داخل `_confirm_exit` (پس از تأیید بسته‌شدن)
است — نه بلافاصله پس از ارسال خروج (باگ v9.2).

### P0-ز) Fail-safe شکست ثبت گارد
`_establish_position`: گارد لازم + ثبت شکست → `_emergency_exit` —
پوزیشن فوراً با market بسته می‌شود (ESM تا POSITION_CLOSED طی می‌شود؛
History با `exit_reason="guard_fail_safe"`). پوزیشنِ بدون حفاظ روی صرافی
باز نمی‌مانَد.
**تست §E:** شکست گارد → بسته فوری + History + سفارش market.

## P1

### P1-الف) PnL بازار IRT → USDT
`_pnl_of` نتیجه در واحد پوزیشن + `pnl_ccy` (rls/usdt) برمی‌گردانَد؛
History ذخیره می‌کند؛ `_realized_paper_pnl` ریال را با نرخ لحظه‌ای به
USDT تبدیل می‌کند — نه جمع مستقیم رلس با دلار (باگ v9.2).
**تست §G:** زیان ریالی −۱,۰۳۰,۶۴۴ → USDT −۱۰.۳۱.

### P1-ب) استاپ تریل روی صرافی (cancel+replace)
`_trail_guard`: در هر hold، اگر استاپ تریل تازه بهتر از گاردِ صرافی باشد
(LONG بالاتر / SHORT پایین‌تر) → گارد جدید با مقدار پرشده ثبت → قدیمی
لغو → `guard_stop_px` به‌روزر (باگ v9.2: گارد اولیه تا ابد).
**تست §F:** استاپ 121,013 → 139,165 → گارد جدید + لغو قدیمی.

### P1-ج) تست جداگانه ورود/خروج Margin
§A/§B/§D کامل با mock چرخهٔ عمر واقعی (order_states/pos_states) که
position_id مستقل (گروه 901) از api_id سفارش (گروه 501) می‌سازد.

## فیلدهای جدید cfg
- `pending_ttl_min` (پیش‌فرض ۱۲۰) — عمر سفارش ناتمام قبل از قفل partial.

## نتایج نهایی (۱۴۲۶-۱۱-۱۸، همه امروز)

| سوئیت | نتیجه |
|---|---|
| test_v93_regression.py (جدید — ESM) | ۳۹/۳۹ ✔ |
| test_v92_regression.py (به‌روزشده به معنای v9.3) | ۳۷/۳۷ ✔ |
| test_v9_integration.py | ۲۷/۲۷ ✔ |
| test_v9_engine_gates.py | ۲۳/۲۳ ✔ |
| test_v7_integration.py (زنده) | ۲۱/۲۱ ✔ |
| test_data_hub.py / _offline | ۱۴/۱۴، ۱۶/۱۶ ✔ |
| test_daily_reporter.py / _offline | ۳۲/۳۲، ۸/۸ ✔ |
| test_bale_bot.py | ۵۲/۵۲ ✔ |
| test_advisor_card.py / test_wizard.py | ۱۵/۱۵، ۲۵/۲۵ ✔ |
| test_gui_v7.py (Xvfb) | GUI_TEST_OK |

مجموع: ۲۸۳ تست سبز / صفر ناموفق.

## نقاط کور باقی‌مانده (صادقانه)
- ESM/guard/position_close با پول واقعی هنوز اجرا نشده (mock با ساختار
  رسمی مستندات). اولین ورود live با حداقل مقدار پیشنهاد می‌شود.
- `_find_position_id` جستجوی مقدار-نزدیک است؛ چون ورود تکراری ممنوع
  است عملاً تک‌موقعیت، ولی با موقعیت‌های هم‌زمانِ دستی کاربر ابهام ممکن است.
- TTL قفل partial مقدار پیش‌فرض دارد؛ تنظیم زندهٔ GUI هنوز ندارد.
