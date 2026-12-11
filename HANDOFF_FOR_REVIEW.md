# HANDOFF FOR REVIEW — APEX v9.6

## ۱) این بسته چیست

پاسخ کامل به ممیزی v9.5.1 با اجرای هفت‌گانهٔ توصیه‌شدهٔ خود ممیز
(امنیت → منبع حقیقت → Recovery → Idempotency → تطبیق → کنترل‌های
عملیاتی → تست). **جدول پذیرش ۹-سناریویی ممیز ملاک پیروزی است، نه
تعداد تست‌های سبز.**

هر ۹ سناریو در `test_v96_fault_injection.py` (FI-A1..A9) به‌صورت
قابل بازتولید اجرا و سبز است. راه اجرا:

```bash
cd APEX_v9_6
python test_v96_fault_injection.py          # ۴۶ چک — جدول پذیرش
python run_regression.py                     # ۳۹ suite؛ خروجی test_report.json
python pytest_collect_check.py               # ۴۳ suite؛ import بدون عوارض
```

## ۲) نقشهٔ تغییرات کد (فایل → مسائل ممیزی)

| فایل | موارد ممیزی پوشش‌یافته |
| --- | --- |
| `persistence/store.py` | P0-2(الف,ج,د) P1-1؛ lease؛ recovery_resolution؛ WAL؛ ماتریس انتقال |
| `services/execution_service.py` | P1-3 (FAILED/UNKNOWN تفکیک، هر خروج تعیین‌تکلیف)؛ §6 (ts آینده) |
| `auto_trader.py` | P0-2(ب) finalization؛ P0-3 probe با client_order_id؛ §4 reconcile با Adapter؛ §5 resolve_recovery؛ §7 گیت Live مرکزی؛ lease+quarantine در init |
| `apex_terminal_v7.py` | P1-2 (intent منطقی فرم)؛ §6 مهر قیمت؛ §7 گیت Live |
| `bale_bot.py` | P1-4 (/probe + /resolve)؛ stage در نامعلومی؛ UNKNOWN کاربر صادق |
| `apex_runner.py` | `--resolve-recovery` CLI |
| `.github/workflows/apex_trade.yml` | §9 continuity marker + گیت live با marker |
| `probe_matrix.py`/`verify_new_key.py` | P0-1 کلید حذف از سورس |
| `crypto_test_key.py` (جديد) | تولید کلید آزمایشی |
| `.gitignore` (جديد) | P0-1 ردیف ۴ ممیز |
| `test_v96_fault_injection.py` (جديد) | ۹ سناریو + FI-4/5/7/8 اصلاح‌شده |
| `pytest_collect_check.py` (جديد) | §8 collect تمیز |
| `run_regression.py` | §8 طبقه‌بندی تست‌ها + env صریح |
| `test_v9_engine_gates.py` | رفع flakeهای digest-reject (B/H/I) |

## ۳) اقدامات الزامی پیش از هر انتشار (امنیت)

ممیزی P0-1 هنوز کامل نیست بدون این دو قدم که فقط از سمت کاربر
قابل اجراست:

1. **چرخش کلید** از پنل نوبیتکس — رشتهٔ خصوصی در تاریخچهٔ Git
   (۶ کامیت) و ZIPهای قبلی بستهٔ review وجود دارد؛ حذف از نسخهٔ
   فعلی سابقه را نمی‌پاک می‌کند. **کلید را افشاشده فرض و باطل کن.**
2. **پاک‌سازی تاریخچهٔ Git** (پس از چرخش کلید، برای بهداشت):

```bash
pip install git-filter-repo
git filter-repo --replace-text replacements.txt
# replacements.txt: هر خط = <کلید-خصوصی-کامل>=>REMOVED و <کلید-عمومی-کامل>=>REMOVED
git push --force --all && git push --force --tags
```

بعد از force-push، همهٔ cloneهای محلی باید دوباره clone شوند.

## ۴) قرارداد منبع حقیقت (§10 ممیزی)

- **SQLite = system of record** (intents + رویدادهای ESM)؛
- snapshot در meta = فقط checkpoint؛
- engine_state.json / JSONL = نمای مشتق و لاگ انسانی؛
- **آخرین حقیقت سفارش عندالشک نزد صرافی است** — سیستم در
  ORDER_UNKNOWN می‌ایستد و با client_order_id همان سفارش را
  برمی‌گرداند.

## ۵) برای ممیزی بعدی — نقاط تأیید پیشنهادی

۱. `test_v96_fault_injection.py` را اجرا کن و `FI-A1..A9` را
   خط‌به‌خط با جدول پذیرش خودت مقایسه کن.
۲. برای ردیابی مستقل: `store.events()` را با seed سه‌transition
   ENTRY→POSITION→EXIT بزن؛ باید ASC برگرداند و `recover()` خروجی
   خالی بدهد (جدول ردیف ۳).
۳. `reconcile_probe()` با پاسخ واقعی Adapter
   (`{"order": {...}, "status": "ok"}`) — نباید هیچ `'str' object
   has no attribute 'get'` ببینی؛ Margin Open → position_open
   (ردیف ۷).
۴. دو Store روی یک دیرکتوری + یک intent_id — دقیقاً یک برنده
   (ردیف ۵). دو TradeEngine — دومی `__engine_lease__` قفل.
۵. `APEX_LIVE_ENABLED` را بردار و `dry_run=False` بده — گیت
   مرکزی به paper برمی‌گردد (§7).

## ۶) محدودیت‌های صادقانهٔ این بسته

- GUI روی Windows و هر سفارش واقعی صرافی — در این محیط
  آزمایش‌نشده باقی می‌مانَد.
- عدد ۹۹۱/۰ از رانر خود پروژه است (mock-only، بدون شبکه)؛ برای
  هر عدد، فرمان بازتولید در §1 آمده.
- Refactor بزرگ فایل‌های ~۲۴۰۰/~۱۵۰۰ خطی، طبق توصیهٔ خود ممیز،
  عمداً به بعد از سبز شدن ۹ معیار موکول شده.
