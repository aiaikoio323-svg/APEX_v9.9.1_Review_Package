#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.1 — تست آفلاین گزارشگر روزانه (mock — بدون شبکه).

بخش‌های قیمت/ارزش‌گذاری/دلتا/متن از test_daily_reporter.py عیناً به‌صورت
آفلاین بازتولید می‌شوند؛ نکتهٔ fix v9.1: سازگاری با DailyReporter.
"""
import os
import shutil
import sys


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from daily_reporter import DailyReporter

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


STATE = "/tmp/test_v91_reporter"


class MockClient:
    """market_stats چند-ارزی: btc/eth به rls و usdt + USDTIRT."""

    def market_stats(self, src=None, dst=None):
        st = {
            ("btc,eth", "rls"): {"btc-rls": {"latest": 7_000_000_000.0},
                                 "eth-rls": {"latest": 350_000_000_0.0}},
            ("btc,eth", "usdt"): {"btc-usdt": {"latest": 64000.0},
                                  "eth-usdt": {"latest": 3200.0}},
            ("usdt", "rls"): {"usdt-rls": {"latest": 105_000.0}},
        }
        return {"stats": st.get((src, dst), {})}


if os.path.isdir(STATE):
    shutil.rmtree(STATE)

print("═" * 66)
print("۱) price_maps با mock")
rep = DailyReporter(MockClient(), STATE)
prls, pusdt, usdtirt = rep.price_maps(["btc", "eth"])
check("قیمت BTC-RLS > 0", prls.get("btc", 0) > 1e9,
      f"{prls.get('btc'):,.0f}")
check("قیمت BTC-USDT > 0", pusdt.get("btc", 0) > 1000,
      f"{pusdt.get('btc'):,.2f}")
check("قیمت ETH-RLS > 0", prls.get("eth", 0) > 1e9,
      f"{prls.get('eth'):,.0f}")
check("نرخ USDTIRT > 0", usdtirt > 10000, f"{usdtirt:,.0f}")

print("─" * 66)
print("۲) ارزش‌گذاری کیف‌ها (محاسبهٔ مستقل مجدد)")
wallets = [
    {"currency": "btc", "balance": 0.05, "_wtype": "spot"},
    {"currency": "eth", "balance": 1.2, "_wtype": "spot"},
    {"currency": "usdt", "balance": 300.0, "_wtype": "spot"},
    {"currency": "rls", "balance": 500_000_000.0, "_wtype": "spot"},
    {"currency": "rls", "balance": 200_000_000.0, "_wtype": "margin"},
]
agg, rows = rep.value_wallets(wallets, prls, pusdt, usdtirt)
exp_spot_rls = (0.05 * prls["btc"] + 1.2 * prls["eth"]
                + 300.0 * usdtirt + 500_000_000.0)
exp_margin_rls = 200_000_000.0
exp_spot_usdt = (0.05 * pusdt["btc"] + 1.2 * pusdt["eth"] + 300.0
                 + 500_000_000.0 / usdtirt)
check("spot_rls = مجموع مستقل", abs(agg["spot_rls"] - exp_spot_rls) < 1.0,
      f"{agg['spot_rls']:,.0f} vs {exp_spot_rls:,.0f}")
check("margin_rls = مستقل", abs(agg["margin_rls"] - exp_margin_rls) < 1.0)
check("spot_usdt = مستقل", abs(agg["spot_usdt"] - exp_spot_usdt) < 0.01,
      f"{agg['spot_usdt']:,.2f}")
check("۵ ردیف ریز", len(rows) == 5, f"rows={len(rows)}")

print("─" * 66)
print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
