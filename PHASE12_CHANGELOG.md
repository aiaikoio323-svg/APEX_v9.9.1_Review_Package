# PHASE12_CHANGELOG — APEX v9.4 (فاز ۱۲: راستی‌آزمایی زندهٔ endpoint)

تاریخ: ۲۰۲۶-۱۱-۲۳ | مبنا: فاز ۱۱. **این فاز با کلید API واقعی کاربر
اجرا شد — تمام تماس‌ها فقط-خواندنی.**

## بخش ۰ — احراز هویت زنده (پیش‌نیاز)

- کلیدها در `work_v94/secrets/nobitex.env` (مجوز ۶۰۰، **خارج از
  ZIP**؛ هرگز در کد/ژورنال/گزارش چاپ نمی‌شوند).
- کشف اول: برچسب‌های کاربر معکوس بودند — مقدار «api» در واقع
  **کلید عمومی** (Nobitex-Key) و «سکرت» **seed خصوصی Ed25519** است.
  راستی‌آزمایی: کلید عمومی مشتق از seed == مقدار ارسالی دیگر.
- کشف دوم: امضا باید **URL-safe Base64 بدون پدینگ** باشد
  (base64 استاندارد → 401 «API key is invalid»). کلاینت اصلاح شد
  (`nobitex_client.py` `_headers`).
- رشتهٔ امضا مطابق مستندات apidocs.nobitex.ir/api_key/api-key-guide:
  `timestamp + METHOD + full_path_with_query + raw_body`؛ ساعت سرور
  سینک چک شد (اختلاف ۰).
- نتیجه: `profile`/`wallets_list` → `status: ok` واقعی.

## بخش ۱ — شکار mismatch واقعی (ارزش اصلی فاز)

`/market/orders/status` زنده روی سفارش واقعی (id 5988347873، خرید
market 0.000008 BTC):

| فرض قدیمی | واقعیت زنده |
|---|---|
| شیء سفارش زیر کلید `status` | زیر کلید **`order`**؛ top-level `status` فقط "ok" رشته |
| وضعیت `Filled` | **`Done`** |
| پرشدگی `executedAmount` | **`matchedAmount`** (+`unmatchedAmount`) |

آداپتور قبلی این payload را UNKNOWN برمی‌گرداند (fail-closed درست
کار می‌کرد — نه سوءرفتار، ولی نقض عملکرد). فرض‌های
مستند-فقط دیگر کافی نبودند — این دقیقاً دلیلی بود که verify-live
داریم.

## بخش ۲ — به‌روزرسانی آداپتور (`services/exchange_adaptor.py`)

- `parse_order_status`: شیء سفارش از `r["order"]` (اگر dict)؛
  fallback legacy `{status:{...}}` برای سازگاری suiteهای قدیمی؛
  پرشدگی `matchedAmount` اول، سپس aliasهای قدیمی.
- واژگان وضعیت: مستندات رسمی **{Active, Done, Inactive, Canceled}**
  (+ New در متن search). **Inactive** (stop-guard در انتظار) به
  OPEN اضافه شد — قبلاً UNKNOWN می‌رفت.
- `raw_status_str`/`closed_reject`/`closed_reason`: خواندن شیء از
  `order` اول (top-level `status` رشته است نه شیء).
- `verify_live`: A1 اکنون وجود `r["order"]` dict را چک می‌کند؛
  **O1 اکنون واقعی چک می‌شود** (order.id == id درخواستی) — قبلاً
  همیشه "ok" بود.
- `ENDPOINT_ASSUMPTIONS`: هر کلید `live_verified` گرفت —
  A1/A2/O1 با شاهد زنده؛ P1/P2 «unverifiable — حساب فعلی
  موقعیت margin ندارد (active/past خالی)» + نکتهٔ مستندات
  (لیکوییدنشده-تا-تسویه هنوز در active می‌آید → ملاک openAmount)؛
  P3/PO1 عمداً نوشتاری — خارج از verify-live.

## بخش ۳ — verify-live زندهٔ نهایی (فقط-خواندنی)

`verify_live_phase12.py` — GETها/POST وضعیت فقط؛ هیچ
سفارش/لغو/بسته‌سازی/برداشت. نتیجهٔ نهایی:

```
A1: ok    A2: ok    O1: ok
P1/P2: unverifiable (no known pid — حساب بدون موقعیت margin)
P3/PO1: not-verified (عمداً نوشتاری)
```

ساختارهای ضبط‌شده: `/tmp/phase12_live_shapes.json` (شکل بدون
مقادیر حساس).

## فایل‌های تغییریافته/جدید
- `nobitex_client.py` — امضای urlsafe بدون پدینگ (تنها تغییر auth)
- `services/exchange_adaptor.py` — پارس/فرض‌ها/verify_live به‌روز
- `test_v94_phase10_regression.py` — mock به شکل واقعی زنده
- جدید: `verify_live_phase12.py`، `test_v94_phase12_regression.py`
- عدم‌تغییر: استراتژی/sizing/PnL/ESM

## رگرسیون
**۲۱ suite / ۴۹۸ چک / ۰ ناموفق.**

## صادقانه — باقی‌مانده
- P1/P2/PO1 (ساختار position_status/پاسخ close) روی این حساب
  قابل راستی‌آزمایی نیست (موقعیت margin وجود ندارد) — با اولین
  موقعیت واقعی margin باید verify_live دوباره اجرا شود.
- P3 (partial-close) نیازمند close کوچک در محیط آزمون است.
- **بدون ادعای Live-Ready** — این فاز «راستی‌آزمایی فرض‌ها» بود،
  نه معامله‌گری زنده.
