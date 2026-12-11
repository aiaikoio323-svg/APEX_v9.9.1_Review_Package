# فاز ۱۴ — فیکس‌های P0/P1 ممیزی بیرونی (GPT Astra)

تاریخ: ۲۰۲۶-۱۱-۲۵ · ورودی: ممیزی `Pasted Content_1795624111375.txt`

## روش (اصل ممیزی: «بر اساس اسم فیکس نکن»)

هر ادعای ممیز اول در کد واقعی راستی‌آزمایی شد؛ فقط موارد تأییدشده
فیکس شدند؛ موارد ردشده با دلیل مستند شدند. بعد از هر فیکس، تست
بازتولید در `test_v94_phase14_regression.py` و رگرسیون کامل فازهای
۱–۱۳ (۳۱۳ چک) اجرا شد — بدون شکستگی.

## راستی‌آزمایی ادعاها (حکم صریح هر مورد)

| # | ادعا | حکم | مبنا (فایل:خط) |
|---|---|---|---|
| P0-1 | شورت مارجین از گیت ریسک می‌گذرد | **تأیید** | risk_engine.py:167 فقط buy/long=increasing؛ شورت مارجین از سقف اکسپوژر/تعداد/اهرم/تمرکز رد می‌شد |
| P0-2 | روزهای تعطیلی تهران غلط | **تأیید** | apex_core_v4.py:244 — `wd in (3,6)` = پنجشنبه+یکشنبه بسته، جمعه باز (با datetime اثبات شد) |
| P0-3 | equity فرضی ۱۰۰۰۰ در live | **تأیید** | auto_trader.py:317 — بدون چک live/paper |
| P0-4 | استاپ صرافی تضمین‌شده نیست؛ شکست گارد → ورود ادامه می‌یابد | **رد (قدیمی)** | فاز ۱۳ (F1) قبلاً fail-safe را پیاده کرده بود: `_establish_position` — گارد=None → `guard_fail_safe` + `_emergency_exit` همان چرخه (auto_trader.py:1316). ممیز نسخهٔ قبل از فاز ۱۳ را دیده بود |
| P0-5 | فروش Spot خارج از OMS/ریسک | **تأیید** | `_sell_holdings` مستقیم spot_add_order — بدون ریسک/قفل submit/idempotency |
| P1 (۵.۱) | validate_ohlcv در مسیر تحلیل نیست | **تأیید** | صفر مصرف‌کننده در build_card/analyze — ابزار بدون اتصال |
| P1 (۳.۱) | دو موتور سایزینگ ناسازگار | **تأیید (جزئی)** | `qty_at_risk` هسته با stop_mult لانگ برای هر دو جهت؛ منبع اجرا compute_order (درست) است؛ ولی مقدار نمایشی شورت غلط بود |
| بک‌تست/Portfolio Risk/AI/Terminal | نقص能力‌های بزرگ | **تأیید** | خارج از دامنهٔ این فاز — در «باقی‌مانده‌ها» ثبت شد |

## فیکس‌های اعمال‌شده (۶ عدد)

### F1 (P0-1) — طبقه‌بندی ماهیت ریسک عملیات
- `services/risk_engine.py`: تابع جدید `op_risk_increasing(req)` —
  ریسک از «ماهیت عملیات» می‌آید نه رشتهٔ side: op صریح
  (`OPEN`/`CLOSE`)، fallback: `mode=margin → همیشه افزایش` (شورت
  مارجین!)، spot: buy=افزایش / sell=کاهش (فروش موجودی).
- سه شرط قدیمی `side in ("buy","long")` در evaluate (dual-guard،
  exposure_incomplete، گیت‌های حساب) همه به `op_risk_increasing`
  ارجاع می‌شوند.
- `services/execution_service.py`: req های submit_auto با
  `"op": "OPEN"` (LONG و SHORT هر دو ورودند)؛ submit_manual با op
  صریح (buy=OPEN، sell spot=CLOSE، sell margin=OPEN شورت).

### F2 (P0-2) — گیت روزهای تهران + اتصال به اسکن
- `apex_core_v4.py`: `(3,6)` → `(3,4)` (پنجشنبه/جمعه).
- `auto_trader.py scan_once`: روز بسته → `auto=False` (ورود ممنوع؛
  مدیریت پوزیشن‌های باز ادامه دارد — خروج آزاد).

### F3 (P0-3) — equity واقعی یا توقف
- `auto_trader.py _equity`: live بدون equity → `0.0` +
  `_equity_ok=False` + لاگ `equity_unavailable`؛ مقدار ۱۰۰۰۰ فقط
  `dry_run` (paper). `_execute_signal_inner` با گیت `_equity_ok`
  ورود را رد می‌کند؛ فلگ هر اسکن ریست (بازیابی بعد از رفع مشکل
  کیف خودکار است).

### F4 (P0-5) — فروش موجودی از سرویس اجرای واحد
- `services/execution_service.py`: `submit_sell_holdings` جدید —
  زیر `submit_guard` (قفل مشترک) → `_submission_active` (idempotency)
  → `evaluate` با `"op": "CLOSE"` → dry-run/live → ژورنال +
  store.record. مسیر مستقیم قدیمی در auto_trader حذف شد.
- اصل «خروج آزاد» حفظ شد: op=CLOSE فقط sanity ساختاری می‌گیرد.

### F5 (P1) — validate_ohlcv الزامی در مسیر تحلیل
- `auto_trader.py build_card`: `DataHub.validate_ohlcv(df)` —
  `rows_ok<60` یا no_data/future_ts → کارت رد (NO TRADE) با لاگ
  `data_quality_reject`؛ issues جزئی → هشدار، ادامه.

### F6 (P1) — سایز نمایشی جهت‌دار در هسته
- `apex_core_v4.py`: `qty_at_risk` (لانگ) + `qty_at_risk_short`
  جدید — هر کدام با فاصلهٔ استاپ همان جهت؛ نمایش/مشاور حالا
  شورت را با `s_stop_mult` خودش نشان می‌دهد. منبع اجرای سایز
  همچنان `compute_order` (تک‌موتور) است.

## نتایج تست

- فاز ۱۴ (جدید): `test_v94_phase14_regression.py` — ۲۱ چک / ۰
  (هر فیکس: بازتولید رفتار قبل/بعد).
- رگرسیون کامل بعد از فیکس‌ها (بدون شکستگی):
  Phase1 60/0 · 2 20/0 · 3 19/0 · 4 26/0 · 5 19/0 · 6 14/0 ·
  7 13/0 · 8 15/0 · 9 24/0 · 10 36/0 · 11 20/0 · 12 21/0 ·
  13 26/0 · 14 21/0 → مجموع ۳۳۴ چک / ۰ ناموفق.
- Engine Gates 23/0 و Integration 27/0 نیز سبز.

## صادقانه — باقی‌مانده‌ها (خارج از این فاز)

ممییز حق دارد که این‌ها «فاصله تا سیستم حرفه‌ای» است؛ ما آنها را
دوردست می‌دانیم و در نقشهٔ راه فازهای بعدی می‌آیند:
- بک‌تست/Walk-Forward/اثبات سودآوری: **هیچ بک‌تستی وجود ندارد**
  — بزرگ‌ترین کار باقی‌مانده. تا آن نشود، ادعای سودآوری نداریم.
- Portfolio Risk تجمیعی (همبستگی/سقف ریسک کل پورتفوی): فعلاً
  max_open_positions + سقف اکسپوژر هست؛ همبستگی نه.
- Pytest-compatible شدن تست‌ها: تست‌ها script-style اند؛ در CI
  متداول قابل collect نیستند (درست گفته شد).
- دو تست محیط‌وابسته (advisor_card PAXG/TMN data،
  private_key_claim به api_key.txt): بستهٔ ریویو self-contained نیست.
- Cache به‌عنوان state در Actions: توصیهٔ ممیز مبالغه‌شده نیست —
  documented risk است؛ راه‌حل درست SQLite در repo خودتان است
  (بکاپ خودکار state در git) — پروژه‌ی فاز بعد.
- تست live سیگنال‌دار هنوز رخ نداده (بازار هنوز trigger فعال نکرده).

## تغییرات فایل

- `services/risk_engine.py` — op_risk_increasing + ۳ شرط جدید
- `services/execution_service.py` — op در req ها + submit_sell_holdings
- `auto_trader.py` — گیت بازار در scan، equity gate، مسیر فروش
  از سرویس، validate در build_card، ریست _equity_ok
- `apex_core_v4.py` — weekday (3,4)؛ qty جهت‌دار
- `test_v94_phase14_regression.py` — جدید (۲۱ چک)
- عدم‌تغییر: استراتژی/ESM/تریل — این فاز فقط گیت‌های پول بود
