#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """فاز ۱۰ — Regression: آداپتور endpoint + soak/fuzz.

    آفلاین؛ mock قطعی. سه بخش:
      A) پارس آداپتور: جدول شکل‌های واقعی/آلوده + fail-closed
      B) verify-live فقط-خواندنی با mock (بدون عملیات نوشتاری)
      C) smoke fuzz (۳ seed × ۶۰ چرخه — نسخهٔ کامل ۳۰×۲۰۰ جدا اجرا می‌شود)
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
    print("Phase10-A — پارس واحد endpoint (جدول شکل‌ها)")
    # ═══════════════════════════════════════════════════════════════

    check("order Filled کامل → CLOSED+filled",
          AD.parse_order_status({"status": {"status": "Filled",
                                            "executedAmount": "0.01",
                                            "averagePrice": "100000"}}) ==
          {"state": AD.ORDER_CLOSED, "filled": 0.01, "avg_px": 100000.0})
    check("order New → OPEN",
          AD.parse_order_status({"status": {"status": "New",
                                            "executedAmount": 0}})["state"]
          == AD.ORDER_OPEN)
    check("order Unknown صریح → UNKNOWN",
          AD.parse_order_status({"status": {"status": "Unknown"}})["state"]
          == AD.UNKNOWN)
    check("order payload خالی (dict بدون status) → UNKNOWN (نه حدس باز)",
          AD.parse_order_status({"status": {}})["state"] == AD.UNKNOWN)
    check("order بدون کلید status/order → UNKNOWN",
          AD.parse_order_status({"foo": 1})["state"] == AD.UNKNOWN)
    check("order غیرdict (None) → UNKNOWN",
          AD.parse_order_status(None)["state"] == AD.UNKNOWN)
    check("order رشتهٔ ناشناخته → UNKNOWN (نه حدس)",
          AD.parse_order_status({"status": {"status": "WeirdState"}})
          ["state"] == AD.UNKNOWN)
    check("order الفبای وضعیت حساس به بزرگی → نرمال",
          AD.parse_order_status({"status": {"status": "FILLED"}})["state"]
          == AD.ORDER_CLOSED)
    check("order key alias: filled/avgPrice",
          AD.parse_order_status({"status": {"status": "Filled",
                                            "filled": 5, "avgPrice": 7}})
          == {"state": AD.ORDER_CLOSED, "filled": 5.0, "avg_px": 7.0})
    check("order NaN amount → 0 (نه گسترش)",
          AD.parse_order_status({"status": {"status": "Filled",
                                            "executedAmount": float("nan")}})
          ["filled"] == 0.0)

    check("position active با openAmount → OPEN+open",
          AD.parse_position_status({"position": {"status": "active",
                                                  "openAmount": "0.005",
                                                  "closedAmount": "0.005"}})
          == {"state": AD.POSITION_OPEN, "open_amount": 0.005,
              "closed_amount": 0.005, "close_px": 0.0})
    check("position closed با closePrice → CLOSED+px",
          AD.parse_position_status({"position": {"status": "closed",
                                                  "closePrice": "98000"}})
          ["close_px"] == 98000.0)
    check("position liquidated → CLOSED",
          AD.parse_position_status({"position": {"status": "liquidated"}})
          ["state"] == AD.POSITION_CLOSED)
    check("position Unknown → UNKNOWN",
          AD.parse_position_status({"position": {"status": "Unknown"}})
          ["state"] == AD.UNKNOWN)
    check("position payload خالی → UNKNOWN",
          AD.parse_position_status({"position": {}})["state"] == AD.UNKNOWN)
    check("position بدون کلید position → UNKNOWN",
          AD.parse_position_status({"x": 2})["state"] == AD.UNKNOWN)
    check("position رشتهٔ ناشناخته بدون openAmount → UNKNOWN",
          AD.parse_position_status({"position": {"status": "????"}})
          ["state"] == AD.UNKNOWN)
    check("position openAmount>0 بدون status → OPEN (مقدار ملاک)",
          AD.parse_position_status({"position": {"openAmount": 0.01}})
          ["state"] == AD.POSITION_OPEN)

    check("parse_order_id {order:{id}} → id (O1)",
          AD.parse_order_id({"order": {"id": 77}}) == 77)
    check("parse_order_id fallback {id}",
          AD.parse_order_id({"id": 88}) == 88)
    check("parse_order_id None-safe",
          AD.parse_order_id(None) is None)
    check("parse_position_id {position:{id}} → id (PO1)",
          AD.parse_position_id({"position": {"id": 555}}) == 555)

    check("closed_reject: Canceled بدون پرشدگی → True",
          AD.closed_reject({"status": {"status": "Canceled"}}))
    check("closed_reject: Filled → False",
          not AD.closed_reject({"status": {"status": "Filled"}}))
    check("closed_reason رشته",
          AD.closed_reason({"status": {"status": "Rejected"}}) == "rejected")
    check("raw_status_str خالی → ''",
          AD.raw_status_str({"status": {}}) == "")

    print("Phase10-B — verify-live فقط-خواندنی (mock)")


    class VC:
        """mock برای verify_live — فقط دو endpoint خواندنی صدا می‌شود."""

        def __init__(self, pid, oid, shapes):
            self._last_known_position_id = pid
            self._last_known_order_id = oid
            self.shapes = shapes          # dict پاسخ‌های ساختگی
            self.calls = []

        def position_status(self, pid):
            self.calls.append(("position_status", pid))
            return self.shapes.get("position")

        def order_status(self, order_id=None, client_order_id=None):
            self.calls.append(("order_status", order_id))
            return self.shapes.get("order")


    # فاز ۱۲ — mock به شکل واقعی زندهٔ ثبت‌شده: شیء سفارش زیر «order»
    vc = VC(555, 901, {
        "position": {"position": {"status": "active", "openAmount": 0.01}},
        "order": {"order": {"id": 901, "status": "Done",
                            "matchedAmount": 0.01,
                            "averagePrice": 78754.99},
                  "status": "ok"}})
    res = AD.verify_live(vc)
    check("P1/P2 ok با ساختار مستند",
          res["P1"] == "ok" and res["P2"] == "ok", str(res))
    check("A1/A2 ok",
          res["A1"] == "ok" and res["A2"] == "ok", str(res))
    check("O1: order.id همخوان با id درخواستی",
          res["O1"] == "ok", str(res))
    check("فقط دو endpoint خواندنی صدا شد (بدون write)",
          set(c[0] for c in vc.calls) == {"position_status",
                                          "order_status"})
    vc2 = VC(555, 901, {"position": {"x": 1},
                        "order": {"order": {"status": "Weird"}}})
    res2 = AD.verify_live(vc2)
    check("ساختار متفاوت → mismatch گزارش (نه حدس)",
          res2["P1"].startswith("mismatch") and
          res2["A2"].startswith("mismatch"), str(res2))
    vc3 = VC(None, None, {})
    res3 = AD.verify_live(vc3)
    check("بدون id شناخته → unverifiable (نه crash)",
          "unverifiable" in res3["P1"] and "unverifiable" in res3["A1"])
    check("P3/PO1 عمداً در verify اجرا نمی‌شوند",
          res3["P3"].startswith("not-verified") and
          res3["PO1"].startswith("not-verified"))
    check("ENDPOINT_ASSUMPTIONS هفت کلید دارد",
          set(AD.ENDPOINT_ASSUMPTIONS) ==
          {"A1", "A2", "P1", "P2", "P3", "O1", "PO1"})
    check("هر فرض روش راستی‌آزمایی read-only دارد",
          all(v.get("verify_read_only")
              for v in AD.ENDPOINT_ASSUMPTIONS.values()))

    print("Phase10-C — smoke fuzz (۳ seed × ۶۰ چرخه)")
    import fuzz_v94_phase10_soak as FZ
    vs = []
    for s in (101, 202, 303):
        vs.extend(FZ.run_seed(s, cycles=60))
    check("smoke fuzz بدون نقض invariant", not vs,
          "; ".join(vs[:2]) if vs else "")

    print("═" * 66)
    print(f"نتیجهٔ Phase10: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
