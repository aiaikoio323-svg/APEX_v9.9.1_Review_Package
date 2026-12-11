# APEX v9.5 — سند تحویل نهایی برای بازبینی مستقل (Handoff for Review)

> این سند مرجعِ یکپارچه برای کسی است که کد را ندیده و می‌خواهد سریع و دقیق
> بفهمد «چه چیزی وجود دارد، کجاست، چه پشتوانه‌ای دارد و چه چیزهایی هنوز
> محدود است». همهٔ اعداد این سند از اجرای واقعی امروز (۲۰۲۶-۱۱-۲۶) و
> گزارش JSON رگرسیون آمده‌اند — نه برآورد.

## ۱) چیستی و وضعیت در یک نگاه

APEX یک ربات معاملهٔ خودکار کریپتو روی صرافی Nobitex است (اسپات +
تعهدی/margin، نماد BTCUSDT و مشابه). سه رابط کاربر دارد: GUI دسکتاپ
(`apex_terminal_v7.py`)، ربات بله (`bale_bot.py`) و CLI headless
(`apex_runner.py`).

| سنجه | مقدار |
| --- | --- |
| نسخه | **9.5.1-execution-integrity** (فاز بستن یافته‌های ممیزی v9.5) |
| مسیر کد | `work_v94/APEX_v9_4_PHASE1/` (۸۰+ ماژول `.py`) |
| فازهای تکمیل | ۲۴ فاز remediation/hardening + فاز 9.5.1 (Execution Integrity) |
| تست | **۹۰۸–۹۴۵ چک موفق / ۰ ناموفق در ۳۸ suite** (عدد از runner؛ واریانس فقط از چک‌های شرطی digest تصادفی paper_fill — fail همیشه ۰؛ ۵ اجرای پشت‌سرهم داخل بستهٔ unpack تازه تأیید شد) + **۲۹ چک fault-injection** (`test_v951_fault_injection.py`) |
| pytest | `--collect-only` بدون INTERNALERROR (همهٔ sys.exitها گارد) |
| مستندات | ۲۱ CHANGELOG فاز + `CHANGELOG_v9_5_1.md` + `docs/` |
| گزارش تست | `test_report.json` (خروجی ماشینی runner؛ اعداد از همین فایل) |

> **v9.5.1 — واکنش به ممیزی بیرونی**: تمام ۱۱ یافتهٔ ممیزی v9.5
> (P0-1/2/3، P1-1 تا P1-4، P2ها و ایرادهای تست‌infra) مستقل
> تأیید و در کد بسته شدند؛ رفع هر مورد با تست بازتولید
> (fault-injection) اثبات شده است. جزئیات: `CHANGELOG_v9_5_1.md`.

**حالت پیش‌فرض ایمن**: dry-run روشن؛ live فقط با `APEX_LIVE_ENABLED=1`؛
بدون کلید API برنامه با پیام تمیز خارج می‌شود، نه کرش.

## ۲) نقشهٔ کد — فایل‌های اصلی و نقششان

```
auto_trader.py            (2342 خط)  TradeEngine: چرخهٔ اسکن/ورود/خروج،
                                      place_manual، reconcile_probe، ESM درایو
services/execution_service.py (831)  هستهٔ اجرا: submit_guard، intent_id
                                      idempotency، قفل per-engine، paper adapter
services/risk_engine.py      (319)  ریسک مستقل: سقف/توقف/تازگی قیمت/roll-up
persistence/store.py         (353)  لجر SQLite: intents، snapshot، meta، events
execution_sm.py              (283)  ماشین حالت اجرا (ENTRY→POSITION→EXIT)
nobitex_client.py            (594)  سمت صرافی: rate-limit، order_status،
                                      wallets، positions
apex_terminal_v7.py         (1478)  GUI (فارسی/راست‌چین) — دستی/پوزیشن/ویزارد
bale_bot.py                 (687)   ربات بله — گفتگوی تأیید سفارش
apex_runner.py              (354)   CLI: --once/--daemon/--status/--probe
data_hub.py                  (281)  تجمیع قیمت/موجودی
```

## ۳) چه کار شد — خط داستانی ۲۴ فاز در شش سرفصل

### ۳.۱ — امنیت اجرا و تراکنش‌ها
- **P0-1** ریسک بعد از restart دوباره وصل می‌شود (`_load_state` به‌جای
  بازسازی، **in-place update** — ریسک سقف/توقف از state واقعی دوباره می‌خواند).
- **P0-2** گیت تازگی قیمت: ورود افزایش‌دهنده در Live با قیمت بدون مهر →
  رد قطعی `stale_price_unknown`؛ خروج (CLOSE) و paper آزاد — «اصل خروج آزاد».
- **P0-3** recovery fail-closed: startup/ledger شکست‌خورده →
  `RECOVERY_REQUIRED`، ورود جدید بلوکه، خروج ادامه دارد.
- **P0-4** چرخهٔ کامل سفارش (ثبت→پرشدن→گارد→خروج→تأیید→restart) تست می‌شود.

### ۳.۲ — idempotency سه‌لایه (فازهای ۲۲–۲۴)
1. **قفل per-engine** (`submit_guard`): هم‌زمانیِ دو submit → duplicate.
2. **پنجرهٔ امضای ۳۰s** (`manual_recent`): دوبار-کلیک/ارسال مجدد همان
   امضا → duplicate. نرمال‌سازی «MKT» برای قیمت لحظه‌ای (فاز ۲۴ — باگ
   کشف‌شده در حین کار: دو submit لحظه‌ای عملاً dedupe نمی‌شدند).
3. **intent_id صریح (TTL 120s، ماندگار در ledger)**: GUI هر کنش تأییدشده
   `gui-<rand16>` می‌سازد؛ بله در گفتگو `bale-<rand16>` تولید و در
   «تأیید» مصرف می‌کند؛ re-send همان intent → **بازپخش نتیجه** نه سفارش دوم.
- **P0-2b**: live بدون RiskEngine → `risk_engine_unavailable` → رد.

### ۳.۳ — چرخهٔ عمر و راستی‌آزمایی
- ESM (`execution_sm.py`): ENTRY_SUBMITTED→PENDING→POSITION_OPEN→EXIT؛
  گاردِ «مقدار واقعاً پرشده» ثبت می‌شود (باگ v9.2: گارد مقدار کامل روی
  سفارش اجرا نشده — رفع شد).
- `_reconcile_orders` (درایور نوشتن): لغو/رد→CLOSE، پرشدگی جزئی+TTL→قفل،
  Filled→position_id+گارد.
- **فاز ۲۴-B `reconcile_probe()`** (درایور فقط-خواندنی): `--probe` CLI —
  verdict هر سفارش/پوزیشن از صرافی، mismatch گزارش؛ **هیچ سفارشی ارسال
  نمی‌شود، state دست نمی‌خورد** (در تست با مقایسهٔ JSON قبل/بعد اثبات).
- منبع حقیقت state: snapshot JSON + لجر SQLite (آینه) —
  `rebuild_state` پس از گم شدن JSON کار می‌کند (تست سبز).

### ۳.۴ — UI/UX و دسترس‌پذیری
- GUI فارسی/راست‌چین با ویزارد مجوزها، پنل دستی (خرید/فروش/اهرم/قیمت)،
  جدول پوزیشن‌ها با استاپ/تریل ATR.
- بله: گفتگوی تأیید دو-مرحله‌ای، mirror دستورها، advice های آموزشی.
- daily_reporter / portfolio_advisor / data_hub آفلاین-تست.

### ۳.۵ — تست و زیرساخت
- ۴۱ فایل `test_*.py`؛ **pytest-safe** (هر suite standalone هم اجرا می‌شود)؛
  runner یکپارچه با JSON report؛ `test_common_v94` با patch گیت تهران تا
  تست‌ها ساعت/روز مستقل باشند.
- fuzz/soak: `fuzz_v94_phase10_soak.py` (fault-injection در لبهٔ صرافی).
- mock client کامل (wallets/stats/ohlc/orders/positions) — بدون شبکه.

### ۳.۶ — عملیات
- `docs/SECRET_MANAGEMENT.md` (کلیدها از env/settings، هرگز در کد)؛
  rate-limit per-endpoint؛ tehran market gate برای ورود خودکار؛
  critical_alert برای خروج اضطراری رد‌شده.

## ۴) پشتوانه: چه چیزهایی واقعاً تست‌شده و سبزند

از `RELEASE_MANIFEST.json` (۱۴ قابلیت verified) — نمونهٔ کلیدی:

| قابلیت | پشتوانهٔ تست |
| --- | --- |
| بازپخش intent_id (همان oid، بدون سفارش دوم) | `test_v94_phase24_regression.py` A |
| MKT-normalization dedupe ۳۰s | همان suite B |
| probe فقط-خواندنی (state ثابت، بدون cancel) | همان suite C |
| خطای API در probe → error نه کرش | همان suite D |
| stale_price_unknown در Live بدون مهر | suiteهای فاز ۲۲ |
| rebuild_state از لجر | suiteهای فاز ۲۰–۲۱ |
| چرخهٔ کامل + توقف/ریستارت | suiteهای فاز ۱۵–۲۳ |

## ۵) محدودیت‌های صادقانه (unverified / known)

سه چیز که Manifest صریحاً «unverified» شمرده — به GPT بگویید این‌ها را
نپذیرد به‌عنوان «تست‌شده»:

1. **SQLite هنوز آینه است نه منبع یگانه** — runtime منبع JSON است؛
   snapshot SQLite برای بازیابی میرور می‌شود (مهاجرت کامل باقی است).
2. **probe با کلید واقعی صرافی یک‌بار اجرا نشده** — موتور probe با mock
   کامل تست شده؛ اجرای واقعی نیاز به کلید API دارد.
3. **سناریوهای GUI روی ویندوز/شبکه‌قطع** — سمت منطق تست شده، نه خود
   Tkinter در محیط هدف.

بقیه در فیلد `known_limitations` مانیفست — از جمله: intent بله پس از
TTL 120s اگر دوباره تأیید شود سفارش جدید می‌سازد (by design)، و
`_evaluate` برای موتورهای paper بدون ریسک `Approval.yes()` سازگار می‌ماند.

## ۶) برای بازبین (GPT) — از کجا شروع کن

1. این سند را بخوان؛ 2. `README.md` (۳ دقیقه)؛ 3. اگر عمیق می‌خواهی:
   `docs/ARCHITECTURE_CURRENT.md` سپس `PHASE22/23/24_CHANGELOG.md`؛
   4. برای شکی در درستی اعداد: `python3 run_regression.py` →
   `test_report.json` — عدد باید ۶۹۱/۰/۲۹ باشد؛ 5. یک نمونهٔ کد:
   `services/execution_service.py` (امضاهای submit، intent replay،
   MKT normalization همه با کامنت فارسی و ارجاع فاز).

## ۷) دعوت صریح به چالش

این بسته ادعایی دارد که «مسیر دستی GUI/بله/CLI یکسان است و idempotency
سه‌لایه دارد». محل‌های طبیعی برای شک‌کردن: مسیر قیمت None با مهر نادرست،
re-send بعد از TTL اما قبل از پاک‌شدن لجر، رفتار probe روی سفارش
PartiallyFilled با filled>0 در دفتر. اگر جایی ادعا و کد نمی‌خوانند، این
همان چیزی است که باید گزارش شود.
