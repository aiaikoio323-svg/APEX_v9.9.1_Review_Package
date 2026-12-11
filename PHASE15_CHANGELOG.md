# فاز ۱۵ — رفع P0 های ممیزی دور دوم (GPT Astra)

تاریخ: ۲۰۲۶-۱۱-۲۵ · ورودی: «بررسی مجدد و موشکافانه APEX v9.4»

## روش

مثل هر فاز قبل: اول بازتولید مستقیم هر ادعا روی کد (۴/۴ P0 تأیید
شد — DRYRUN_BYPASS با سناریوی خود ممیز بازتولید شد، کرش validator
روی دادهٔ ragged با همان ورودی ممیز، توالی submit→persist در _submit،
شاخهٔ dry-run زود-return در auto_trader). بعد فیکس، بعد تست
بازتولید، بعد رگرسیون کامل.

## فیکس‌ها (۱۰ عدد)

### F1 (P0 سفارش تکراری/تایم‌اوت) — Order Intent Ledger
- `persistence/store.py`: جدول دائمی `intents` در SQLite لجر +
  `record_intent` (ثبت PENDING_SEND **قبل از ارسال**)،
  `set_intent_state` (SENT/ORDER_UNKNOWN/FAILED/SIMULATED)،
  `get_intent`، `intents_in_state`.
- `services/execution_service.py _submit` (ورود) و
  `_submit_sell_impl` (فروش موجودی): intent ثبت → ارسال API →
  نتیجه. خطای مبهم (NetworkError/Unreachable/Timeout/5xx) →
  **ORDER_UNKNOWN** (نه FAILED — سفارش ممکن است روی صرافی باشد) +
  قفل `state["recovery"]` همان لحظه.
- `auto_trader._startup_recovery`: UNKNOWN intents از لجر →
  قفل بازیابی در راه‌اندازی — تا reconcile نشود ورود جدید ممنوع
  (ضد سفارش تکراری — سناریوی دقیق ممیز).

### F2 (P0 DRYRUN_BYPASS) — درای‌ران همان گیت‌های Live
- `risk_engine.evaluate`: شاخهٔ `dry_run → yes()` حذف شد. گیت‌های
  مشترک (halt/recovery/dual-guard/مجوزها/قیمت/نرخ/اکسپوژر/سقف
  پوزیشن/اهرم/تمرکز/اندازه) برای paper و live یکسان؛ تنها گیت
  مختص live: `no_cash` (کیف واقعی).
- باگ پیاپی: `base=0` سقف اندازه را بی‌اثر نمی‌کند — حالا live
  بدون مرجع پورتفوی → رد `no_base` (fail-closed)؛ paper با مرجع
  شبیه‌سازی ادامه می‌دهد.

### F3+F4 (P0 اعتبارسنجی fail-open + حذف‌نشدن داده خراب)
- `data_hub.validate_ohlcv`: مقاوم به دادهٔ ragged (IndexError ممیز
  بازتولید و رفع شد) + خروجی `clean_mask` موقعیتی هم‌طول ts.
- `auto_trader.build_card`: `except → None` بی‌صدا حذف شد
  (Validation crash = NO TRADE)؛ ماسک روی df اعمال می‌شود — کندل
  خراب از تحلیل **حذف** می‌شود؛ بعد از حذف حداقل ۶۰ کندل سالم؛
  ردیف ragged → رد قطعی.

### F5 (P1 مسیر پیپر ≠ Live) — یکسان‌سازی
- شاخهٔ dry-run زود-return در `_execute_signal_inner` حذف شد.
  paper و live هر دو: scan → risk → submit_auto → (paper_fill |
  API) → ESM → reconcile. تفاوت فقط Adapter است (اصل ممیز).
  paper_fill از قبل partial/reject را شبیه‌سازی می‌کرد — حالا واقعاً
  در مسیر auto مصرف می‌شود.

### F6 (P0 اسکریپت‌های live) — دروازهٔ دوکلیدی
- `phase13_watch_and_trade.py` و `phase13_margin_probe.py`:
  `APEX_LIVE_ENABLED=1` + تأیید تعاملی `y` — بدون هر دو خروج ۲
  قبل از هر اتصال. margin_probe: کلیدها از env / NOBITEX_ENV_PATH
  (نه مسیر ثابت dev) + `import os` کامل شد (خطای ممیز).
- `apex_runner.py`: live درخواستی بدون APEX_LIVE_ENABLED → برگشت
  امن به paper + ژورنال.

### F7 (P0 مسیر مطلق تست) — F8 (workflow) — F9 (pytest)
- تست فاز۱۴: مسیر نسبت به `__file__` (در Windows/CI هم کار می‌کند)
- `.github/workflows/apex_trade.yml`: مسیر استاندارد GitHub +
  `python apex_runner.py --once` (نه apex_v9/ غایب) + live فقط با
  secret صریح `APEX_LIVE_SECRET`.
- تست فاز۱۴: `sys.exit` زیر `if __name__ == "__main__"` — import
  pytest-collectable بدون exit.

## رگرسیون کامل بعد از همهٔ فیکس‌ها

| سوئیت | نتیجه |
|---|---|
| فازهای ۱–۱۵ (۱۵ سوئیت) | ۳۳۵ چک / ۰ |
| Engine Gates | ۲۳ / ۰ (+۲ چک جدید گیت) |
| Integration | ۲۷ / ۰ |
| DataHub/Daily/Wizard/Bale offline | ۱۰۱ / ۰ |
| **جمع** | **۴۸۶ / ۰** |

نکته: چک G فاز۱۳ و چک exposure gates دو مورد broke قابل‌توقع
داشتند (دروازهٔ live جدید / re-mark واقعی) — هر دو با به‌روزرسانی
تست حل شد؛ رفتار تولیدی عوض نشد.

## رد/تصحیح ادعاهای ممیز

- «pytest نمی‌گذرد» → درست بود؛ تست‌ها script-based با exit.
  **حالا**: فاز۱۴/۱۵ import-safe؛ بقیهٔ سوئیت‌های قدیمی هنوز
  script-style اند (تبدیل کامل به فاز Test Engineering موکول شد —
  کار مفید ولی حجم‌دار؛ ۱۵+ فایل).
- «import os در margin_probe» → در نسخهٔ scrubbed قبلاً رفع
  شده بود؛ با بازبینی کامل شد + گیت live + env-secret.
- «Workflow قابل اجرا نیست» → درست بود؛ حالا مسیر استاندارد
  `.github/workflows/` + مسیر runner درست.
- «ZIP یک Release کامل نیست» → بسته ریویو است و همان می‌ماند —
  عمداً (بستهٔ ممیزی، نه نصب). README عنوان v9.3 داشت → v9.4 فاز۱۵.

## باقی‌مانده (صادقانه)

1. Backtesting/Walk-Forward — هنوز هیچ (بزرگ‌ترین فاصله).
2. Margin Risk Engine تخصصی (کلاترال/مارجین/لیکوییدیشن) — گیت‌های
   عمومی موجود؛ تفکیک کامل نه.
3. Portfolio Risk تجمیعی (همبستگی/بتا) — نه.
4. Cache-as-state در Actions — باقی؛ راه‌حل SQLite-in-repo فاز بعد.
5. Pytest کامل همهٔ سوئیت‌ها — فاز۱۴/۱۵ import-safe شدند؛ بقیه نه.
6. سه شکست تست Advisor (PAXG/USD_TMN/GOLD18_TMN) — ناقص بودن
   دیتای تست، نه الگوریتم (خود ممیز تأیید کرد).
