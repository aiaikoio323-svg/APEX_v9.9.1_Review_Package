# -*- coding: utf-8 -*-
"""v9.4 Phase10 — آداپتور ایزولهٔ پاسخ endpoint صرافی.

چرا: ممیزی v9.3 (R1) نشان داد فرض‌های «شکل پاسخ» در موتور پخش
شده‌اند و رفتار واقعی endpointها فقط با راستی‌آزمایی زنده قطعی می‌شود.
این ماژول تمام فرض‌های شکل پاسخ را «یک‌جا» ایزوله می‌کند:

  - parse_order_status(r)  → OrderView {state, filled, avg_px}
  - parse_position_status(r) → PositionView {state, open_amount,
    closed_amount, close_px}
  - parse_order_id(r) / parse_position_id(r) → id سفارش/موقعیت از
    پاسخ ثبت ({order:{id}} / {position:{id}})

فرض‌های صریح (ENDPOINT_ASSUMPTIONS) — هر ключ: نام فرض، جایی که
مصرف می‌شود، حدس فعلی از پاسخ، و «چگونه با یک تماس read-only
راستی‌آزمایی شود». verify_live() فقط خواندنی است: پرسش وضعیت
سفارش/موقعیت موجود — هیچ سفارش جدید، هیچ cancel/close.

هر parser محافظه‌کارانه fail-closed است: ساختار ناشناخته →
state=UNKNOWN (نه حدس). موتور خودش UNKNOWN را با RECOVERY
مدیریت می‌کند (فاز ۹ R3/R5).
"""
from __future__ import annotations

# ── نمایش‌های نرمال‌شدهٔ parser
ORDER_OPEN = "OPEN"            # سفارش فعال/باز است
ORDER_CLOSED = "CLOSED"        # Filled/Canceled/Rejected/Expired قطعی
POSITION_OPEN = "OPEN"         # موقعیت با open_amount > 0 باز است
POSITION_CLOSED = "CLOSED"     # closed/liquidated/… قطعی
UNKNOWN = "UNKNOWN"            # ساختار پاسخ قابل تعیین نبود

# حالت‌هایی که صرافی «قطعاً بسته» می‌گوید
_ORDER_CLOSED_STATES = {"filled", "done", "canceled", "cancelled",
                        "rejected", "expired", "settled"}
_POSITION_CLOSED_STATES = {"closed", "liquidated", "deleted",
                           "rejected", "canceled", "settled"}
# حالت‌های «در حال» که نهایی نیستند
# فاز ۱۲ — «Inactive» مستندات: سفارش حد ضرر که هنوز به قیمت توقف
# نرسیده → باز/در انتظار (OPEN)؛ نه نامعلوم
_ORDER_OPEN_STATES = {"new", "active", "pending", "partiallyfilled",
                      "partially_filled", "open", "inactive",
                      "refreshed", "placed"}


def _f(x):
    try:
        v = float(x)
        return v if v == v else 0.0      # NaN → 0
    except (TypeError, ValueError):
        return 0.0


def _norm(st):
    return (st or "").strip().lower() if isinstance(st, str) else ""


def parse_order_status(r):
    """پاسخ order_status → OrderView.

    فاز ۱۲ — به‌روزشده با شواهد زندهٔ read-only (۲۰۲۶-۱۱-۲۳،
    /tmp/phase12_live_shapes.json):
      - فرض A1 ✗→✓: پاسخ واقعی {order: {...}, status: "ok"}؛
        شیء سفارش زیر کلید «order» است (نه «status»؛ top-level
        «status» فقط ok/failed است)
      - فرض A2 ✓: وضعیت‌های مستند Active/Done/Inactive/Canceled؛
        نمونهٔ زنده: «Done». Filled از واژگان صرافی نیست ولی برای
        سازگاری mockها قدیمی باقی می‌ماند.
      - پرشدگی: «matchedAmount» (نمونهٔ زنده 0.000008)؛
        executedAmount/filled alias قدیمی برای سازگاری testها.
    ساختار غیرdict → UNKNOWN (پاسخ خالی/ناقص) — R3.
    """
    if not isinstance(r, dict):
        return {"state": UNKNOWN, "filled": 0.0, "avg_px": 0.0}
    o = r.get("order") if isinstance(r.get("order"), dict) else \
        (r.get("status") if isinstance(r.get("status"), dict) else {})
    if not isinstance(o, dict) or not o:
        return {"state": UNKNOWN, "filled": 0.0, "avg_px": 0.0}
    st = _norm(o.get("status"))
    filled = _f(o.get("matchedAmount") or o.get("executedAmount")
                or o.get("filled"))
    avg = _f(o.get("averagePrice") or o.get("avgPrice"))
    if st == "unknown":
        return {"state": UNKNOWN, "filled": filled, "avg_px": avg}
    if st in _ORDER_CLOSED_STATES:
        return {"state": ORDER_CLOSED, "filled": filled, "avg_px": avg}
    if st in _ORDER_OPEN_STATES:
        return {"state": ORDER_OPEN, "filled": filled, "avg_px": avg}
    # st خالی یا رشتهٔ ناشناخته → ساختار/وضعیت نامعلوم (R3: نه حدس
    # باز)؛ پاسخ خالی dict بدون status همان blank قبلی است
    return {"state": UNKNOWN, "filled": filled, "avg_px": avg}


def parse_position_status(r):
    """پاسخ position_status → PositionView.

    فرض P1: نتیجه زیر کلید «position» است؛ خود r هم پذیرفته می‌شود.
    فرض P2: باز بودن با status=Open نشان داده می‌شود؛ مقدار باز واقعی
    «delegatedAmount» است (راستی‌آزمایی زندهٔ ۲۰۲۶-۱۱-۲۴: openAmount/
    closedAmount/amount همگی null بودند و delegatedAmount=4.19454 مقدار
    باز واقعی بود — بعد از close نصف → 2.10454 و status همچنان Open).
    closedAmount/closePrice اختیاری. ساختار غیرdict → UNKNOWN.
    """
    if not isinstance(r, dict):
        return {"state": UNKNOWN, "open_amount": 0.0,
                "closed_amount": 0.0, "close_px": 0.0}
    ps = r.get("position") if isinstance(r.get("position"), dict) else r
    if not isinstance(ps, dict):
        return {"state": UNKNOWN, "open_amount": 0.0,
                "closed_amount": 0.0, "close_px": 0.0}
    st = _norm(ps.get("status"))
    if st == "unknown":
        return {"state": UNKNOWN,
                "open_amount": _f(ps.get("openAmount")),
                "closed_amount": _f(ps.get("closedAmount")),
                "close_px": _f(ps.get("closePrice")
                                or ps.get("avgClosePrice"))}
    if st in _POSITION_CLOSED_STATES:
        return {"state": POSITION_CLOSED, "open_amount": 0.0,
                "closed_amount": _f(ps.get("closedAmount")),
                "close_px": _f(ps.get("closePrice")
                                or ps.get("avgClosePrice"))}
    # حالت‌های باز/در حال — مقدار باز ملاک است. زنده ۲۰۲۶-۱۱-۲۴:
    # openAmount=null → fallback delegatedAmount (مقدار وام‌گرفتهٔ باز)
    oa = _f(ps.get("openAmount"))
    if not oa:
        oa = _f(ps.get("delegatedAmount") or 0)
    if st in ("active", "open", "pending", "new") or oa > 0:
        return {"state": POSITION_OPEN, "open_amount": oa,
                "closed_amount": _f(ps.get("closedAmount")),
                "close_px": 0.0}
    # رشتهٔ ناشناخته بدون مقدار باز → UNKNOWN (نه حدس بسته)
    return {"state": UNKNOWN, "open_amount": oa,
            "closed_amount": _f(ps.get("closedAmount")),
            "close_px": 0.0}


def parse_order_id(r):
    """id سفارش از پاسخ ثبت: {order:{id}} یا {id}. فرض O1."""
    if not isinstance(r, dict):
        return None
    o = r.get("order") or r.get("position") or {}
    if isinstance(o, dict) and o.get("id") is not None:
        return o.get("id")
    return r.get("id")


def raw_status_str(r):
    """رشتهٔ خام وضعیت از پاسخ (برای تفتیک blank/unknown/unrecognized).

    فاز ۱۲ — شیء سفارش زیر «order»؛ top-level «status» فقط ok/failed
    است (رشته) — نباید به‌عنوان شیء سفارش خوانده شود.
    """
    if not isinstance(r, dict):
        return ""
    o = r.get("order") if isinstance(r.get("order"), dict) else \
        (r.get("status") if isinstance(r.get("status"), dict) else {})
    if not isinstance(o, dict):
        return ""
    return _norm(o.get("status"))


def closed_reject(r):
    """آیا سفارشِ بسته با «رد/لغو» بسته شده (نه Filled)?

    فقط برای پیامِ خروج: Filled با پرشدگی صفر نامعقول است ولی
    «Canceled بدون پرشدگی» رد قطعی است.
    """
    o = (r.get("order") if isinstance(r.get("order"), dict)
         else r.get("status")) if isinstance(r, dict) else {}
    if not isinstance(o, dict):
        return False
    return _norm(o.get("status")) in ("canceled", "cancelled",
                                      "rejected", "expired")


def closed_reason(r):
    """دلیل رشته‌ای بسته شدن (برای ژورنال/آلارم)."""
    o = (r.get("order") if isinstance(r.get("order"), dict)
         else r.get("status")) if isinstance(r, dict) else {}
    if isinstance(o, dict):
        return _norm(o.get("status")) or "closed"
    return "closed"


def parse_position_id(r):
    """id از پاسخ close — زندهٔ ۲۰۲۶-۱۱-۲۴ (فرض PO1 رد شد):

    پاسخ position_close فقط «order.id» (id سفارش close) برمی‌گرداند،
    نه position.id — و خود pid را هم ندارد. پس این تابع «id موجود در
    پاسخ» را می‌دهد (order-id) و مصرف‌کننده نباید آن را pid فرض کند؛
    برای pid باید position_id پاس را با فیلد positions/list تأیید کند.
    """
    if not isinstance(r, dict):
        return None
    o = r.get("position") or r.get("order") or {}
    if isinstance(o, dict) and o.get("id") is not None:
        return o.get("id")
    return r.get("id")


# ────────────────────────────────────────────────────────────────
# فرض‌های endpoint — یک‌جا، صریح، و روش راستی‌آزمایی read-only
ENDPOINT_ASSUMPTIONS = {
    "A1": {
        "title": "order_status شیء سفارش را زیر کلید «order» می‌دهد",
        "consumed_by": "parse_order_status (services/exchange_adaptor.py)",
        "current_guess": "{'order': {'status': 'Done'|'Active'|'Inactive'"
                        "|'Canceled', 'matchedAmount': …, "
                        "'unmatchedAmount': …, 'averagePrice': …}, "
                        "'status': 'ok'}",
        "live_verified": "2026-11-23 ✔ — نمونهٔ زندهٔ read-only: "
                         "{order:{status:'Done', matchedAmount:"
                         "'0.000008', averagePrice:'78754.99', "
                         "partial:false, …}, status:'ok'}",
        "verify_read_only": "order_status(order_id=<id سفارش موجود>) "
                            "→ ساختار پاسخ را ثبت/مقایسه کن؛ بدون تغییر",
    },
    "A2": {
        "title": "مقادیر وضعیت سفارش Active/Done/Inactive/Canceled "
                 "(مستندات spot_trade/مشاهده-وضعیت-سفارش)",
        "consumed_by": "parse_order_status",
        "current_guess": "Done=کامل؛ Active=باز با پرشدگی ناقص؛ "
                        "Inactive=stop-guard در انتظار؛ Canceled=لغو "
                        "با matchedAmount ممکن >0",
        "live_verified": "2026-11-23 ✔ (Done)؛ Active/Inactive/Canceled "
                         "از مستندات رسمی",
        "verify_read_only": "order_status روی سفارش Active و Done موجود",
    },
    "P1": {
        "title": "position_status نتیجه را زیر کلید «position» می‌دهد",
        "consumed_by": "parse_position_status",
        "current_guess": "{'position': {'status': 'active'|'closed', "
                        "'openAmount': …, 'closedAmount': …}}",
        "live_verified": "2026-11-24 ✔ تأیید زنده — {status:'ok', "
                         "position:{id:124117450, status:'Open', "
                         "side:'buy', leverage:3, collateral:…, "
                         "delegatedAmount:'4.19454', …}}؛ کلید "
                         "«position» موجود و پر",
        "verify_read_only": "position_status(position_id=<pid موجود>) "
                            "روی موقعیت باز و بستهٔ موجود",
    },
    "P2": {
        "title": "باز بودن = status=Open و مقدار باز «delegatedAmount»؛ "
                 "openAmount در API واقعی null است",
        "consumed_by": "parse_position_status",
        "current_guess": "active + openAmount>0 → باز؛ closed/"
                        "liquidated → بسته",
        "live_verified": "2026-11-24 ✗ mismatch واقعی (شکار شد) — "
                         "status='Open' (نه 'active') و openAmount/"
                         "amount/closedAmount همگی null؛ مقدار باز "
                         "واقعی delegatedAmount است. آداپتور اصلاح شد: "
                         "fallback delegatedAmount وقتی openAmount null/"
                         "صفر است؛ close کامل → status='Closed'",
        "verify_read_only": "position_status بعد از close کامل "
                            "(delegatedAmount=0?) و قبل آن",
    },
    "P3": {
        "title": "position_close فقط بخشی از مقدار را می‌بندد و باقی "
                 "را باز می‌گذارد (partial-fill ممکن)",
        "consumed_by": "_confirm_exit margin (auto_trader.py فاز ۹ R5)",
        "current_guess": "closedAmount<amount → residual باز می‌ماند",
        "live_verified": "2026-11-24 ✔ تأیید زنده — close(2.09727 از "
                         "4.19454) → delegatedAmount=2.10454 و status "
                         "همچنان 'Open'؛ residual واقعاً باز ماند؛ سپس "
                         "close کامل(2.10454) → status='Closed'",
        "verify_read_only": "position_close(<pid>, <amount کوچک>) روی "
                            "موقعیت آزمایشی کوچک + position_status "
                            "بعدش — مصرف‌کننده: خودش صرفاً read-only "
                            "در production نیست؛ فقط در محیط "
                            "آزمایشی",
    },
    "O1": {
        "title": "پاسخ ثبت سفارش id را زیر «order.id» می‌دهد",
        "consumed_by": "parse_order_id",
        "current_guess": "{'order': {'id': …}}",
        "live_verified": "2026-11-23 (نیمه) — orders_list با "
                         "details=2 فیلد id برمی‌گرداند (نمونهٔ زنده "
                         "5988347873)؛ پاسخ ثبت سفارش نهایی با اولین "
                         "سفارش موتور verify شود",
        "verify_read_only": "هر سفارش ثبت‌شدهٔ موجود: order_status("
                            "order_id=<id برگشتی>) باید همان سفارش "
                            "را برگرداند",
    },
    "PO1": {
        "title": "position_close id موقعیت را زیر «position.id» "
                 "می‌دهد",
        "consumed_by": "parse_position_id",
        "current_guess": "{'position': {'id': …}}",
        "live_verified": "2026-11-24 ✗ رد شد زنده — پاسخ close فقط "
                         "{status, order:{id:<order-id>, type:'sell', "
                         "side:'close', partial, …}} دارد؛ pid در پاسخ "
                         "نیست. parse_position_id حالا order-id را "
                         "برمی‌گرداند و مستند شد که pid نیست؛ pid باید "
                         "از positions/list تأیید شود",
        "verify_read_only": "position_status(position_id=<id برگشتی>)",
    },
}


def verify_live(client, log=None):
    """راستی‌آزمایی زندهٔ فرض‌ها — فقط خواندنی.

    ورودی client باید خودش endpointهای read-only را صدا بزند.
    هیچ سفارش/لغو/بسته‌سازی نمی‌گذارد (P3 عمداً اینجا اجرا نمی‌شود —
    آن فرض فقط با close کوچکِ آزمایشی در محیط آزمون قابل چک است).

    خروجی: {کلید فرض: «unverifiable» | «mismatch:<جزئیات>» | «ok»}
    + دکمهٔ تصمیم: هیچ تغییری خودکار اعمال نمی‌شود؛ نتایج برای بازبینی
    انسانی ذخیره می‌شود.
    """
    res = {}
    # P1/P2: نیاز به position_status روی pid موجود
    pid = getattr(client, "_last_known_position_id", None)
    if pid is None:
        res["P1"] = res["P2"] = "unverifiable (no known pid)"
    else:
        try:
            r = client.position_status(int(pid))
            v = parse_position_status(r)
            res["P1"] = "ok" if isinstance(
                r.get("position"), dict) else \
                "mismatch: کلید position غایب — ساختار واقعی:" \
                f" {sorted(r)[:6]}"
            res["P2"] = ("ok" if v["state"] in (POSITION_OPEN,
                                                POSITION_CLOSED)
                         else f"mismatch: state={v['state']}")
        except Exception as ex:                    # noqa: BLE001
            res["P1"] = res["P2"] = f"error: {ex}"
    # A1/A2/O1: نیاز به سفارش موجود
    oid = getattr(client, "_last_known_order_id", None)
    if oid is None:
        res["A1"] = res["A2"] = res["O1"] = \
            "unverifiable (no known order)"
    else:
        try:
            r = client.order_status(order_id=int(oid))
            v = parse_order_status(r)
            # فاز ۱۲ — شیء سفارش زیر کلید «order» (شاهد زنده)؛
            # «status» سطح-بالا فقط ok/failed است — آن را نباید
            # به‌عنوان جایگزین شیء سفارش بپذیریم
            res["A1"] = "ok" if isinstance(r.get("order"), dict) else \
                "mismatch: کلید order غایب — ساختار واقعی:" \
                f" {sorted(r)[:6]}"
            res["A2"] = ("ok" if v["state"] in (ORDER_OPEN, ORDER_CLOSED)
                         else f"mismatch: state={v['state']}"
                         f" raw={raw_status_str(r)!r}")
            res["O1"] = "ok" if (r.get("order") or {}).get("id") \
                == int(oid) else \
                "mismatch: order.id با id درخواستی همخوان نیست"
        except Exception as ex:                    # noqa: BLE001
            res["A1"] = res["A2"] = res["O1"] = f"error: {ex}"
    # P3/PO1: نیازمند عملیات نوشتاری کوچک — عمداً خارج از verify_live
    res["P3"] = "not-verified (needs scripted close in test env)"
    res["PO1"] = "not-verified (needs close in test env)"
    if log:
        for k, v in res.items():
            log("endpoint_assumption", key=k, result=v)
    return res
