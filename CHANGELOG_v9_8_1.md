# CHANGELOG v9.8.1 — 2026-12-05 (پاسخ ممیزی دوم)

## خلاصه
اجرای کامل دستور «INDEPENDENT AUDIT ROUND 2»: یکسان‌سازی منطق استراتژی/پژوهش/بک‌تست/ریسک/اجرا. **هیچ قابلیت جدیدی اضافه نشد.** جزئیات کامل: AUDIT_RESPONSE_v981.md.

## P0 (بحرانی)
- **P0-1 گیت تهران**: per-symbol (فقط USD_TMN/GOLD18_TMN) + Fail-Closed در خطای گیت. کریپتو دیگر محدودیت ساعت ندارد (عدم‌تطابق live↔بک‌تست رفع).
- **P0-2 رژیم روزانه**: dfd در همهٔ پنجره‌های WFA (IS+OOS) و پرتفوی پاس می‌شود — سه مسیر WFA/holdout/live اکنون یکسان.
- **P0-3 معناشناسی SHORT**: `short_semantics="spot_close"` پیش‌فرض — شورت خالی در اسپات ممنوع؛ SHORT=بستن لانگ (عین فروش موجودی live). margin فقط پژوهشی صریح.
- **P0-4 استخراج پیکربندی**: `build_final_cfg.py` مستقل/تکرارپذیر — modal per-parameter + tie-break مستند + allow_short با اکثریت + provenance کامل.
- **P0-5 موتور پرتفوی**: بازنویسی کامل با Mark-to-Market هر کندل (زیان شناور واقعی در MDD) + سقف exposure کل + ترتیب قطعی + holdout تمیز.
- **P0-6 پیکربندی واحد**: `apex_config.py` — DEFAULTS واحد، validate (margin رد)، migrate (3→2، v1→۷نماد)، config_hash؛ سه مسیر اجرا وصل شدند.

## P1
- **P1-1 holdout علمی**: ledger append-only با dataset/config SHA256 کامل + بازپخش از لحظهٔ holdout (بدون پوزیشن مخفی).
- **P1-2 مونت‌کارلو**: Block Bootstrap + ruin باریکی مسیر (۳۰/۴۰/۵۰٪) + ES5% + time-under-water؛ DSR با N=۲۴۳ از فایل‌های واقعی.
- **P1-3 paper fill**: spread (۰.۰۵٪ در ضرر) + market impact + تأخیر ۰-۳۰۰ms + ۳.۵٪ limit-پرنشده.
- **P1-4 تست/runner**: returncode مستقل؛ BROKEN جزو شکست؛ retry شفاف؛ S3 واقعی (بدون or True)؛ S9 با ریشهٔ git (بدون .git → UNVERIFIED).

## پژوهش مجدد (منطق یکسان)
Stage1/Stage2 از نو اجرا شد؛ PARAMS از build_final_cfg با provenance.
**Holdout#2 (ledger):** CAGR +۱۲.۷٪ · MDD واقعی MTM ‏۲۳.۸٪ (اصلاح از ۱۵.۲٪ کم‌برآورد v9.8) · PF ‏۱.۱۴ · DSR ‏۰.۰۲۷.

## بسته
همهٔ وابستگی‌ها + دادهٔ پژوهش (data/multi + context_v6) + مسیر دادهٔ env-پذیر (APEX_DATA_DIR) + SHA256 کامل ۶۴ کاراکتری در MANIFEST.

## نتیجهٔ رگرسیون نهایی
**۱۱۲۳ موفق / ۰ ناموفق / ۰ شکسته در ۴۴ suite** — گزارش تمیز (تست‌های
مارجین-واقعی با skip مستند/چک گیت جایگزین شدند: v93-A، v951-FI1،
phase1-F6 — چون مارجین live بسته است).

## قفل‌ها
Auto-Live قفل · مارجین fail-fast در مسیر پول · بدون سفارش واقعی · paper زنده گام بعدی.
