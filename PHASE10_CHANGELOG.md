# PHASE10_CHANGELOG — APEX v9.4 (فاز ۱۰: soak/fuzz + آداپتور endpoint)

تاریخ: ۲۰۲۶-۱۱-۲۰ | مبنا: فاز ۹.

## بخش ۱ — soak/fuzz چند-Seed (`fuzz_v94_phase10_soak.py`)

**روش:** ۳۰ seed × ۲۰۰ چرخهٔ `scan_once + manage_positions` با
fault-injection احتمالاتی روی لبهٔ صرافی (خطا / Unknown / payload
خالی / رد / پرشدگی جزئی ۰..۱۰۰٪ ورود و ۵۰..۱۰۰٪ خروج / لغو شکست‌خورده
گارد) + رندوم-واک ملایم قیمت. ورود فقط از `submit_manual` (مسیر
سرویس واقعی) — استراتژی-نفرس: `auto_trade=False` تا فاز، رفتار
ماشین اجرا را بسنجد نه سیگنال‌دهی را.

**Invariantها (پس از هر چرخه):** stale>۳ فقط با recovery؛ مقدار
منفی ممنوع؛ recovery → ورود بلوکه؛ closed بدون قیمت خروج ممنوع؛
بدون exception در scan/manage.

**نتایج:** دو اجرای کامل (پیش/پس از آداپتور): **۰ نقض invariant**.
پوشش واقعی (از ژورنال seedها): order_live، esm_transition،
stop_guard placed/trailed/canceled، dual_guard،
entry_status_unknown، critical_recovery_required،
exit_partial — چرخهٔ کامل ورود→مدیریت→خروج→بسته‌شدگی فعال بود
(risk_denied های زیاد خود fail-closed اکسپوژر بودند).

**تفسیر صادقانه:** fuzz باگ جدید شکار نکرد — این «عدم‌یافته»
عمداً با آمار پوشش (ژورنال per-seed) گزارش شد نه فقط «۰ نقض».

## بخش ۲ — آداپتور ایزولهٔ endpoint (`services/exchange_adaptor.py`)

خواستهٔ ممیزی (R1): «به adaptor ایزوله سپرده شود». تمام فرض‌های
«شکل پاسخ صرافی» از موتور استخراج و یک‌جا شدند:

- `parse_order_status(r)` → `{state: OPEN|CLOSED|UNKNOWN, filled,
  avg_px}` — alias ها (filled/avgPrice) + نرمال‌سازی بزرگی حروف؛
  رشتهٔ ناشناخته/خالی → **UNKNOWN** (نه حدس) — همان R3
- `parse_position_status(r)` → `{state, open_amount,
  closed_amount, close_px}` — openAmount ملاک باز بودن (P2)
- `parse_order_id` / `parse_position_id` — فرض O1/PO1
- `closed_reject` / `closed_reason` / `raw_status_str`
- `ENDPOINT_ASSUMPTIONS`: هفت فرض صریح (A1,A2,P1,P2,P3,O1,PO1)
  هرکدام با «guess فعلی» + «روش راستی‌آزمایی read-only»
- `verify_live(client)`: **فقط خواندنی** — فقط position_status/
  order_status روی idهای شناخته‌شده؛ هیچ سفارش/لغو/بسته‌سازی؛
  خروجی ok/mismatch/unverifiable برای بازبینی انسانی؛ P3/PO1
  عمداً «needs scripted close in test env» (نوشتاری)

**سیم‌کشی موتور (۶ نقطهٔ پارس خام حذف شد):** `_confirm_exit`
(margin: UNKNOWN→آلارم+توقف تأیید؛ spot)، `_reconcile_orders`
(paper هم از همان پارس — ساخت {status:{...}} سازگار)،
startup recovery verify، `_find_position_id`، `_place_exchange_stop`
(gid)، exit-api ids (۲ نقطه). رفتار پیش‌فرض تغییر نکرد جز یک
**رفع regression** که خود سیم‌کشی پیدا کرد: payload خالی {} قبلاً
در پارس جدید OPEN تفسیر می‌شد → آداپتور blank → UNKNOWN برگرداند
(تست فاز ۹ R3-3 آن را شکار کرد و پچ شد).

## فایل‌های تغییریافته/جدید
- جدید: `services/exchange_adaptor.py`،
  `fuzz_v94_phase10_soak.py`، `test_v94_phase10_regression.py`
- `auto_trader.py` — ۶ نقطهٔ پارس به آداپتور
- عدم‌تغییر: استراتژی/sizing/PnL (byte-identical)

## رگرسیون
**۱۹ suite / ۴۴۸ چک / ۰ ناموفق** + fuzz کامل ۳۰ seed (دو اجرا) ۰ نقض.
پذیرش از ZIP نهایی: ۲۴۵ چک سبز (۹ فاز v9.4 با fuzz smoke).

## باقی‌ماندهٔ صادقانه
- verify_live واقعی نیازمند **کلید/اتصال زنده** است — اینجا فقط
  mock. پیش از live: اجرای verify_live + بازبینی ENDPOINT_ASSUMPTIONS.
- P3 (partial-close رفتار صرافی) فقط در محیط آزمونِ کوچک قابل
  تعیین است — verify_live عمداً آن را اجرا نمی‌کند.
- **بدون ادعای Live-Ready.**
