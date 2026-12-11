# PHASE9_CHANGELOG — APEX v9.4 (فاز ۹: R1/R3/R5 + re-mark + F8)

تاریخ: ۲۰۲۶-۱۱-۲۰ | مبنا: نسخهٔ فاز ۸. تمام باقی‌مانده‌های «صادقانه»ٔ ممیزی که به‌عنوان candidate معرفی شده بودند، این‌جا تعیین تکلیف شدند.

## روش (همان چرخه)
بازتولید قطعی با پروب fail-first → پچ (بدون تغییر استراتژی/sizing) → suite جدید `test_v94_phase9_regression.py` → بازاجرای کل ۱۸ suite → بازبینی مستقل diff.

## اصلاحات

### R1 [P1] — حذف fallback «pid = exit_api_id» در تأیید خروج margin
- **بازتولید:** رکورد margin با position_id=555 و exit_api_id=556 → `position_status(556)` روی **موجودیت غلط** (id سفارش/پاسخ، نه موقعیت) صدا می‌شد؛ نتیجهٔ status آن رکورد را EXIT_PENDING ابدی نگه می‌داشت.
- **پچ:** در `_confirm_exit` شاخهٔ margin فقط `position_id` قطعی؛ غایب → همان `_find_position_id` سخت‌گیرانه (تطبیق یک‌به‌یک) → اگر باز هم نبود: `_recovery_lock("exit_confirm_no_pid")` — نه حدس با شناسهٔ نامربوط، نه بسته‌سازی خوش‌بینانه. ممیزی می‌گفت «به adaptor ایزوله سپرده شود» — با حذف fallback، خطر wrong-entity ریشه‌کن شد؛ رفتار endpoint واقعی همچنان نیازمند راستی‌آزمایی زنده است (ثبت در TEST_REPORT).

### R3 [P2] — وضعیت Unknown سفارش ورود: دیگر ابدی نیست
- **بازتولید:** سه حالت (خطای API / status=Unknown صریح / payload خالی) → رکورد در ENTRY_SUBMITTED **تا ابد**، بدون آلارم.
- **پچ:** شمارندهٔ `entry_stale` در رکورد + آستانهٔ `entry_unknown_max_cycles` (پیش‌فرض ۳) → `_recovery_lock("entry_unknown")` + آلارم `entry_unknown` + قفل ورود؛ هر پاسخ قطعی (Filled/Canceled/…) شمارنده را صفر می‌کند. مسیرهای bump: `api_error` / `unknown` / `blank` / `empty_payload` / `bad_payload`.

### R5 [P2] — partial-exit residual در margin
- **بازتولید:** `position_close` هر بار نصف می‌بندد → residual → EXIT_PENDING بی‌پایان (ممNãoclosure).
- **پچ:** در `_confirm_exit` شاخهٔ active با `openAmount`: residual با `position_close(pid, rem)` **idempotent** دوباره بسته می‌شود (یک‌بار/چرخه، شمارندهٔ `exit_partial_tries`)؛ اگر همگرایی به dust رسید (بیش از `exit_partial_max_cycles` تلاش و residual < ۱٪ مقدار) → `RECOVERY_REQUIRED` + آلارم — نه حلقهٔ بی‌پایان، نه ادعای بسته‌شدن. بسته‌شدن کامل (status != active) → همان POSITION_CLOSED + History.

### re-mark [P1-اصلاح ممیزی §25] — اکسپوژر با قیمت لحظه‌ای
- **بازتولید:** پوزیشن با value=1000 (قیمت ورود) و قیمت لحظه‌ای 150k → snapshot=1000 — سقف‌ها با رشد قیمت عبور بی‌ربط می‌شدند.
- **پچ:** `exposure_snapshot` جدید: مقدار = **filled** (پرشدگی واقعی، نه amount سفارش‌شده)؛ قیمت = **mark لحظه‌ای** از جفت `base-dst` خود رکورد (dst رکورد ملاک است نه market_pref — باگ دوبل-نرمال IRT/USDT که در بازتولید پیدا شد)؛ mark غایب → fallback value + `incomplete=True` (گیت `exposure_incomplete` فقط buy — sell آزاد). IRT: mark ریالی/usdtirt.
- **اثر جانبی مثبت:** گیت `exposure_incomplete` حالا واقعاً fail-closed است (قبلاً هرگز incomplete نمی‌شد).

### F8 [P1] — قیمت None → سفارش limit بی‌قیمت
- **راستی‌آزمایی:** در v9.4 (پس از فازهای قبلی) ریسک `bad_price` مسیر live را رد می‌کند (پروب: stats fail → رد، بدون سفارش). تست قفل‌شده در suite فاز ۹.

## فایل‌های تغییریافته
- `auto_trader.py` — `_confirm_exit` (R1/R5)، `_reconcile_orders`+`_entry_stale_bump` (R3)
- `services/execution_service.py` — `exposure_snapshot` (re-mark)
- `test_v94_phase2_regression.py`, `test_v94_phase3_regression.py` — به‌روزرسانی mock (btc-rls) و انتظارات عددی re-mark (value↔amount سازگار؛ اعداد ایزوله per-engine)
- جدید: `test_v94_phase9_regression.py` (۲۴ چک)

## عدم‌تغییر
استراتژی/sizing/PnL/بودجه byte-identical با v9.3 (بازبینی diff فاز ۸ همچنان معتبر؛ فاز ۹ فقط مسیرهای اجرا/تأیید/ریسک-اکسپوژر را تغییر داد).

## جمع‌بندی رگرسیون (۱۸ suite)
**۴۲۱ چک سبز / ۰ ناموفق** — شامل فاز ۹ جدید (۲۴) و فازهای ۱-۸ (۳۰۴) + ۹۳ چک قدیمی (v9.3/9.2/gates/services/integration/...).

## باقی‌ماندهٔ صادقانه
- **R1-زنده:** رفتار واقعی endpoint `positions/{id}` و پاسخ `position_close` در صرافی واقعی نیازمند راستی‌آزمایی زنده است (mock قطعی بود). پچ ما «بدون فرض مستندنشده» است: فقط position_id معتبر.
- **stale_rate:** فقط برای نرخ کش‌شده معنا دارد (per-call fetch همیشه تازه).
- **هیچ ادعای Live-Ready.** قبل از live: راستی‌آزمایی endpointهای واقعی + soak-test طولانی پیشنهاد می‌شود.
