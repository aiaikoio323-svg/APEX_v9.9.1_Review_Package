# گزارش تست APEX v9.9

## suiteهای جدید (هر فاز یک فایل مستقل)

| suite | چک‌ها | پوشش |
|---|---|---|
| test_v99_phase1_portability | 8 | resolver ۴-حالته + بارگذاری از ZIP منتقل‌شده |
| test_v99_phase2_daily_ema | 16 | EMA علّی: lookahead/هم‌ارزی/گپ/None-gate |
| test_v99_phase3_portfolio | 18 | قیمت اجرا open/MTM close/دفتر/invariant/رد صریح/EOD |
| test_v99_phase4_execution | 11 | گپ استاپ/m+1 مفقود/اولویت استاپ/تطابق رکورد-منحنی |
| test_v99_phase5_short_unify | 15 | SHORT+LONG باز → بستن (live==bt)؛ شورت خالی رد |
| test_v99_phase6_paper | 22 | چهار-وضعیتی/Intent نهایی/انکار شبکه/لغو داخلی |
| test_v99_phase7_startup | 10 | چرخهٔ اول <۵s + مرز exception هر پوزیشن |
| test_v99_phase8_config | 11 | hash ۲۷ کلید + fail-fast نامعتبر |
| test_v99_phase9_data_quality | 22 | گپ/تکراری/null/سیاست pause + گزارش واقعی |
| test_v99_phase10_holdout | 17 | زنجیره/دستکاری/SEALED/قفل فایل هم‌زمان |
| test_v99_phase11_montecarlo | 15 | بازده‌های هم‌زمان/DSR رجیستری/تکرارپذیری |
| test_v99_phase12_quality | 12 | مانيفست/UNVERIFIED/رانر امن/تاوتولوژی صفر |

مجموع چک‌های جدید v9.9: **۱۷۷** — همه سبز.

## رگرسیون قدیمی

همهٔ suiteهای قبلی (v93…v981) پس از مهاجرت به قرارداد v9.9 سبزند؛
سه مورد نیازمند مهاجرت بودند که انجام شد (ریشه‌ها در CHANGELOG).
