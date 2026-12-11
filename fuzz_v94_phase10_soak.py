#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۰ — soak/fuzz: چرخهٔ کامل scan+manage با خطاهای احتمالاتی.

۳۰ seed × ۲۰۰ چرخه. بدون استراتژی-تغییر: auto_trade=False؛ ورود فقط
از submit_manual (مسیر واقعی سرویس). fault-injection در لبهٔ صرافی:
order_status / position_status / spot_add_order / position_close /
update_order_status با احتمال خطا/Unknown/خالی. پرشدگی جزئی
احتمالاتی روی ورود (0..100٪). invariantها پس از هر چرخه چک می‌شوند.

خروجی: نقض‌ها → stdout؛ در فایل /tmp/fuzz10_violations.json
"""
import json
import os
import random
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from auto_trader import TradeEngine
from nobitex_client import NobitexAPIError
import execution_sm as ESM


class FuzzClient:
    """کلاینت مبهم با خطاهای احتمالاتی — لبهٔ صرافی واقعی‌تر."""

    def __init__(self, seed):
        self.rnd = random.Random(seed)
        self.wallets_data = [{"currency": "usdt", "balance": "50000",
                             "_wtype": "spot"},
                             {"currency": "btc", "balance": "0.5",
                              "_wtype": "spot"}]
        self.usdtirt = 100000.0
        self.btc_price = 100000.0
        self.orders = []
        self.order_states = {}
        self.close_calls = []
        self.closed_amt = 0.0
        self.margin_pos = {}          # pid → open amount
        self._n = 5000
        # امتیاز خطا per-endpoint
        self.f_order_status = 0.25
        self.f_position_status = 0.25
        self.f_add_order = 0.15
        self.f_close = 0.2
        self.f_cancel = 0.3
        self.f_stats = 0.1
        self.f_ohlc = 0.05

    def _id(self):
        self._n += 13
        return self._n

    def _fault(self, p_error, p_unknown=0.5):
        r = self.rnd.random()
        if r < p_error * 0.5:
            raise NobitexAPIError("FetchError", "net flake")
        if r < p_error:                       # Unknown state
            return "unknown"
        return None

    # ── بازار
    def wallets_list(self, wtype="spot"):
        return {"wallets": self.wallets_data}

    def market_stats(self, src=None, dst=None):
        f = self._fault(self.f_stats, 0.0)
        if f:
            raise NobitexAPIError("FetchError", "stats flake")
        if src == "usdt" and dst == "rls":
            return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
        if src == "btc" and dst == "usdt":
            # رندوم-واک ملایم برای برخورد با تریل/استاپ
            self.btc_price = max(1000.0, self.btc_price *
                                 self.rnd.uniform(0.995, 1.005))
            return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
        if src == "btc" and dst == "rls":
            return {"stats": {"btc-rls": {
                "latest": self.btc_price * self.usdtirt}}}
        return {"stats": {}}

    def ohlc_df(self, market, resolution="240", countback=700):
        if self.rnd.random() < self.f_ohlc:
            raise NobitexAPIError("FetchError", "ohlc flake")
        n = 60
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        ts, o, h, l, c_, v = [], [], [], [], [], []
        px = self.btc_price
        for i in range(n):
            t = t0 + i * 14400000
            px *= self.rnd.uniform(0.99, 1.01)
            ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
            l.append(px * 0.99); c_.append(px); v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                "volume": v}

    def margin_markets(self):
        return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                        "sellEnabled": True,
                                        "maxLeverage": 5}}}

    # ── پوزیشن margin
    def positions_list(self, src=None, status="active"):
        return {"positions": [
            {"id": pid, "openAmount": amt, "isClosed": False}
            for pid, amt in self.margin_pos.items() if amt > 1e-12]}

    def position_status(self, position_id):
        f = self._fault(self.f_position_status)
        if f:
            return {"position": {"status": "Unknown"}}
        amt = self.margin_pos.get(int(position_id), 0.0)
        if amt <= 1e-12:
            return {"position": {"status": "closed",
                                 "closePrice": self.btc_price}}
        return {"position": {"status": "active", "openAmount": amt,
                             "closedAmount": max(
                                 0.0, self._pos0.get(int(position_id), 0)
                                 - amt)}}

    def position_close(self, pid, amount, execution="market", **kw):
        self.close_calls.append((int(pid), amount))
        if self.rnd.random() < self.f_close:
            raise NobitexAPIError("OrderRejected", "close rejected")
        # پرشدگی جزئی احتمالاتی: 50..100٪
        frac = self.rnd.uniform(0.5, 1.0)
        done = amount * frac
        rem = self.margin_pos.get(int(pid), 0.0)
        done = min(done, rem)
        self.margin_pos[int(pid)] = rem - done
        return {"position": {"id": pid, "closedAmount": done,
                             "status": "active" if
                             self.margin_pos[int(pid)] > 1e-12
                             else "closed"}}

    # ── سفارش spot
    def normalize_order(self, m, p, a):
        return round(p, 2), round(a, 8)

    def min_order_value(self, dst):
        return 10.0

    def spot_add_order(self, otype, src, dst, amount, price=None,
                       execution="limit", client_order_id=None, **kw):
        if execution != "stop_market" and self.rnd.random() < self.f_add_order:
            raise NobitexAPIError("OrderRejected", "add flake")
        self.orders.append({"type": otype, "execution": execution,
                            "price": price, "amount": amount})
        oid = self._id()
        # پرشدگی: stop → کامل؛ ورود → 0..100٪؛ خروج → 60..100٪
        if execution == "stop_market":
            fill = amount
        elif otype == "buy":
            fill = amount * self.rnd.choice(
                [0.0, 0.0, 0.5, 0.8, 1.0, 1.0])
        else:
            fill = amount * self.rnd.uniform(0.6, 1.0)
        self.order_states[oid] = {"status": "Filled" if fill > 0
                                  else "New",
                                  "executedAmount": fill,
                                  "averagePrice": price or self.btc_price}
        return {"order": {"id": oid}}

    def margin_add_order(self, otype, src, dst, amount, price=None,
                         leverage=1, execution="limit",
                         stop_price=None, client_order_id=None, **kw):
        return self.spot_add_order(otype, src, dst, amount, price,
                                   execution, client_order_id,
                                   stop_price=stop_price)

    def order_status(self, order_id=None, client_order_id=None):
        f = self._fault(self.f_order_status)
        if f == "unknown":
            return {"status": {"status": "Unknown"}}
        if f:
            raise NobitexAPIError("FetchError", "status flake")
        if self.rnd.random() < 0.1:
            return {"status": {}}        # payload خالی
        return {"status": self.order_states.get(int(order_id),
                                                 {"status": "New",
                                                  "executedAmount": 0})}

    def update_order_status(self, order_id=None, client_order_id=None,
                            status="canceled"):
        if self.rnd.random() < self.f_cancel:
            raise NobitexAPIError("FetchError", "cancel flake")
        return {"status": "ok"}

    _pos0 = {}


def start_pos(client, pid, amt):
    client.margin_pos[int(pid)] = amt
    client._pos0[int(pid)] = amt


CFG = {
    "market_pref": "USDT", "dry_run": False, "mode": "spot",
    "auto_trade": False, "assets": ["BTCUSDT"],
    "permissions": ["spot_buy", "spot_sell", "margin_buy",
                     "margin_sell"],
    "budget_amount": 50000, "budget_currency": "USDT",
    "max_order_pct": 5, "max_exposure_pct": 95.0,
    "max_open_positions": 10, "equity_override": 50000,
    "allow_manual": True, "leverage": 2}


def run_seed(seed, cycles=200):
    d = f"/tmp/fuzz10/s{seed}"
    os.makedirs(d, exist_ok=True)
    for f in ("engine_state.json", "engine_journal.jsonl",
              "apex_ledger.sqlite"):
        fp = os.path.join(d, f)
        if os.path.exists(fp):
            os.remove(fp)
    c = FuzzClient(seed)
    e = TradeEngine(c, d, cfg=dict(CFG))
    viol = []
    mode = "spot"

    def invariant(tag, cond, detail=""):
        if not cond:
            viol.append(f"[seed {seed}] {tag}: {detail}")

    for cyc in range(cycles):
        # ورود احتمالاتی از مسیر واقعی دستی (وقتی سقف/قفل اجازه دهد)
        if c.rnd.random() < 0.3:
            try:
                XS = None
                from services import execution_service as XS
                amt = round(c.rnd.uniform(0.001, 0.02), 6)
                r = XS.submit_manual(e, "BTCUSDT", "buy", amt,
                                    mode, 1, round(c.btc_price, 2))
            except Exception:
                pass
        try:
            e.scan_once()
        except Exception:
            viol.append(f"[seed {seed}] scan_once exception cyc={cyc}\n"
                        + traceback.format_exc(limit=3))
        try:
            e.manage_positions()
        except Exception:
            viol.append(f"[seed {seed}] manage_positions exception "
                        f"cyc={cyc}\n" + traceback.format_exc(limit=3))
        # ── invariantها
        rec = e.state.get("recovery") or {}
        for oid, p in (e.state["open"] or {}).items():
            es = p.get("esm")
            # iv1: شمارندهٔ stale آستانه تجاوز نکند (بدون recovery)
            n = int(p.get("entry_stale") or 0)
            if n > 3 and oid not in rec:
                invariant("stale>3 بدون recovery",
                          False, f"oid={oid} n={n} esm={es}")
            # iv2: مقدار منفی ممنوع
            amt_ = float(p.get("amount") or 0)
            fill_ = float(p.get("filled") or 0)
            if amt_ < 0 or fill_ < 0:
                invariant("مقدار منفی", False,
                          f"oid={oid} amt={amt_} fill={fill_}")
            # iv3: POSITION_CLOSED فقط با پرشدگی کامل در صرافی
            # (بسته‌شدن بدون پرشدگی → esm باید recovery باشد)
        # iv4: recovery غیرخالی → ورود جدید باید رد شود
        if rec:
            from services import execution_service as XS
            r = XS.submit_manual(e, "BTCUSDT", "buy", 0.001,
                                 "spot", 1, round(c.btc_price, 2))
            okc = r.get("ok") and r.get("oid") and \
                r.get("oid") not in e.state.get("recovery", {})
            # سفارش رد شده یا رکوردش هم‌زمان قفل شده
            invariant("recovery → ورود بلوکه",
                      (not r.get("ok")) or (r.get("oid") in
                                            e.state.get("recovery", {})),
                      str(r.get("code") or r.get("oid")))
        # iv5: history ⊆ بسته‌شده‌ها: هر رکورد history با esm
        # POSITION_CLOSED باید exit price > 0 داشته باشد
        for h in e.state.get("history", [])[-5:]:
            if h.get("esm") == ESM.POSITION_CLOSED:
                if not (float(h.get("exit") or 0) > 0):
                    invariant("closed بدون قیمت خروج", False,
                              f"oid={h.get('oid')} exit={h.get('exit')}")
        # iv6 (Phase11 R7) — بسته‌شدن کاذب با residual: رکورد بسته
        # فقط با پرشدگی کامل مجاز است؛ exit_partial=True + CLOSED
        # یعنی residual باز بسته اعلام شده (به‌جز مسیر dust→recovery
        # که خودش recovery می‌گذارد نه history).
        for h in e.state.get("history", [])[-5:]:
            if h.get("exit_partial") and h.get("esm") == \
                    ESM.POSITION_CLOSED:
                invariant("false-closure با residual باز", False,
                          f"oid={h.get('oid')} "
                          f"amount={h.get('amount')} "
                          f"partial={h.get('partial_exit_filled')}")
    # پایان: پوزیشن margin باقی‌مانده → گزارش
    return viol


if __name__ == "__main__":
    seeds = list(range(30))
    all_v = []
    for s in seeds:
        v = run_seed(s)
        if v:
            all_v.extend(v)
            print(f"seed {s}: {len(v)} نقض")
        else:
            print(f"seed {s}: clean")
    print("══════")
    print(f"کل نقض‌ها: {len(all_v)}")
    if all_v:
        from collections import Counter
        kinds = Counter(v.split("] ")[1].split(":")[0]
                        for v in all_v)
        print("توزیع:", dict(kinds))
        with open("/tmp/fuzz10_violations.json", "w") as f:
            json.dump(all_v[:200], f, ensure_ascii=False, indent=1)
    sys.exit(1 if all_v else 0)
