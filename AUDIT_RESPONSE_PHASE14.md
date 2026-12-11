# پاسخ به ممیزی بیرونی — فاز ۱۴ (P0/P1 فیکس شد)

این سند جواب مستقیم به گزارش «بررسی سخت‌گیرانه APEX v9.4» است.

## روش

هر ادعای P0 اول در کد راستی‌آزمایی شد (نه بر اساس اسم). حکم هر
ادعا با `فایل:خط` در `PHASE14_CHANGELOG.md` ثبت است. فقط موارد
تأییدشده فیکس شدند؛ هر فیکس تست بازتولید دارد
(`test_v94_phase14_regression.py` — ۲۱ چک) و رگرسیون کامل
فازهای ۱–۱۳ (۳۱۳ چک) بعدش اجرا شد: **۳۳۴/۰ سبز**.

## تأیید و فیکس شد

| ادعا | فیکس |
|---|---|
| شورت مارجین از گیت ریسک عبور می‌کرد | op_risk_increasing: ریسک از ماهیت عملیات (op=OPEN/CLOSE؛ mode=margin → همیشه افزایش). شورت مارجین حالا همهٔ سقف‌ها را می‌بیند |
| روزهای تعطیلی تهران غلط ((3,6)) | (3,4) = پنجشنبه/جمعه + گیت در scan_once: روز بسته → ورود ممنوع (مدیریت پوزیشن ادامه دارد) |
| equity فرضی ۱۰۰۰۰$ در live | live بدون equity → 0.0 + گیت `_equity_ok` → ورود ممنوع؛ ۱۰۰۰۰ فقط paper |
| فروش Spot خارج از OMS/ریسک | `submit_sell_holdings`: submit_guard + idempotency + evaluate(op=CLOSE) + ژورنال |
| validate_ohlcv بدون مصرف‌کننده | الزامی در build_card — دادهٔ ناقص → NO TRADE |
| سایز نمایشی شورت با مولتی‌پلایر لانگ | qty جهت‌دار: `qty_at_risk` + `qty_at_risk_short` (منبع اجرا یکتا: compute_order) |

## رد شد (با دلیل)

- **«شکست استاپ → ورود ادامه می‌یابد»**: نسخهٔ ممیزشده قبل از فاز ۱۳
  بود. کد فعلی `_establish_position` → شکست گارد = `guard_fail_safe`
  + `_emergency_exit` همان چرخه (auto_trader.py). Fail-safe strict
  از فاز ۱۳ (F1) فعال است.

## پذیرفتیم — باقی‌مانده (فازهای بعد، نه این فاز)

1. **بک‌تست/اثبات سودآوری**: وجود ندارد — بزرگ‌ترین کار باقی‌مانده.
   تا walk-forward/out-of-sample نیاید، هیچ ادعای سودی نمی‌کنیم.
2. **Portfolio Risk تجمیعی** (همبستگی/سقف ریسک کل): فقط سقف‌های
   per-position هست.
3. **Pytest-compatible**: تست‌ها script-style اند (در CI قابل
   collect نیستند) — درست گفته شد؛ تبدیل در فاز Test Engineering.
4. **دو تست محیط‌وابسته** (advisor_card دیتای PAXG/TMN؛
   private_key_claim به api_key.txt): بستهٔ ریویو self-contained نیست.
5. **Cache-as-state در Actions**: ریسک document شده؛ راه‌حل درست
   SQLite داخل repo خودتان است (فاز Infrastructure).
6. **پیشنهادهای معماری بزرگ** (Multi-engine/AI/Terminal/Screener):
   نقشهٔ راه میمیز پذیرفته شد؛ ترتیب همان است که گفت: ایمنی پول ←
   ریسک پورتفوی ← بک‌تست ← بقیه.
