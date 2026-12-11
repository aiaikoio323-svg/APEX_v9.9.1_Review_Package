# Monte Carlo / DSR — APEX v9.9.1 (2026-12-09)

- §7.1 بازده‌های **غیرهم‌پوشان** ۶کندلی (n_eff واقعی؛ تورم حذف).
- §7.2 DSR با فرمول مرجع Bailey & López de Prado 2014:
  raw kurtosis (نه excess)، SR* از T آزمون با γ؛ بدون clip.
  T نامشخص → UNVERIFIED.
- §7.3 T از رجیستری واقعی (پنجره‌های انتخاب‌شدهٔ JSON پژوهش)؛
  ثابت‌های ۹۰/۱۰۸/۱۰ حذف شدند.
- §7.4 barrierها per-path flag؛ تفکیک terminal-below /
  intraperiod-DD (از HWM مسیر) / MDD.
- §7.5 استرس هزینه ×2/×3 «همان روش» پایه: موتور پرتفوی جدید
  (fee×m) → همان portfolio_returns → همان bootstrap (seed ثابت).
  fallback به r معاملات مستقل حذف شد.
`test_v991_phase7_stats.py` 13/0؛ زنده: `test_v99_phase11…` 10/0.
