# OPERATIONS v9.9 — راه‌اندازی، اجرا و واژه‌نامهٔ وضعیت (دستور ۶)

## ۱) راه‌اندازی سریع

```bash
# پیش‌نیاز: Python 3.12+ (مستند به تست), pip, venv
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # فقط stdlib + requests
python3 run_regression.py                 # رگرسیون کامل (همهٔ suiteها)
python3 apex_terminal_v7.py               # ترمینال کاربر
python3 apex_runner.py                    # اجرای دستی یکبار
```

**قواعد عملیاتی غیرقابل‌مذاکره:**
- گیت live پیش‌فرض **خاموش** است؛ `APEX_LIVE_ENABLED=1` فقط برای
  مسیر mock در تست‌ها ست می‌شود. سفارش واقعی ارسال نمی‌شود.
- مارجین live **بسته** (fail-closed در `validate`): `mode=margin` +
  `dry_run=False` → `ValueError`.
- holdout ‏SEALED است: بازهٔ 2025-01→2026-11 قابل اجرای دوباره نیست؛
  نتایج فقط از `holdout_ledger.jsonl` (هش‌زنجیره) خوانده می‌شوند.
- داده: فقط از resolver مرکزی `apex_paths.resolve_data_dir()`؛ هیچ
  مسیر مطلقی در کد توزیع نیست.

## ۲) فرمان‌های کلیدی

| فرمان | کار |
|---|---|
| `run_regression.py` | رگرسیون کامل + test_report.json |
| `run_regression.py --only 1,6` | زیرمجموعهٔ فازها |
| `python3 research_v981_holdout.py` | خواندن نتایج SEALED از لجر |
| `python3 research_v981_montecarlo.py` | MC بازده‌های هم‌زمان + DSR |
| `python3 build_v99_zip.py` | بیلد ZIP + MANIFEST SHA256 |

## ۳) واژه‌نامهٔ وضعیت سخت‌گیرانه (Strict Status Vocabulary)

هر سند/گزارش فقط از این واژه‌ها استفاده می‌کند — ممنوع:
"بسیار خوب"، "تقریباً کامل"، "به‌نظر درست":

| وضعیت | معنی دقیق | شاهد لازم |
|---|---|---|
| **PASS** | همهٔ چک‌های suite در اجرای دوباره‌پذیر سبز | خط نتیجه + rc=0 |
| **FAIL** | ≥۱ چک ناموفق | خط نتیجه + عدد |
| **BROKEN** | crash/exit≠0 (حتی پس از خط نتیجه) | rc |
| **UNVERIFIED** | exit=0 بدون خط نتیجهٔ عددی | rc (v9.9 رانر) |
| **SKIP** | کلید/محیط موجود نیست | "⏭" در خروجی |
| **SEALED** | بازهٔ آزمون مهر شده؛ اجرای دوباره ممنوع | لجر هش‌زنجیره |
| **LOCKED** | قفل عملیاتی فعال (live/margin) | کد گیت |
| **NOT-AUDITED** | مدعی عملیاتی نشده؛ تأیید اجرا نشده | — |

## ۴) فایل‌های وضعیت و مسئول مستند

| فایل | مسئولیت |
|---|---|
| `RELEASE_NOTES_v9_9.md` | نسخه + جدول فازها + SHA256 |
| `CHANGELOG_v9_9.md` | تغییرات دقیق per-module |
| `KNOWN_ISSUES_v9_9.md` | محدودیت‌ها — هیچ ادعایی بدون این فایل |
| `ACCEPTANCE_v9_9.md` | ۲۷ شرط + شاهد هر شرط |
| `PHASE12_TEST_REPORT.md` | جدول suiteها + تعداد چک |
| `SECURITY_v9_9.md` | یافته‌های امنیتی + اقدام‌ها |
| `DATA_QUALITY_REPORT.md` | کیفیت داده + سیاست گپ |
| `OPERATIONS_v9_9.md` | همین فایل |
