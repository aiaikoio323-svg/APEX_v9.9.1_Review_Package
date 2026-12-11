# Final Acceptance Matrix — APEX v9.9.1 (2026-12-09)

معیارها (۲۸ شرط پرامپت PHASE 12) — وضعیت: **VERIFIED**

| # | معیار | مرجع | شاهد |
|---|---|---|---|
| 1 | Paper Exit نمی‌تواند پوزیشن پرنشده را ببندد | P0-1 | test_v991_phase1_paper_exit 3/0 |
| 2 | PnL خروج جزئی دقیقاً یک‌بار ثبت | P0-2 | همان + Fill Ledger |
| 3 | Fillها ماندگار + idempotent | P0-2 | record_fill PK→no-op ✔ |
| 4 | Paper به endpoint جهش صرافی نمی‌رسد | §۳ | source-check + NET_GUARD |
| 5 | Holdout reserve بازهٔ SEALED را قبل از پژوهش رد می‌کند | §6.1 | PHASE6 6.1 ✔ |
| 6 | تطبیق reservation/consumption دقیق | §6.2 | config_mismatch رد ✔ |
| 7 | JSON خرابی لجر → شکست یکپارچگی | §6.4 | corrupt_json_line ✔ |
| 8 | reservation هم‌زمان سریالیزه | §6.3 | ۲ پردازش → ۱ موفق ✔ |
| 9 | import/قفل Windows | §6.6 | شبیه‌سازی ImportError ✔ (native UNVERIFIED) |
| 10 | EOD پرتفوی قیمت مستند صحیح | P0-4 | Close آخرین کندل ✔ |
| 11 | curve[-1] == cash == metrics.final | P0-5 | triple invariant ✔ |
| 12 | متریک‌ها همه از همان دفتر | PHASE5 | test_v991_phase4 t4 ✔ |
| 13 | Stop/gap علّی صحیح | P0-6 | min/max بدترین ✔ |
| 14 | زمان‌بندی دادهٔ WFA/Backtest/Holdout هم‌خوان | § | existing suites سبز |
| 15 | Barrierها مسیرها را درست می‌شمارند | §7.4 | per-path flag ✔ |
| 16 | DSR مستقل معتبر | §7.2 | مرجع مستقل 1e-12 ✔ |
| 17 | T از رجیستری کامل | §7.3 | JSON پژوهش ✔ |
| 18 | استرس هزینه هم‌روش | §7.5 | همان bootstrap ✔ |
| 19 | Mark کهنه هرگز بی‌صدا trusted | §۸ | stale_block ✔ |
| 20 | Config Hash همهٔ تنظیمات رفتاری | §۹ | ۳۸ کلید ✔ |
| 21 | تست‌ها فایل Release را تغییر نمی‌دهند | §۱۰.۱ | hermetic فاز 9 ✔ |
| 22 | Runner env/شبکه را ایزوله | §۱۰.۲ | allowlist + NET_GUARD ✔ |
| 23 | py3.12.16 clean-env موفق | §۱۰.۴ | executor همین 3.12.16 ✔ |
| 24 | رگرسیون کامل بدون شکست بی‌توضیح | — | ۱۳۳۳/۰/۰/۰ ✔ |
| 25 | ZIP قابل‌تکرار/قابل‌حمل | §۱۱ | build resolver + MANIFEST واحد |
| 26 | هش فایل‌ها با مانیفست مرجع | §۱۱.۱ | PHASE12 12/0 ✔ |
| 27 | Auto-Live خاموش | قفل | dry_run قفل ✔ |
| 28 | Margin-Live خاموش | قفل | gated ValueError ✔ |

رگرسیون: ۱۳۳۳/۰/۰/۰ در ۶۱ suite (test_report.json همین بسته).
