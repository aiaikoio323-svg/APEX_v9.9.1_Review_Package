# CHANGELOG v9.5.1 — Execution Integrity & Recovery Hardening

تاریخ: ۲۰۲۶-۱۱-۲۶
ورودی: ممیزی سخت‌گیرانهٔ بیرونی v9.5 («APEX v9.5 Reliability Hardening
Audit») — تمام یافته‌ها پیش از رفع، به‌صورت مستقل در کد راستی‌آزمایی شدند
(۱۱/۱۱ تأیید) و سپس با سوئیت fault-injection بازتولید و اثباتِ رفع شدند.

## دامنه

فاز صرفاً بستن یافته‌های ممیزی است؛ هیچ قابلیت جدیدی اضافه نشد.

## رفع‌ها

### P0-1 — ترد per-order در مسیر API (services/execution_service.py, auto_trader.py)

- `order` dict خودش `mode` / `leverage` / `op` / `origin` را حمل
  می‌کند (تک‌منبع حقیقت)؛ مسیر دستی مقدارهای انتخابی کاربر را پاس
  می‌کند و مسیر خودکار از cfg موتور seed می‌گذارد.
- `_submit` دیگر برای سفارش دستی از `engine.cfg` حدس نمی‌زند:
  انتخاب `margin_add_order` / `spot_add_order` از `order["mode"]`.
- leverage به API از `order["leverage"]`.
- ثبت intent و رکورد open هم از همان ترد (درست مثل API).
- تست مستقل: FI-1 (margin→margin، spot→spot حتی با cfg مخالف).

### P0-2 — پنجرهٔ PENDING_SEND بسته شد (persistence/store.py, auto_trader.py)

- گذارهای ESM حالا dual-journal می‌شوند: JSONL (مثل قبل) **و**
  جدول Events در SQLite — `recover()` واقعاً دادهٔ پایدار می‌بیند
  (قبلاً فقط JSONL می‌رفت → recover همیشه خالی).
- `Store.recover()` علاوه بر esm_transition ها، intentهای
  غیرنهایی (PENDING_SEND/SENT/ORDER_UNKNOWN) را هم seed می‌کند.
- `_startup_recovery` همهٔ intentهای غیرنهایی را قفل می‌کند
  (`unfinalized_intents_locked`) نه فقط ORDER_UNKNOWN.
- `rebuild_state()` با snapshot موجود، intentهای «جدیدتر از
  snapshot» را merge می‌کند (پنجرهٔ کرش بین ثبت intent و
  save_state)؛ fallback intents-first هم PENDING_SEND را
  می‌پوشاند.
- Store با فایل SQLite خراب: قرنطینهٔ `.corrupt.<ts>` + فایل
  تازه + رخداد `ledger_quarantined` — startup کرش نمی‌کند
  (fail-closed ادامه دارد).

### P0-3 — intent_id کاربر = کلید پایدار DB (persistence/store.py, services/execution_service.py)

- جدول `user_intents` با `intent_id TEXT PRIMARY KEY`:
  رزرو تراکنشی «قبل از ارسال».
- چرخه: RESERVED → SENDING → SENT/UNKNOWN → COMPLETED/FAILED.
- بازگشت همان intent با نتیجهٔ قطعی → بازپخش نتیجه؛ بدون
  نتیجه (کرش بین ارسال و ثبت) → پاسخ صریح
  `intent-state-unknown` + پیام «با --probe بگیر» — سفارش
  دومی هرگز ساخته نمی‌شود.
- «except: pass» روی ذخیرهٔ نتیجه حذف شد: شکست ذخیره → intent
  به UNKNOWN می‌رود نه COMPLETED.

### P1-1 — paper دستی از سرویس واحد (auto_trader.py)

- شاخهٔ dry-run زود-return در `place_manual` حذف شد؛ paper و
  live یک مسیر: ریسک + intent_id + ESM + paper_fill.
- idempotency در paper دور زده نمی‌شود (FI-2: همان intent →
  بازپخش، یک رکورد).

### P1-2 — reconcile_probe false-green بسته (auto_trader.py, apex_runner.py)

- اختلاف مقدار پرشده (book vs exchange، tolerance ۰.۱٪) →
  mismatch.
- پوزیشن داخلی باز ولی صرافی closed → mismatch.
- وضعیت ناشناخته/خطای status → `unverified` و `ok=False`.
- خروجی `unverified` همیشه لیست است (قابل تست).
- CLI `--probe` علامت `?` و متن فارسی برای unverified.

### P1-3/P2 — لجر و پاسخ (services/execution_service.py)

- `op` بدون بازتفسیر از `order["op"]` (فروش اسپات → CLOSE).
- origin واقعی (`manual`/`auto`/`sell_holdings`) در intent.
- پاسخ سفارش live قیمت/مقدار (fallback از ورودی) برمی‌گرداند.

### P1-4 — بله/GUI (bale_bot.py)

- intent در stage «مصرف» نمی‌شود: تا نتیجهٔ قطعی می‌مانَد؛
  re-confirm همان پیام → بازپخش نتیجه یا پیام unknown.
- خطای اجرا → stage بازیابی + پیام راهنما؛ هرگز intent تازه
  بی‌دلیل ضرب نمی‌شود.

## تست‌infra

- همهٔ `sys.exit` های سطح-ماژول گارد `if __name__` شدند؛
  ۴ فایل legacy کل بدنه زیر main() رفتند؛ `pytest
  --collect-only` بدون INTERNALERROR تمیز است.
- `run_regression.py` حالا **همهٔ** suiteهای استاندارد دیسک را
  اجرا می‌کند (۳۸ suite) نه فقط phaseها+۵ فایل؛ live/کلیددار
  SKIP صریح.
- دادهٔ advisor (PAXG/USD_TMN/GOLD18) در بستهٔ بازبینی قرار
  گرفت — ۳ شکست قبلی test_advisor_card به‌خاطر نبود CSV در
  ZIP بود.
- legacy suites: گیت تهران patch + پاک‌سازی residue-ledger در
  `fresh()` (ledger کهنه → قفل بازیابی → شکست مقطعی).
- ردیف‌های scan_once گزارشی/executed در تست‌های قدیمی با
  انتخابگر `row_of` تفکیک شدند.

## سوئیت جدید: test_v951_fault_injection.py (۲۹ چک)

سناریوهای ممیزی که ۶۹۱ تست سبز پوششان نمی‌داد:

| # | سناریو | ادعا |
|---|---|---|
| FI-1 | margin-routing | انتخاب کاربر → API درست (P0-1) |
| FI-2 | paper-idempotency | همان intent → یک سفارش (P1-1) |
| FI-3 | کرش بعد از رزرو | re-send → unknown نه سفارش دوم (P0-3) |
| FI-4 | PENDING_SEND restart | seed/قفل بازیابی (P0-2) |
| FI-5 | snapshot+intent merge | rebuild ادغام (P0-2) |
| FI-6 | esm_transition در SQLite | dual journal (P0-2) |
| FI-7 | probe false-green | اختلاف/closed/unknown → ok=False (P1-2) |
| FI-8 | JSON/SQLite خراب | rebuild / قرنطینه fail-closed |
| FI-9 | stale در live-OPEN | رد بدون مهر؛ CLOSE آزاد |
| FI-10 | origin/op لجر | manual + CLOSE (P2/P1-3) |

همه با MockClient بدون شبکه؛ هیچ سفارش واقعی ارسال نشد.

## نتیجهٔ رگرسیون

- `run_regression.py`: **۳۸ suite، ۰ ناموفق** (عدد از خود runner؛
  بین اجراها ±چند تستِ وابسته به digest تصادفی paper_fill —
  همیشه سبز).
- `test_v951_fault_injection.py`: ۲۹/۰.
- `pytest --collect-only`: collect تمیز.

## محدودیت‌های شناخته‌شدهٔ باقی‌مانده (صادقانه)

- probe واقعی روی صرافی زنده هنوز اجرا نشده (نیاز به کلید).
- GUI روی Windows بصری تست نشده (wiring intent_id/price_ts در
  کد تأیید شد و فایل در بسته هست).
- TTL بازپخش نتیجهٔ intent = ۱۲۰ ثانیه؛ بعد از آن intent
  COMPLETED ولی stale — پاسخ unknown نمی‌دهد؛ بازطراحی TTL
  به فاز بعد.
