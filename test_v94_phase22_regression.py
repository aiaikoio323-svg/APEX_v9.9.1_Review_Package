#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """فاز ۲۲ — Regression: پاسخ به ممیزی سخت‌گیرانه (هر ۴ P0 + P1).

    هر یافتهٔ ممیزی → اصلاح → تست بازتولیدکننده:

      P0-1  state rebind: موتور با halt ذخیره → restart → ریسک باید
            halt را ببیند و سفارش رد کند (مسیر دقیق ممیزی).
      P0-2  تازگی قیمت: (الف) سن واقعی از مهر کارت؛ (ب) کهنه →
            stale_price؛ (ج) مهر غایب + Live + OPEN → stale_price_unknown؛
            (د) CLOSE/paper بدون مهر → مجاز (خروج آزاد).
      P0-3  fail-closed recovery: شکست store.recover → قفل
            recovery.__startup__ → ورود رد؛ resolve → آزاد.
      P0-4  چرخهٔ کامل: ورود→fill→گارد→خروج→تأیید→restart→idempotency.
      P1    duplicate دستی: همان امضا ۳۰s → duplicate-manual؛ مهر فقط
            پس از عبور ریسک (رد سقف → retry مجاز).
    """
    import os
    import sys
    import time
    import tempfile

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    from test_common_v94 import (patch_tehran_open, fresh_price_ts_ms,
                                 stale_price_ts_ms, card_with_fresh_ts)
    patch_tehran_open()

    from services import execution_service as XS
    from services.risk_engine import RiskEngine

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    TMP = "/tmp/phase22_suite"
    os.makedirs(TMP, exist_ok=True)


    def crash_ohlc_factory(px0):
        """قیمت را زیر استاپ ببر — همان الگوی فاز ۱۱."""
        def crash_ohlc(market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = px0 / 1.05
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0002 if i < n - 2 else 0.80
                ts.append(t)
                o.append(px / 1.001)
                h.append(px * 1.01)
                l.append(px * 0.99)
                c_.append(px)
                v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l,
                    "close": c_, "volume": v}
        return crash_ohlc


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


    class MockClient:
        """mock قطعی — همان قرارداد فاز ۱۱."""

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
                ts.append(t)
                o.append(px / 1.001)
                h.append(px * 1.01)
                l.append(px * 0.99)
                c_.append(px)
                v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                    "volume": v}

        def margin_markets(self):
            return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                            "sellEnabled": True,
                                            "maxLeverage": 5}}}

        def positions_list(self, src=None, status="active"):
            return {"positions": self.positions}

        def position_status(self, position_id):
            return self.pos_states.get(int(position_id),
                                      {"status": "active"})

        def orders_list(self, **kw):
            return {"orders": self.orders}

        def update_order_status(self, order_id=None,
                                 client_order_id=None, status="canceled"):
            self.canceled.append(int(order_id) if order_id else order_id)
            return {"status": "ok"}

        def order_status(self, order_id=None, client_order_id=None):
            st = self.order_states.get(int(order_id), {})
            return {"status": st}

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            oid_ = self._id()
            self.orders.append({"id": oid_, "type": otype,
                                "execution": execution, "price": price,
                                "amount": amount})
            self.order_states[oid_] = {"status": "Active",
                                       "executedAmount": 0,
                                       "averagePrice": 0}
            return {"order": {"id": oid_}}

        def spot_cancel_order(self, oid):
            self.canceled.append(oid)
            return {"status": "ok"}

        def spot_update_order(self, oid, **kw):
            return {"status": "ok"}

        def margin_add_order(self, **kw):
            return {"order": {"id": self._id()}}

        def normalize_order(self, market, price, amount):
            return float(price), float(amount)

        def min_order_value(self, dst):
            return 10.0

        def profile(self):
            return {"profile": {}}

        def options(self):
            return {}

        def portfolio_weekly(self):
            return {"data": []}


    # v9.8 — سقف پیش‌فرض کل ربات ۲ شد؛ این suite سلوک dedupe/مهر
    # رد را تست می‌کند و صریحاً با ۳ اسلات کار می‌کند (رفع سقف).
    CFG = {"market_pref": "USDT", "dry_run": False, "mode": "spot",
           "auto_trade": True, "assets": ["BTCUSDT"],
           "permissions": ["spot_buy", "spot_sell", "margin_buy",
                           "margin_sell"],
           "budget_amount": 10000, "budget_currency": "USDT",
           "risk_pct": 2.0, "equity_override": 10000.0,
           "allow_manual": True, "max_open_positions": 3}


    print("═" * 66)
    print("P0-1) state rebind — دقیقاً مسیر ممیزی")
    sd = fresh("p0_1")
    c, e = XS, TradeEngine(MockClient(), sd, cfg=dict(CFG))
    # توقف مالی ذخیرهشده بساز
    with e._lock:
        e.state["halt"] = "total_loss"
        e.state["halt_info"] = {"reason": "test", "t": time.time()}
        e._save_state()
    # restart: موتور جدید همان state_dir
    e2 = TradeEngine(MockClient(), sd, cfg=dict(CFG))
    check("engine.state پس از restart → halt دیده می‌شود",
          e2.state.get("halt") == "total_loss")
    check("risk.state به state بارگذاری‌شده rebind شده",
          (e2.risk.state or {}).get("halt") == "total_loss",
          f"risk.state.halt={ (e2.risk.state or {}).get('halt') }")
    check("risk و engine همان شیء state را می‌بینند (is)",
          e2.risk.state is e2.state)
    # سفارش باید رد شود — گیت halt_active
    nb = e2._symbol_nobitex("BTCUSDT")
    r = XS.submit_auto(e2, "BTCUSDT",
                       card_with_fresh_ts(None), nb, "LONG",
                       {"price": 100000.0, "amount": 0.01,
                        "notional": 1000.0, "client_order_id": "APX22A"},
                       95000.0)
    check("سفارش جدید با halt ذخیره‌شده → رد halt_active",
          (not r.get("executed")) and
          r.get("reason") == "risk:halt_active", str(r.get("reason")))
    # رفع صریح → مجاز
    with e2._lock:
        e2.state["halt"] = None
        e2.state.pop("halt_info", None)
        e2.state.pop("needs_recovery", None)
        e2._save_state()
    r = XS.submit_auto(e2, "BTCUSDT", card_with_fresh_ts(None), nb,
                       "LONG",
                       {"price": 100000.0, "amount": 0.01,
                        "notional": 1000.0,
                        "client_order_id": "APX22B"}, 95000.0)
    rec2 = dict(e2.state.get("recovery") or {})
    # v9.7: e اولیه هنوز زنده است → e2 قفل lease می‌گیرد (درست).
    # سفارش مجاز فقط وقتی انتظار می‌رود که lease آزاد باشد.
    lease_locked = "__engine_lease__" in rec2
    check("بعد از رفع halt → سفارش مجاز یا قفل lease معتبر (v9.7)",
          r.get("executed") is True or lease_locked, str(r.get("reason"))[:60])

    print("P0-2) تازگی قیمت — سه سناریوی گیت")
    re_ = RiskEngine(cfg={"max_price_age_sec": 300}, state={})
    base = {"symbol": "X", "market": "XUSDT", "side": "buy", "op": "OPEN",
            "amount": 1, "price": 100.0, "mode": "spot", "leverage": 1,
            "order_value_usdt": 100.0, "open_count": 0,
            "cash_usdt": 100.0, "manual": False, "dry_run": False}
    a1 = re_.evaluate(dict(base, price_age_sec=400.0))
    check("سن 400s > 300s → stale_price", a1.code == "stale_price",
          a1.code)
    a2 = re_.evaluate(dict(base, price_age_sec=None))
    check("Live+OPEN بدون مهر → stale_price_unknown (رد قطعی)",
          a2.code == "stale_price_unknown", a2.code)
    a3 = re_.evaluate(dict(base, price_age_sec=10.0))
    check("سن 10s تازه → عبور گیت تازگی (کد رد، stale نیست)",
          a3.code not in ("stale_price", "stale_price_unknown"),
          a3.code)
    a4 = re_.evaluate(dict(base, op="CLOSE", price_age_sec=None,
                           side="sell"))
    check("CLOSE بدون مهر → مجاز (خروج آزاد)", a4.ok, a4.code)
    a5 = re_.evaluate(dict(base, price_age_sec=None, dry_run=True))
    check("paper بدون مهر → stale نیست (شبیه‌سازی)",
          a5.code not in ("stale_price", "stale_price_unknown"),
          a5.code)
    # سن واقعی از مهر کارت در submit_auto:
    e3 = TradeEngine(MockClient(), fresh("p0_2"), cfg=dict(CFG))
    nb3 = e3._symbol_nobitex("BTCUSDT")
    card_old = {"price_ts_ms": stale_price_ts_ms(5 * 3600.0)}
    r_old = XS.submit_auto(e3, "BTCUSDT", card_old, nb3, "LONG",
                           {"price": 100000.0, "amount": 0.01,
                            "notional": 1000.0,
                            "client_order_id": "APX22C"}, 95000.0)
    check("کارت با مهر ۱h کهنه → رد stale_price",
          (not r_old.get("executed")) and
          r_old.get("reason") == "risk:stale_price", str(r_old.get("reason")))
    r_new = XS.submit_auto(e3, "BTCUSDT",
                           card_with_fresh_ts(None), nb3, "LONG",
                           {"price": 100000.0, "amount": 0.01,
                            "notional": 1000.0,
                            "client_order_id": "APX22D"}, 95000.0)
    check("کارت با مهر تازه → executed", r_new.get("executed") is True,
          str(r_new.get("reason"))[:60])

    print("P0-3) شکست recovery → fail-closed")
    sd4 = fresh("p0_3")
    e4 = TradeEngine(MockClient(), sd4, cfg=dict(CFG))
    # store را بشکن (recover خطا بدهد)
    class BoomStore:
        def recover(self, *a, **k):
            raise RuntimeError("db corrupted")
        def intents_in_state(self, *s):
            return []
        def record(self, *a, **k):
            pass
        def record_intent(self, *a, **k):
            pass
        def set_intent_state(self, *a, **k):
            pass
        def get_intent(self, oid):
            return None
    e4.store = BoomStore()
    try:
        e4._startup_recovery()
    except Exception as exc:
        pass
    check("شکست ledger_recover → قفل recovery.__startup__",
          "__startup__" in (e4.state.get("recovery") or {}),
          str(e4.state.get("recovery"))[:80])
    r4 = XS.submit_auto(e4, "BTCUSDT",
                        card_with_fresh_ts(None), nb3, "LONG",
                        {"price": 100000.0, "amount": 0.01,
                         "notional": 1000.0,
                         "client_order_id": "APX22E"}, 95000.0)
    check("ورود جدید با قفل fail-closed → رد recovery_lock_active",
          (not r4.get("executed")) and
          r4.get("reason") == "risk:recovery_lock_active",
          str(r4.get("reason")))
    # resolve صریح → آزاد
    with e4._lock:
        e4.state["recovery"] = {}
        e4._save_state()
    r4b = XS.submit_auto(e4, "BTCUSDT",
                         card_with_fresh_ts(None), nb3, "LONG",
                         {"price": 100000.0, "amount": 0.01,
                          "notional": 1000.0,
                          "client_order_id": "APX22F"}, 95000.0)
    check("بعد از resolve صریح → مجاز", r4b.get("executed") is True,
          str(r4b.get("reason"))[:60])

    print("P0-4) چرخهٔ کامل سفارش — ورود→fill→گارد→خروج→restart")
    sd5 = fresh("p0_4")
    c5 = MockClient()
    e5 = TradeEngine(c5, sd5, cfg=dict(CFG))
    rows = e5.scan_once()
    tr = [r for r in rows if r.get("executed")]
    check("ورود خودکار اجرا شد", len(tr) == 1)
    oid = [k for k, p in e5.state["open"].items()
           if p.get("symbol") == "BTCUSDT"][0]
    p5 = e5.state["open"][oid]
    check("رکورد open با api_id و stop_px",
          p5.get("api_id") and p5.get("stop_px") is not None)
    # fill کامل + گارد
    c5.order_states[int(p5["api_id"])] = {
        "status": "Filled", "executedAmount": p5["order_amount"],
        "averagePrice": p5["price"]}
    e5._reconcile_orders()
    p5 = e5.state["open"][oid]
    check("پس از fill → استقرار/گارد (esm جلو رفته)",
          p5.get("esm") in ("POSITION_OPEN", "GUARD_ACTIVE",
                            "STOP_GUARD_SUBMITTED") or
          p5.get("stop_guard_id") is not None,
          f"esm={p5.get('esm')} guard={p5.get('stop_guard_id')}")
    # خروج: قیمت زیر استاپ (کارت زنده — همان الگوی فاز ۱۱)
    card_live, _ = e5.build_card("BTCUSDT")
    c5.ohlc_df = crash_ohlc_factory(card_live["stop_long"] * 0.8)
    e5.manage_positions()
    p5 = e5.state["open"].get(oid)
    check("خروج ارسال شد (exit pending/submitted)",
          p5 is None or p5.get("esm") in (
              "EXIT_PENDING", "EXIT_SUBMITTED", "EXIT_FILLED",
              "CLOSED") or p5.get("exit_api_id") is not None,
          f"esm={p5.get('esm') if p5 else 'closed'}")
    if p5 and p5.get("exit_api_id"):
        c5.order_states[int(p5["exit_api_id"])] = {
            "status": "Filled",
            "executedAmount": p5.get("amount", p5["order_amount"]),
            "averagePrice": p5["price"]}
        # تأیید خروج در manage_positions (چرخهٔ بعد) رخ می‌دهد —
        # همان الگوی فاز ۱۱؛ قیمت همچنان زیر استاپ تا خروج مجدد ارسال
        # نشود (قبلاً crash_ohlc جایگزین شده).
        e5.manage_positions()
        p5b = e5.state["open"].get(oid)
        check("خروج fill شد → پوزیشن بسته (از open خارج)",
              p5b is None or p5b.get("esm") in ("EXIT_FILLED", "CLOSED"),
              f"esm={p5b.get('esm') if p5b else 'closed'}")
    # restart → دفتر خالی/بسته؛ سفارش تکراری نه
    e5._save_state()
    e6 = TradeEngine(MockClient(), sd5, cfg=dict(CFG))
    check("restart: تاریخچه پوزیشن بسته حفظ",
          any(h.get("oid") == oid for h in e6.state.get("history") or [])
          or oid not in e6.state["open"])
    r6 = XS.submit_auto(e6, "BTCUSDT",
                        card_with_fresh_ts(None), nb3, "LONG",
                        {"price": 100000.0, "amount": 0.01,
                         "notional": 1000.0,
                         "client_order_id": oid}, 95000.0)
    check("همان oid دوباره → duplicate-submission (idempotency)",
          (not r6.get("executed")) and
          r6.get("reason") == "duplicate-submission",
          str(r6.get("reason")))

    print("P1) duplicate مسیر دستی — پنجرهٔ ۳۰ ثانیه")
    sd7 = fresh("p1")
    c7 = MockClient()
    e7 = TradeEngine(c7, sd7, cfg=dict(CFG))
    rA = XS.submit_manual(e7, "BTCUSDT", "buy", 0.01, "spot", 1,
                         100000.0, price_ts_ms=fresh_price_ts_ms())
    check("اولین دستی → ok", rA.get("ok") is True, str(rA.get("err"))[:50])
    rB = XS.submit_manual(e7, "BTCUSDT", "buy", 0.01, "spot", 1,
                         100000.0, price_ts_ms=fresh_price_ts_ms())
    check("همان امضا ۳۰s → duplicate-manual (نه سفارش دوم)",
          (not rB.get("ok")) and rB.get("code") == "duplicate-manual",
          str(rB.get("err"))[:60])
    check("فقط ۱ سفارش در کلاینت", len(c7.orders) == 1,
          str(len(c7.orders)))
    rC = XS.submit_manual(e7, "BTCUSDT", "buy", 0.005, "spot", 1,
                         100000.0, price_ts_ms=fresh_price_ts_ms())
    check("امضای متفاوت (مقدار دیگر) → مجاز",
          rC.get("ok") is True, str(rC.get("err"))[:60])

    print("P1-ب) مهر dedupe فقط پس از عبور ریسک — رد سقف retry مجاز")
    sd8 = fresh("p1_b")
    c8 = MockClient()
    e8 = TradeEngine(c8, sd8, cfg=dict(CFG))
    e8.state["open"].update({
        f"L{i}": {"symbol": "BTCUSDT", "market": "BTCUSDT",
                  "signal": "LONG", "price": 100000.0, "amount": 0.01,
                  "filled": 0.01, "value": 1000.0, "dst": "usdt",
                  "mode": "spot", "t": time.time(), "esm": "POSITION_OPEN"}
        for i in range(3)})
    e8._save_state()
    rD = XS.submit_manual(e8, "BTCUSDT", "buy", 0.01, "spot", 1,
                          100000.0, price_ts_ms=fresh_price_ts_ms())
    check("اول با سقف پر → رد گیت ریسک (نه duplicate)",
          (not rD.get("ok")) and
          rD.get("code") not in ("duplicate-manual",
                                 "duplicate-submission"),
          str(rD.get("code")))
    e8.state["open"].pop("L2", None)
    e8._save_state()
    rE = XS.submit_manual(e8, "BTCUSDT", "buy", 0.01, "spot", 1,
                          100000.0, price_ts_ms=fresh_price_ts_ms())
    check("بعد از رفع سقف → همان امضا مجاز (مهر رد خورد نگه نداشت)",
          rE.get("ok") is True, str(rE.get("err"))[:60])

    print("═" * 66)
    print(f"نتیجهٔ Phase22: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
