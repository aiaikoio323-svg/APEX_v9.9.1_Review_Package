# جدول مسائل — APEX v9.9.1 (2026-12-09)

| ID | شدت | بازتولید | ریشه | فایل‌های تغییرشده | تست | نتیجه |
|---|---|---|---|---|---|---|
| P0-1 | بحرانی | سناریوی ممیز: Filled ناقص/بدون fill-px → بسته‌شدن غلط | fallback قیمت کارت/ورود به‌عنوان مدرک اجرا | auto_trader.py | test_v991_phase1_paper_exit.py | PASS |
| P0-2 | بحرانی | PnL خروج‌های جزئی گم می‌شد | PnL فقط از باقی‌مانده؛ بدون ledger fillها | auto_trader.py + persistence/store.py | همان (سناریو 100/30/20/50) | PASS |
| P0-3 | بحرانی | سه آزمایش عبور قفل holdout | SEALED late-check/no-mismatch/فیلتر JSON خراب | apex_holdout_ledger.py | test_v991_phase6_holdout.py | PASS 19/0 |
| P0-4 | بحرانی | EOD پرتفوی با Open (126.9/121.9) | مسیر exit عادی هم open_at برای reason=EOD | portfolio_engine.py | test_v991_phase4_eod.py | PASS 4/0 |
| P0-5 | بحرانی | curve[-1]≠cash (اختلاف 0.999) | نقطهٔ نهایی بعد از تسویه ثبت نمی‌شد | portfolio_engine.py | همان (triple invariant) | PASS |
| P0-6 | بحرانی | Stop پرتفوی ≠ تک‌نمادی | سیاست بدترینِ (stop,open) ناهم‌گانه بود | portfolio_engine.py/backtest_engine.py | همان t3 + فاز۴ قدیم | PASS |
| P0-7 | بحرانی | fcntl در Windows نیست | import بی‌قید fcntl | apex_holdout_ledger.py | test ۶.۶ (شبیه‌سازی) | PASS |
| §۳.۱/۳.۲ | آماری | DSR هم‌پوشان + T هاردکد | بازده هم‌پوشان/ثابت ۹۰/۱۰۸/۱۰ | research_v981_montecarlo.py | test_v991_phase7_stats.py | PASS 13/0 |
| §۳.۳ | آماری | barrier چندبار شمرده | counter هر گام افزایش | همان | همان (per-path) | PASS |
| §۳.۴ | آماری | استرس هزینه ≠ روش پایه | fallback به r معاملات مستقل | همان | همان (همان bootstrap) | PASS |
| §۴.۱ | کیفیت | تست فاز ۹ فایل Release را می‌نوشت | گزارش در HERE نوشته می‌شد | test_v99_phase9_data_quality.py | hermetic (hash before/after) | PASS |
| §۴.۲ | کیفیت | ۳ مانیفست متناقض | MANIFEST/V99/RELEASE_MANIFEST | build_v991_zip.py→build_v991_zip.py | بیلد واحد MANIFEST.json | PASS |
| §۴.۳ | کیفیت | Runner env بیش‌حد تغییر | setdefault LIVE/FILL سراسری | run_regression.py | test_v991_phase9_config.py | PASS 13/0 |
| §۴.۴ | کیفیت | Config hash ناقص | BEHAVIORAL_KEYS ناکامل | apex_config.py | همان | PASS |
| §۴.۵ | کیفیت | Mark کهنه بی‌هشدار | بدون سن/گزارش | portfolio_engine.py | stale_block + گزارش | PASS |
| §۶.۴.۶ | امنیت | توکن GitHub افشا | PAT فعال در ۲ کامیت | scripts خارج بسته | SECURITY (sanitize شد؛ revocation دستی) | MANUAL_ACTION_REQUIRED |

مجموع: ۱۵ مورد PASS + ۱ اقدام دستی (توکن).
