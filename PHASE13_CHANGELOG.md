# PHASE13_CHANGELOG — APEX v9.4 (فاز ۱۳: ترید خودکار زندهٔ اولین سیگنال)

تاریخ: ۲۰۲۶-۱۱-۲۴ | مبنا: فاز ۱۲. **با دستور صریح کاربر: اولین
موقعیت پیشِ‌رو با احتمال موفقیت بالا به‌صورت خودکار ترید شود.**

## بخش A — حساب زندهٔ واقعی (فقط-خواندنی)

- کیف واقعی: usdt≈2.073 | btc≈8.845e-6 | rls≈15.8k | gram≈2e-9
- کلید: مجوز READ+TRADE فعال؛ **مجوز انتقال کیف ندارد** (زنده
  ثابت شد — `Permission denied` روی /wallets/transfer)
- `minOrders` زنده از /v2/options: **usdt=0.5$، rls=500k ریال**
  (fallback ۱۱ تتر مستندات قدیمی است؛ موتور از مقدار زنده می‌خواند)

## بخش B — اسکن زندهٔ ۱۱ نماد

همهٔ نمادها بدون سیگنال فعال؛ نزدیک‌ترین triggerها:
- لانگ: TRXUSDT +9.5% | PAXGUSDT +16% | بقیهٔ ۳۱-۹۰%
- شورت (ژورنال مشاور BTC): short_trigger ≈ −۲.۳٪ زیر قیمت —
  **اجراپذیر** چون موجودی BTC واقعی داریم (مسیر «فروش holdings»)

## بخش C — موتور پایش و ترید خودکار (زنده)

`scripts/phase13_watch_and_trade.py` — بهبودهای این فاز:
- **state ماندگار** در `work_v94/phase13_live_state` (نه /tmp؛
  بازیافت sandbox پوزیشن/وضعیت را نمی‌کشد)
- پنجره‌های env: `PHASE13_WATCH_MIN` (۷۵ دقیقه) / `PHASE13_MANAGE_MIN`
- **خلاصهٔ JSON** هر اسکن در `data/phase13/watch_summary.json`
  با مسیر قابل‌جداسازی (`PHASE13_SUMMARY`) — تست‌ها summary زنده را
  بازنویسی نمی‌کنند
- مسیر اجرای واقعی (خشک نه): سیگنال LONG → خرید اسپات با سایز
  ریسک‌مدار از سرویس اجرای واحد (idempotency + استاپ روی صرافی +
  ESM)؛ سیگنال SHORT → فقط فروش موجودی واقعی؛ بدون موجودی → رد
  صادقانه (شورت naked هرگز)
- گیت‌ها: تازگی داده ≤۲۴ساعت، یک پوزیشن باز، سقف exposure،
  halts روزانه/کل، قفل بازیابی R1، قفل اتمیک ورود
- واقعیت اجرا: هر اسکن کامل ۱۱ نماد ~۵ دقیقه (rate-limit صرافی) —
  اسکن‌ها در ژورنال موتور (`scan_done`) ثبت می‌شوند

## بخش D — پروب margin (پوزیشن کوچک واقعی) — نتیجهٔ صادقانه

برای بستن P1/P2/P3/PO1 یک پروب کوچک (~1.3$ ناتینونال، اهرم ۳،
TRX-USDT) اجرا شد؛ ژورنال کامل: `data/phase13/probe_margin.json`:
1. انتقال spot→margin: **Permission denied** — کلید مجوز wallet
   ندارد
2. delegation_limit("TRX-USDT"): InvalidSymbol (فرمت نماد متفاوت —
   نکتهٔ جزئی مستندسازی شد)
3. margin_add_order: **InsufficientBalance** — کیف margin خالی
   بدون انتقال

** verdict: P1/P2/P3/PO1 با این کلید غیرقابل‌راستی‌آزمایی‌اند.**
مسیر بستنشان (مستند): کلید با مجوز انتقال کیف، یا اولین پوزیشن
margin واقعی موتور (نیازمند فعال‌کردن mode=margin و مجوزها).
بازارهای margin زنده: btc/xrp/sol/trx/eth-USDT فعال دوجانبه،
اهرم ۱۰، کارمزد پوزیشن ۰.۰۵٪ — زیرساخت آماده است.

## بخش D′ — اجرای دوم ۲۰۲۶-۱۱-۲۴ (بعد از کلاترال دستی کاربر)

کاربر خودش ۱ USDT را از پنل به کیف margin منتقل کرد (تأیید
زنده: margin usdt=1.037) و گفت کلید «هیچ محدودیتی ندارد؛
مستندات را مجدد بخوان». بازخوانی مستندات رسمی انجام شد:
- old-apidocs.nobitex.ir: POST `/wallets/transfer` با
  {currency, amount, src∈{spot,margin}, dst} — همان مسیر کلاینت
- مستندات کلید: مجوزها فقط READ/TRADE/WITHDRAW هستند
- تست زندهٔ انتقال با هدرهای صحیح امضا (Nobitex-Key/
  Nobitex-Signature/Nobitex-Timestamp): باز **Permission denied**
  → این کلید واقعاً مجوز wallets/transfer را ندارد (زندهٔ
  ۲۰۲۶-۱۱-۲۴؛ ژورنال data/phase13/transfer_verify.json)

**پروب با کلاترال واقعی اجرا شد — ۴ یافتهٔ زندهٔ قطعی:**
1. **P1 ✔** — position_status زیر کلید «position» (id=124117450)
2. **P2 mismatch واقعی (شکار شد)** — status='Open' (نه 'active')؛
   openAmount/amount/closedAmount همگی **null**؛ مقدار باز واقعی
   **delegatedAmount** است. آداپتور اصلاح شد (fallback
   delegatedAmount وقتی openAmount null/صفر)
3. **P3 ✔** — close(2.09727 از 4.19454) → delegatedAmount=2.10454
   و status همچنان Open؛ residual واقعاً باز ماند؛ سپس close
   کامل → status='Closed'
4. **PO1 mismatch واقعی (شکار شد)** — پاسخ close فقط
   {status, order:{id, side:'close', partial}} دارد؛ pid در پاسخ
   نیست. parse_position_id حالا «order-id» را برمی‌گرداند و
   مستند شد pid نیست؛ مصرف‌کننده‌ها pid را از position_id/
   _find_position_id می‌گیرند (فاز ۹ R1) — امن بود تأیید شد

پوزیشن پروب کامل بسته شد؛ کیف margin بعد از تسویه: **1.026
USDT** (هزینهٔ کل پروب ≈ ۰.۰۱$ کارمزد). مطمئن: هیچ موقعیتی
باز نماند (positions/list active=0).

**verify_live زندهٔ مجدد (read-only روی pid/order واقعی):**
P1=ok, P2=ok, A1=ok, A2=ok, O1=ok
(data/phase13/verify_live_2026-11-24.json)

## بخش E — suite و رگرسیون

`test_v94_phase13_regression.py` — **۲۶ چک / ۰ ✖** (آفلاین، mock
با شکل واقعی فاز ۱۲ + payloadهای واقعی ضبط‌شدهٔ فاز ۱۳-D′):
- cfg پایش: شورت naked غیرممکن؛ بودجه از کیف واقعی (~2.6$)؛ سقف ۱
- سایزینگ equity کوچک: سفارش ≥ حداقل زندهٔ بازار و ≤ بودجه
- اجرای end-to-end LONG (real mode با mock): سفارش + APX* +
  ledger order_submitted(origin=auto) + state با stop_px
- restart با پوزیشن باز → هیچ سفارش دوم (gate تکراری) — state
  ماندگار
- SHORT بدون/با موجودی (فروش کل holdings واقعی)
- سقف پوزیشن؛ سیم‌کشی اسکریپت (state ماندگار، env، خلاصهٔ مجزا)

**رگرسیون کامل: ۱۳ suite / ۳۱۳ چک / ۰ ✖** (فاز ۱۲: ۲۱ چک —
تستِ «P1 unverifiable» به‌روز شد چون P1 امروز زنده تأیید شد)

## فایل‌های تغییریافته/جدید
- جدید: `phase13_watch_and_trade.py`، `phase13_account_status.py`،
  `phase13_margin_probe.py`، `test_v94_phase13_regression.py`
- تغییر فاز ۱۳-D′: `services/exchange_adaptor.py` (P2 fallback
  delegatedAmount؛ PO1 مستندشدن order-id؛ ENDPOINT_ASSUMPTIONS
  P1/P2/P3/PO1 با شواهد زندهٔ ۲۰۲۶-۱۱-۲۴)
- `test_v94_phase12_regression.py` — چک P1 به‌روز (تأیید زنده)
- عدم‌تغییر: موتور/استراتژی/sizing/ESM — فقط آداپتور و ابزار

## صادقانه — باقی‌مانده
- ترید واقعیِ سیگنال‌دار هنوز رخ **نداده** — پایش کامل دوم
  ۲۰۲۶-۱۱-۲۴ (۲۱:۱۹–۲۲:۳۵ UTC؛ ۴۹ اسکن / ۵۳۶ ردیف؛ exit تمیز)
  هم هیچ سیگنالی را فعال نکرد؛ نزدیک‌ترین TRXUSDT ~۶.۳٪ ماند
  (خرسیِ زودهنگام). موتور طبق استراتژی منتظر است؛ هیچ ورود خارج از
  سیگنال انجام نمی‌شود (اصل v9.4). شواهد: data/phase13/
  {watch_summary.json, watch_run_2026-11-24.log}
- انتقال API بین کیف‌ها (POST /wallets/transfer): این کلید مجوزش
  را ندارد (Permission denied زنده) — با کلید READ+TRADE+WITHDRAW
  یا انتقال دستی پنل (مثل امروز) دور می‌زود؛ مستندات در بخش D′
- **بدون ادعای Live-Ready** — فاز ۱۳ «اتصال زنده + پایش خودکار با
  گیت‌های کامل + آداپتور راستی‌آزمایی‌شده با پوزیشن واقعی» است؛
  کیفیت هر ورود را استراتژی APEX تعیین می‌کند
