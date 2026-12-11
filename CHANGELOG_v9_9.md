# CHANGELOG v9.9

اصلاحات ممیزی سوم — ۱۲ فاز؛ مهم‌ترین‌ها:

- apex_paths.py (جدید): resolver مرکزی؛ حذف دو-منبعیِ data/ قدیمی
- daily_regime_series/regime_at (هسته): EMA200 علّی یک‌بار + نگاشت
- portfolio_engine: بازطراحی کامل — قیمت اجرا open+اسلیپیج، MTM
  close تکمیل‌شده، دفتر پرتفوی §3.2، rejections، invariant err<1e-6
- backtest_engine: §4.6 m+1>=n → break (قیمت ساختگی ممنوع)؛ §4.4
  استاپ=min/max(open,stop)؛ golden/داده resolver
- auto_trader: SHORT→CLOSE_LONG (submit_close_position)؛ گارد/لغو/
  retry paper داخلی (PG)؛ _manage_one مرز exception؛ startup فوری؛
  config_hash در state؛ data_gap_h گیت
- execution_service: intent نهایی (REJECTED/CANCELED/FAILED)؛
  submit_close_position؛ paper_cancel داخلی
- apex_config: BEHAVIORAL_KEYS ۲۷تایی + schema در hash؛ validate_struct
  سخت (افق/محدوده/مجوز)
- apex_data_quality (جدید): گزارش per asset/tf + GAP_POLICY
- apex_holdout_ledger (جدید): JSONL هش‌زنجیره + flock + رزرو + SEALED
- run_regression: UNVERIFIED≠BROKEN
- تست: ۱۲ suite جدید v99 (۱۷۷ چک) + مهاجرت phase1/v951/audit2
