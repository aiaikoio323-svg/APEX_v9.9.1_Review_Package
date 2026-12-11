# PHASE1_CHANGELOG — APEX v9.4 Phase 1 (F1 + F6)

تاریخ: ۲۰۲۶-۱۱-۲۰ | مبنا: `APEX_v9_3_STABILIZATION` (پرستین، دست‌نخورده)
کپی کاری: `APEX_v9_4_PHASE1` — فقط ۴ فایل تغییر کردند:

| فایل | تغییر |
|---|---|
| `execution_sm.py` | ۵ حالت جدید + گذارها + متدها |
| `auto_trader.py` | هویت سختگیرانه/خروج اضطراری/آلارم/قفل بازیابی |
| `services/risk_engine.py` | ۱۰ خط: گیت قفل بازیابی |
| `test_v93_regression.py` | سناریوی E مطابق رفتار جدید (توضیح پایین) |

فایل جدید: `test_v94_phase1_regression.py` (۶۰ چک).
**دست‌نخورده:** `apex_core_v4.py` (استراتژی)، `wizard.py`، `apex_terminal_v7.py` (GUI)، `bale_bot.py`، `services/execution_service.py`، `persistence/store.py` — `diff` تأیید کرد.

---

## F1 — خروج اضطراری بدون بسته‌سازی خوش‌بینانه

**بازتولید (پیش از پچ):** شکست گارد → `_emergency_exit` سفارش market می‌فرستاد و همان لحظه `esm.position_closed()` + حذف دفتر + History/PnL — حتی وقتی `order_status` صرافی خطا می‌داد. رد سفارش → فقط log؛ پوزیشن live بدون گارد و بدون رکورد.

### تغییرات `execution_sm.py`
- حالت‌های جدید: `PROTECTION_FAILED`, `EMERGENCY_EXIT_SUBMITTED`, `EXIT_REJECTED`, `EXIT_UNKNOWN`, `RECOVERY_REQUIRED`.
- گذارهای معتبر: هیچ مسیری از `PROTECTION_FAILED` به `POSITION_OPEN` نیست؛ `EXIT_PENDING → POSITION_CLOSED` فقط با تأیید؛ `RECOVERY_REQUIRED` تنها با `resolve_recovery()` ختم می‌شود.
- `protection_failed(reason)`, `emergency_exit_submitted(exit_api_id, client_order_id, qty)` (ثبت قصد: مقدار+شناسهٔ کلاینت قبل از API), `exit_rejected(reason)`, `exit_unknown(reason)`, `recovery_required(reason)` (idempotent), `resolve_recovery(new_state)`.
- `sync()`: مقدار esm ناشناخته/آلوده → `RECOVERY_REQUIRED` (نه بازنشانی به SIGNAL_CREATED).

### تغییرات `auto_trader.py`
- `critical_alert(kind, text)`: ژورنال `critical_*` + callback `on_critical` (اختیاری؛ سازگار با الگوی `on_halt`). هیچ‌وقت «بسته شد» نمی‌گوید مگر تأیید شده.
- `_emergency_exit` بازنویسی:
  - قبل از API: `protection_failed` + `exit_qty_requested` + `exit_client_order_id` ماندگار (`_save_state`) → کرش بین ارسال/تأیید قابل reconcile.
  - ارسال موفق: `EMERGENCY_EXIT_SUBMITTED → EXIT_PENDING`؛ **حذف دفتر/History/PnL/بسته‌سازی ممنوع**.
  - رد: `EXIT_REJECTED` + آلارم بحرانی؛ بازتلاور چرخهٔ بعد.
  - margin بدون pid قطعی: بستن ممنوع → recovery lock (بستن پوزیشن غلط ممنوع).
- `_confirm_exit` ارتقا:
  - خروج اضطراری هم از همین تأیید عبور می‌کند.
  - خطای وضعیت (`NobitexAPIError`) → `EXIT_UNKNOWN` + آلارم «وضعیت نامعلوم» (نه سکوت، نه بسته‌سازی)؛ چرخهٔ بعد دوباره می‌پرسد.
  - رد قطعی (`canceled/rejected` بدون پرشدگی) → `EXIT_REJECTED` + آلارم.
  - پرشدگی جزئی خروج (spot): `amount/filled` به باقی‌مانده کاهش، `partial_exit_filled` انباشتی، آلارم «partial»؛ بدون ادعای بسته‌شدن.
- `_retry_exit(oid, p, esm, emergency=False)` جدید — idempotency: اگر `exit_api_id` زنده است فقط تأیید می‌گیرد (بازارسال = سفارش تکراری ممنوع)؛ «رد قطعی → بازارسال» ولی «وضعیت نامعلوم → فقط پرسش».
- `manage_positions`: شاخه‌های `RECOVERY_REQUIRED` (action مرئی `recovery-required`), `EMERGENCY_EXIT_SUBMITTED/EXIT_UNKNOWN` (→ تأیید), `EXIT_REJECTED` (→ بازتلاور), `PROTECTION_FAILED` (→ بازتلاور اضطراری).
- `_establish_position`: شکست گارد → `_emergency_exit` (بدون `position_open`).

## F6 — هویت سختگیرانهٔ موقعیت margin

**بازتولید (پیش از پچ):** positions خالی → `POSITION_OPEN` بدون pid با گارد «وابسته به هیچ» → `hold` بی‌نهایت بی‌آلارم. دو موقعیت هم‌مقدار → heuristic اولی انتخاب می‌شد (خطر بستن غلط).

### تغییرات
- `_find_position_id` بازنویسی — خروجی `(pid, status)`:
  - `ok` (تطبیق یک‌به‌یک؛ اول تأیید مستقیم pid ثبت‌شده از `position_status`، بعد positions_list با مقدار **دقیق** — تطبیق ±۱٪ حذف شد)؛
  - `none` / `ambiguous` (بیش از یک کاندید → انتخاب ممنوع) / `unverified` (خطا/دادهٔ ناقص).
- `_establish_position` (margin): `match != ok` → `position_identity_failed` + `_recovery_lock`؛ گارد هرگز به pid مبهم وصل نمی‌شود.
- خروج margin (`manage_positions`/`_retry_exit`/`_emergency_exit`): بدون pid قطعی، `position_close` ممنوع → recovery lock.
- `_recovery_lock(oid, p, reason)`: `state["recovery"][oid]` + esm→`RECOVERY_REQUIRED` + آلارم بحرانی؛ idempotent (تکرار → بدون رگبار آلارم).
- قفل fail-closed:
  - `scan_once`: `recovery` غیرخالی → اجرای سیگنال‌ها skip + `scan_blocked` ژورنال (مدیریت پوزیشن‌های باز ادامه دارد — تأیید خروج/بازیابی نباید متوقف شود).
  - `services/risk_engine.py::evaluate`: گیت جدید `recovery_lock_active` (قبل از هر گیت حساب) → مسیر **دستی** هم بلوکه.
  - `_load_state`: `state.setdefault("recovery", {})` — قفل بین restartها ماندگار؛ فقط تأیید بسته‌شدن (`_confirm_exit` → pop) یا resolve صریح.
- `_migrate_legacy` (margin بدون api_id): هویت سختگیرانه؛ `ok` بدون گارد → `POSITION_OPEN` + `legacy_guard_missing` (گارد همان چرخهٔ مدیریت نصب می‌شود)؛ غیر ok → recovery lock.
- `_confirm_exit` موفق: `state["recovery"].pop(oid)` — قفل رکورد بسته‌شده آزاد می‌شود.

## سازگاری / مهاجرت
- رکوردهای قدیمی بدون `esm` → مهاجرت legacy همان‌طور؛ مقدار esm نامعتبر → `RECOVERY_REQUIRED`.
- `state["recovery"]` کلید جدید؛ رکوردهای v9.3 بدون آن → `setdefault` → خالی.
- رفتار paper/spot بدون api_id در `_migrate_legacy` عمداً حفظ شد (تست v9.2/9.3 سبز ماند).

## تغییر عمدی رفتار (توضیح لازم)
سناریوی E تست v9.3 «Fail-safe: پوزیشن فوراً بسته شد» انتظار رفتار قدیمی را داشت؛ رفتار جدید **امن‌تر** است: خروج اضطراری ارسال → رکورد در `EXIT_PENDING` → فقط با تأیید صرافی (پرشدن سفارش خروج) → `POSITION_CLOSED` + History. تست به‌روز شد تا چرخهٔ تأیید را بگذراند؛ نامسنویسن همان است (guard_fail_safe در History).

## عدم‌تغییر تأییدشده
- توابع استراتژی/سایزینگ/PnL/تریل byte-identical: `compute_order`, `_signal_of`, `_perm_ok`, `_pnl_of`, `_trail_guard`, `build_card`.
- GUI/ربات/ویزارد/سرویس اجرا/ذخیره‌سازی: بدون diff.
