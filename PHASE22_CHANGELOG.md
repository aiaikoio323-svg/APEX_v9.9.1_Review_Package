# فاز ۲۲ — پاسخ ممیزی: Reliability Hardening (۲۰۲۶-۱۱-۲۶)

- P0-1: RiskEngine.rebind(state) پس از _load_state — گیت‌های
  halt/needs_recovery/recovery/dual_guard وضعیت بارگذاری‌شده را
  می‌بینند؛ ژورنال risk_state_rebind.
- P0-2: کارت price_ts_ms (close-time کندل)؛ سن واقعی در
  submit_auto/sell؛ submit_manual(price_ts_ms=…)؛ ریسک:
  Live+OPEN بدون مهر → stale_price_unknown (fail-closed)؛
  CLOSE/paper آزاد.
- P0-3: شکست recovery در سازنده یا ledger → قفل
  recovery.__startup__ (ورود مسدود، مدیریت پوزیشن ادامه)؛ resolve
  صریح → آزاد.
- P1: پنجرهٔ dedupe ۳۰s دستی روی امضای سفارش؛ مهر فقط پس از
  عبور ریسک؛ oid/client_order_id در history هنگام بسته‌شدن.
- تست‌ها: test_common_v94.py — patch_tehran_open (زمان-مستقل) +
  مهر تازه؛ همهٔ تست‌ها main()/__main__ guard (pytest-safe؛
  collect بدون SystemExit).
- کشف: شکست فاز ۱/۱۱/۱۳ در ممیزی تاریخ‌وابسته بود (پنجشنبهٔ
  تهران)؛ شکست advisor_card محیطی (دادهٔ PAXG/… فقط در مخزن کامل).
- رگرسیون: ۶۴۸/۰ بدون broken؛ تست فاز ۲۲: ۲۸/۰.
