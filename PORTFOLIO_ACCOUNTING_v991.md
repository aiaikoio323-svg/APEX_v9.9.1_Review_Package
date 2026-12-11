# Portfolio Accounting — APEX v9.9.1 (2026-12-09)

## EOD (P0-4 — اصلاح شد)
پوزیشن بازِ پایان داده با **Close آخرین کندل کامل‌شده** بسته
می‌شود (هم‌سیاست موتور تک‌نمادی §4.7) — نه Open همان کندل.
بازتولید ممیز (126.9 vs 121.9) رفع شد؛ منبع قیمت صریح:
`exit_px_source=close_last_completed_candle`.

## اینوارینت سه‌گانه (P0-5 — اصلاح شد)
`curve[-1] == equity_final_cash == metrics.equity_final`
(تلورانس مستند 1e-6 نسبی)؛ تخلف → `RuntimeError` (نه PASS).
نقطهٔ نهایی منحنی/اکسپوژر بعد از تسویهٔ EOD ثبت می‌شود.

## Stop/Gap (P0-6)
بدترینِ (stop, open بعدی) برای LONG؛ متقارن برای SHORT —
هم‌سیاست در دو موتور؛ reason=end_of_data → مرجع Close.

## دفتر واحد (PHASE 5)
همهٔ متریک‌ها (PF/E/WR/Sharpe/CAGR/MDD/Turnover) از همان دفتر
پرتفوی + همان منحنی؛ reconcile: `equity0 + Σpnl_net == cash` در
هر مهر. Mark کهنه: `mark_age_bars > 6` (24h) → stale →
ورود جدید ممنوع، مدیریت پوزیشن ادامه (PHASE 8).

## شواهد
`test_v991_phase4_eod.py` 4/0؛ `test_v99_phase3_portfolio.py` 18/0.
