# CHANGELOG — APEX

## v9.7 (2026-12-03) — remediation ممیزی دوم + DIRECTIVE-9.7

### اصلاحات بحرانی (ممیزی دوم — همه با تست بازتولید/اثبات)

- **P0-R1 قفل Recovery ماندگار**: `_load_state` در `auto_trader.py` کل
  state را جایگزین نمی‌کند؛ قفل‌های قرنطینه/lease/استارتاپ ادغام می‌شوند
  و هرگز حذف نمی‌شوند. بازتولید: SQLite خراب + state سالم → قفل حذف
  می‌شد؛ اکنون ماندگار است.
- **P0-R2 مهر زمانی قیمت واقعی**: سه زمان مستقل
  (`price_ts_ms`/`quote_recv_ms`/`price_stale`)؛ حذف مهر جعلی
  «زمان سیستم»؛ آستانهٔ stale = یک دورهٔ کندل ۴h + ۱۵ دقیقه؛
  NaN/Inf = fail-stale (باگ کشف‌شده در تأیید مستقل دستور ۳ و اصلاح).
  گیت ورود live روی stale بسته می‌شود؛ paper با fresh_h تصمیم می‌گیرد.
- **P0-R3 سفارش تکراری**: POST/PUT/DELETE بدون retry کور؛ خطای شبکهٔ
  POST → `NobitexUnknownOrder` با client_order_id؛ در هر ۵ مسیر ارسال
  (خودکار/دستی/GUI/بله → place_manual → submit_auto/manual/sell،
  emergency exit، retry exit) → قفل recovery؛ استعلام با
  client_order_id، نه ارسال مجدد.
- **P0-R4 جداسازی اسکن/مدیریت**: `_loop` دو try مستقل؛ هر نماد مرز
  exception خودش (شامل خطاهای غیر NobitexAPIError).
- **P0-R5/3.1 حسابداری کامل بک‌تست**: `pnl_net = gross - fee_in -
  fee_out`؛ `r_multiple` پس از همهٔ هزینه‌ها؛ `stop0` در رکورد
  معامله برای ردیابی R.
- **3.2 نقطهٔ نهایی equity_curve**: نقطهٔ تسویهٔ آخر همیشه اضافه
  می‌شود؛ curve[-1] == equity_final؛ Σpnl_net == ΔEquity.
- **3.3 سالانه‌سازی از تایم‌فریم**: `periods_per_year_from_curve` از
  میانهٔ گام‌های منحنی؛ sharpe/sortino پارامتری (روزانه ~365، نه
  همیشه 2190).
- **3.4/1.5 golden_trade_test واقعی**: مقایسهٔ مستقل BacktestEngine با
  `apex_core_v4.replay` روی پیشوندهای داده؛ قواعد تطبیق صریح (گیت
  live، هم‌زمانی پوزیشن، توالی خروج/سیگنال، تلورانس ±۳ کندل)؛
  ETH: ۱۱۰ چک match، BTC: match؛ استقلال با انحراف عمدی تک‌مسیره
  اثبات شد (۱۰ mismatch).
- **2.3 گیت نقدینگی مرکزی**: `insufficient_cash` در خود RiskEngine
  (order_value > cash×0.999) — همهٔ مسیرها، دورزدن غیرممکن.
- **2.5 اعتبارسنجی تنظیمات**: `_cfg_int/_cfg_float` — مقدار 0/None/
  نامعتبر → journal خطا + پیش‌فرض (هرگز سقف بازتر)؛ الگوی
  `value or default` حذف شد.
- **5.2 redaction کامل**: case-insensitive + زیررشته‌های حساس
  (key/token/secret/password/auth/credential/cookie/chat_id) +
  مقادیر عددی حساس + بازگشتی تو‌درتو.
- **2.2 validator مقاوم**: `validate_ohlcv` روی دادهٔ غیرعددی کرش
  نمی‌کند؛ ردیف nan → dirty.
- **stale_price فقط OPEN-live**: خروج (CLOSE) هرگز برای قیمت کهنه قفل
  نمی‌شود (اصل خروج آزاد)؛ سن در ژورنال ثبت می‌شود.
- **max_price_age_sec**: پیش‌فرض ۴h+900s (سازگار با کندل ۴h؛ قبلاً
  ۳۰۰s هر ورود تازه را می‌بست).

### ریشه‌یابی دو شکست اولیهٔ رگرسیون (دستور ۲)

- `test_v94_phase4`: دو چک با کدهای جدید (insufficient_cash) رد
  می‌شدند — قرارداد v9.7 مستند و تست‌ها با اثبات عددی به‌روز شدند.
- `test_v94_phase21`: (الف) وابستگی به خروجی باقی‌ماندهٔ اجرای قبلی
  (watchdog_out/gates) → تست‌ها خودشان اسکریپت‌ها را اجرا می‌کنند؛
  (ب) حکم گیت شورت TRX: با فرمول قدیم pf=1.035 (بدون کارمزد ورود)،
  با فرمول صحیح pf=0.995 → گیت بسته؛ انتظار تست با اثبات عددی
  به‌روز شد (XRP/BNB/TRX/DOGE بسته).
- `test_v7_integration`: suite زندهٔ شبکهٔ واقعی — HTTP گذرا ۵xx →
  از رگرسیون آفلاین جدا شد (قطعیت رگرسیون)؛ جداگانه ۲۱/۰ سبز.

### تست‌های جدید (۹۲ چک)

- `test_v96_audit2_repro.py` — ۳۱ چک بازتولید/اصلاح هر ایراد ممیز
- `test_v97_directive3_independent.py` — ۳۸ چک تأیید مستقل P0
- `test_v97_directive4_risk_audit.py` — ۱۳ چک ممیزی RiskEngine
- `test_v97_directive5_security_audit.py` — ۱۰ چک ممیزی امنیت

### وضعیت نهایی

- رگرسیون کامل: **1058/0 در 40 suite** (سه اجرای پیاپی یکسان)
- Suite زنده (جدا): 21/0
- Auto-Live: همچنان قفل (APEX_LIVE_ENABLED)
- محدودیت‌ها: در RELEASE_MANIFEST.json (in_window، Liquidation/
  MarginEquity/Collateral=NOT_IMPLEMENTED، تلگرام UNVERIFIED)

## v9.6 (قبلی) — Transactional OMS & Deterministic Recovery
(بدون تغییر؛ سابقه در git history)
