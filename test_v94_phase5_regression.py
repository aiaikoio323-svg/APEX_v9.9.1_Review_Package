#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase5 — Regression: F5 (ترتیب امن تریل‌گارد + dual-guard).

    آفلاین؛ fault-injection روی لغو سفارش.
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
        def __init__(self, cancel_fail_ids=None):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.stop_orders = []
            self.canceled = []
            self.cancel_fail_ids = set(cancel_fail_ids or [])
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
            self.orders.append({"type": otype, "execution": execution,
                                "amount": amount})
            oid = self._id()
            if execution == "stop_market":
                self.stop_orders.append({"id": oid, "amount": amount,
                                         "stop": kw.get("stop_price")})
                self.order_states[oid] = {"status": "Active",
                                          "executedAmount": 0,
                                          "averagePrice": 0}
            else:
                self.order_states[oid] = {"status": "Filled",
                                          "executedAmount": amount,
                                          "averagePrice": price or
                                          self.btc_price}
            return {"order": {"id": oid}}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            if order_id in self.cancel_fail_ids:
                raise NobitexAPIError("OrderCanceledError",
                                      "cancel rejected")
            self.canceled.append(order_id)
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase5"


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        for f in ("engine_state.json", "engine_journal.jsonl",
                  "apex_ledger.sqlite"):
            fp = os.path.join(p, f)
            if os.path.exists(fp):
                os.remove(fp)
        return p


    def mk(sub, cancel_fail_ids=None):
        c = MC(cancel_fail_ids=cancel_fail_ids)
        e = TradeEngine(c, fresh(sub), cfg={
            "market_pref": "USDT", "dry_run": False, "mode": "spot",
            "auto_trade": True, "assets": ["BTCUSDT"],
            "permissions": ["spot_buy", "spot_sell"],
            "budget_amount": 5000, "budget_currency": "USDT",
            "max_order_pct": 60, "max_exposure_pct": 60.0,
            "max_open_positions": 10, "equity_override": 5000,
            "allow_manual": True})
        return c, e


    def open_pos(oid, guard=9001, guard_px=95000.0):
        return {oid: {
            "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
            "price": 100000.0, "amount": 0.01, "filled": 0.01,
            "value": 1000.0, "dst": "usdt", "mode": "spot",
            "t": time.time(), "esm": "POSITION_OPEN",
            "stop_guard_id": guard, "guard_stop_px": guard_px,
            "stop_px": guard_px, "api_id": 777}}


    from services import execution_service as XS

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F5 — تریل‌گارد: ترتیب امن + dual-guard + قفل ورود")
    # ════════════════════════════════════════════════════════════════

    print("F5-1) لغو موفق — رفتار عادی بدون dual")
    c, e = mk("f5_1")
    e.state["open"].update(open_pos("A1"))
    e._save_state()
    alerts = []
    orig = e.critical_alert
    e.critical_alert = lambda k, t, **kw: alerts.append(k) or orig(k, t, **kw)
    e._trail_guard("A1", e.state["open"]["A1"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 97000.0)
    p = e.state["open"]["A1"]
    check("گارد جدید ثبت + قدیمی لغو",
          p.get("stop_guard_id") == 900 and 9001 in c.canceled)
    check("بدون dual_guard_ids", not p.get("dual_guard_ids"))
    check("بدون state dual_guard", not e.state.get("dual_guard"))
    check("بدون آلارم", "dual_guard" not in alerts)
    check("guard_stop_px جدید", p.get("guard_stop_px") == 97000.0)

    print("F5-2) لغو شکست → هر دو id + آلارم + قفل")
    c, e = mk("f5_2", cancel_fail_ids={9001})
    e.state["open"].update(open_pos("A2"))
    e._save_state()
    alerts = []
    orig = e.critical_alert
    e.critical_alert = lambda k, t, **kw: alerts.append(k) or orig(k, t, **kw)
    e._trail_guard("A2", e.state["open"]["A2"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 97000.0)
    p = e.state["open"]["A2"]
    check("گارد جدید هم ثبت شد (ترتیب امن)",
          p.get("stop_guard_id") == 900)
    check("dual_guard_ids هر دو", p.get("dual_guard_ids") == [900, 9001],
          str(p.get("dual_guard_ids")))
    check("state dual_guard", "A2" in (e.state.get("dual_guard") or {}))
    check("آلارم dual_guard صادر", "dual_guard" in alerts)

    print("F5-3) قفل ورود فعال (auto+manual) تا resolve")
    c, e = mk("f5_3", cancel_fail_ids={9001})
    e.state["open"].update(open_pos("A3"))
    e._save_state()
    e._trail_guard("A3", e.state["open"]["A3"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 97000.0)
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.005, "spot", 1, 100000.0)
    check("ورود دستی بلوکه (dual_guard_lock)",
          (not r.get("ok")) and r.get("code") == "dual_guard_lock",
          str(r.get("code")))
    nb = e._symbol_nobitex("BTCUSDT")
    r = XS.submit_auto(e, "BTCUSDT", None, nb, "LONG",
                       {"price": 100000.0, "amount": 0.005,
                        "notional": 500.0, "client_order_id": "APXT53"},
                       95000.0)
    check("ورود خودکار بلوکه",
          (not r.get("executed")) and
          "dual_guard_lock" in str(r.get("reason")), str(r.get("reason")))
    check("هیچ سفارش ورودی ارسال نشد",
          not [o for o in c.orders if o.get("execution") == "limit"])

    print("F5-4) خروج/فروش با dual قفل نمی‌شود (کاهش ریسک)")
    c, e = mk("f5_4", cancel_fail_ids={9001})
    e.state["open"].update(open_pos("A4"))
    e._save_state()
    e._trail_guard("A4", e.state["open"]["A4"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 97000.0)
    r = XS.submit_manual(e, "BTCUSDT", "sell", 0.005, "spot", 1, 100000.0)
    check("sell بلوکه نشد", r.get("code") != "dual_guard_lock",
          str(r.get("code")))

    print("F5-5) حل‌شدن dual (لغو بعدی موفق) → رکورد پاک می‌شود")
    c, e = mk("f5_5", cancel_fail_ids={9001})
    e.state["open"].update(open_pos("A5"))
    e._save_state()
    e._trail_guard("A5", e.state["open"]["A5"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 97000.0)
    p = e.state["open"]["A5"]
    check("dual ثبت شد", p.get("dual_guard_ids"))
    # reconcile: لغو دوباره موفق (fault برداشته شد)
    c.cancel_fail_ids = set()
    stale_id = p["dual_guard_ids"][0] if p["dual_guard_ids"][0] != \
        p.get("stop_guard_id") else p["dual_guard_ids"][1]
    self_cancel = e._cancel_order_safe(stale_id)
    check("لغو بعدی موفق", self_cancel and stale_id in c.canceled)
    e._trail_guard("A5", e.state["open"]["A5"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 98000.0)
    p = e.state["open"]["A5"]
    check("dual پاک شد بعد لغو موفق",
          not p.get("dual_guard_ids") and
          "A5" not in (e.state.get("dual_guard") or {}),
          str(p.get("dual_guard_ids")))

    print("F5-6) تریل بدون بهبود — هیچ سفارشی نمی‌رود")
    c, e = mk("f5_6")
    e.state["open"].update(open_pos("A6", guard_px=97000.0))
    e._save_state()
    n0 = len(c.orders)
    e._trail_guard("A6", e.state["open"]["A6"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 96000.0)
    check("بدون ثبت/لغو جدید",
          len(c.orders) == n0 and not c.canceled)

    print("F5-7) شکست ثبت گارد جدید → گارد قدیم دست‌نخورده")
    c, e = mk("f5_7")
    e.state["open"].update(open_pos("A7"))
    e._save_state()
    # fault: place stop خطا بدهد
    orig_stop = e._place_exchange_stop
    e._place_exchange_stop = lambda *a, **kw: None
    e._trail_guard("A7", e.state["open"]["A7"],
                   e._symbol_nobitex("BTCUSDT"), "LONG", 97000.0)
    e._place_exchange_stop = orig_stop
    p = e.state["open"]["A7"]
    check("گارد قدیم ماند (stop_guard_id=9001)",
          p.get("stop_guard_id") == 9001)
    check("بدون dual", not p.get("dual_guard_ids"))

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase5: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
