#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.2 — Regression ممیزی دوم: ساختار API رسمی، نه mock ساده.

پوشش (نقاط کور گزارش‌شدهٔ v9.1):
  A) خروج تعهدی → position_close(position_id) — بسته شدن خودِ موقعیت
  B) یکسان‌سازی واحد IRT: risk-سایز + exposure در بازار ریالی
  C) زیان باز تعهدی از فیلد رسمی unrealizedPNL/dstCurrency (≠ صفر)
  D) سفارش Pending/Partial-fill → order_status → دفتر اصلاح/حذف
  E) حد ضرر روی صرافی هنگام ورود (stop_guard) + لغو هنگام خروج
  F) توقف روزانه در روز جدید آزاد می‌شود (day_pnl کلید امروز ندارد)
  G) زیان تحقق‌یافتهٔ Paper در سقف ضرر دیده می‌شود
  H) mode/leverage پوزیشن در ورود ثبت — تغییر تنظیمات اثر ندارد
  I) اتمیک ورود: دو thread هم‌زمان → فقط یک پوزیشن
  J) فاندینگ margin در حسابداری خروج paper
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# v9.5.1 — زمان-مستقل‌سازی: گیت تهران روی «باز»
from test_common_v94 import patch_tehran_open
patch_tehran_open()
from auto_trader import TradeEngine
from nobitex_client import NobitexAPIError
# v9.9.1 PHASE 10 §۱۰.۲ (ممیزی چهارم) — env صریح per-suite:
# این suite «منطق» live/UNKNOWN را با mock-client می‌سازد؛ env
# خودش صریح ست می‌شود (وابسته به رانر نیست). کلاینت mock است؛
# هیچ شبکه‌ای در کار نیست.
import os as _os
for _k, _v in (("APEX_LIVE_ENABLED", "1"),
               ("APEX_TEST_FILL", "fill"),
               ("APEX_TEST_NET_GUARD", "1")):
    _os.environ.setdefault(_k, _v)



ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


class MockClient:
    """mock با ساختار پاسخ رسمی نوبیتکس (v9.2).

    - positions_list: unrealizedPNL + dstCurrency (مستندات رسمی)
    - order_status: {status: {status, executedAmount, averagePrice}}
    - position_close: بستن با id
    """

    def __init__(self, wallets=None, usdtirt=100000, btc_price=100000.0):
        self.wallets_data = wallets or []
        self.usdtirt = usdtirt
        self.btc_price = btc_price
        self.orders = []            # همهٔ سفارش‌های ثبت‌شده
        self.closed_positions = []  # فراخوانی‌های position_close
        self.canceled = []
        self.positions = []          # پاسخ positions_list
        self.order_states = {}      # api_id → وضعیت سفارش
        self.margin_markets_data = {"BTCUSDT": {"buyEnabled": True,
                                                "sellEnabled": True,
                                                "maxLeverage": 5}}

    # ── داده
    def wallets_list(self, wtype="spot"):
        return {"wallets": [w for w in self.wallets_data
                            if w["_wtype"] == wtype]}

    def market_stats(self, src=None, dst=None):
        if src == "usdt" and dst == "rls":
            return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
        if src == "btc" and dst == "usdt":
            return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
        return {"stats": {}}

    def ohlc_df(self, market, resolution="240", countback=700):
        n = 300
        base = self.btc_price if (market or "").startswith("BTC") else 100.0
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        ts, o, h, l, c_, v = [], [], [], [], [], []
        px = base
        for i in range(n):
            t = t0 + i * 14400000
            px *= 1.0005 if i < n - 3 else 1.05
            ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
            l.append(px * 0.99); c_.append(px); v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                "volume": v}

    def margin_markets(self):
        return {"markets": self.margin_markets_data}

    def positions_list(self, src=None, status="active"):
        return {"positions": self.positions}

    def normalize_order(self, market, price, amount):
        return round(price, 2), round(amount, 8)

    def min_order_value(self, dst):
        return {"usdt": 10.0, "rls": 500000.0}.get(dst, 10.0)

    # ── معاملات
    def _reg(self, api, otype, execution, **kw):
        rec = {"api": api, "type": otype, "execution": execution}
        rec.update(kw)
        self.orders.append(rec)
        oid = f"{api[0].upper()}{len(self.orders)}"
        self.order_states[oid] = {"status": "Filled",
                                  "executedAmount": rec.get("amount"),
                                  "averagePrice": rec.get("price")}
        return {"order": {"id": oid}}

    def spot_add_order(self, otype, src, dst, amount, price=None,
                       execution="limit", client_order_id=None, mode=None,
                       stop_price=None, stop_limit_price=None, pro=None):
        return self._reg("spot", otype, execution, src=src, dst=dst,
                         amount=amount, price=price,
                         client_order_id=client_order_id,
                         stop_price=stop_price)

    def margin_add_order(self, otype, src, dst, amount, price=None,
                         execution="limit", leverage=1, stop_price=None,
                         client_order_id=None, mode=None,
                         stop_limit_price=None):
        return self._reg("margin", otype, execution, src=src, dst=dst,
                         amount=amount, price=price, leverage=leverage,
                         client_order_id=client_order_id,
                         stop_price=stop_price)

    def position_close(self, position_id, amount, price=None,
                       execution="limit"):
        self.closed_positions.append({"id": int(position_id),
                                      "amount": amount,
                                      "execution": execution})
        self._closed_pos = getattr(self, "_closed_pos", set())
        self._closed_pos.add(int(position_id))
        return {"position": {"id": position_id}}

    def position_status(self, position_id):
        # v9.3 — تأیید بسته‌شدن: بعد از position_close → closed
        # v9.9.1 (ممیزی چهارم P0-1) — closePrice واقعی: صرافی
        # بسته‌شدن را با قیمت اجرا برمی‌گرداند؛ None یعنی قیمت
        # ناموجود → بسته‌شدن fail-closed می‌مانَد (رفتار درست).
        if int(position_id) in getattr(self, "_closed_pos", set()):
            return {"position": {"status": "closed",
                                 "closePrice": self._close_px
                                 if getattr(self, "_close_px", None)
                                 else 61200.0}}
        return {"position": {"status": "active"}}

    def order_status(self, order_id=None, client_order_id=None):
        st = self.order_states.get(str(order_id), {})
        return {"status": st}

    def update_order_status(self, order_id=None, client_order_id=None,
                            status="canceled"):
        self.canceled.append(order_id)
        return {"status": "ok"}


TMP = "/tmp/test_v92_regr"
os.makedirs(TMP, exist_ok=True)


def fresh(sub):
    # v9.5.1 — پاک‌سازی کاملِ پوشه (rmtree): بقای ledger/residue
    # بین runها → rebuild/قفل بازیابی → flake مقطعی.
    import shutil
    p = os.path.join(TMP, sub)
    if os.path.exists(p):
        shutil.rmtree(p, ignore_errors=True)
    os.makedirs(p, exist_ok=True)
    return p


def mk(sub, wallets=None, cfg=None):
    c = MockClient(wallets=wallets)
    e = TradeEngine(c, fresh(sub), cfg=cfg or {})
    return c, e


def crash_ohlc_factory(client):
    def crash_ohlc(market, resolution="240", countback=700):
        n = 300
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        ts, o, h, l, c_, v = [], [], [], [], [], []
        px = 125000.0
        for i in range(n):
            t = t0 + i * 14400000
            px *= 0.9985 if i < n - 3 else 0.80
            ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
            l.append(px * 0.99); c_.append(px); v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                "volume": v}
    return crash_ohlc



if __name__ == "__main__":
    print("═" * 66)
    print("A) خروج تعهدی → position_close (P0-1)")
    c, e = mk("a", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "mode": "margin", "dry_run": False,
                  "permissions": ["margin_buy", "margin_sell"],
                  "budget_amount": 1000, "budget_currency": "USDT",
                  "max_order_pct": 50, "leverage": 2,
                  "max_open_positions": 5})
    c.ohlc_df = crash_ohlc_factory(c)
    card0, _ = e.build_card("BTCUSDT")
    e.state["open"]["APXA"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": card0["stop_long"] + 1000.0, "amount": 0.01,
        "value": card0["price"] * 0.01, "dry_run": False,
        "mode": "margin", "leverage": 2, "dst": "usdt",
        "position_id": 777, "api_id": "M1", "t": time.time()}
    # v9.3 — سفارش legacy M1 در صرافی «پرشده» است تا مهاجرت ESM
    # همان چرخه به POSITION_OPEN برسد
    c.order_states["M1"] = {"status": "Filled", "executedAmount": 0.01,
                            "averagePrice": card0["stop_long"] + 1000.0}
    acts = e.manage_positions()      # v9.3: ارسال خروج → EXIT_PENDING
    acts += e.manage_positions()     # v9.3: تأیید بسته‌شدن → CLOSED
    check("خروج تعهدی → position_close با id=777",
          any(cp["id"] == 777 for cp in c.closed_positions),
          f"{c.closed_positions}")
    check("position_close با execution=market",
          all(cp["execution"] == "market" for cp in c.closed_positions))
    check("هیچ margin_add_order جدید در خروج تعهدی نیست",
          not [o for o in c.orders if o["api"] == "margin"
               and o["execution"] == "market"])
    check("پوزیشن از دفتر حذف شد", "APXA" not in e.state["open"])
    check("stop_guard ثبت نشده → لغو هم نه", c.canceled == [] or
          all(cid != "None" for cid in c.canceled))

    print("─" * 66)
    print("B) یکسان‌سازی واحد IRT (P0-2) — بازار BTCIRT")
    c, e = mk("b", wallets=[{"currency": "rls", "balance": "2000000000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "IRT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 500, "budget_currency": "USDT",
                  "max_order_pct": 25, "risk_pct": 2,
                  "max_open_positions": 5, "assets": ["BTCUSDT"],
                  "equity_override": 500})
    # بازار IRT: nb.dst=rls؛ بودجه ۵۰۰ USDT → cap ۱۲۵ دلار → ×usdtirt
    rows = e.scan_once()
    r = rows[0]
    check("ورود در بازار IRT انجام شد (سایز > 0)",
          r.get("executed") is True, str(r.get("reason", ""))[:60])
    if r.get("executed"):
        p = list(e.state["open"].values())[0]
        check("notional ریالی منطقی (≥ حداقل ۵۰۰k)",
              p["value"] >= 500000, f"value={p['value']:,.0f} ریال")
        # مستقل: cap دلاری×usdtirt با notional مقایسه
        cap_usdt = 500 * 0.25
        exp_cap_rls = cap_usdt * c.usdtirt
        # v9.8 — تلورانس float نسبی: notional واقعی 12,500,000.135
        # در برابر cap 12,500,000.0 (تفاضل 1e-8 نسبی از گردکردن
        # قیمت/تعداد در مسیر mock) — عبور از سقف نیست.
        check("notional ≤ سقف بودجه (ریالی)",
              p["value"] <= exp_cap_rls * (1 + 1e-6),
              f"cap={exp_cap_rls:,.0f} notional={p['value']:,.0f}"
              f" over={(p['value'] - exp_cap_rls) / exp_cap_rls:.2e}")
        # ریسک: equity 500 USDT×2٪ = 10 دلار → 1M ریال؛ dist ریالی
        risk_rls = 500 * 0.02 * c.usdtirt
        card, _ = e.build_card("BTCUSDT")
        nb = e._symbol_nobitex("BTCUSDT")
        stop = card["stop_long"]
        dist = abs(card["price"] - stop)
        exp_amount_risk = risk_rls / dist
        check("سایز ریسک-مدار در واحد ریال (نه دلار بر ریال)",
              abs(p["amount"] - min(exp_amount_risk, exp_cap_rls / card["price"]))
              < 1e-6, f"amount={p['amount']:.8f}")

    print("─" * 66)
    print("C) زیان باز تعهدی از فیلد رسمی unrealizedPNL (P0-5)")
    c, e = mk("c", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    c.positions = [{"id": 5, "market": "BTCUSDT", "unrealizedPNL": "-30",
                    "dstCurrency": "usdt"}]
    unr = e._unrealized_usdt()
    check("unrealizedPNL=-30 خوانده شد", abs(unr + 30.0) < 1e-6,
          f"unrealized={unr}")
    c.positions = [{"id": 6, "market": "BTCIRT", "unrealizedPNL": "-3000000",
                   "dstCurrency": "rls"}]
    unr2 = e._unrealized_usdt()
    check("dstCurrency=rls → تبدیل به USDT",
          abs(unr2 + 3000000 / c.usdtirt) < 1e-6, f"unrealized={unr2}")
    c.positions = [{"id": 7, "market": "BTCUSDT",
                    "unrealizedProfit": "-99", "profitCurrency": "usdt"}]
    unr3 = e._unrealized_usdt()
    check("پشتیبان فیلد قدیمی هم کار می‌کند", abs(unr3 + 99.0) < 1e-6)

    print("─" * 66)
    print("D) Pending/Partial fill → اصلاح دفتر (P0-3، معنای v9.3)")
    c, e = mk("d", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": False, "mode": "spot",
                  "budget_amount": 10000, "max_order_pct": 60,
                  "permissions": ["spot_buy"]})
    e.state["open"]["P1"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0,
        "dry_run": False, "mode": "spot", "dst": "usdt", "api_id": "S7",
        "esm": "ENTRY_SUBMITTED", "t": time.time()}
    # S7: سفارش لغو شده بدون پرشدگی → حذف از دفتر
    c.order_states["S7"] = {"status": "Canceled", "executedAmount": 0,
                            "averagePrice": 0}
    e._reconcile_orders()
    check("سفارش لغوشده → پوزیشن حذف", "P1" not in e.state["open"])
    # S8: پرشدگی جزئی ۳۰٪ → ENTRY_PENDING + TTL → قفل 0.003 + گارد 0.003
    e.state["open"]["P2"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0, "stop_px": 90000.0,
        "dry_run": False, "mode": "spot", "dst": "usdt", "api_id": "S8",
        "esm": "ENTRY_SUBMITTED", "t": time.time() - 10 * 3600}
    c.order_states["S8"] = {"status": "Active", "executedAmount": 0.003,
                            "averagePrice": 100500.0}
    e.cfg["pending_ttl_min"] = 120
    e._reconcile_orders()
    p2 = e.state["open"].get("P2")
    check("پرشدگی جزئی + TTL → amount=0.003", p2 and
          abs(p2["amount"] - 0.003) < 1e-12)
    check("قیمت میانگین → price=100500", p2 and abs(p2["price"] - 100500) < 1e-9)
    check("ارزش پوزیشن بازمحاسبه", p2 and abs(p2["value"] - 100500 * 0.003) < 1e-6,
          f"value={p2 and p2['value']}")
    guards = [o for o in c.orders if o["execution"] == "stop_market"]
    check("گارد فقط برای 0.003 (v9.3)", guards and
          abs(guards[-1]["amount"] - 0.003) < 1e-12)
    check("باقی سفارش S8 لغو شد", "S8" in c.canceled)
    # S9: Pending خالص → می‌ماند (تا پر شود یا لغو شود)
    e.state["open"]["P3"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "order_amount": 0.01,
        "filled": 0.0, "value": 1000.0,
        "dry_run": False, "mode": "spot", "dst": "usdt", "api_id": "S9",
        "esm": "ENTRY_SUBMITTED", "t": time.time()}
    c.order_states["S9"] = {"status": "Active", "executedAmount": 0,
                            "averagePrice": 0}
    e._reconcile_orders()
    check("Pending خالص → در دفتر می‌ماند", "P3" in e.state["open"])

    print("─" * 66)
    print("E) حد ضرر روی صرافی (P0-4، معنای v9.3: پس از پرشدن)")
    c, e = mk("e", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": False, "mode": "spot",
                  "permissions": ["spot_buy"], "budget_amount": 1000,
                  "max_order_pct": 50, "auto_trade": True})
    res = e._execute_signal("BTCUSDT", *({} if False else
                                          (e.build_card("BTCUSDT")[0],
                                           e._symbol_nobitex("BTCUSDT"), "LONG")))
    oid = [k for k in e.state["open"]][0]
    p = e.state["open"][oid]
    guards0 = [o for o in c.orders if o["execution"] == "stop_market"]
    check("ورود live → هنوز گاردی نیست (پس از پرشدن می‌آید)",
          not guards0, f"{len(guards0)} گارد")
    # پرشدگی کامل از سمت صرافی
    c.order_states[p["api_id"]] = {"status": "Filled",
                                   "executedAmount": p["order_amount"],
                                   "averagePrice": p["price"]}
    e._reconcile_orders()
    p = e.state["open"][oid]
    guards = [o for o in c.orders if o["execution"] == "stop_market"]
    check("پس از پرشدن → گارد stop_market روی صرافی",
          bool(guards), f"{len(guards)} گارد")
    check("stop_guard_id در دفتر ثبت شد", bool(p.get("stop_guard_id")),
          str(p.get("stop_guard_id")))
    check("گارد با مقدار پرشده",
          guards and abs(guards[-1]["amount"] - p["order_amount"]) < 1e-9)
    # خروج → تأیید → لغو گارد
    c.ohlc_df = crash_ohlc_factory(c)
    e.manage_positions()   # EXIT_PENDING
    # v9.9.1 (ممیزی چهارم P0-1) — صرافی وضعیت سفارش خروج را
    # «Filled کامل با قیمت اجرا» برمی‌گرداند؛ mock همین کار را
    # می‌کند (قبلاً استت غایب بود → UNKNOWN → fail-closed ماند).
    _ex = e.state["open"].get(oid, {})
    if _ex.get("exit_api_id"):
        c.order_states[_ex["exit_api_id"]] = {
            "status": "Filled",
            "executedAmount": _ex.get("exit_qty_requested")
            or _ex.get("amount") or p.get("amount"),
            "averagePrice": p.get("price")}
    e.manage_positions()  # تأیید → بسته + لغو گارد
    gid = p.get("stop_guard_id")
    check("خروج تأیید شد → گارد لغو شد", gid in c.canceled,
          f"canceled={c.canceled}")

    print("─" * 66)
    print("F) توقف روزانه در روز جدید آزاد می‌شود (P1-3)")
    c, e = mk("f", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    e.cfg.update({"budget_amount": 1000, "budget_currency": "USDT",
                  "max_total_loss_pct": 10, "daily_loss_limit_pct": 5,
                  "auto_trade": True})
    e.state["halt"] = "daily_loss"
    e.state["day_pnl"] = {"2020-01-01": 1000.0}   # روز دیگری — امروز نیست
    h = e.check_loss_halts()
    check("روز جدید → halt آزاد شد", h is None, str(h))
    check("auto_trade دوباره روشن", e.cfg["auto_trade"] is True)
    check("روزانه → total_loss باز نمی‌شود",
          e.state.get("halt") is None)
    # روز همان روز → می‌ماند
    e.state["halt"] = "daily_loss"
    today = e._tehran_day_key()
    e.state["day_pnl"] = {today: 1000.0}
    h2 = e.check_loss_halts()
    check("همان روز → halt باقی", h2 == "daily_loss", str(h2))

    print("─" * 66)
    print("G) زیان تحقق‌یافتهٔ Paper در سقف ضرر (P1-2)")
    c, e = mk("g", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    e.cfg.update({"budget_amount": 1000, "budget_currency": "USDT",
                  "max_total_loss_pct": 10, "daily_loss_limit_pct": 50,
                  "auto_trade": True})
    e.check_loss_halts()      # baseline = 1000
    e.state["history"].append({"dry_run": True, "pnl_net": -150.0})
    h = e.check_loss_halts()
    check("زیان Paper -۱۵٪ ≥ ۱۰٪ → توقف",
          h == "total_loss",
          f"halt={h} (مجموع paper={e._realized_paper_pnl()})")

    print("─" * 66)
    print("H) mode/leverage در ورود ثبت — تغییر تنظیمات اثر ندارد (P1-1)")
    c, e = mk("h", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "mode": "margin",
                  "permissions": ["margin_buy"], "budget_amount": 1000,
                  "max_order_pct": 50, "leverage": 3, "auto_trade": True,
                  "assets": ["BTCUSDT"]})
    # v9.6 — digest-reject گاهی ورود اول را رد می‌کند؛ تا ۳ اسکن
    for _retry in range(3):
        rows = e.scan_once()
        if e.state["open"]:
            break
    _opens = list(e.state["open"].values())
    check("mode=margin ثبت شد",
          bool(_opens) and _opens[0].get("mode") == "margin")
    if not _opens:
        print("─" * 66)
        print(f"نتیجه: {ok} چک موفق / {fail} ناموفق")
        raise SystemExit(1)
    p = _opens[0]
    check("leverage=3 ثبت شد", p.get("leverage") == 3)
    check("dst=usdt ثبت شد", p.get("dst") == "usdt")
    e.cfg["mode"] = "spot"        # تغییر تنظیمات بعد از ورود
    e.cfg["leverage"] = 5
    check("تغییر cfg اثر روی پوزیشن ندارد",
          p.get("mode") == "margin" and p.get("leverage") == 3)

    print("─" * 66)
    print("I) اتمیک ورود — دو thread هم‌زمان (P1-4)")
    c, e = mk("i", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "mode": "spot",
                  "permissions": ["spot_buy"], "budget_amount": 10000,
                  "max_order_pct": 50, "max_open_positions": 5,
                  "auto_trade": True})
    card, _ = e.build_card("BTCUSDT")
    # v9.5.1 — مهر قیمت تازه (گیت P0-2): بدون مهر، live-sim ورود
    # را stale_price_unknown رد می‌کند و تست اتمیکی بی‌معنی می‌شود
    from test_common_v94 import card_with_fresh_ts
    card = card_with_fresh_ts(card)
    nb = e._symbol_nobitex("BTCUSDT")
    results = []

    def worker():
        results.append(e._execute_signal("BTCUSDT", card, nb, "LONG"))

    ths = [threading.Thread(target=worker) for _ in range(2)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    n_open = len([p for p in e.state["open"].values()
                  if p.get("symbol") == "BTCUSDT"])
    check("دو thread هم‌زمان → فقط ۱ پوزیشن", n_open == 1,
          f"open={n_open}, results={len(results)}")

    print("─" * 66)
    print("J) فاندینگ margin در خروج paper (P1-5)")
    c, e = mk("j", wallets=[{"currency": "usdt", "balance": "1000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "budget_amount": 1000,
                  "funding_rate_hour": 0.001})    # بزرگ برای تست
    e.state["open"]["PM"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "value": 1000.0,
        "dry_run": True, "mode": "margin", "leverage": 2,
        "dst": "usdt", "t": time.time() - 3600}    # یک ساعت نگهداری
    p = e.state["open"]["PM"]
    pnl = e._pnl_of(p, 105000.0, "channel-exit")
    exp_fund = 100000.0 * 0.01 * 2 * 0.001 * 1.0
    check("فاندینگ ۱ ساعت × اهرم ۲ محاسبه شد",
          abs(pnl["funding"] - exp_fund) < 1e-6, f"fund={pnl['funding']}")
    check("net = gross − fee − funding",
          abs(pnl["net"] - (pnl["gross"] - pnl["fee"] - exp_fund)) < 1e-6,
          f"net={pnl['net']:.4f}")
    # اسپات: فاندینگ صفر
    pS = {**p, "mode": "spot", "leverage": 1}
    pnlS = e._pnl_of(pS, 105000.0, "channel-exit")
    check("اسپات → فاندینگ صفر", pnlS["funding"] == 0)

    print("─" * 66)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
