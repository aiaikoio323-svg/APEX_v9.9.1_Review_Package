#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """فاز ۱۱ — Regression: R7 (خروج جزئی spot: residual/گارد/false-closure).

    سه گپ گزارش فاز ۱ + یک باگ رانشده در فاز ۱۰ (missing return در
    شاخهٔ OPEN/0) — همه آفلاین، mock قطعی:

      A) false-closure: سفارش خروج OPEN با filled=0 → دفتر باید باز بماند
         (بسته‌شدن فقط با Filled کامل) — باگ فاز ۱۰ همین‌جا بود.
      B) partial-exit: نصف پر شد → مقدار کاهش، id پاک، گارد residual
         re-arm (اندازهٔ باقی‌مانده) → چرخهٔ بعد residual بازارسال.
      C) بازارسال residual: سقف exit_residual_max_cycles → بعد ۵ چرخه
         همگرا نشد → recovery_lock (نه حلقهٔ بی‌پایان).
      D) residual بعداً کامل پر شد → بسته + History با پرچم partial.
    """
    import os
    import sys
    import time

    import json as J

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    import execution_sm as ESM
    # v9.4 Phase22 — زمان-مستقل‌سازی (پنجشنبه/جمعه: قفل تهران؛
    # بازتولید ۲۰۲۶-۱۱-۲۶) + مهر قیمت تازه برای live-sim.
    from test_common_v94 import patch_tehran_open, card_with_fresh_ts
    patch_tehran_open()

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MockClient:
        def __init__(self):
            self.wallets_data = [{"currency": "usdt", "balance": "10000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.positions = []
            self.pos_states = {}
            self.canceled = []
            self._next_id = 500
            self._next_pid = 900

        def _id(self):
            self._next_id += 400
            return self._next_id

        def wallets_list(self, wtype="spot"):
            return {"wallets": self.wallets_data}

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
            return {"stats": {}}

        def ohlc_df(self, market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = self.btc_price
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                    "volume": v}

        def margin_markets(self):
            return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                             "sellEnabled": True,
                                             "maxLeverage": 5}}}

        def positions_list(self, src=None, status="active"):
            return {"positions": self.positions}

        def position_status(self, position_id):
            st = self.pos_states.get(int(position_id),
                                     {"status": "active",
                                      "openAmount": 0.01})
            return {"position": st}

        def position_close(self, pid, amount, execution="market", **kw):
            self.orders.append({"id": self._id(), "type": "close",
                                "amount": amount, "execution": "market"})
            self.pos_states[int(pid)] = {"status": "closed", "openAmount": 0}
            return {"position": {"id": pid, "status": "closed"}}

        def normalize_order(self, m, p, a):
            return round(p, 2), round(a, 8)

        def min_order_value(self, dst):
            return 10.0

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            self.orders.append({"type": otype, "execution": execution,
                                "price": price, "amount": amount})
            oid = self._id()
            if execution == "stop_market":
                self.order_states[oid] = {"status": "Active",
                                          "executedAmount": 0,
                                          "averagePrice": 0}
            else:
                self.order_states[oid] = {"status": "New",
                                          "executedAmount": 0,
                                          "averagePrice": 0}
            return {"order": {"id": oid}}

        def margin_add_order(self, otype, src, dst, amount, price=None,
                             leverage=1, execution="limit", **kw):
            return self.spot_add_order(otype, src, dst, amount, price,
                                       execution, **kw)

        def order_status(self, order_id=None, client_order_id=None):
            st = self.order_states.get(int(order_id), {})
            return {"status": st}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            self.canceled.append(int(order_id) if order_id else order_id)
            return {"status": "ok"}


    def crash_ohlc_factory(px0):
        def crash_ohlc(market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = px0 / 1.05
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0002 if i < n - 2 else 0.80
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                    "volume": v}
        return crash_ohlc


    TMP = "/tmp/test_v94_p11"


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        # v9.5.1 — پاک‌سازی کاملِ پوشه (rmtree): بقای residue بین
        # runها → rebuild/قفل بازیابی → flake مقطعی.
        import shutil
        if os.path.exists(p):
            shutil.rmtree(p, ignore_errors=True)
        os.makedirs(p, exist_ok=True)
        return p


    CFG = {"market_pref": "USDT", "dry_run": False, "mode": "spot",
           "auto_trade": True, "assets": ["BTCUSDT"],
           "permissions": ["spot_buy", "spot_sell", "margin_buy",
                           "margin_sell"],
           "budget_amount": 10000, "budget_currency": "USDT",
           "max_order_pct": 60, "leverage": 2, "max_open_positions": 5,
           "equity_override": 10000}


    def mk(sub):
        c = MockClient()
        e = TradeEngine(c, fresh(sub), cfg=dict(CFG))
        return c, e


    def drive(c, e):
        rows = e.scan_once()
        r = rows[0]
        assert r.get("executed") is True, str(r.get("reason"))[:80]
        oid = [k for k, p in e.state["open"].items()
               if p.get("symbol") == "BTCUSDT"][0]
        p = e.state["open"][oid]
        # پرشدگی کامل ورود + استقرار
        c.order_states[int(p["api_id"])] = {"status": "Filled",
                                            "executedAmount":
                                            p["order_amount"],
                                            "averagePrice": p["price"]}
        e._reconcile_orders()
        return oid, e.state["open"][oid]


    def drive_exit(c, e, oid=None):
        """قیمت را زیر استاپ ببر → خروج ارسال شود."""
        if oid is None or oid not in e.state["open"]:
            oid = [k for k in e.state["open"]
                   if e.state["open"][k].get("symbol") == "BTCUSDT"][0]
        p = e.state["open"][oid]
        card, _ = e.build_card("BTCUSDT")
        c.ohlc_df = crash_ohlc_factory(card["stop_long"] * 1.5)
        e.manage_positions()
        return e.state["open"].get(oid)


    def journal_kinds(e):
        ks = []
        fp = os.path.join(e.state_dir, "engine_journal.jsonl")
        if os.path.exists(fp):
            for line in open(fp, encoding="utf-8"):
                try:
                    ks.append(J.loads(line).get("kind"))
                except Exception:
                    pass
        return ks


    print("═" * 66)
    print("A) false-closure: خروج OPEN/filled=0 → دفتر باز می‌ماند")
    c, e = mk("a")
    oid, p = drive(c, e)
    gid0 = p["stop_guard_id"]
    p = drive_exit(c, e)
    exit_api = int(p["exit_api_id"])
    assert p.get("esm") in (ESM.EXIT_PENDING, ESM.EXIT_SUBMITTED), p.get("esm")
    # سفارش خروج هنوز OPEN بدون پرشدگی
    c.order_states[exit_api] = {"status": "Active", "executedAmount": 0,
                                "averagePrice": 0}
    e.manage_positions()
    p2 = e.state["open"].get(oid)
    check("OPEN/0 → دفتر باز (نه بسته)", p2 is not None,
          f"esm={p2 and p2.get('esm')}")
    check("OPEN/0 → History خالی", len(e.state["history"]) == 0)
    check("OPEN/0 → گارد لغو نشد", gid0 not in c.canceled)
    check("OPEN/0 → residual بازارسال نشد (سفارش زنده است)",
          p2 and p2.get("exit_api_id") == exit_api)

    print("B) partial: نصف پر شد → مقدار/id/گارد → بازارسال residual")
    c, e = mk("b")
    oid, p = drive(c, e)
    gid0 = p["stop_guard_id"]
    p = drive_exit(c, e)
    exit_api = int(p["exit_api_id"])
    want = float(p["amount"])
    half = want / 2
    c.order_states[exit_api] = {"status": "Filled", "executedAmount": half,
                                "averagePrice": p["price"]}
    e.manage_positions()          # → partial ثبت + re-arm گارد
    p2 = e.state["open"].get(oid)
    check("باقی‌مانده در دفتر (amount=نصف)", p2 is not None and
          abs(p2.get("amount") - half) < 1e-12,
          f"amount={p2 and p2.get('amount')} want={want}")
    check("exit_partial=True ثبت شد", p2 and p2.get("exit_partial"))
    check("exit_api_id قدیمی دیگر مرجع نیست (id جدید residual)", p2 and
          p2.get("exit_api_id") and int(p2["exit_api_id"]) != exit_api,
          f"api={p2 and p2.get('exit_api_id')}")
    check("partial_exit_filled انباشته = نصف", p2 and
          abs(p2.get("partial_exit_filled", 0) - half) < 1e-12)
    # گارد residual: گارد جدید به اندازهٔ نصف ثبت، قدیم لغو
    guards = [o for o in c.orders if o["execution"] == "stop_market"]
    check("گارد residual با اندازهٔ باقی‌مانده ثبت شد", guards and
          abs(guards[-1]["amount"] - half) < 1e-12,
          f"last guard amt={guards[-1]['amount'] if guards else None}")
    check("گارد قدیمی لغو شد", gid0 in c.canceled)
    check("دفتر/History: بسته نه", p2 is not None and
          len(e.state["history"]) == 0)
    # بازارسال residual همان چرخهٔ مدیریت بعد از partial ثبت شد
    check("residual همان چرخه/چرخهٔ بعد بازارسال شد",
          any(k == "exit_retry_submitted" for k in journal_kinds(e)) or
          p2.get("exit_api_id"))
    new_exit = p2 and p2.get("exit_api_id")
    check("residual با exit_api_id جدید (≠ قدیم)", new_exit and
          int(new_exit) != exit_api, f"new={new_exit}")
    # residual کامل پر شود → بسته + History با پرچم partial
    c.order_states[int(new_exit)] = {"status": "Filled",
                                     "executedAmount": half,
                                     "averagePrice": p2["price"]}
    e.manage_positions()
    p3 = e.state["open"].get(oid)
    check("residual کامل → بسته", p3 is None or
          p3.get("esm") in (ESM.POSITION_CLOSED, ESM.CLOSED))
    h = e.state["history"][-1:]
    check("History با پرچم partial ثبت شد", h and
          h[0].get("exit_partial") is True and
          h[0].get("partial_exit_filled", 0) > 0)

    print("C) residual همگرا نمی‌شود → سقف → recovery (نه حلقه)")
    c, e = mk("c")
    oid, p = drive(c, e)
    p = drive_exit(c, e)
    exit_api = int(p["exit_api_id"])
    want = float(p["amount"])
    c.order_states[exit_api] = {"status": "Filled",
                               "executedAmount": want * 0.6,
                               "averagePrice": p["price"]}
    e.manage_positions()          # partial → residual ثبت
    orders_before = len(c.orders)
    for _ in range(8):             # هر چرخه: بازارسال، باز partial 60٪
        p = e.state["open"].get(oid)
        if not p:
            break
        ea = p.get("exit_api_id")
        if ea:
            c.order_states[int(ea)] = {
                "status": "Filled",
                "executedAmount": float(p["amount"]) * 0.6,
                "averagePrice": p["price"]}
        e.manage_positions()
    p = e.state["open"].get(oid)
    check("residual چسبیده → recovery_lock (نه حلقهٔ بی‌پایان)", p and
          p.get("esm") == ESM.RECOVERY_REQUIRED,
          f"esm={p and p.get('esm')} tries={p and p.get('exit_residual_tries')}")
    check("recovery در state ثبت شد", oid in
          (e.state.get("recovery") or {}))
    check("تلاش‌ها سقف‌دار بود (≤ ۶)", p and
          int(p.get("exit_residual_tries") or 0) <= 6)

    print("D) دفتر باز بعد partial هرگز «ادعای بسته» ندارد (iv6)")
    c, e = mk("d")
    oid, p = drive(c, e)
    p = drive_exit(c, e)
    exit_api = int(p["exit_api_id"])
    c.order_states[exit_api] = {"status": "Filled",
                               "executedAmount": float(p["amount"]) * 0.9,
                               "averagePrice": p["price"]}
    e.manage_positions()
    p2 = e.state["open"].get(oid)
    check("90٪ پر شد → هنوز residual باز است", p2 is not None and
          p2.get("amount") > 0)
    check("هیچ history بدون بسته‌شدن واقعی", len(e.state["history"]) == 0)

    print("═" * 66)
    print(f"نتیجهٔ Phase11: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
