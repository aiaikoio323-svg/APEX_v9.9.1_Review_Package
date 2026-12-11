# فاز ۲۴ — v9.5: وایرینگ intent_id در GUI/بله + reconcile-probe (۲۰۲۶-۱۱-۲۶)

دو قابلیت «تأییدنشده» فاز ۲۳ بسته شد.

## A — وایرینگ intent_id در لایهٔ کاربر (§7.1 تکمیل)
- `TradeEngine.place_manual(..., intent_id=…, price_ts_ms=…)`:
  intent صریح از فراخوان پاس می‌شود؛ قیمت لحظه‌ای مهر fetch_tx_ms
  می‌گیرد (سن واقعی قیمت در ریسک — پیشتر مسیر لحظه‌ای هم مهر
  نمی‌شد و در Live با stale_price_unknown رد می‌شد).
- GUI (`apex_terminal_v7._manual_trade`): intent یکتا
  `gui-<rand16>` به‌ازای هر کنش تأییدشده + مهر قیمت کاربر
  (لحظهٔ کلید زدن) → re-send/خطای شبکه همان کنش = بازپخش نتیجه،
  نه سفارش دوم.
- بله (`bale_bot`): intent یکتا `bale-<rand16>` در stage گفتگو
  تولید و در «تأیید» مصرف می‌شود → re-send همان پیام تأیید =
  بازپخش؛ TTL ۱۲۰s + ماندگار پس از restart (ledger meta).
- Dedupe امضا: نرمال‌سازی «قیمت لحظه‌ای» با marker `MKT` در
  امضا — دو submit لحظه‌ایِ هم‌بقیه حتی با قیمت‌های متفاوتِ
  دریافتی از بازار، همان امضا را می‌گیرند (پیشتر dedupe بین
  submitهای لحظه‌ای عملاً شکسته بود).
- مهر `price_ts_ms` روی رکورد open در `_submit` (paper و live) —
  قابل راستی‌آزمایی در probe/audit بعدی.

## B — reconcile-probe فقط-خواندنی (§9.1 «راستی‌آزمایی زندهٔ ایمن»)
- `TradeEngine.reconcile_probe()`: برای هر رکورد open با api_id →
  `order_status` فقط-خواندنی؛ پوزیشن margin با position_id →
  `position_status`. verdict: live_filled/partially/active/
  canceled/rejected/…؛ رکورد بازِ لغو/ردشدهٔ بی‌پرشدگی →
  mismatch. هیچ سفارش ثبت/لغو/بستن ارسال نمی‌شود؛ state دست
  نمی‌خورد؛ خروجی + journal `reconcile_probe`.
- CLI: `python3 apex_runner.py --probe` — جدول سفارش/پوزیشن +
  خلاصهٔ mismatch؛ exit 2 اگر mismatch/خطا.
- در نبود کلید API پیام تمیز می‌دهد (بدون کرش).

## رگرسیون
- `run_regression.py`: **۶۹۱ موفق / ۰ ناموفق در ۲۹ suite — بدون broken**
- تست فاز ۲۴: ۱۷ چک (A: بازپخش/سفارش جدید/مهر؛ B: مسیر قدیمی/
  duplicate؛ C: probe تطابق/اختلاف/skip/فقط-خواندنی؛ D: خطای API)
