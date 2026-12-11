#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase7 — Regression: F7 (startup recovery از ledger).

    شبیه‌سازی کرش: esm_transition در ledger ولی state["open"] ذخیره
    نشده؛ TradeEngine جدید (startup) باید recover کند.
    """
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MC:
        def __init__(self):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.status_raise = False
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
            self.orders.append({"type": otype, "execution": execution})
            oid = self._id()
            self.order_states[oid] = {"status": "Filled",
                                       "executedAmount": amount,
                                       "averagePrice": price or
                                       self.btc_price}
            return {"order": {"id": oid}}

        def order_status(self, order_id=None, client_order_id=None):
            if self.status_raise:
                raise NobitexAPIError("FetchError", "status unavailable")
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase7"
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


    def crash_and_restart(sub, oid, api_id, fill_state):
        """یک چرخهٔ کرش‌شده بساز و TradeEngine جدید (startup) برگردان.

        نکته: fresh فقط بار اول (پیش از ثبت ledger) — restart باید
        همان state_dir/ledger را ببیند.
        """
        p = fresh(sub)
        c = MC()
        e = TradeEngine(c, p, cfg=dict(CFG))
        e.store.record("esm_transition", oid=oid, payload={
            "esm": "ENTRY_SUBMITTED", "was": "SIGNAL_CREATED",
            "api_id": api_id, "order_amount": 0.01, "price": 100000.0,
            "mode": "spot", "symbol": "BTCUSDT", "market": "BTCUSDT",
            "signal": "LONG", "dst": "usdt"})
        if fill_state:
            c.order_states[api_id] = fill_state
        del e
        e2 = TradeEngine(c, p, cfg=dict(CFG))
        return c, e2


    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F7 — بازیابی startup (store.recover اجرا می‌شود)")
    # ════════════════════════════════════════════════════════════════

    print("F7-1) یتیم Filled → رکورد recovered + استقرار با reconcile")
    c, e = crash_and_restart("f7_1", "APXF71", 6401,
                             {"status": "Filled", "executedAmount": 0.01,
                              "averagePrice": 100000.0})
    check("رکورد در open بعد restart",
          "APXF71" in e.state["open"])
    p = e.state["open"]["APXF71"]
    check("فلگ recovered", p.get("recovered") is True)
    check("esm=ENTRY_SUBMITTED (ادامهٔ چرخه)",
          p.get("esm") == "ENTRY_SUBMITTED", str(p.get("esm")))
    e._reconcile_orders()
    p = e.state["open"].get("APXF71") or {}
    check("reconcile → POSITION_OPEN",
          p.get("esm") == "POSITION_OPEN", str(p.get("esm")))
    check("بدون قفل recovery (تأیید شده)",
          "APXF71" not in (e.state.get("recovery") or {}))

    print("F7-2) یتیم نامعلوم (status خالی) → RECOVERY_REQUIRED + قفل")
    c, e = crash_and_restart("f7_2", "APXF72", 6402, None)
    p = e.state["open"].get("APXF72") or {}
    check("esm=RECOVERY_REQUIRED",
          p.get("esm") == "RECOVERY_REQUIRED", str(p.get("esm")))
    check("قفل recovery فعال",
          "APXF72" in (e.state.get("recovery") or {}))
    from services import execution_service as XS
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.005, "spot", 1, 100000.0)
    check("ورود بلوکه (recovery_lock)",
          (not r.get("ok")) and r.get("code") == "recovery_lock_active",
          str(r.get("code")))

    print("F7-3) یتیم با خطای API وضعیت → fail-closed")
    c = MC()
    c.status_raise = True          # از ابتدا وضعیت خطا می‌دهد
    p3 = fresh("f7_3")
    e = TradeEngine(c, p3, cfg=dict(CFG))
    e.store.record("esm_transition", oid="APXF73", payload={
        "esm": "ENTRY_SUBMITTED", "was": "SIGNAL_CREATED",
        "api_id": 6403, "order_amount": 0.01, "price": 100000.0,
        "mode": "spot", "symbol": "BTCUSDT", "market": "BTCUSDT",
        "signal": "LONG", "dst": "usdt"})
    del e
    e2 = TradeEngine(c, p3, cfg=dict(CFG))
    p = e2.state["open"].get("APXF73") or {}
    check("خطای وضعیت → RECOVERY_REQUIRED",
          p.get("esm") == "RECOVERY_REQUIRED", str(p.get("esm")))

    print("F7-4) idempotent — رکورد موجود در open دوباره ساخته نمی‌شود")
    c = MC()
    e = TradeEngine(c, fresh("f7_4"), cfg=dict(CFG))
    e.store.record("esm_transition", oid="APXF74", payload={
        "esm": "ENTRY_SUBMITTED", "was": "SIGNAL_CREATED",
        "api_id": 6404, "order_amount": 0.01, "price": 100000.0,
        "mode": "spot", "symbol": "BTCUSDT", "market": "BTCUSDT",
        "signal": "LONG", "dst": "usdt"})
    c.order_states[6404] = {"status": "Filled",
                            "executedAmount": 0.01,
                            "averagePrice": 100000.0}
    # restart اول: recover می‌کند
    p4 = e.state_dir
    del e
    e2 = TradeEngine(c, p4, cfg=dict(CFG))
    p1 = dict(e2.state["open"]["APXF74"])
    t1 = p1.get("t")
    # restart دوم: نباید دوباره بسازد (seed جدید/t جدید نگیرد)
    time.sleep(0.05)
    p4 = e2.state_dir
    del e2
    e3 = TradeEngine(c, p4, cfg=dict(CFG))
    p2 = e3.state["open"].get("APXF74") or {}
    check("idempotent: t تغییر نکرد", p2.get("t") == t1,
          f"{t1} vs {p2.get('t')}")

    print("F7-5) رکوردهای CLOSED در ledger → بازیابی نمی‌شوند")
    c = MC()
    e = TradeEngine(c, fresh("f7_5"), cfg=dict(CFG))
    e.store.record("esm_transition", oid="APXF75", payload={
        "esm": "POSITION_CLOSED", "was": "EXIT_PENDING", "api_id": 6405})
    del e
    e2 = TradeEngine(c, fresh("f7_5"), cfg=dict(CFG))
    check("CLOSED بازیابی نشد",
          "APXF75" not in e2.state["open"])

    print("F7-6) dفتر سالم (بدون یتیم) → recovery کاری نمی‌کند")
    c = MC()
    e = TradeEngine(c, fresh("f7_6"), cfg=dict(CFG))
    n_open = len(e.state["open"])
    check("بدون یتیم: بدون تغییر",
          len(e.state["open"]) == n_open and not e.state.get("recovery"))

    print("F7-7) خطای store.recover → startup نمی‌میرد")
    c = MC()
    e = TradeEngine(c, fresh("f7_7"), cfg=dict(CFG))
    # خراب کردن store دلبخواهی — متد recover raising
    orig = e.store.recover
    e.store.recover = lambda x: (_ for _ in ()).throw(
        RuntimeError("db locked"))
    try:
        e._startup_recovery()
        check("خطای recover گرفته شد (startup زنده)", True)
    except Exception as ex:
        check("خطای recover گرفته شد (startup زنده)", False, str(ex))
    e.store.recover = orig

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase7: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
