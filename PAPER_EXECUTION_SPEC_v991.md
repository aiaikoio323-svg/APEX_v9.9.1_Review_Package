# Paper Execution Specification — APEX v9.9.1 (2026-12-09)

## ۱. چرخهٔ عمر سفارش (ESM)
`CREATED → NEW → PARTIALLY_FILLED → FILLED`؛ پایانی‌ها:
`NEW → CANCELED/EXPIRED/REJECTED`، `PARTIALLY_FILLED → CANCELED/FILLED`
، `UNKNOWN → RECOVERY_REQUIRED`. هر گذار `TransitionError` صریح دارد؛
گذار نامعتبر پوزیشن را تغییر نمی‌دهد (تست PHASE 3).

## ۲. قواعد تأیید خروج (P0-1 — اصلاح شد)
| وضعیت | رفتار |
|---|---|
| Filled کامل + px معتبر | بستن کامل |
| PARTIALLY_FILLED | فقط مقدار پرشده کاهش |
| New | EXIT_PENDING می‌مانَد |
| Rejected | ثبت رد + retry چرخهٔ بعد |
| Unknown | RECOVERY_REQUIRED |
| Filled ناقص | فقط مقدار واقعاً پرشده |
| بدون fill price | **بسته‌شدن ممنوع** — EXIT_PENDING + آلارم |

**قیمت جایگزین (کارت/ورود/آخرین quote) به‌عنوان «مدرک اجرا» ممنوع**
(مسیر fallback حذف شد؛ آلارم `exit_fill_price_missing`).

## ۳. Fill Ledger تغییرناپذیر (P0-2)
هر fill رکورد با Fill-ID یکتا (PK → idempotent؛ تکرار no-op):
qty/px/fee/spread/slippage/remaining/realized_pnl.
سناریوی ممیز 100→(30@110)+(20@108)+(50@105): همهٔ ۱۰۰ واحد،
هر PnL یک‌بار، کارمزد هر fill، باقی‌مانده ۰، CLOSED — تست سبز.

## ۴. ایزوله‌سازی
`paper_fill` محض است: هیچ تماس client/HTTP (source-check تست)؛
سفارش paper هرگز به endpoint جهش صرافی نمی‌رسد؛ نگهبان شبکهٔ
تست `APEX_TEST_NET_GUARD=1` در runner فعال.

## ۵. شواهد
`test_v991_phase1_paper_exit.py` ۱۷/۰ + `test_v99_phase6_paper.py`
۲۲/۰ + رگرسیون کلی ۱۳۳۳/۰.
