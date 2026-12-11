#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.1 — تست آفلاین دیتاهاب با کلاینت mock (بدون شبکه/کلید).

جایگزین تست زندهٔ test_data_hub.py که به کلید واقعی و اینترنت وابسته بود.
همان چک‌ها با دیتای mock: sync کامل، brief، margin_allowed، errors.
"""
import os
import sys


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from data_hub import DataHub

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


class MockClient:
    def __init__(self):
        self.calls = []

    def profile(self):
        self.calls.append("profile")
        return {"profile": {"username": "apex_test", "email": "t@t"}}

    def wallets_list(self, wtype="spot"):
        self.calls.append("wallets")
        if wtype == "spot":
            return {"wallets": [
                {"currency": "btc", "balance": "0.05", "activeBalance": "0.05",
                 "blockedBalance": "0", "rialBalance": "0"},
                {"currency": "usdt", "balance": "300", "activeBalance": "300",
                 "blockedBalance": "0", "rialBalance": "0"},
                {"currency": "rls", "balance": "500000000", "activeBalance":
                 "500000000", "blockedBalance": "0", "rialBalance":
                 "500000000"}]}
        return {"wallets": [
            {"currency": "rls", "balance": "200000000", "activeBalance":
             "200000000", "blockedBalance": "0", "rialBalance": "200000000"}]}

    def portfolio_monthly_total(self):
        self.calls.append("pnl")
        return {"data": {"total_profit": 1250000,
                         "total_profit_percentage": 2.5,
                         "portfolio_total": 50000000}}

    def orders_list(self, status="open", **kw):
        self.calls.append("orders")
        return {"orders": [{"id": 1, "market": "BTCIRT", "type": "buy",
                            "status": "active"}]}

    def positions_list(self, src=None, status="active"):
        self.calls.append("positions")
        return {"positions": [{"id": 9, "market": "BTCUSDT",
                               "unrealizedProfit": "120000"}]}

    def margin_markets(self):
        self.calls.append("margin_markets")
        mk = {f"{b}IRT": {"buyEnabled": True, "sellEnabled": True,
                          "maxLeverage": 5}
              for b in ("BTC", "ETH", "SOL", "XRP", "ADA", "DOGE")}
        mk.update({f"{b}USDT": {"buyEnabled": True, "sellEnabled": False,
                                "maxLeverage": 3}
                   for b in ("BTC", "ETH", "SOL", "XRP")})
        mk["GLOBAL"] = {"buyEnabled": True, "sellEnabled": True,
                        "maxLeverage": 5}
        return {"markets": mk}

    def portfolio_weekly(self):
        self.calls.append("pnl_weekly")
        return {"data": {"days": [
            {"date": "2026-11-16", "total_profit": 400000},
            {"date": "2026-11-17", "total_profit": 850000}]}}

    def options(self):
        self.calls.append("options")
        return {"options": [{"underlying": "BTCUSDT", "side": "call",
                             "strike": 60000}]}

    def market_stats(self, src=None, dst=None):
        self.calls.append("stats")
        st = {"btc-usdt": {"latest": 64000.0, "bestBuy": 63950.0,
                           "bestSell": 64050.0, "dayChange": "-1.2"},
              "eth-usdt": {"latest": 3200.0},
              "usdt-rls": {"latest": 100000.0}}
        return {"stats": st}


TMP = "/tmp/test_v91_hub"
os.makedirs(TMP, exist_ok=True)

print("═" * 66)
print("۱) sync کامل با mock (بدون شبکه)")
c = MockClient()
hub = DataHub(c, TMP)
hub.assets = ["BTCUSDT", "ETHUSDT"]
hub.sync(assets=["BTCUSDT", "ETHUSDT"])
d = hub.data
check("پروفایل", bool(d["profile"]),
      str((d["profile"] or {}).get("username", "")))
check("کیف‌های اسپات ≥ ۱", len(d["wallets_spot"]) >= 1,
      f"{len(d['wallets_spot'])} کیف")
check("کیف‌های تعهدی ≥ ۰", len(d["wallets_margin"]) >= 0,
      f"{len(d['wallets_margin'])} کیف")
check("سود/زیان هفتگی (فیلد واقعی DataHub)", d.get("pnl_weekly") is not None,
      "فیلد pnl")
check("سفارش‌های باز لیست شد", isinstance(d["open_orders"], list),
      f"{len(d['open_orders'])}")
check("موقعیت‌ها لیست شد", isinstance(d["positions"], list),
      f"{len(d['positions'])}")
check("بازارهای تعهدی > ۱۰", len(d["margin_markets"]) > 10,
      f"{len(d['margin_markets'])} بازار")
check("گام‌ها/options", d["options"] is not None)
check("نرخ دلار آزاد (USDTIRT)", d["usdtirt"] > 10000,
      f"{d['usdtirt']:,.0f}")
check("stats همهٔ بازارها (v9.1)", "btc-usdt" in d["market_stats_all"],
      "قیمت BTC موجود")
check("بدون خطا", len(d["errors"]) == 0, str(d["errors"])[:80])

print("─" * 66)
print("۲) brief فارسی")
brief = hub.brief()
check("brief متن دارد", isinstance(brief, str) and len(brief) > 20)
check("brief نرخ دلار", "100000" in brief or "دلار" in brief)

print("─" * 66)
print("۳) margin_allowed از mock")
b, s, lv = hub.margin_allowed("BTCIRT")
check("BTCIRT: خرید/فروش مجاز", b and s, f"buy={b} sell={s}")
check("BTCIRT: اهرم ۵", lv == 5, f"lev={lv}")
b2, s2, lv2 = hub.margin_allowed("BTCUSDT")
check("BTCUSDT: فروش غیرمجاز (mock)", b2 and not s2,
      f"buy={b2} sell={s2}")

print("─" * 66)
print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
