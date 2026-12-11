# PHASES_3-8_CHANGELOG — APEX v9.4 (فازهای ۳ تا ۸)

تاریخ: ۲۰۲۶-۱۱-۲۰ | مبنا: کپی فاز ۲. ZIP پرستین v9.3 دست‌نخورده.

## روش (در هر فاز)
بازتولید قطعی با پروب fail-first → پچ (بدون تغییر استراتژی) → suite رگرسیون جدید + بازاجرای کل suiteها → بازبینی مستقل diff.

## خلاصهٔ فازها

### فاز ۳ — F3 [P0]: نرمال‌سازی واحد پول در ریسک
- **بازتولید:** سفارش ۱۰۰M ریالی → `order_value_usdt=100,000,000` خام به ریسک (سقف‌های USDT روی ریال)؛ cash ریالی «به‌طور اتفاقی» ریال-با-ریال پاس می‌شد.
- **پچ:** `normalize_usdt()` — val/cash هر دو مسیر قبل evaluate به USDT تبدیل؛ **base سقف = پورتفوی کل نرمال** (`portfolio_base_usdt` از `_equity()`) نه cash یک بازار؛ **`stale_rate`** (نرخ کهنه > `max_rate_age_sec` پیش‌فرض ۳۰۰s) + `no_usdtirt` فقط برای جهت افزایش‌دهنده — **فروش/کاهش همیشه آزاد**؛ `_usdtirt` سن نرخ را ثبت می‌کند (`state["usdtirt_t"]`).
- **تست:** ۱۷ چک — req در هر دو بازار USDT-صحیح، سقف‌ها با اعداد USDT روی IRT، نرخ غایب/کهنه رد، sell آزاد، مسیر auto نرمال.

### فاز ۴ — F4 [P0]: Paper با همان ESM
- **بازتولید:** submit paper → رکورد بدون `esm/filled/order_amount/api_id` (پرشدگی/گارد/تأیید هرگز تمرین نمی‌شد).
- **پچ:** `paper_fill()` — adapter پرشدگی با seed قطعی از digest oid (≈۸۰٪ fill کامل + slip ≤۰.۱٪، ≈۱۵٪ جزئی ۴۰–۸۰٪، ≈۵٪ reject)؛ `_submit` شاخهٔ paper همان رکورد live را می‌سازد (filled/order_amount/api_id=P…) و همان `esm.entry_submitted` را صدا می‌زند؛ partial → `ENTRY_PENDING+fill_update`؛ `_reconcile_orders` وضعیت paper را از رکورد می‌خواند (نه API)؛ `manage_positions` در dry_run هم reconcile/ESM را درایو می‌کند؛ **خروج paper فقط با تأیید adapter در `_confirm_exit`** (PX…/paper_exit) بسته می‌شود — نه بستن مستقیم v9.2. paper قدیمی (بدون adapter) سازگار می‌مانَد.
- **تست:** ۲۶ چک — seed تکرارپذیر، reject بدون رکورد، partial→ENTRY_PENDING، استقرار+گارد paper، خروج با تأیید، History/PnL.

### فاز ۵ — F5 [P1]: تریل‌گارد امن + dual-guard
- **بازتولید:** گارد جدید موفق + لغو قدیمی reject → دو استاپ فعال؛ دفتر فقط id جدید.
- **پچ:** ترتیب امن: ثبت جدید → لغو قدیم → **شکست لغو: هر دو id در رکورد (`dual_guard_ids`) + `state["dual_guard"]` + آلارم بحرانی + قفل ورود (`dual_guard_lock`) فقط buy)**؛ حل‌شدن با لغو موفق بعدی فلگ را پاک می‌کند؛ شکست ثبت جدید → گارد قدیم دست‌نخورده.
- **تست:** ۱۹ چک — لغو موفق عادی، شکست→dual+آلارم+قفل auto/manual، sell آزاد، resolve→پاک، بدون-بهبود→هیچ، شکست ثبت→گارد قدیم.

### فاز ۶ — F6 [P1]: هویت margin (رگرسیون لبه‌ها)
کد فاز ۱ (`_find_position_id` سخت‌گیرانه/`_establish_position`/`_migrate_legacy`) با ۱۴ چک قطعی: pid مستقیم، تک‌کاندید ok، خالی none، **دو کاندید → ambiguous**، ±۱٪ → none (ممنوعیت تطبیق تقریبی)، خطای API → unverified، establish با none → RECOVERY+آلارم+قفل ورود، legacy margin بدون api_id → RECOVERY، status خطا → fallback صفحه، isClosed → کاندید نمی‌شود.

### فاز ۷ — F7 [P1]: startup recovery اجرا شد
- **بازتولید:** `store.recover` پیاده بود ولی هیچ فراخوانی در startup — رکورد گم ENTRY_SUBMITTED هیچ‌کس reconcile نمی‌کرد.
- **پچ:** `_startup_recovery()` در `__init__` بعد `_load_state`: recover → seed رکورد در open (recovered=True) → `order_status(api_id)`: Filled → چرخهٔ reconcile استقرار می‌گیرد؛ نامعلوم/خطا → `_recovery_lock` (fail-closed)؛ idempotent؛ خطای recover → startup نمی‌میرد.
- **تست:** ۱۳ چک — یتیم Filled→POSITION_OPEN با reconcile، نامعلوم→RECOVERY+قفل، خطای API→fail-closed، idempotent (t ثابت)، CLOSED بازیابی نمی‌شود، dفتر سالم کاری نمی‌کند، خطای store→startup زنده.

### فاز ۸ — R4+R2 [P0-ارزان/P1]: قفل مشترک اجرا + لغوی فوری remnant
- **R4 بازتولید:** دو thread هم‌زمان manual → هر دو ok → **۲ سفارش live** (oid متفاوت idempotency را دور می‌زد).
- **R4 پچ:** `submit_guard` — قفل per-engine non-blocking در execution_service؛ هر دو مسیر auto/manual wrapper شدند؛ concurrent دوم → duplicate-submission رد؛ try/finally بدون نشتی؛ موتورهای مختلف مستقل.
- **R2 پچ:** پرشدگی جزئی روی سفارش فعال → **باقی‌مانده بلافاصله لغو** (`mode="immediate"` + `remnant_locked`) — نه انتظار TTL (ریسک قیمتی بدون گارد مقدار کامل در پنجرهٔ pending→TTL).
- **تست:** ۱۵ چک — رقابت واقعی thread (فقط ۱ عبور)، manual×auto، سریال هر دو، کرش→قفل آزاد، per-engine، remnant فوری/کامل-بدون لغو/صفر-بدون لغو.

## جمع کل رگرسیون (۱۷ suite)
**۳۹۵ چک سبز / ۰ ناموفق** (فازهای v9.4: 8=۱۵, 7=۱۳, 6=۱۴, 5=۱۹, 4=۲۶, 3=۱۷, 2=۲۰, 1=۶۰ = ۱۸۴ جدید + ۲۱۱ قبلی).

## عدم‌تغییر تأییدشده (بازبینی مستقل diff)
- ۴ فایل کد فقط تغییر یافت: `auto_trader.py`, `execution_sm.py` (فاز۱), `services/execution_service.py`, `services/risk_engine.py`.
- استراتژی/سایزینگ/PnL/بودجه byte-identical با v9.3: `compute_order`, `_signal_of`, `_perm_ok`, `_pnl_of`, `_position_value`, `budget_usdt`, `_equity`.
- `data/EW_INDEX_1d.csv` بازنویسی‌شده توسط تست‌ها → از پرستین بازیابی شد.

## ریسک‌های باقی‌مانده (صادقانه)
۱. R1 (pid=exit_api_id در margin exit fallback) — نیازمند راستی‌آزمایی مستندات واقعی endpoint؛ untouched. ۲. R3 (وضعیت Unknown سفارش ورود در ENTRY_SUBMITTED تا ابد) — اخصاص UNKNOWN_EXCHANGE_STATE در فاز بعدی. ۳. R5 (partial-exit residual) — طراحی Phase-6 هنوز ساده. ۴. re-mark اکسپوژر از دفتر است (value رکورد) نه قیمت لحظه‌ایِ همهٔ پوزیشن‌ها. ۵. stale_rate فقط برای نرخِ کش‌شده معنا دارد (per-call fetch در mock همیشه تازه است).
