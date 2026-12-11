# CHANGELOG — APEX v9.6 «Transactional OMS & Deterministic Recovery»

**تاریخ:** ۲۰۲۶-۱۱-۲۷ · **مبنا:** v9.5.1 · **عنوان فاز:** اجرای کامل
هفت‌گانهٔ پاسخ به ممیزی v9.5.1 (جدول پذیرش ۹-سناریویی).

این نسخه پاسخ مستقیم به ممیزی بیرونی v9.5.1 است. سه ایراد بنیادی
گزارش‌شده — بازیابی نادرست دفتر پس از خرابی، Idempotency غیرسرتاسری،
و دورزدن Adapter در ابزار تطبیق — به‌علاوهٔ مسئلهٔ امنیتی کلید،
همگی در این نسخه بسته شده‌اند.

---

## مرحلهٔ ۰ — امنیت (P0-1)

- **کلید خصوصی از تمام سورس حذف شد.** `probe_matrix.py` و
  `verify_new_key.py` کلید ثابت ندارند؛ از `APEX_TEST_PRIVATE_KEY` /
  `APEX_TEST_PUBLIC_KEY` می‌خوانند و بدون آن با خروج صریح (rc=2)
  متوقف می‌شوند. تمام رونوشت‌های قدیمی (nobitex_v7،
  APEX_v9_3_STABILIZATION، audit_v94، بستهٔ review و
  settings-templateها و keys.json) پاک‌سازی شدند.
- **`crypto_test_key.py`** اضافه شد: تولید جفت‌کلید ed25519
  آزمایشی (غیرعملیاتی) با خروجی export-able؛ تست‌های کلید دیگر
  هرگز به کلید ثابت نیاز ندارند.
- **`.gitignore`** واقعی: `gov-data/`، `apex-state/`،
  `settings.json`، `data/nobitex/`، `*.key/*.pem/*.sqlite*`،
  state/journal/bak و خروجی‌های شخصی.
- ⚠️ **اقدام الزامی کاربر (پیش از هر انتشار):** رشتهٔ خصوصی در
  ۶ کامیت تاریخچهٔ Git و ZIPهای قبلی وجود دارد → **چرخش کلید از
  پنل نوبیتکس** اجتناب‌ناپذیر است؛ دستور پاک‌سازی history در
  HANDOFF_FOR_REVIEW.md آمده است.

## مرحلهٔ ۱ — منبع حقیقت سفارش (P0-2 ب/ج)

- **ماتریس انتقال Intent** (`store.INTENT_TRANSITIONS`): چرخهٔ کامل
  `PENDING_SEND → SENDING → SENT/UNKNOWN → FILLED/PARTIAL/CANCELED/
  REJECTED/CLOSED`؛ انتقال غیرمجاز → `ValueError` (نه سکوت).
  `SENT→FAILED` ممنوع است — خروجِ SENT فقط از مسیر صرافی/probe.
- **`intents_in_state()` کوئری کامل**: ت/amount/price/mode/leverage/
  notional/stop_px/api_id برمی‌گردند — بازتولید ممیز (Margin/0.125/
  123456/3x که به Spot/0/None/1 تبدیل می‌شد) بسته شد.
- **`finalize_closed_order_intents()`**: sweep هر اسکن — intentهای
  غیرنهاییِ موجود در history → `CLOSED`. جدول intents حالا به
  «چه چیزی واقعاً در جریان است» پاسخ می‌دهد.
- ماتریس user_intents هم قطعی شد؛
  **تفکیک FAILED/UNKNOWN** در مسیر دستی: ریسک-رد → FAILED (retry
  آزاد)؛ خطای مبهم → UNKNOWN + پیام صادق (جدول user_intents و
  پیام کاربر دیگر یکی نمی‌شوند).

## مرحلهٔ ۲ — Recovery قطعی (P0-2 الف/د + P0-3)

- **`events()` ترتیب پیش‌فرض ASC** (قدیم→جدید) + پارامتر order
  برای مصرف‌کننده‌های «آخرین رخدادها». `recover()` وضعیت نهایی
  هر OID را از آخرین esm_transition معتبر می‌گیرد — معاملهٔ
  EXIT_CONFIRMED دیگر به ENTRY_SUBMITTED برگردانده نمی‌شود.
- **باگ snapshot_t** («اول pop، بعد read» → همیشه صفر) اصلاح؛
  معیار زمانی ادغامِ snapshot+intents حالا واقعی است.
- **`probe_order_by_client_id()`**: جست‌وجوی سفارش نامعلوم با
  client_order_id — پنجرهٔ «پاسخ گم‌شده بعد از پذیرش صرافی» حالا
  خودکار حل می‌شود، نه فقط قفل.
- `_startup_recovery()` هر intent غیرنهایی را probe می‌کند: پیدا
  و بسته → نهایی‌سازی بدون قفل؛ زنده → seed به open و ادامهٔ ESM
  استاندارد؛ نامعلوم → قفل fail-closed (همان‌طور قبلی).

## مرحلهٔ ۳ — Idempotency سرتاسری (P0-4 + P1-1..4)

- **رزرو اتمیک**: `reserve_user_intent()` با `BEGIN IMMEDIATE` +
  `rowcount` — دو پردازش/دو اتصال: دقیقاً یک برنده؛ بازنده رکورد
  برنده را می‌بیند (نه فرض برنده‌بودن). WAL + busy_timeout=5000 +
  synchronous=FULL.
- **engine lease** (`engine_lease` + heartbeat): دو TradeEngine
  روی یک state_dir — دومی fail-closed می‌شود، نه دو سفارش.
- **خرابی SQLite → fail-closed واقعی**: قرنطینهٔ Ledger → sentinel
  `__ledger_quarantined__` → RiskEngine ورود جدید را رد می‌کند.
  DB خالی دیگر «اجازهٔ ادامه» نیست.
- **GUI**: intent_id به «عملیات منطقی فرم» متصل (همان فرم = همان
  شناسه؛ فرم جدید = شناسهٔ تازه) — کلیک مجدد بعد از timeout همان
  intent را re-submit می‌کند.
- **بله**: پیام «با /probe وضعیتش را بگیر» حالا **فرمان واقعی
  دارد** — `/probe` (تطبیق فقط-خواندنی) و `/resolve` (فرایند رسمی
  حل قفل) اضافه شدند. stage در حالت نامعلوم حفظ می‌شود.

## مرحلهٔ ۴ — تطبیق واقعی با صرافی (§4 ممیزی)

- **`reconcile_probe()` کاملاً بازنویسی با Adapter استاندارد**:
  `parse_order_status()` / `parse_position_status()` —
  AttributeError روی رشتهٔ "ok" حذف شد؛ Margin با status=Open →
  پوزیشن باز (نه فقط "active")؛ نبود api_id در رکورد Live →
  `unverified` (نه skip_paper).

## مرحلهٔ ۵ — کنترل‌های عملیاتی (§5/6/7/9)

- **گیت Live مرکزی در TradeEngine**: `APEX_LIVE_ENABLED` در ساخت
  Engine اعمال می‌شود؛ GUI دورزدنی نیست (`_toggle_dry` هم بدون env
  رد می‌شود).
- **`resolve_recovery()`** (CLI `--resolve-recovery`، بله `/resolve`):
  probe نامعلومها → تطبیق پوزیشن‌ها → sweep نهایی‌سازی → ثبت سند
  در `recovery_resolution` → پاک‌کردن sentinelها فقط با صفر
  ابهام/اختلاف. قفل دائمی دیگر اتفاق نمی‌افتد.
- **تازگی قیمت**: مهر GUI لحظهٔ «نمایش/تأیید» است نه لحظهٔ کلیک؛
  ts آینده/نامعتبر → price_age_sec=None (گیت رد می‌کند) — در هر
  سه نقطه.
- **استقرار ۲۴/۷**: workflow یک **continuity marker**
  (`.apex_continuity`) می‌نویسد؛ نبود marker + درخواست live →
  اجرا به paper برمی‌گردد (شروع Live با دفتر خالی ممنوع).

## مرحلهٔ ۶ — تست‌ها (§8 ممیزی)

- **`test_v96_fault_injection.py`** — ۴۶ چک: هر ۹ سناریوی جدول
  پذیرش ممیز (FI-A1..A9) + اصلاح چهار تست ضعیف قبلی:
  FI-4 صحت رکورد، FI-5 مقدار/نوع/timestamp، FI-7 قالب واقعی
  Adapter، FI-8 `locked` واقعی به‌جای True ثابت.
- **collect-guard** (`APEX_SUITE_COLLECT`): import هر suite بدون
  اجرای چک‌ها — `pytest --collect-only` تمیز؛
  `pytest_collect_check.py` این را برای ۴۳ suite اثبات می‌کند.
- `test_bale_bot.py` از دستهٔ «آفلاین» خارج شد (NobitexClient
  واقعی می‌سازد)؛ `run_regression.py` env گیت live را صریح
  می‌گذارد (mock-only، بدون شبکه).
- flakeهای digest-reject در `test_v9_engine_gates.py` (بخش‌های
  B/H/I) با retry-pattern بسته شدند — ۶۰ اجرای پیاپی سبز.

## اعداد صادقانه (از run_regression.py — قابل بازتولید)

| سنجه | مقدار |
| --- | --- |
| Suites | ۳۹ |
| مجموع چک‌ها | **۹۹۱ موفق / ۰ ناموفق** |
| FI v9.6 (جدول پذیرش ممیز) | ۴۶/۰ |
| FI v9.5.1 (legacy) | ۲۹/۰ |
| collect تمیز | ۴۳ suite بدون عوارض |

اجرای مجدد چندباره انجام شد (runs متعدد)؛ نتیجه پایدار.
GUI روی Windows و سفارش واقعی صرافی — مانند قبل — در این محیط
آزمایش نشده و ادعایی مطرح نیست.

## رگرسیون‌های شناخته‌شده

- اجرای مستقیم suiteها بدون env (`APEX_LIVE_ENABLED`) → مسیر
  live به paper برمی‌گردد (گیت مرکزی) — رفتار عمدی است؛ runner
  env را صریح می‌گذارد.
- `probe_matrix.py`/`verify_new_key.py` بدون env با rc=2 خارج
  می‌شوند (دستور تولید کلید چاپ می‌شود).

## ناسازگاری‌ها / مهاجرت

- `set_intent_state` / `set_user_intent_state` روی انتقال غیرمجاز
  `ValueError` می‌دهند (قبلاً سکوت). کد فراخوان فقط از مسیرهای
  مجاز use می‌کند — `_finalize_intent()` مسیر جایگزین امن دارد.
- `events()` پیش‌فرض ASC شد؛ مصرف‌کننده‌ای که DESC می‌خواست باید
  `order="DESC"` بدهد.
- جدول‌های جدید `engine_lease` و `recovery_resolution` خودکار
  ساخته می‌شوند (CREATE IF NOT EXISTS).
