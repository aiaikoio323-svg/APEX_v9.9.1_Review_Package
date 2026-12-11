# فاز ۲۲ — پاسخ به ممیزی سخت‌گیرانه (APEX v9.4)

تاریخ: ۲۰۲۶-۱۱-۲۶. مرجع: گزارش ممیزی «ممیزی سخت‌گیرانه APEX v9.4».

## روش

هر یافتهٔ ممیز ابتدا در کد راستی‌آزمایی شد، سپس اصلاح، سپس تست
بازتولیدکنندهٔ همان سناریوی دقیق ممیزی.

## یافته‌ها → وضعیت

| # | یافتهٔ ممیز | راستی‌آزمایی | اصلاح | تست |
|---|---|---|---|---|
| P0-1 | `self.state` rebind در `_load_state` → `risk.state` دیکشنری قدیمی | ✓ تأیید (auto_trader.py:88→90→113) | `RiskEngine.rebind()` + فراخوانی پس از `_load_state` + ژورنال `risk_state_rebind` | halt ذخیره → restart → ریسک halt را می‌بیند (`risk.state is engine.state`) → سفارش رد `halt_active` → رفع → مجاز |
| P0-2 | `price_age_sec=None` هاردکد در ۳ مسیر submit | ✓ تأیید (سه خط) | `price_ts_ms` در کارت (close-time کندل)؛ سن واقعی در submit_auto/sell؛ submit_manual پارامتر `price_ts_ms`؛ ریسک: Live+OPEN بدون مهر → `stale_price_unknown`؛ CLOSE/paper آزاد | سناریوهای کهنه/None/تازه/CLOSE/paper — ۵ چک |
| P0-3 | شکست recovery فقط log؛ fail-open | ✓ تأیید | سازنده + `_startup_recovery` دو مسیر شکست → قفل `recovery.__startup__` (ورود رد `recovery_lock_active`؛ مدیریت پوزیشن ادامه)؛ resolve صریح → آزاد | BoomStore → قفل → رد → resolve → مجاز |
| P0-4 | چرخهٔ کامل بدون تست یکپارچه | — | تست جدید | ورود→fill→گارد(id ثبت شد)→خروج→تأیید(fill→بسته)→restart→تاریخچه→idempotency ✓ |
| P1-idem | `APXM+uuid` هر فراخوانی؛ قفل فقط هم‌زمانی | ✓ تأیید | پنجرهٔ dedupe ۳۰s روی امضای (symbol,action,amount,mode,leverage,price)؛ مهر فقط پس از عبور ریسک (رد سقف → retry مجاز)؛ `oid/client_order_id` در history هنگام بسته‌شدن (idempotency خودکار پس از بسته‌شدن) | همان امضا → `duplicate-manual`؛ امضای دیگر → مجاز؛ سقف‌پر→رد→رفع→مجاز |
| تست‌ها | pytest جمع‌آوری fail؛ شکست فازها | ✓ | `test_common_v94.py` (زمان-مستقل‌سازی تهران + مهر تازه)؛ همهٔ تست‌ها `main()`+`__main__` guard → pytest collect بدون SystemExit | collect سبز؛ رگرسیون ۶۴۸/۰ |

## کشف مهم این فاز (فراتر از ممیزی)

شکست‌های گزارش‌شدهٔ ممیز در فازهای ۱/۱۱/۱۳ **تاریخ‌وابسته** بودند نه
کدی: گیت بازار تهران پنجشنبه/جمعی ورود خودکار را می‌بندد؛ ممیز در
پنجشنبه (۲۰۲۶-۱۱-۲۶ ≈) اجرا کرده. بازتولید: روی درخت دست‌نخوردهٔ
HEAD در پنجشنبه، فاز۱۳ → ۵ شکست. تست‌ها اکنون با
`patch_tehran_open()` زمان-مستقل‌اند — نتیجه در هر روز اجرا یکسان.

شکست‌های advisor_card ممیز (PAXG/USD_TMN/GOLD18) **محیطی** بود: دادهٔ
این نمادها فقط در مخزن کامل است، نه بستهٔ ۳-نمادی. در مخزن ۱۵/۰.

## رگرسیون

- فاز ۱–۲۲ + advisor_card + bale_bot + data_hub_offline +
  daily_reporter_offline + wizard: **۶۴۸/۰، بدون broken**
- pytest `--collect-only`: بدون SystemExit (INTERNALERROR رفع شد)
- تست‌ها pytest-safe: import تمیز، اجرا فقط زیر `__main__`

## چه چیزی هنوز باز است (صادقانه)

- ممیز درخواست کرد idempotency با «شناسهٔ Intent از سمت کاربر» —
  پیاده‌شده با پنجرهٔ dedupe امضا (۳۰s) که همان سناریوی دوبار-کلیک
  را می‌بندد؛ Intent-id صریح GUI هنوز پیاده نشده.
- موارد P1 معماری ممیز (Ledger به‌عنوان منبع قطعی؛ Manifest نسخه؛
  GUI حرفه‌ای) منتقل به نسخهٔ بعد — با توصیهٔ ممیز «v9.5 Reliability
  Hardening» موافقم.
- Fail-open `_evaluate` وقتی `engine.risk` نیست باقی است (برای
  سازگاری تست‌های قدیمی؛ در معماری جدید engine همیشه risk دارد).
