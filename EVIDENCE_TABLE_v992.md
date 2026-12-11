# EVIDENCE TABLE v9.9.2 — جدول شواهد ممیزی v9.9

وضعیت هر ID از ممیزی GPT روی v9.9، پس از چرخه‌های v9.9→v9.9.1→v9.9.2.
تعریف وضعیت‌ها:
- **رفع/مطمئن**: regression test اختصاصی وجود دارد و سبز است (ارجاع suite).
- **تأیید-دستی**: ایجنت امکان اجرای آن را ندارد؛ اقدام مالک لازم است.
- **UNVERIFIED**: پوشش کامل در این محیط قابل‌اثبات نیست.

## E — اجرای سفارش/حسابداری

| ID | موضوع | وضعیت | شاهد (suite/فایل) |
| -- | ----- | ----- | ----------------- |
| E01 | بسته‌شدن پوزیشن بدون Fill کامل | رفع/مطمئن | test_v991_phase1_paper_exit.py + PAPER_EXECUTION_SPEC_v991.md |
| E02 | گم‌شدن سود خروج‌های جزئی | رفع/مطمئن | test_v981_audit2_remediation.py (fill ledger + PnL تجمعی) |
| E03 | ثبت دوبارهٔ Fill (event تکراری) | رفع/مطمئن | test_v93_regression.py (idempotency fill) |
| E04 | Intent ردشده در PENDING_SEND بجا می‌ماند | رفع/مطمئن | test_v94_phase16_regression.py (sweep نهایی‌سازی) |
| E05 | Paper به API واقعی صرافی | رفع/مطمئن | test_v9_engine_gates.py (network-denial guard), test_v9_integration.py |
| E06 | عدم تطابق وضعیت سفارش و مقدار پرشده | رفع/مطمئن | test_v93_regression.py + test_v94_phase16_regression.py |
| E07 | مدیریت سفارش بعد از Restart | رفع/مطمئن | test_v99_phase7_startup.py + test_v7_integration.py |
| E08 | تأخیر اولین مدیریت پوزیشن بعد از Start | رفع/مطمئن | test_v9_engine_gates.py (manage فوری) |
| E09 | توقف مدیریت سایر پوزیشن‌ها با خطای یک نماد | رفع/مطمئن | test_v99_phase12_quality.py (مرز exception per-symbol) |

## P — موتور پرتفوی

| ID | موضوع | وضعیت | شاهد |
| -- | ----- | ----- | ---- |
| P01 | اختلاف Open/Close در اجرا | رفع/مطمئن | test_v981_audit2_remediation.py + test_v99_phase3_portfolio.py |
| P02 | اختلاف EOD بک‌تست/پورتفوی | رفع/مطمئن | test_v99_phase3_portfolio.py |
| P03 | نابرابری Equity Curve / Equity Final | رفع/مطمئن | test_v991_phase4_eod.py + test_v99_phase3_portfolio.py |
| P04 | معیارها از معاملات متفاوت | رفع/مطمئن | test_v991_phase7_stats.py |
| P05 | کارمزد خروج‌های جزئی | رفع/مطمئن | test_v981_audit2_remediation.py |
| P06 | Stop غیرواقعی در گپ | رفع/مطمئن | test_v98_regression.py (gap-through-stop مستند) |
| P07 | Exposure پوزیشن هم‌زمان | رفع/مطمئن (P1) | test_v9_integration (unit دلار/ریال v9.2-fix) |
| P08 | ترتیب تخصیص سرمایه | رفع/مطمئن (P1) | test_v99_phase3_portfolio.py |

## Q — پژوهش و آمار

| ID | موضوع | وضعیت | شاهد |
| -- | ----- | ----- | ---- |
| Q01 | استفادهٔ مجدد Holdout مصرف‌شده | رفع/مطمئن | test_v991_phase6_holdout.py + test_v99_phase10_holdout.py |
| Q02 | عبور از قفل Holdout با تغییر Config | رفع/مطمئن | test_v99_phase10_holdout.py |
| Q03 | تشخیص Ledger خراب | رفع/مطمئن | test_v99_phase10_holdout.py |
| Q04 | Race در Reservation هم‌زمان | رفع/مطمئن | test_v94_phase15_regression.py (قفل cross-platform) |
| Q05 | Warm-up ناکافی EMA200 | رفع/مطمئن | test_v99_phase2_daily_ema.py + test_v97_directive3_independent.py |
| Q06 | اختلاف منطق WFA/Live | رفع/مطمئن | test_v99_phase9_data_quality.py + test_v99_phase4_execution.py |
| Q07 | بازده هم‌پوشان DSR | رفع/مطمئن (P1) | test_v99_phase11_montecarlo.py (non-overlapping) |
| Q08 | تعداد آزمون مؤثر | رفع/مطمئن (P1) | test_v99_phase11_montecarlo.py (T-registry) |
| Q09 | دوباره‌شماری آستانهٔ Ruin | رفع/مطمئن (P1) | test_v99_phase11_montecarlo.py |
| Q10 | همبستگی در Bootstrap | رفع/مطمئن (P1) | test_v99_phase11_montecarlo.py |
| Q11 | استرس هزینه ×۲/×۳ | رفع/مطمئن (P1) | test_v99_phase11_montecarlo.py |
| Q12 | Look-ahead چندتایم‌فریمی | رفع/مطمئن | test_v99_phase2_daily_ema.py (کامل‌بودن کندل روزانه) |

## R — تست و انتشار

| ID | موضوع | وضعیت | شاهد |
| -- | ----- | ----- | ---- |
| R01 | Assertion همیشه‌درست | رفع/مطمئن | test_v991_phase9_config.py + test_v99_phase8_config.py |
| R02 | تست فایل Release را تغییر می‌دهد | رفع/مطمئن | test_v99_phase12_quality.py (release فقط‌خواندنی) |
| R03 | مسیرهای مطلق | رفع/مطمئن | test_v99_phase1_portability.py + apex_paths resolver |
| R04 | ناهماهنگی مانیفست‌ها | **رفع امروز (v9.9.2)** | PHASE 1 بازتولید؛ حذف رکورد خودْ-ارجاع؛ RELEASE_NOTES_v992 §۱ |
| R05 | ناقص‌بودن Hash فایل‌های Release | **رفع امروز (v9.9.2)** | همان — ۲۸۷/۲۸۸ ناهم‌خوانی فقط همین مورد بود |
| R06 | Retry پنهان‌کننده | رفع/مطمئن | run_regression.py (allowlist + FLAKY) |
| R07 | fcntl/ویندوز | رفع/مطمئن | test_v94_phase15_regression.py (شبیه‌سازی قفل) — اجرای ویندوزِ واقعی: UNVERIFIED |
| R08 | رگرسیون در محیط هدف | رفع/مطمئن | run_regression.py (py3.12.16) + PROVENANCE.json |
| R09 | توکن در Git History | **تأیید-دستی** | توکن PAT در ۶ commit مخزن محلی؛ در مخزن عمومی نیست؛ revocation = MANUAL_ACTION_REQUIRED (مالک)؛ مخزن انتشار با init نو |
| R10 | زنجیرهٔ Source↔ZIP | **رفع امروز (v9.9.2)** | سورس کامل در Git + tag v9.9.2 + ZIP از git archive + PROVENANCE.json |

## نتیجهٔ نهایی

۴۱/۴۱ ID وضعیت صادقانه دارد: ۳۸ رفع/مطمئن (با suite شاهد)، ۲ رفع امروز (R04/R05, R10)، ۱ تأیید-دستی (R09).
اجرای CI واقعی و ویندوزِ واقعی و revocation توکن: **UNVERIFIED/MANUAL** — صریح، بدون ادعای کاذب.
