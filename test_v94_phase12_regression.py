#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """فاز ۱۲ — Regression: راستی‌آزمایی زندهٔ فرض‌های endpoint.

    آفلاین — با payloadهای واقعی ضبط‌شده از پاسخ زندهٔ صرافی
    (۲۰۲۶-۱۱-۲۳، فقط-خواندنی؛ بدون هیچ سفارش/لغو/بسته‌سازی).
    ساختارها عین /tmp/phase12_live_shapes.json.

    توجه: تست آفلاین است و کلید نمی‌خواهد؛ اجرای زندهٔ مستقل با
    verify_live_phase12.py (کلید از work_v94/secrets/nobitex.env).
    """
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from services import exchange_adaptor as AD

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    print("═" * 66)
    print("Phase12-A — پارس payload واقعی ضبط‌شده (زنده)")

    # عین پاسخ زندهٔ /market/orders/status (id واقعی سفارش Done)
    LIVE_ORDER_DONE = {
        "order": {
            "id": 5988347873, "status": "Done", "type": "buy",
            "execution": "Market", "tradeType": "Spot",
            "srcCurrency": "Bitcoin", "dstCurrency": "Tether",
            "price": "market", "amount": "0.000008",
            "matchedAmount": "0.000008", "unmatchedAmount": "0",
            "averagePrice": "78754.99", "partial": False,
            "totalPrice": "0.63003992",
            "totalOrderPrice": "0.69313168", "fee": "0.0000000104",
            "clientOrderId": None, "market": "BTC-USDT",
            "created_at": 1737000000, "user": 0},
        "status": "ok"}

    v = AD.parse_order_status(LIVE_ORDER_DONE)
    check("زنده: Done → CLOSED + matchedAmount→filled",
          v == {"state": AD.ORDER_CLOSED, "filled": 8e-06,
                "avg_px": 78754.99}, str(v))
    check("زنده: top-level status='ok' رشته — نه شیء سفارش",
          AD.raw_status_str(LIVE_ORDER_DONE) == "done")
    check("زنده: closed_reject(Done)=False (پرشدگی کامل)",
          not AD.closed_reject(LIVE_ORDER_DONE))
    check("زنده: O1 — parse_order_id از {order:{id}}",
          AD.parse_order_id(LIVE_ORDER_DONE) == 5988347873)
    check("زنده: closed_reason",
          AD.closed_reason(LIVE_ORDER_DONE) == "done")

    # سفارش Canceled مستند (matchedAmount ممکن >0)
    LIVE_ORDER_CANCELED = {
        "order": {"id": 901, "status": "Canceled",
                  "matchedAmount": "0.002", "unmatchedAmount": "0.003",
                  "averagePrice": "78000", "partial": True},
        "status": "ok"}
    v = AD.parse_order_status(LIVE_ORDER_CANCELED)
    check("مستند: Canceled → CLOSED با filled=matched",
          v["state"] == AD.ORDER_CLOSED and v["filled"] == 0.002, str(v))
    check("مستند: closed_reject(Canceled)=True",
          AD.closed_reject(LIVE_ORDER_CANCELED))

    # سفارش Active مستند (باز، مقدار پرنشده)
    LIVE_ORDER_ACTIVE = {
        "order": {"id": 902, "status": "Active",
                  "matchedAmount": "0.001", "unmatchedAmount": "0.004",
                  "averagePrice": "77900"},
        "status": "ok"}
    v = AD.parse_order_status(LIVE_ORDER_ACTIVE)
    check("مستند: Active → OPEN با filled=0.001",
          v == {"state": AD.ORDER_OPEN, "filled": 0.001,
                "avg_px": 77900.0}, str(v))

    # Inactive = stop-guard در انتظار (باز) — مستندات
    LIVE_ORDER_INACTIVE = {
        "order": {"id": 903, "status": "Inactive",
                  "matchedAmount": "0", "unmatchedAmount": "0.01"},
        "status": "ok"}
    v = AD.parse_order_status(LIVE_ORDER_INACTIVE)
    check("مستند: Inactive (stop-guard) → OPEN نه UNKNOWN",
          v["state"] == AD.ORDER_OPEN, str(v))

    print("Phase12-B — سازگاری adapter با کلاینت v9.4")

    # کلاینت قبلی مقادیر mock قدیمی {status:{...}} می‌فرستاد؛ backward-compat
    LEGACY_SHAPE = {"status": {"status": "Filled",
                               "executedAmount": 0.01,
                               "averagePrice": 100000}}
    v = AD.parse_order_status(LEGACY_SHAPE)
    check("legacy {status:{Filled}} → CLOSED (سازگاری testها)",
          v == {"state": AD.ORDER_CLOSED, "filled": 0.01,
                "avg_px": 100000.0}, str(v))
    # رشتهٔ ناشناخته همچنان UNKNOWN (fail-closed حفظ شد)
    check("رشتهٔ ناشناخته → UNKNOWN (R3 حفظ)",
          AD.parse_order_status({"order": {"status": "Weird"}})
          ["state"] == AD.UNKNOWN)
    check("payload خالی {order:{}} → UNKNOWN",
          AD.parse_order_status({"order": {}})["state"] == AD.UNKNOWN)
    check("top-level فقط status='ok' بدون order → UNKNOWN",
          AD.parse_order_status({"status": "ok"})["state"] == AD.UNKNOWN)

    print("Phase12-C — ENDPOINT_ASSUMPTIONS به‌روزشده")

    check("A1 عنوان/محتوا = کلید order (زنده تأیید)",
          "order" in AD.ENDPOINT_ASSUMPTIONS["A1"]["title"] and
          AD.ENDPOINT_ASSUMPTIONS["A1"].get("live_verified"))
    check("A2 شامل Done/Inactive (مستندات)",
          "Done" in AD.ENDPOINT_ASSUMPTIONS["A2"]["current_guess"] and
          "Inactive" in AD.ENDPOINT_ASSUMPTIONS["A2"]["current_guess"])
    check("P1 live_verified = unverifiable یا تأیید زندهٔ بعدی",
          ("unverifiable" in AD.ENDPOINT_ASSUMPTIONS["P1"].get(
              "live_verified", ""))
          or ("تأیید زنده" in AD.ENDPOINT_ASSUMPTIONS["P1"].get(
              "live_verified", "")))
    check("P2 نکتهٔ لیکویید-تسویه‌نشده در active (مستندات)",
          "active" in AD.ENDPOINT_ASSUMPTIONS["P2"].get(
              "live_verified", ""))
    check("هر فرض verify_read_only دارد",
          all(v.get("verify_read_only")
              for v in AD.ENDPOINT_ASSUMPTIONS.values()))

    print("Phase12-D — verify_live با mock به شکل زنده")


    class VC:
        def __init__(self, pid, oid, shapes):
            self._last_known_position_id = pid
            self._last_known_order_id = oid
            self.shapes = shapes
            self.calls = []

        def position_status(self, pid):
            self.calls.append(("position_status", pid))
            return self.shapes.get("position")

        def order_status(self, order_id=None, client_order_id=None):
            self.calls.append(("order_status", order_id))
            return self.shapes.get("order")


    vc = VC(None, 5988347873, {
        "order": {"order": {"id": 5988347873, "status": "Done",
                            "matchedAmount": "0.000008",
                            "averagePrice": "78754.99"},
                  "status": "ok"}})
    res = AD.verify_live(vc)
    check("بدون pid → P1/P2 unverifiable؛ A1/A2/O1 ok",
          "unverifiable" in res["P1"] and res["A1"] == "ok" and
          res["A2"] == "ok" and res["O1"] == "ok", str(res))
    check("فقط endpointهای خواندنی صدا شد",
          set(c[0] for c in vc.calls) == {"order_status"})
    vc2 = VC(None, 5988347873,
             {"order": {"order": {"id": 999, "status": "Done"},
                        "status": "ok"}})
    res2 = AD.verify_live(vc2)
    check("O1 mismatch وقتی order.id≠درخواست",
          res2["O1"].startswith("mismatch"), str(res2))

    print("═" * 66)
    print(f"نتیجهٔ Phase12: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
