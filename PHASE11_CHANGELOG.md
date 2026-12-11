# PHASE11_CHANGELOG — APEX v9.4 (فاز ۱۱: R7 — خروج جزئی spot)

تاریخ: ۲۰۲۶-۱۱-۲۱ | مبنا: فاز ۱۰.

## زمینه

بازبینی «همهٔ قیدهای باز» در مستندات فازهای ۱-۱۰ سه مورد عملی
(بدون نیاز به اتصال زنده) داشت؛ همه در مسیر **خروج جزئی spot**
بودند — margin در فاز ۹ (R5) کامل شده بود ولی spot نه. گزارش
فاز ۱ صریحاً نوشته بود: «residual دوباره نصب نمی‌شود؛ حفاظ کامل
نیست».

## گپ‌های سه‌گانه (R7)

1. **false-closure با id کهنه:** بعد از خروج جزئی، `exit_api_id`
   همچنان به سفارش قدیمی اشاره می‌کرد؛ چرخهٔ بعد پرشدگی همان
   سفارش قدیمی (مثلاً ۹۰٪ کل) را با want کاهش‌یافته (۱۰٪)
   مقایسه می‌کرد → ۹۰٪ ≥ ۹۹.۹٪×۱۰٪ → رکورد **کامل بسته ثبت می‌شد
   در حالی که residual باز است** + گارد لغو می‌شد.
2. **residual هرگز بازارسال نمی‌شد:** مسیر spot فقط مقدار را کم
   می‌کرد و برمی‌گردت؛ هیچ سفارشی برای باقی‌مانده ثبت نمی‌شد.
3. **گارد stale:** بعد از فروش جزئی holdings=باقی‌مانده ولی گارد
   صرافی به‌اندازهٔ مقدار اولیه می‌ماند.

بعلاوه در همین مسیر یک **باگ رانده‌شده از فاز ۱۰** (سیم‌کزی
آداپتور) کشف و رفع شد: در شاخهٔ spot وقتی سفارش خروج OPEN با
filled=0 بود، مسیر بعد از شرط partial هیچ `return` نداشت →
اجرا به «تأیید و بستن» می‌رسید → بسته‌شدن کاذب با سفارش
ناتمام (تست D سویییت v9.3 آن را شکار کرد؛ suite v9.4 فاز ۱۰
آن سناریو را نداشت — درس: coverage سناریو OPEN/0 اضافه شد).

## تغییرات

- `_confirm_exit` (spot): partial → **id قدیمی پاک** (مرجع نیست)
  + `exit_qty_requested=باقی‌مانده` + `return` صریح برای
  OPEN/ناقص (رفع باگ missing-return).
- `_rearm_guard_after_partial` (جدید): بازتنظیم امن گارد residual —
  الگوی F5: اول گارد جدید به اندازهٔ remain، بعد لغو قدیم؛ شکست
  لغو → dual_guard_ids + قفل ورود؛ شکست ثبت گارد → گارد قدیم
  (اندازهٔ کامل) فعال می‌ماند (بیش‌فروش در حد ضرر، محافظه‌کارانه)
  + آلارم.
- `manage_positions`: EXIT_PENDING بدون exit_api_id با پرچم
  partial → **بازارسال residual همان چرخه** (گذار ESM:
  EXIT_PENDING→EXIT_SUBMITTED اضافه شد — سفارش residual، نه
  emergency)؛ سقف `exit_residual_max_cycles` (پیش‌فرض ۵) →
  `recovery_lock` (نه حلقهٔ بی‌پایان).
- `_retry_exit`: بازارسال residual با `exit_submitted(partial=True)`
  (نه emergency) + شمارندهٔ تلاش؛ دو نقطهٔ پارس خام باقی‌مانده
  هم به آداپتور فاز ۱۰ وصل شد (parse_position_id /
  parse_order_id) — اکنون **صفر نقطهٔ پارس خام** در auto_trader.

## فایل‌های تغییریافته/جدید
- `auto_trader.py` — مسیر partial spot + rearm + residual retry
- `execution_sm.py` — گذار EXIT_PENDING→EXIT_SUBMITTED
- جدید: `test_v94_phase11_regression.py` (۲۰ چک)،
  `soak_v94_phase11_long.py` (۱۰ seed × ۱۰۰۰ چرخه)
- `fuzz_v94_phase10_soak.py` — invariant ششم: «history ⊃
  exit_partial=True ممنوع» (false-closure detector)
- عدم‌تغییر: استراتژی/sizing/PnL/margin

## رگرسیون
**۲۰ suite / ۴۷۶ چک / ۰ ناموفق** + fuzz ۳۰×۲۰۰ (با iv6) ۰ نقض
+ soak طولانی ۱۰×۱۰۰۰ ۰ نقض.

## باقی‌ماندهٔ صادقانه
- راستی‌آزمایی زندهٔ endpointها (verify_live با کلید) — همچنان
  نیازمند اتصال؛ آفلاین قابل اجرا نیست.
- partial-exit margin با pid: مسیر R5 فاز ۹ پوشش داده؛
  ترکیب «partial مکرر margin + residual_rearm گارد» همان منطق
  را به‌کار می‌برد (گارد margin re-arm در _rearm فراخوانی
  نمی‌شود چون خروج margin با position_close است و گارد مستقل
  ندارد — رفتار موجود سالم است).
- **بدون ادعای Live-Ready.**
