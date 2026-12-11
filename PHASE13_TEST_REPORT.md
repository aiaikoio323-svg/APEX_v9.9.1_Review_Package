# PHASE13_TEST_REPORT — APEX v9.4

تاریخ: ۲۰۲۶-۱۱-۲۴ | اجرای زندهٔ پایش + پروب margin (کوچک، کنترل‌شده)

## اجرا

```
# suite آفلاین (بدون کلید):
python3 test_v94_phase13_regression.py     # ۲۶ چک / ۰ ✖
# پایش زندهٔ خودکار (کلید از secrets؛ اولین سیگنال → ترید واقعی):
python3 scripts/phase13_watch_and_trade.py # پنجرهٔ ۷۵ دقیقه
# پروب margin راستی‌آزمایی (P1/P2/P3/PO1؛ نیازمند کلاترال کیف margin):
python3 scripts/phase13_margin_probe.py    # → بسته شد زندهٔ ۲۰۲۶-۱۱-۲۴ (بخش D′)
# رگرسیون کامل: ۱۳ suite / ۳۱۳ چک / ۰ ✖
```

## A) حساب زندهٔ تازه (فقط-خواندنی)

| کیف | مقدار |
|---|---|
| usdt | 2.0726 |
| btc | 8.8449e-06 |
| rls | 15,826 |
| gram | 2e-09 |

مجوز کلید: READ+TRADE؛ **بدون مجوز انتقال کیف** (زنده ثابت شد).

## B) اسکن زندهٔ ۱۱ نماد (آخرین scan_done)

همه بدون سیگنال فعال. نزدیک‌ترین trigger لانگ: TRXUSDT +9.5%،
PAXGUSDT +16%. نزدیک‌ترین trigger شورت BTC ≈ −۲.۳٪ (اجراپذیر —
فروش holdings واقعی BTC؛ مسیر «بدون شورت naked»).

## C) suite فاز ۱۳ — ۱۸ چک

| محور | ✔ |
|---|---|
| cfg پایش: بدون شورت naked؛ بودجهٔ کیف واقعی؛ سقف ۱ | 3 |
| سایزینگ equity ~2.6$: ≥ حداقل زندهٔ 0.5$ و ≤ بودجه | 1 |
| end-to-end LONG: سفارش + APX* + ledger(auto) + stop_px | 4 |
| restart: state ماندگار؛ هیچ سفارش دوم | 2 |
| SHORT: بدون موجودی → رد؛ با موجودی → فروش کل | 2 |
| سقف پوزیشن دوم رد | 1 |
| سیم‌کشی اسکریپت (state ماندگار/env/summary مجزا/فقط-با-سیگنال) | 4 |
| اجرای واقعی اسکریپت پنجرهٔ ۰ → خروجی تمیز | 1 |

## D) پروب margin — شواهد زنده

| گام | نتیجه |
|---|---|
| transfer spot→margin | HTTP401 Permission denied |
| margin_add_order (بدون کلاترال) | InsufficientBalance |
| بازارهای margin فعال | btc/xrp/sol/trx/eth-USDT — اهرم ۱۰، fee ۰.۰۵٪ |
| **P1/P2/P3/PO1** | **unverifiable با این کلید** — مسیر مستند |

هزینهٔ پروب: صفر (هیچ سفارشی اجرا نشد؛ هیچ انتقالی ممکن نشد).

## D′) اجرای دوم ۲۰۲۶-۱۱-۲۴ — کلاترال واقعی (۱$ دستی کاربر)

کاربر ۱ USDT را خودش از پنل به کیف margin منتقل کرد (تأیید زنده:
margin=1.037) و خواست مستندات مجدد خوانده شود. بازخوانی مستندات
(old-apidocs.nobitex.ir) + تست زندهٔ امضاشده: POST /wallets/transfer
برای این کلید باز Permission denied — کلید فقط READ+TRADE دارد
(مجوزها فقط READ/TRADE/WITHDRAW است). با کلاترالِ واقعی، پروبِ
پوزیشن کوچک TRX-USDT (اهرم ۳، ~1.3$ ناتینونال) اجرا شد:

| فرض | نتیجهٔ زنده | اقدام |
|---|---|---|
| P1 | ✔ {status:ok, position:{id, status:'Open', …}} | — |
| P2 | ✗ mismatch شکار شد: status='Open' (نه active)؛ openAmount/amount/closedAmount=null؛ مقدار باز واقعی **delegatedAmount** | آداپتور اصلاح: fallback delegatedAmount |
| P3 | ✔ close نصف → delegatedAmount 4.19→2.10 و status Open (residual باز)؛ close کامل → 'Closed' | — |
| PO1 | ✗ mismatch شکار شد: پاسخ close فقط {order:{id, side:'close'}} — pid نیست | parse_position_id مستند شد order-id برمی‌گرداند؛ مصرف‌کننده‌ها pid را از position_id می‌گیرند (امن) |

- verify_live مجدد (read-only روی pid=124117450 / order=7253188169):
  **P1/P2/A1/A2/O1 هرچه ok** — `data/phase13/verify_live_2026-11-24.json`
- پوزیشن پروب کامل بسته شد؛ active positions=0؛ کیف margin بعد از
  تسویه **1.026 USDT** (هزینهٔ کل ≈۰.۰۱$ کارمزد)
- payloadهای واقعی به suite فاز ۱۳ اضافه شد (چک‌های «زنده»)

## E) رگرسیون کامل — ۱۳ suite / ۳۱۳ چک / ۰ ✖

phase13: 26 | phase12: 21 | phase11: 20 | phase10: 36 |
phase9: 24 | phase8..1: 166

## F) پایش زنده — اجرای کامل دوم (۲۰۲۶-۱۱-۲۴، ۲۱:۱۹–۲۲:۳۵ UTC)

- موتور زنده تمام پنجرهٔ ۷۵ دقیقه را طی کرد: **۴۹ اسکن / ۵۳۶ ردیف
  نماد** (rate-limit ۱۱ نماد ≈ هر ۹۰ ثانیه)؛ خروج تمیز exit 0
- ژورنال: `work_v94/phase13_live_state/engine_journal.jsonl` (۸۸
  scan_done)؛ لاگ کامل: `data/phase13/watch_run_2026-11-24.log`
- خلاصهٔ نهایی: `data/phase13/watch_summary.json` →
  result=no_signal, scans=49
- نزدیک‌ترین trigger در طول پنجره: **TRXUSDT ≈ ۶.۲–۶.۶٪** (خرسیِ
  زودهنگام؛ همهٔ مدت)؛ بعدی: PAXGUSDT ≈ ۱۶.۷٪ — هیچ‌کدام به آستانهٔ
  فعال‌شدن سیگنال نرسید؛ ترید انجام‌شده: **نداشت** (طبق استراتژی)
- راستی‌آزمایی ایمنی بعد از پایان: پوزیشن margin باز=۰، سفارش باز=۰،
  کیف spot دست‌نخورده (usdt 1.0426 / btc 8.84e-6)

## صادقانه
- هیچ ورود خارج از سیگنال APEX انجام نمی‌شود — موتور منتظر
  breakout است؛ این «احتمال موفقیت بالا» را استراتژی تعیین می‌کند
  نه این فاز
- انتقال API بین کیف‌ها با این کلید ممکن نیست (مجوز ندارد) —
  انتقال دستی پنل (مثل امروز) یا کلید با WITHDRAW؛ مستند شد
- P1/P2/P3/PO1 **امروز همه بسته شدند** با شواهد زنده (بخش D′)؛
  دو mismatch واقعی شکار و در آداپتور اصلاح شد
- **Live-Ready ادعا نمی‌شود** — تنها گام باقی‌مانده: اولین تریدِ
  سیگنال‌دار بازار (خارج از کنترل ما)
