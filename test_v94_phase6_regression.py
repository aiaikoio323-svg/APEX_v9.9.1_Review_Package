#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase6 — Regression: F6 (هویت margin سخت‌گیرانه).

    لبه‌های ممیزی:
      - positions_list خالی (pid=None) → نه hold بی‌نهایت: در establish/
        migrate → RECOVERY_REQUIRED + آلارم + قفل ورود
      - چند کاندید هم‌مقدار → ambiguous → رد (نه تطبیق تقریبی ±۱٪)
      - unverified (API خطا) → رد
      - pid ثبت‌شده → تأیید مستقیم
      - «تطبیق تقریبی» v9.2 واقعاً حذف شده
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
        """mock با positions قابل‌کنترل + fault (خطای API)."""

        def __init__(self, positions=None, pos_fail=False, status_fail=False):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.positions = positions or []
            self.pos_fail = pos_fail
            self.status_fail = status_fail
            self.closed = []
            self.canceled = []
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
            if self.pos_fail:
                raise NobitexAPIError("FetchError", "positions unavailable")
            return {"positions": self.positions}

        def position_status(self, position_id):
            if self.status_fail:
                raise NobitexAPIError("FetchError", "status unavailable")
            return {"position": {"status": "active",
                                 "openAmount": 0.01}}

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
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            self.canceled.append(order_id)
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase6"


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        for f in ("engine_state.json", "engine_journal.jsonl",
                  "apex_ledger.sqlite"):
            fp = os.path.join(p, f)
            if os.path.exists(fp):
                os.remove(fp)
        return p


    def mk(sub, positions=None, pos_fail=False, status_fail=False,
           mode="margin"):
        c = MC(positions=positions, pos_fail=pos_fail,
               status_fail=status_fail)
        e = TradeEngine(c, fresh(sub), cfg={
            "market_pref": "USDT", "dry_run": False, "mode": mode,
            "auto_trade": True, "assets": ["BTCUSDT"],
            "permissions": ["margin_buy", "margin_sell"],
            "budget_amount": 5000, "budget_currency": "USDT",
            "max_order_pct": 60, "max_exposure_pct": 60.0,
            "max_open_positions": 10, "equity_override": 5000,
            "allow_manual": True})
        return c, e


    def margin_rec(oid):
        return {oid: {
            "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
            "price": 100000.0, "amount": 0.01, "filled": 0.01,
            "value": 1000.0, "dst": "usdt", "mode": "margin",
            "leverage": 2, "t": time.time(), "esm": "POSITION_OPEN",
            "stop_guard_id": 9101, "guard_stop_px": 95000.0,
            "stop_px": 95000.0}}


    from services import execution_service as XS

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F6 — هویت margin: ok/none/ambiguous/unverified + قفل ورود")
    # ════════════════════════════════════════════════════════════════

    print("F6-1) pid ثبت‌شده → تأیید مستقیم (ok)")
    c, e = mk("f6_1", positions=[{"id": 555, "openAmount": 0.01,
                                  "isClosed": False}])
    e.state["open"].update(margin_rec("M1"))
    e.state["open"]["M1"]["position_id"] = 555
    pid, m = e._find_position_id(e.state["open"]["M1"])
    check("pid معتبر → (555, ok)", (pid, m) == (555, "ok"),
          str((pid, m)))

    print("F6-2) تطبیق یک‌به‌یک مقدار دقیق (بدون pid)")
    c, e = mk("f6_2", positions=[{"id": 556, "openAmount": 0.01,
                                  "isClosed": False}])
    e.state["open"].update(margin_rec("M2"))
    pid, m = e._find_position_id(e.state["open"]["M2"])
    check("تک‌کاندید → ok", m == "ok" and pid == 556, str((pid, m)))

    print("F6-3) خالی (none) — سناریوی P5 ممیزی: نه hold بی‌نهایت")
    c, e = mk("f6_3", positions=[])
    e.state["open"].update(margin_rec("M3"))
    pid, m = e._find_position_id(e.state["open"]["M3"])
    check("خالی → (None, none)", (pid, m) == (None, "none"),
          str((pid, m)))

    print("F6-4) دو کاندید هم‌مقدار → ambiguous (نه تقریبی v9.2)")
    c, e = mk("f6_4", positions=[
        {"id": 71, "openAmount": 0.01, "isClosed": False},
        {"id": 72, "openAmount": 0.01, "isClosed": False}])
    e.state["open"].update(margin_rec("M4"))
    pid, m = e._find_position_id(e.state["open"]["M4"])
    check("دو کاندید → (None, ambiguous)", (pid, m) == (None, "ambiguous"),
          str((pid, m)))

    print("F6-5) مقدار نزدیک ولی نه مساوی → هیچ تطبیقی (ممنوعیت ±۱٪)")
    c, e = mk("f6_5", positions=[{"id": 81, "openAmount": 0.0101,
                                  "isClosed": False}])   # +۱٪ قدیم می‌خورد
    e.state["open"].update(margin_rec("M5"))
    pid, m = e._find_position_id(e.state["open"]["M5"])
    check("۰.۰۱۰۱ با ۰.۰۱ → none (نه تطبیق تقریبی)",
          (pid, m) == (None, "none"), str((pid, m)))

    print("F6-6) خطای API → unverified (نه هیچ‌کدام دیگر)")
    c, e = mk("f6_6", pos_fail=True)
    e.state["open"].update(margin_rec("M6"))
    pid, m = e._find_position_id(e.state["open"]["M6"])
    check("خطا → (None, unverified)", (pid, m) == (None, "unverified"),
          str((pid, m)))

    print("F6-7) establish با none → RECOVERY_REQUIRED + آلارم + قفل")
    c, e = mk("f7_x", positions=[])
    e.state["open"].update(margin_rec("M7"))
    e._save_state()
    alerts = []
    orig = e.critical_alert
    e.critical_alert = lambda k, t, **kw: alerts.append(k) or orig(k, t, **kw)
    import execution_sm as ESM
    esm = e._esm("M7", e.state["open"]["M7"])
    esm.sync()
    e._establish_position("M7", e.state["open"]["M7"], esm, 0.01, 100000.0)
    p = e.state["open"].get("M7") or {}
    check("esm=RECOVERY_REQUIRED",
          p.get("esm") == ESM.RECOVERY_REQUIRED, str(p.get("esm")))
    check("state.recovery ثبت شد",
          "M7" in (e.state.get("recovery") or {}))
    check("آلارم recovery_required", "recovery_required" in alerts)
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.005, "spot", 1, 100000.0)
    check("ورود جدید بلوکه (recovery_lock)",
          (not r.get("ok")) and r.get("code") == "recovery_lock_active",
          str(r.get("code")))

    print("F6-8) migrate_legacy margin بدون api_id → همان سخت‌گیری")
    c, e = mk("f6_8", positions=[])
    e.state["open"].update(margin_rec("M8"))
    e.state["open"]["M8"].pop("esm", None)      # legacy v9.2 بدون esm
    e.state["open"]["M8"].pop("position_id", None)
    e._save_state()
    alerts = []
    orig = e.critical_alert
    e.critical_alert = lambda k, t, **kw: alerts.append(k) or orig(k, t, **kw)
    esm = e._esm("M8", e.state["open"]["M8"])
    st = e._migrate_legacy("M8", e.state["open"]["M8"], esm)
    p = e.state["open"]["M8"]
    check("legacy margin بدون api_id → RECOVERY_REQUIRED",
          st == ESM.RECOVERY_REQUIRED and
          p.get("esm") == ESM.RECOVERY_REQUIRED, str(st))
    check("آلارم legacy identity", "recovery_required" in alerts)

    print("F6-9) pid ثبت‌شده ولی status خطا → fallback به صفحهٔ positions")
    c, e = mk("f6_9", positions=[{"id": 91, "openAmount": 0.01,
                                  "isClosed": False}], status_fail=True)
    e.state["open"].update(margin_rec("M9"))
    e.state["open"]["M9"]["position_id"] = 91
    pid, m = e._find_position_id(e.state["open"]["M9"])
    check("status خطا ولی صفحه ok → ok",
          m == "ok" and pid == 91, str((pid, m)))

    print("F6-10) isClosed → کاندید نمی‌شود")
    c, e = mk("f6_10", positions=[{"id": 111, "openAmount": 0.01,
                                  "isClosed": True}])
    e.state["open"].update(margin_rec("M10"))
    pid, m = e._find_position_id(e.state["open"]["M10"])
    check("بسته‌شده → none", (pid, m) == (None, "none"), str((pid, m)))

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase6: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
