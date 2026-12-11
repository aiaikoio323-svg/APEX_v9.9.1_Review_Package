# PHASE10_TEST_REPORT — APEX v9.4

تاریخ: ۲۰۲۶-۱۱-۲۰ | آفلاین؛ mock قطعی + fault-injection. **هیچ سفارش واقعی/کلید/تماس صرافی.**

## اجرا

```
cd APEX_v9_4_PHASE1
python3 test_v94_phase10_regression.py    # 35 چک (A: پارس 29، B: verify-live 6، C: smoke fuzz)
python3 fuzz_v94_phase10_soak.py           # 30 seed × 200 چرخه — 0 نقض
# و کل 19 suite (پایین)
```

## A) پارس آداپتور — جدول شکل‌ها (خلاصهٔ ۲۹ چک سبز)

| ورودی | خروجی parser |
|---|---|
| {status:{status:Filled, executedAmount, averagePrice}} | CLOSED + filled + avg_px |
| {status:{status:New}} | OPEN |
| {status:{status:Unknown}} / {status:{}} / رشتهٔ ناشناخته / بدون کلید / غیرdict | **UNKNOWN (نه حدس)** |
| FILLED (بزرگی حروف) | نرمال → CLOSED |
| filled/avgPrice alias | پذیرفته |
| executedAmount=NaN | 0.0 |
| {position:{status:active, openAmount, closedAmount}} | OPEN + open_amount |
| {position:{status:closed, closePrice}} | CLOSED + close_px |
| liquidated | CLOSED |
| {position:{}} / بدون کلید / رشتهٔ ناشناخته بدون مقدار | UNKNOWN |
| openAmount>0 بدون status | OPEN (مقدار ملاک) |
| {order:{id}} / {id} / {position:{id}} | parse_order_id / parse_position_id |
| closed_reject/reason/raw_status_str | ✔ |

## B) verify-live فقط-خواندنی (mock)

- ساختار مستند → P1/P2/A1/A2 = ok؛ فقط ۲ endpoint خواندنی صدا
  شد (بدون write).
- ساختار متفاوت → mismatch با جزئیات ساختار واقعی (نه حدس).
- بدون id شناخته → unverifiable (نه crash).
- P3/PO1 = «needs scripted close in test env» — عمداً نوشتاری نیست.
- ENDPOINT_ASSUMPTIONS = ۷ کلید، هرکدام با verify_read_only.

## C) smoke fuzz — ۳ seed × ۶۰ چرخه، ۰ نقض invariant.

## رگرسیون کامل (۱۹ suite)

| Suite | ✔ |
|---|---|
| phase10 (adaptor+verify+fuzz-smoke) | 35 |
| phase9 (R1/R3/R5/re-mark/F8) | 24 |
| phase8..phase1 | 15+13+14+19+26+19+20+60 |
| ۹ suite قدیمی | 111 |
| **جمع** | **448 / 0 ✖** |

+ fuzz کامل ۳۰ seed × ۲۰۰ چرخه (دو اجرا: قبل و بعد از سیم‌کشی
آداپتور): **۰ نقض invariant**؛ پوشش ژورنالی گزارش‌شده در CHANGELOG.

## باگ شکارشده در این فاز
یک regression خود-ساخته حین سیم‌کشی: payload خالی {status:{}}
در پارس اولیه OPEN تفسیر شد → آداپتور اصلاح شد به UNKNOWN
(تست فاز ۹ R3-3 شکارش کرد). غیر از آن: **fuzz باگ جدید نیافت** —
با آمار پوشش documented، نه ادعای خالی.

## عدم‌تغییر استراتژی
compute_order/_signal_of/_pnl_of/_position_value — identical با
v9.3 (بازبینی diff فاز ۸ معتبر؛ فاز ۱۰ فقط پارس/آداپتور).

## وضعیت نهایی ممیزی v9.3
F1-F9 + R2 + R4 + re-mark (رفع در فازهای ۱-۹)؛ **R1 این فاز
کامل شد**: fallback غلط حذف (فاز ۹) + فرض‌های endpoint ایزوله و
قابل راستی‌آزمایی read-only (این فاز). **بدون ادعای Live-Ready؛
verify_live واقعی نیازمند اتصال زنده.**
