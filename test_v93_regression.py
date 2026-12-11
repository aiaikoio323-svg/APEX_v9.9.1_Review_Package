#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.3 — Regression ممیزی سوم: Execution State Machine.

سناریوهای دقیق خواستهٔ ممیزی:
  A) ورود Margin: سفارش 501 → صرافی پوزیشن 901 → خروج باید با 901 بسته شود
  B) Partial fill: سفارش 0.01 BTC فقط 0.003 پر شود → گارد فقط 0.003 →
     باقی سفارش لغو → خروج فقط 0.003 را می‌بندد
  C) Pending: سفارش اجرا‌نشده هرگز به‌عنوان پوزیشن فعال مدیریت نمی‌شود
  D) خروج: دفتر/History/لغو گارد فقط پس از تأیید واقعی بسته‌شدن
  E) Fail-safe: شکست ثبت گارد → پوزیشن فوراً بسته می‌شود (باز نمی‌مانَد)
  F) تریل گارد: استاپ تریل جلو رفت → گارد صرافی cancel+replace شد
  G) PnL بازار IRT: ریال → USDT در `_realized_paper_pnl` (نه جمع مستقیم)
  H) گذارهای نامعتبر ESM رد می‌شوند (مرجع واحد وضعیت)
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# v9.5.1 — زمان-مستقل‌سازی: گیت تهران روی «باز»
from test_common_v94 import patch_tehran_open
patch_tehran_open()
from auto_trader import TradeEngine
from nobitex_client import NobitexAPIError
import execution_sm as ESM

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


class MockClient:
    """mock با ساختار رسمی + چرخهٔ عمر واقعی سفارش/پوزیشن.

    - order_status: {status: {status, executedAmount, averagePrice}}
    - position_status: {position: {status, closePrice, ...}}
    - position_close: بسته‌شدن ثبت می‌شود + status→closed
    """

    def __init__(self, wallets=None, usdtirt=100000, btc_price=100000.0):
        self.wallets_data = wallets or []
        self.usdtirt = usdtirt
        self.btc_price = btc_price
        self.orders = []
        self.closed_positions = []
        self.canceled = []
        self.positions = []        # پوزیشن‌های تعهدی فعال
        self.order_states = {}    # api_id → وضعیت سفارش
        self.pos_states = {}      # pid → وضعیت پوزیشن
        self._next_id = 500
        self.guard_will_fail = False
        self.margin_markets_data = {"BTCUSDT": {"buyEnabled": True,
                                                "sellEnabled": True,
                                                "maxLeverage": 5}}

    def _id(self):
        self._next_id += 400
        return self._next_id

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
        return {"positions": [p for p in self.positions
                              if p.get("status", "active") == "active"]}

    def position_status(self, position_id):
        return {"position": self.pos_states.get(int(position_id),
                                                 {"status": "active"})}

    def normalize_order(self, market, price, amount):
        return round(price, 2), round(amount, 8)

    def min_order_value(self, dst):
        return {"usdt": 10.0, "rls": 500000.0}.get(dst, 10.0)

    # ── معاملات
    def _reg(self, api, otype, execution, **kw):
        rec = {"api": api, "type": otype, "execution": execution}
        rec.update(kw)
        self.orders.append(rec)
        oid = self._id()
        self.order_states[oid] = {"status": "Filled",
                                  "executedAmount": rec.get("amount"),
                                  "averagePrice": rec.get("price")}
        return oid, rec

    def spot_add_order(self, otype, src, dst, amount, price=None,
                       execution="limit", client_order_id=None, **kw):
        oid, rec = self._reg("spot", otype, execution, src=src, dst=dst,
                             amount=amount, price=price,
                             client_order_id=client_order_id,
                             stop_price=kw.get("stop_price"))
        if execution == "stop_market":
            self.order_states[oid] = {"status": "Active",
                                      "executedAmount": 0,
                                      "averagePrice": 0}
        return {"order": {"id": oid}}

    def margin_add_order(self, otype, src, dst, amount, price=None,
                         execution="limit", leverage=1, stop_price=None,
                         client_order_id=None, **kw):
        oid, rec = self._reg("margin", otype, execution, src=src, dst=dst,
                             amount=amount, price=price, leverage=leverage,
                             client_order_id=client_order_id,
                             stop_price=stop_price)
        if execution == "stop_market":
            self.order_states[oid] = {"status": "Active",
                                      "executedAmount": 0,
                                      "averagePrice": 0}
        # سفارش ورود margin → موقعیت تعهدی با شناسهٔ مستقل می‌سازد
        if execution == "limit":
            pid = self._id()
            self.positions.append({"id": pid, "src": src, "dst": dst,
                                   "openAmount": amount, "status": "active"})
            self.pos_states[pid] = {"status": "active", "openAmount": amount}
        return {"order": {"id": oid}}

    def position_close(self, position_id, amount, price=None,
                       execution="limit"):
        self.closed_positions.append({"id": int(position_id),
                                      "amount": amount,
                                      "execution": execution})
        pid = int(position_id)
        if pid in self.pos_states:
            self.pos_states[pid]["status"] = "closed"
        self.positions = [p for p in self.positions if p.get("id") != pid]
        return {"position": {"id": position_id}}

    def order_status(self, order_id=None, client_order_id=None):
        st = self.order_states.get(int(order_id), {})
        return {"status": st}

    def update_order_status(self, order_id=None, client_order_id=None,
                            status="canceled"):
        self.canceled.append(int(order_id) if order_id else order_id)
        k = int(order_id) if order_id else None
        if k in self.order_states:
            self.order_states[k] = dict(self.order_states[k],
                                        status="Canceled")
        return {"status": "ok"}


TMP = "/tmp/test_v93_regr"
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


def drive_entry_live(c, e, mode="spot", pref="USDT"):
    """ورود live تا ENTRY_SUBMITTED؛ بعد پرشدگی کامل و استقرار."""
    e.cfg.update({"market_pref": pref, "dry_run": False, "mode": mode,
                  "auto_trade": True, "assets": ["BTCUSDT"],
                  "permissions": ["spot_buy", "spot_sell",
                                  "margin_buy", "margin_sell"],
                  "budget_amount": 10000, "budget_currency": "USDT",
                  "max_order_pct": 60, "leverage": 2,
                  "max_open_positions": 5,
                  "equity_override": 10000})
    rows = e.scan_once()
    r = rows[0]
    assert r.get("executed") is True, str(r.get("reason", ""))[:80]
    oid = [k for k, p in e.state["open"].items()
           if p.get("symbol") == "BTCUSDT"][0]
    p = e.state["open"][oid]
    assert p.get("esm") == ESM.ENTRY_SUBMITTED, p.get("esm")
    return oid, p


def fill_entry(c, e, oid, p, filled=None, avg=None):
    """پرشدن کامل/جزئی سفارش ورود از سمت صرافی."""
    filled = filled if filled is not None else p["order_amount"]
    avg = avg if avg is not None else p["price"]
    c.order_states[int(p["api_id"])] = {"status": "Filled",
                                        "executedAmount": filled,
                                        "averagePrice": avg}




def crash_ohlc_factory(px0):
    """OHLC مصنوعی: رشد آرام سپس کرش ۲۰٪ در ۳ کندل آخر."""
    def crash_ohlc(market, resolution="240", countback=700):
        n = 300
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        ts, o, h, l, c_, v = [], [], [], [], [], []
        px = px0
        for i in range(n):
            t = t0 + i * 14400000
            px *= 1.0005 if i < n - 3 else 0.80
            ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
            l.append(px * 0.99); c_.append(px); v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l,
                "close": c_, "volume": v}
    return crash_ohlc


if __name__ == "__main__":
    print("═" * 66)
    print("A) v9.8.1: مارجین live بسته — گیت مسیر پول اثبات می‌شود")
    # سناریوی A قدیم (سفر کامل سفارش مارجین 501→901) «مسیر مارجین
    # live» را می‌آزمود که در v9.8.1 (ممیزی دوم §۳.۴) عمداً بسته شد
    # تا مدل وثیقه/لیکوییداسیون کامل شود. اکنون همین گیت تست
    # می‌شود؛ سناریوهای ESM مارجین از مسیر paper در phase1/phase9
    # پوشش داده می‌شوند و با فعال‌سازی مجدد مارجین باید برگردند.
    c, e = mk("a", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": False,
                  "mode": "margin",
                  "auto_trade": True, "assets": ["BTCUSDT"],
                  "permissions": ["spot_buy", "spot_sell",
                                  "margin_buy", "margin_sell"],
                  "budget_amount": 10000, "budget_currency": "USDT",
                  "max_order_pct": 60, "leverage": 2,
                  "max_open_positions": 5,
                  "equity_override": 10000})
    rows = e.scan_once()
    r0 = rows[0]
    check("ورود مارجین live رد شد (گیت v9.8.1)",
          r0.get("executed") is False,
          str(r0.get("reason", ""))[:60])
    check("هیچ رکورد مارجین live ساخته نشد",
          not e.state["open"])

    print("B) Partial fill 0.01 → 0.003: گارد/خروج فقط 0.003")
    c, e = mk("b", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    oid, p = drive_entry_live(c, e, mode="spot")
    full = p["order_amount"]
    check("سفارش با مقدار کامل ثبت شد", full > 0.009,
          f"order_amount={full}")
    # فقط ۰.۰۰۳ پر شود + TTL بگذرد تا باقی لغو شود
    c.order_states[int(p["api_id"])] = {"status": "Active",
                                        "executedAmount": 0.003,
                                        "averagePrice": p["price"]}
    p["t"] = time.time() - 10 * 3600     # TTL گذشته
    e.cfg["pending_ttl_min"] = 120
    e._reconcile_orders()
    p = e.state["open"][oid]
    check("باقی سفارش لغو شد", int(p["api_id"]) in c.canceled)
    check("amount به پرشدگی واقعی 0.003 شد",
          abs(p["amount"] - 0.003) < 1e-12, f"amount={p['amount']}")
    check("ESM → POSITION_OPEN (قفل partial)",
          p.get("esm") == ESM.POSITION_OPEN)
    guards = [o for o in c.orders if o["execution"] == "stop_market"]
    check("گارد فقط برای 0.003", guards and
          abs(guards[-1]["amount"] - 0.003) < 1e-12,
          f"guard={guards[-1]['amount'] if guards else None}")
    # خروج فقط 0.003 را می‌بندد — سقوط بازار زیر استاپ
    card, _ = e.build_card("BTCUSDT")
    c.ohlc_df = crash_ohlc_factory(card["stop_long"] * 1.5)
    e.manage_positions()          # EXIT_PENDING
    e.manage_positions()          # تأیید
    sp_exits = [o for o in c.orders if o["api"] == "spot"
                and o["execution"] == "market"]
    check("خروج فقط مقدار 0.003 را بست",
          sp_exits and abs(sp_exits[-1]["amount"] - 0.003) < 1e-12,
          f"exit={sp_exits[-1]['amount'] if sp_exits else None}")

    print("─" * 66)
    print("C) Pending خالص → مدیریت نمی‌شود (نه استاپ، نه تریل، نه خروج)")
    c, e = mk("c", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    oid, p = drive_entry_live(c, e, mode="spot")
    c.order_states[int(p["api_id"])] = {"status": "Active",
                                        "executedAmount": 0,
                                        "averagePrice": 0}
    before_orders = len(c.orders)
    acts = e.manage_positions()
    check("سفارش Pending هیچ عملیات مدیریت نگرفت",
          len(c.orders) == before_orders,
          f"orders={len(c.orders) - before_orders} جدید")
    check("ESM در ENTRY_* ماند", p.get("esm") in
          (ESM.ENTRY_SUBMITTED, ESM.ENTRY_PENDING))
    check("ردیف awaiting-entry برگشت",
          any(a.get("action") == "awaiting-entry" for a in acts))

    print("─" * 66)
    print("D) خروج تأیید نمی‌شود → دفتر/History/گارد دست‌نخورده")
    c, e = mk("d", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    oid, p = drive_entry_live(c, e, mode="spot")
    fill_entry(c, e, oid, p)
    e._reconcile_orders()
    p = e.state["open"][oid]
    gid = p["stop_guard_id"]
    card, _ = e.build_card("BTCUSDT")
    c.ohlc_df = crash_ohlc_factory(card["stop_long"] * 1.5)
    e.manage_positions()      # ارسال خروج
    # خروج هنوز پر نشده
    exit_api = int(p["exit_api_id"])
    c.order_states[exit_api] = {"status": "Active", "executedAmount": 0,
                                 "averagePrice": 0}
    e.manage_positions()    # اسکن بعدی → تأیید ناموفق
    p2 = e.state["open"].get(oid)
    check("خروج ناتمام → دفتر باز ماند", p2 is not None)
    check("History ثبت نشد", len(e.state["history"]) == 0)
    check("گارد لغو نشد", gid not in c.canceled)
    # اکنون پر شود
    c.order_states[exit_api] = {"status": "Filled",
                                "executedAmount": p["amount"],
                                "averagePrice": card["stop_long"]}
    e.manage_positions()
    check("پس از پرشدن خروج → بسته + History", oid not in e.state["open"]
          and len(e.state["history"]) == 1)

    print("─" * 66)
    print("E) Fail-safe: شکست گارد → خروج اضطراری از چرخهٔ تأیید (v9.4)")
    c, e = mk("e", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    oid, p = drive_entry_live(c, e, mode="spot")
    fill_entry(c, e, oid, p)
    _orig_stop = TradeEngine._place_exchange_stop
    def _fail_stop(self, nb, sig, amount, stop_px, mode=None):
        return None
    TradeEngine._place_exchange_stop = _fail_stop
    try:
        e._reconcile_orders()
    finally:
        TradeEngine._place_exchange_stop = _orig_stop
    p = e.state["open"].get(oid)
    check("Fail-safe: خروج اضطراری ارسال شد (market)",
          bool([o for o in c.orders if o["api"] == "spot"
                and o["execution"] == "market"]))
    check("v9.4 (F1): رکورد قبل از تأیید بسته نشد",
          p is not None and p.get("esm") in
          (ESM.PROTECTION_FAILED, ESM.EXIT_PENDING,
           ESM.EMERGENCY_EXIT_SUBMITTED), f"esm={p and p.get('esm')}")
    check("v9.4 (F1): قصد خروج ثبت شد (مقدار/کلاینت‌آیدی)",
          p is not None and p.get("exit_qty_requested", 0) > 0 and
          bool(p.get("exit_client_order_id")))
    # صرافی خروج را پر می‌کند → چرخهٔ بعد تأیید → فقط حالا بسته
    exit_api = int(p["exit_api_id"])
    c.order_states[exit_api] = {"status": "Filled",
                                "executedAmount": p["exit_qty_requested"],
                                "averagePrice": p["price"]}
    e.manage_positions()
    check("تأیید صرافی → بسته + History با guard_fail_safe",
          oid not in e.state["open"] and
          any(h.get("exit_reason") == "guard_fail_safe"
              for h in e.state["history"]))
    check("ESM نهایی: CLOSED/POSITION_CLOSED",
          e.state["history"][-1].get("esm") in
          (ESM.POSITION_CLOSED, ESM.CLOSED))

    print("─" * 66)
    print("F) تریل گارد: استاپ جلو رفت → cancel+replace")
    c, e = mk("f", wallets=[{"currency": "usdt", "balance": "10000",
                             "_wtype": "spot"}])
    oid, p = drive_entry_live(c, e, mode="spot")
    fill_entry(c, e, oid, p)
    e._reconcile_orders()
    p = e.state["open"][oid]
    gid0 = p["stop_guard_id"]
    stop0 = p["guard_stop_px"]
    # رشد قیمتی → استاپ تریل جدید بالاتر
    c.btc_price *= 1.15
    acts = e.manage_positions()
    p = e.state["open"].get(oid)
    gid1 = p and p.get("stop_guard_id")
    stop1 = p and p.get("guard_stop_px")
    check("استاپ تریل جلو رفت", stop1 and stop1 > stop0,
          f"{stop0:.0f} → {stop1 and stop1:.0f}")
    check("گارد جدید ثبت شد (≠ قدیمی)", gid1 and gid1 != gid0)
    check("گارد قدیمی لغو شد", gid0 in c.canceled)
    guards = [o for o in c.orders if o["execution"] == "stop_market"]
    check("گارد جدید با استاپ جدید",
          any(abs(o.get("stop_price") - stop1) < 1e-6 for o in guards))

    print("─" * 66)
    print("G) PnL بازار IRT → تبدیل به USDT در سقف ضرر")
    c, e = mk("g", wallets=[{"currency": "rls", "balance": "2000000000",
                             "_wtype": "spot"}])
    e.cfg.update({"market_pref": "IRT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 500, "budget_currency": "USDT",
                  "max_order_pct": 25, "risk_pct": 2,
                  "max_open_positions": 5, "assets": ["BTCUSDT"],
                  "equity_override": 500,
                  "max_total_loss_pct": 10, "daily_loss_limit_pct": 50})
    # v9.6 — digest-reject گاهی اولین ورود را رد می‌کند؛ تا ۳ اسکن
    for _retry in range(3):
        rows = e.scan_once()
        if e.state["open"]:
            break
    _opens = list(e.state["open"].values())
    check("پوزیشن paper در بازار IRT باز شد",
          bool(_opens) and _opens[0].get("dst") == "rls",
          f"open={len(_opens)}")
    p = _opens[0] if _opens else None
    # خروج paper با زیان ریالی بزرگ
    if p is None:
        check("G: ورود paper رخ نداد (digest-reject ×۳)", False)
    if p is None:
        print("─" * 66)
        print(f"نتیجه: {ok} چک موفق / {fail} ناموفق")
        raise SystemExit(1)
    pnl = e._pnl_of(p, p["price"] * 0.9, "channel-exit")
    check("_pnl_of واحد ریال را برمی‌گرداند + pnl_ccy=rls",
          pnl["pnl_ccy"] == "rls" and pnl["net"] < -100000,
          f"net={pnl['net']:,.0f} ccy={pnl['pnl_ccy']}")
    e.state["history"].append({**p, "dry_run": True,
                               "pnl_net": pnl["net"], "pnl_ccy": "rls"})
    rp = e._realized_paper_pnl()
    check("زیان ریالی → USDT تبدیل شد (≠ جمع مستقیم)",
          abs(rp - pnl["net"] / c.usdtirt) < 1e-6,
          f"rls={pnl['net']:,.0f} → usdt={rp:,.2f}")

    print("─" * 66)
    print("H) ESM گذار نامعتبر → رد")
    sm = ESM.ExecutionSM("X", {}, lambda *a, **k: None)
    sm.state = ESM.ENTRY_PENDING
    try:
        sm.exit_pending()
        bad = False
    except ESM.TransitionError:
        bad = True
    check("ENTRY_PENDING → EXIT_PENDING مجاز نیست", bad)
    sm2 = ESM.ExecutionSM("Y", {}, lambda *a, **k: None)
    sm2.state = ESM.POSITION_CLOSED
    try:
        sm2.position_open(1.0, 100.0)
        bad2 = False
    except ESM.TransitionError:
        bad2 = True
    check("POSITION_CLOSED → POSITION_OPEN مجاز نیست", bad2)

    print("─" * 66)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
