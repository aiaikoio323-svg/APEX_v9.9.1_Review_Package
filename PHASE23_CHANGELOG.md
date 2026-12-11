# فاز ۲۳ — v9.5 Reliability Hardening (۲۰۲۶-۱۱-۲۶)

منبع قطعی وضعیت + idempotency صریح + runner واحد (ادامهٔ پاسخ ممیزی §6/§7/§9).

## P1 — Persistence: Ledger به‌عنوان منبع قطعی دوم (§6.1)
- کشف: `esm_transition` فقط در ژورنال JSONL می‌رفت؛ `Store.recover()`
  که از events می‌خواند عملاً همیشه خالی بود.
- `Store.save_state_snapshot()` — هر `_save_state` یک snapshot
  ساختاریافته در meta ledger می‌نویسد (تراکنشی، سقف history=50).
- `Store.rebuild_state()` — ترتیب بازیابی: snapshot → intents/events
  (رکورد باز ENTRY_SUBMITTED با api_id/stop_px برای intent های
  SENT/UNKNOWN) → None.
- `_load_state`: JSON گم/خراب → بکاپ چرخشی → rebuild؛ بعد از
  بازسازی، قفل `__state_rebuild__` fail-closed (halt/baseline
  نامطمئن)؛ ledger رخداد‌دار بدون بازسازی → قفل `__state_missing__`؛
  ledger خالی = اجرای نخست → شروع تازه.
- تست‌ها: fresh() سوئیت‌ها اکنون کل پوشهٔ state را پاک می‌کنند.

## P1 — Idempotency صریح (§7.1)
- `submit_manual(..., intent_id=…)`: همان intent در TTL ۱۲۰s →
  بازپخش نتیجه (نه سفارش دوم)؛ ماندگار در ledger meta و پس از
  restart فعال؛ فقط نتیجهٔ موفق ثبت می‌شود (رد ریسک retry آزاد)؛
  فراخوانِ intent-dار از پنجرهٔ امضای ۳۰s معاف (دو کلیک عمدی جدا
  مجاز).

## P1 — Live بدون RiskEngine (§7.3)
- `_evaluate`: Live بدون ریسک → رد `risk_engine_unavailable`؛
  paper سازگار قدیمی.

## ابزار (§9.2/§9.3)
- `run_regression.py`: runner واحد — اجرای ۲۸ suite، عدد از خود
  suite، خروجی `test_report.json` (ماشین‌خوان)، exit غیرصفر روی
  هر شکست/BROKEN.
- `RELEASE_MANIFEST.json`: نسخه/فاز/commit/تست‌ها/تأییدشده/
  تأییدنشده/محدودیت‌ها — تولید از گزارش runner.
- README به v9.5 هماهنگ شد.

## رگرسیون
- `run_regression.py`: **۶۷۴ موفق / ۰ ناموفق در ۲۸ suite — بدون broken**
- تست فاز ۲۳: ۱۹ چک (snapshot/intents/قفل‌ها/Live بدون ریسک/
  intent_id پس از restart)
