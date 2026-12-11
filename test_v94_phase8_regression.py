#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase8 — Regression: R4 (قفل مشترک اجرا) + R2 (لغو فوری remnant).

    آفلاین؛ fault: تأخیر API برای باز کردن پنجرهٔ رقابت thread.
    """
    import os
    import sys
    import time
    import threading

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    # v9.4 Phase22 (P0-2) — مهر قیمت تازه در live-sim
    from test_common_v94 import card_with_fresh_ts, fresh_price_ts_ms

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MC:
        def __init__(self, order_delay=0.0):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.canceled = []
            self.order_delay = order_delay
            self._n = 500

        def _id(self):
            self._n += 400
            return self._n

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
            return {"positions": []}

        def position_status(self, position_id):
            return {"position": {"status": "active"}}

        def normalize_order(self, m, p, a):
            return round(p, 2), round(a, 8)

        def min_order_value(self, dst):
            return 10.0

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            if self.order_delay:
                time.sleep(self.order_delay)
            self.orders.append({"type": otype, "execution": execution,
                                "amount": amount})
            oid = self._id()
            self.order_states[oid] = {"status": "Filled",
                                      "executedAmount": amount,
                                      "averagePrice": price or
                                      self.btc_price}
            return {"order": {"id": oid}}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            self.canceled.append(int(order_id))
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase8"
    CFG = {
        "market_pref": "USDT", "dry_run": False, "mode": "spot",
        "auto_trade": True, "assets": ["BTCUSDT"],
        "permissions": ["spot_buy", "spot_sell"],
        "budget_amount": 5000, "budget_currency": "USDT",
        "max_order_pct": 60, "max_exposure_pct": 60.0,
        "max_open_positions": 10, "equity_override": 5000,
        "allow_manual": True}


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        for f in ("engine_state.json", "engine_journal.jsonl",
                  "apex_ledger.sqlite"):
            fp = os.path.join(p, f)
            if os.path.exists(fp):
                os.remove(fp)
        return p


    def mk(sub, order_delay=0.0):
        c = MC(order_delay=order_delay)
        e = TradeEngine(c, fresh(sub), cfg=dict(CFG))
        return c, e


    from services import execution_service as XS

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("Phase8 — R4: قفل مشترک اجرا + R2: لغو فوری remnant")
    # ════════════════════════════════════════════════════════════════

    print("R4-1) دو submit_manual هم‌زمان → فقط یکی عبور")
    c, e = mk("r4_1", order_delay=0.15)
    results = []
    def w():
        r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1,
                             100000.0, price_ts_ms=fresh_price_ts_ms())
        results.append(r)
    ts = [threading.Thread(target=w) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    n_ok = sum(1 for r in results if r.get("ok"))
    check("فقط ۱ ورود موفق", n_ok == 1, str(n_ok))
    check("۱ سفارش live", len(c.orders) == 1, str(len(c.orders)))
    check("۱ رکورد open", len(e.state["open"]) == 1)
    check("دومی duplicate رد شد",
          any(r.get("code") == "duplicate-submission"
              for r in results if not r.get("ok")))

    print("R4-2) manual هم‌زمان با auto → فقط یکی")
    c, e = mk("r4_2", order_delay=0.15)
    results = []
    def wm():
        results.append(XS.submit_manual(e, "BTCUSDT", "buy", 0.01,
                                        "spot", 1, 100000.0,
                                        price_ts_ms=fresh_price_ts_ms()))
    def wa():
        nb = e._symbol_nobitex("BTCUSDT")
        results.append(XS.submit_auto(
            e, "BTCUSDT", card_with_fresh_ts(None), nb, "LONG",
            {"price": 100000.0, "amount": 0.01, "notional": 1000.0,
             "client_order_id": "APXR42"}, 95000.0))
    ts = [threading.Thread(target=wm), threading.Thread(target=wa)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    n_exec = sum(1 for r in results
                 if r.get("ok") or r.get("executed"))
    check("فقط ۱ اجرا", n_exec == 1, str(n_exec))
    check("۱ سفارش live", len(c.orders) == 1, str(len(c.orders)))

    print("R4-3) سریال (نه هم‌زمان) → هر دو مجاز")
    c, e = mk("r4_3")
    r1 = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0,
                          price_ts_ms=fresh_price_ts_ms())
    r2 = XS.submit_manual(e, "BTCUSDT", "buy", 0.005, "spot", 1, 100000.0,
                          price_ts_ms=fresh_price_ts_ms())
    check("هر دو سریال ok", r1.get("ok") and r2.get("ok"))
    check("۲ سفارش", len(c.orders) == 2, str(len(c.orders)))

    print("R4-4) کرش داخل submit → قفل آزاد می‌شود (نه نشتی)")
    c, e = mk("r4_4")
    orig = e._wallet_balance
    def boom(*a, **kw):
        raise RuntimeError("wallet boom")
    e._wallet_balance = boom
    try:
        XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0,
                         price_ts_ms=fresh_price_ts_ms())
    except RuntimeError:
        pass
    e._wallet_balance = orig
    # قفل باید آزاد باشد — submit بعدی کار می‌کند
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0,
                         price_ts_ms=fresh_price_ts_ms())
    check("بعد از کرش قفل آزاد", r.get("ok") is True,
          str(r.get("code")))

    print("R4-5) قفل per-engine — موتورهای مختلف آزادند")
    c, e = mk("r4_5a", order_delay=0.15)
    c2, e2 = mk("r4_5b", order_delay=0.15)
    results = []
    def w1():
        results.append(XS.submit_manual(e, "BTCUSDT", "buy", 0.01,
                                        "spot", 1, 100000.0,
                                        price_ts_ms=fresh_price_ts_ms()))
    def w2():
        results.append(XS.submit_manual(e2, "BTCUSDT", "buy", 0.01,
                                        "spot", 1, 100000.0,
                                        price_ts_ms=fresh_price_ts_ms()))
    ts = [threading.Thread(target=w1), threading.Thread(target=w2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check("هر engine مستقل — هر دو ok",
          sum(1 for r in results if r.get("ok")) == 2)

    print("R2-1) پرشدگی جزئی active → remnant فوراً لغو (نه TTL)")
    c, e = mk("r2_1")
    # سفارش با پرشدگی جزئی ۵۰٪
    oid = "APXR21"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "ENTRY_SUBMITTED", "api_id": 2001}
    c.order_states[2001] = {"status": "Active",
                             "executedAmount": 0.005,   # ۵۰٪
                             "averagePrice": 100000.0}
    e._save_state()
    e._reconcile_orders()
    p = e.state["open"].get(oid) or {}
    check("remnant فوراً لغو شد (2001 در canceled)",
          2001 in c.canceled, str(c.canceled))
    check("remnant_locked فلگ", p.get("remnant_locked") is True)
    check("esm → استقرار ادامه یافت",
          p.get("esm") in ("POSITION_OPEN", None) or
          "APXR21" not in e.state["open"], str(p.get("esm")))

    print("R2-2) پرشدگی کامل → بدون لغو")
    c, e = mk("r2_2")
    oid = "APXR22"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "ENTRY_SUBMITTED", "api_id": 2002}
    c.order_states[2002] = {"status": "Filled",
                             "executedAmount": 0.01,
                             "averagePrice": 100000.0}
    e._save_state()
    e._reconcile_orders()
    check("پرشدگی کامل → لغو نمی‌شود", 2002 not in c.canceled)

    print("R2-3) پرشدگی صفر + active → هیچ (سفارش هنوز معتبر TTL)")
    c, e = mk("r2_3")
    oid = "APXR23"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "ENTRY_SUBMITTED", "api_id": 2003}
    c.order_states[2003] = {"status": "Active",
                             "executedAmount": 0.0,
                             "averagePrice": 0}
    e._save_state()
    e._reconcile_orders()
    check("پرشدگی صفر → لغو نمی‌شود (TTL نرسیده)",
          2003 not in c.canceled)

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase8: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
