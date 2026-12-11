#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase9 — Regression: R1/R3/R5 + re-mark + F8.

    آفلاین؛ mock قطعی + fault-injection (partial-close / unknown-status /
    stats-fail). هیچ تماس واقعی.
    """
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    # v9.4 Phase22 (P0-2) — مهر تازه در live-sim
    from test_common_v94 import fresh_price_ts_ms
    import execution_sm as ESM

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MC:
        """mock با حالت‌های قابل‌کنترل برای همهٔ سناریوهای فاز ۹."""

        def __init__(self, status_mode="ok", stats_fail=False):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.close_calls = []
            self.closed_amt = 0.0
            self.status_mode = status_mode      # ok|error|unknown|empty
            self.stats_fail = stats_fail
            self._n = 500

        def _id(self):
            self._n += 400
            return self._n

        def wallets_list(self, wtype="spot"):
            return {"wallets": self.wallets_data}

        def market_stats(self, src=None, dst=None):
            if self.stats_fail:
                raise NobitexAPIError("FetchError", "stats unavailable")
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
            if src == "btc" and dst == "rls":
                return {"stats": {"btc-rls": {
                    "latest": self.btc_price * self.usdtirt}}}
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
            rem = 0.01 - self.closed_amt
            if rem <= 1e-9:
                return {"positions": []}
            return {"positions": [{"id": 555, "openAmount": rem,
                                   "isClosed": False}]}

        def position_status(self, position_id):
            rem = 0.01 - self.closed_amt
            if rem <= 1e-9:
                return {"position": {"status": "closed",
                                     "closePrice": 100000.0}}
            return {"position": {"status": "active", "openAmount": rem,
                                 "closedAmount": self.closed_amt}}

        def normalize_order(self, m, p, a):
            return round(p, 2), round(a, 8)

        def min_order_value(self, dst):
            return 10.0

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            self.orders.append({"type": otype, "execution": execution,
                                "price": price, "amount": amount})
            oid = self._id()
            self.order_states[oid] = {"status": "Filled",
                                      "executedAmount": amount,
                                      "averagePrice": price or
                                      self.btc_price}
            return {"order": {"id": oid}}

        def position_close(self, pid, amount, execution="market", **kw):
            self.close_calls.append((pid, amount))
            done = amount * 0.5          # partial-residual (همگرایی هندسی)
            self.closed_amt += done
            return {"position": {"id": pid, "closedAmount": done,
                                 "status": "active" if
                                 0.01 - self.closed_amt > 1e-9
                                 else "closed"}}

        def order_status(self, order_id=None, client_order_id=None):
            if self.status_mode == "error":
                raise NobitexAPIError("FetchError",
                                      "order status unavailable")
            if self.status_mode == "empty":
                return {"status": {}}
            if self.status_mode == "unknown":
                return {"status": {"status": "Unknown"}}
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase9"
    CFG = {
        "market_pref": "USDT", "dry_run": False, "mode": "spot",
        "auto_trade": True, "assets": ["BTCUSDT"],
        "permissions": ["spot_buy", "spot_sell", "margin_buy",
                        "margin_sell"],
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


    def mk(sub, status_mode="ok", stats_fail=False, mode="spot"):
        c = MC(status_mode=status_mode, stats_fail=stats_fail)
        e = TradeEngine(c, fresh(sub), cfg=dict(CFG, mode=mode))
        return c, e


    def alerts_hook(e):
        alerts = []
        orig = e.critical_alert
        def hook(k, t, **kw):
            alerts.append(k)
            return orig(k, t, **kw)
        e.critical_alert = hook
        return alerts


    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("Phase9 — R1 (pid قطعی) / R3 (unknown ورود) / R5 (residual) "
          "/ re-mark / F8")
    # ════════════════════════════════════════════════════════════════

    print("R1-1) margin exit بدون position_id → fallback به exit_api_id ممنوع")
    c, e = mk("r1_1", mode="margin")
    oid = "R1X"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "filled": 0.01,
        "value": 1000.0, "dst": "usdt", "mode": "margin", "leverage": 2,
        "t": time.time(), "esm": "EXIT_PENDING", "exit_api_id": 556}
    # positions_list mock: pid=555 موجود (تطبیق مقدار 0.01)
    e._save_state()
    alerts = alerts_hook(e)
    p = e.state["open"][oid]
    esm = e._esm(oid, p)
    e._confirm_exit(oid, p, esm)
    p = e.state["open"].get(oid) or {}
    check("بدون pid رکورد → هویت از positions_list (نه exit_api_id)",
          p.get("position_id") == 555, str(p.get("position_id")))
    check("position_close روی pid درست (555، نه 556)",
          c.close_calls and c.close_calls[0][0] == 555,
          str(c.close_calls))
    # 556 هرگز به‌عنوان pid صدا نمی‌خورد چون match ok → 555
    check("esm نه EXIT_PENDING-ابدی با pid غلط",
          p.get("esm") in (ESM.EXIT_PENDING, ESM.POSITION_CLOSED,
                           ESM.RECOVERY_REQUIRED), str(p.get("esm")))

    print("R1-2) هیچ pid و هیچ تطبیق → recovery (نه حدس exit_api_id)")
    c, e = mk("r1_2", mode="margin")
    # positions_list خالی؟ mock ما positions_list با مقدار rem دارد؛
    # رکورد با amount متفاوت → هیچ کاندید → none
    oid = "R1Y"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.02, "filled": 0.02,
        "value": 2000.0, "dst": "usdt", "mode": "margin", "leverage": 2,
        "t": time.time(), "esm": "EXIT_PENDING", "exit_api_id": 777}
    e._save_state()
    alerts = alerts_hook(e)
    p = e.state["open"][oid]
    esm = e._esm(oid, p)
    e._confirm_exit(oid, p, esm)
    p = e.state["open"].get(oid) or {}
    check("هویت ناموفق → RECOVERY_REQUIRED",
          p.get("esm") == ESM.RECOVERY_REQUIRED, str(p.get("esm")))
    check("آلارم recovery", "recovery_required" in alerts)
    check("777 هرگز به‌عنوان pid استفاده نشد",
          all(pid != 777 for pid, _ in c.close_calls))

    print("R3-1) status خطا → شمارش → RECOVERY (نه سکوت ابدی)")
    c, e = mk("r3_1", status_mode="error")
    oid = "R3X"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "ENTRY_SUBMITTED", "api_id": 3001}
    e._save_state()
    alerts = alerts_hook(e)
    for _ in range(3):
        try:
            e._reconcile_orders()
        except NobitexAPIError:
            pass
    p = e.state["open"].get(oid) or {}
    check("خطای API ×۳ → RECOVERY_REQUIRED",
          p.get("esm") == ESM.RECOVERY_REQUIRED, str(p.get("esm")))
    check("آلارم entry_unknown", "entry_unknown" in alerts)
    check("قفل recovery", oid in (e.state.get("recovery") or {}))

    print("R3-2) status=Unknown صریح → همان مسیر")
    c, e = mk("r3_2", status_mode="unknown")
    oid = "R3U"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "ENTRY_SUBMITTED", "api_id": 3002}
    e._save_state()
    alerts = alerts_hook(e)
    for _ in range(3):
        e._reconcile_orders()
    p = e.state["open"].get(oid) or {}
    check("Unknown ×۳ → RECOVERY_REQUIRED",
          p.get("esm") == ESM.RECOVERY_REQUIRED, str(p.get("esm")))

    print("R3-3) payload خالی → همان مسیر؛ بازیابی موفق شمارنده صفر")
    c, e = mk("r3_3", status_mode="empty")
    oid = "R3E"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "ENTRY_SUBMITTED", "api_id": 3003}
    e._save_state()
    e._reconcile_orders()
    check("یک چرخهٔ نامعلوم → شمارنده = ۱",
          e.state["open"][oid].get("entry_stale") == 1,
          str(e.state["open"][oid].get("entry_stale")))
    e._reconcile_orders()
    check("دو چرخهٔ نامعلوم → شمارنده = ۲ (آستانه ۳ نرسیده)",
          e.state["open"][oid].get("entry_stale") == 2,
          str(e.state["open"][oid].get("entry_stale")))
    # بهبود: پاسخ Filled → صفر
    c.status_mode = "ok"
    c.order_states[3003] = {"status": "Filled", "executedAmount": 0.01,
                            "averagePrice": 100000.0}
    e._reconcile_orders()
    p = e.state["open"].get(oid) or {}
    check("بعد Filled → استقرار (شمارنده صفر شد)",
          p.get("esm") == ESM.POSITION_OPEN and
          not p.get("entry_stale"), str(p.get("esm")))

    print("R5-1) partial-close → residual re-close تا dust → recovery")
    c, e = mk("r5_1", mode="margin")
    oid = "R5X"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "filled": 0.01,
        "order_amount": 0.01, "value": 1000.0, "dst": "usdt",
        "mode": "margin", "leverage": 2, "t": time.time(),
        "esm": "POSITION_OPEN", "position_id": 555,
        "stop_guard_id": 9101, "guard_stop_px": 95000.0,
        "stop_px": 95000.0}
    e._save_state()
    alerts = alerts_hook(e)
    p = e.state["open"][oid]
    esm = e._esm(oid, p)
    esm.exit_submitted(exit_api_id=None, partial=False)
    esm.exit_pending()
    for i in range(12):
        p = e.state["open"].get(oid)
        if not p:
            break
        esm = e._esm(oid, p)
        st = esm.sync()
        if st in (ESM.EXIT_PENDING, ESM.EMERGENCY_EXIT_SUBMITTED):
            e._confirm_exit(oid, p, esm)
        if ESM.RECOVERY_REQUIRED == (e.state["open"].get(oid) or {}).get(
                "esm"):
            break
    p = e.state["open"].get(oid) or {}
    check("residual با position_close(idempotent) دوباره بسته شد",
          len(c.close_calls) >= 5, str(len(c.close_calls)))
    check("dust نهایی → RECOVERY_REQUIRED (نه حلقهٔ بی‌پایان)",
          p.get("esm") == ESM.RECOVERY_REQUIRED, str(p.get("esm")))
    check("هیچ بسته‌سازی خوش‌بینانه (closed فریبخورده) نیست",
          p.get("esm") != ESM.POSITION_CLOSED)
    check("آلارم residual/dust",
          "recovery_required" in alerts)

    print("R5-2) بسته‌شدن کامل → POSITION_CLOSED عادی")
    c, e = mk("r5_2", mode="margin")
    oid = "R5Y"
    e.state["open"][oid] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "filled": 0.01,
        "order_amount": 0.01, "value": 1000.0, "dst": "usdt",
        "mode": "margin", "leverage": 2, "t": time.time(),
        "esm": "POSITION_OPEN", "position_id": 555,
        "stop_guard_id": 9101, "guard_stop_px": 95000.0,
        "stop_px": 95000.0}
    e._save_state()
    # close کامل: بسته‌شدن کامل روی صرافی (شبیه‌سازی مستقیم وضعیت)
    p = e.state["open"][oid]
    esm = e._esm(oid, p)
    esm.exit_submitted(exit_api_id=None, partial=False)
    esm.exit_pending()
    c.closed_amt = 0.01              # صرافی: کل 0.01 بسته شد
    e._confirm_exit(oid, p, esm)
    check("بسته‌شدن کامل → POSITION_CLOSED + تاریخچه",
          oid not in e.state["open"] and
          e.state["history"] and
          e.state["history"][-1].get("esm") == ESM.POSITION_CLOSED)

    print("re-mark-1) اکسپوژر = قیمت لحظه‌ای × filled (نه value دفتر)")
    from services.execution_service import exposure_snapshot
    c, e = mk("rem_1")
    c.btc_price = 150000.0            # قیمت بالا رفته
    e.state["open"]["M1"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "filled": 0.01,
        "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "POSITION_OPEN"}
    snap = exposure_snapshot(e)
    check("mark×filled = 1500 (نه 1000 دفتر)",
          abs(snap["exposure_usdt"] - 1500.0) < 1e-9, str(snap))
    check("بدون incomplete (mark موجود)",
          not snap["incomplete"])

    print("re-mark-2) mark غایب → fallback دفتر + incomplete (fail-closed)")
    c, e = mk("rem_2")
    e.state["open"]["M2"] = {
        "symbol": "ZZZUSDT", "market": "ZZZUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "filled": 0.01,
        "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "POSITION_OPEN"}
    snap = exposure_snapshot(e)
    check("نماد بی‌mark → value fallback + incomplete=True",
          snap["incomplete"] and
          abs(snap["exposure_usdt"] - 1000.0) < 1e-9, str(snap))

    print("re-mark-3) گیت incomplete → رد سفارش (fail-closed)")
    from services import execution_service as XS
    c, e = mk("rem_3")
    e.state["open"]["M3"] = {
        "symbol": "ZZZUSDT", "market": "ZZZUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "filled": 0.01,
        "value": 1000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "POSITION_OPEN"}
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("اکسپوژر نامعلوم → سفارش رد",
          (not r.get("ok")) and r.get("code") == "exposure_incomplete",
          str(r.get("code")))

    print("re-mark-4) مقدار = filled (نه amount سفارش‌شده)")
    c, e = mk("rem_4")
    e.state["open"]["M4"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.02, "filled": 0.005,
        "value": 2000.0, "dst": "usdt", "mode": "spot",
        "t": time.time(), "esm": "POSITION_OPEN"}
    snap = exposure_snapshot(e)
    check("mark×filled=500 (نه amount=0.02→2000)",
          abs(snap["exposure_usdt"] - 500.0) < 1e-9, str(snap))

    print("F8-1) قیمت None + stats fail → رد پیش از سفارش (نه limit بی‌قیمت)")
    c, e = mk("f8_1", stats_fail=True)
    r = e.place_manual("BTCUSDT", "buy", 0.01, "spot", 1, None)
    check("رد قطعی (بدون سفارش live)",
          (not r.get("ok")) and not c.orders, str(r.get("code") or
                                                  r.get("err", "")[:40]))

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase9: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
