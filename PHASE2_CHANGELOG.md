# PHASE2_CHANGELOG — APEX v9.4 Phase 2 (F2: اکسپوژر واقعی + گیت ریسک مسیر دستی)

تاریخ: ۲۰۲۶-۱۱-۲۰ | مبنا: کپی فاز ۱ (`APEX_v9_4_PHASE1`).
ZIP اصلی v9.3 دست‌نخورده. تغییرات این فاز فقط ۲ فایل کد:

| فایل | تغییر |
|---|---|
| `services/execution_service.py` | +`exposure_snapshot` / `_exposure_req_fields`؛ سیم‌کشی هر دو مسیر |
| `services/risk_engine.py` | +۱ گیت `exposure_incomplete` (~۱۲ خط) |

فایل جدید: `test_v94_phase2_regression.py` (۲۰ چک).
`auto_trader.py` در این فاز دست‌نخورد (تغییراتش مال فاز ۱ است)؛ توابع استراتژی همچنان byte-identical با v9.3.

---

## ایراد بازتولیدشده (fail-first، پیش از پچ)

- **F2-A (مسیر دستی):** ۵۰۰۰ USDT پورتفو، سقف ۶۰٪ = ۳۰۰۰؛ سه پوزیشن ۱۰۰۰ دلاری (دقیقاً روی سقف) → ورود چهارم دستی **ok=True** (باید `max_exposure` رد می‌شد). `state["exposure_usdt"]` = None — هرگز نوشته نمی‌شود.
- **F2-B (مسیر خودکار):** مخلوط ۲ پوزیشن USDT + ۱ پوزیشن IRT (معادل ۳۰۰۰) → `submit_auto` اکسپوژر صفر می‌فرستد؛ سقف با بازار ریالی نقض می‌شود.

## اصلاح

### ۱) `exposure_snapshot(engine, market=None)` — تولیدکنندهٔ مشترک
- منبع = خود رکوردهای `state["open"]` با ارزش لحظه‌ای (نه فیلد ایستا).
- USDT → value مستقیم؛ IRT → `value/usdtirt` با نرخ لحظه‌ای (`_usdtirt`).
- رکورد بدون `value` → fallback `price×amount`.
- **نرخ غایب → `incomplete=True`** (پوزیشن ریالی نادیده گرفته نمی‌شود؛ صفر حساب‌شدن = سقف غیرواقعی).
- paper (dry_run) و رکورد RECOVERY هم شمرده می‌شوند (محافظه‌کارانه).
- `market` داده شود → فقط همان بازار (برای گیت تمرکز).

### ۲) `_exposure_req_fields(engine, nb, val, manual)` — سیم‌کزی هر دو مسیر
- `submit_auto` و `submit_manual` هر دو حالا فیلدهای `exposure_usdt`/`market_exposure_usdt` را از snapshot تازه می‌گیرند — گیت‌های `max_exposure`/`concentration` در مسیر دستی **دیگر خاموش نیست**.
- سفارش در بازار ریالی + نرخ غایب → رد قطعی `no_usdtirt` (fail-closed؛ هم‌راستا با F3 فاز بعد — لایهٔ تبدیل همین‌جا گذاشته شد چون `_exposure_req_fields` نرخ را به req هم می‌دهد).

### ۳) گیت جدید در `risk_engine::evaluate`
- `exposure_incomplete` + جهت افزایش‌دهنده (buy/long) → رد قطعی `exposure_incomplete` («اکسپوژر کل قابل محاسبه نیست»).
- فقط جهت افزایش‌دهنده؛ **فروش/کاهش مسدود نمی‌شود** (خروج همیشه آزاد — قاعدهٔ ممیزی).

## عدم‌تغییر تأییدشده
- `auto_trader.py`: بدون تغییر جدید (diff نسبت به v9.3 همان فاز ۱).
- `compute_order`/`_signal_of`/`_perm_ok`/`_pnl_of`: byte-identical.
- `data/EW_INDEX_1d.csv`: در بازبینی مستقل متوجه بازنویسی توسط خودِ تست‌های sync شدم؛ از نسخهٔ پرستین بازیابی شد تا diff تحویلی فقط ۴ فایل کد باشد.

## ریسک‌های باقی‌ماندهٔ مرتبط
۱. `place_manual` (مسیر dry-run مستقیم auto_trader) هنوز از سرویس رد می‌شود — گیت اکسپوژر paper-دستی فقط برای live-active مسیر سرویس است؛ adapter paper فاز F4 این را یکسان می‌کند. ۲. اکسپوژر از «ارزش دفتر» است نه قیمت لحظه‌ای re-mark کامل (value رکورد)؛ re-mark لحظه‌ای در F4/F5 با data قیمت زنده اعمال می‌شود. ۳. `_exposure_req_fields` برای بازار IRT نرخ را از همان snapshot می‌گیرد — کش نرخ جدا ندارد (هر ارزیابی ۲ فراخوانی market_stats؛ قابل قبول آفلاین/تست، در live بهینه‌سازی کش فاز بعد).
