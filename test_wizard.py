#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9 — تست ویزارد: normalize/validate/نگاشت موتور/خلاصهٔ فارسی."""
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import wizard as WZ

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not cond)


    print("═" * 64)
    print("normalize_assets")
    check("«BTC, ETH» → 2 نماد USDT",
          WZ.normalize_assets("BTC, ETH") == ["BTCUSDT", "ETHUSDT"])
    check("«btc sol doge» (فاصله)",
          WZ.normalize_assets("btc sol doge") == ["BTCUSDT", "SOLUSDT", "DOGEUSDT"])
    check("ورودی لیست + تکراری حذف",
          WZ.normalize_assets(["BTCUSDT", "BTC", "ETH"]) == ["BTCUSDT", "ETHUSDT"])
    check("خالی → []", WZ.normalize_assets("") == [])

    print("─" * 64)
    print("validate — گام ۱")
    # رشتهٔ خالی/غایب → پیش‌فرض (رفتار bale wizard: خالی = پذیرش پیش‌فرض)
    w, e = WZ.validate({"assets": ""})
    check("خالی → پیش‌فرض ۴ دارایی", not e and len(w["assets"]) == 4)
    # لیست خالی صریح → خطا (کاربر هیچ دارایی نخواسته)
    w, e = WZ.validate({"assets": []})
    check("لیست خالی صریح → خطا", bool(e))
    w, e = WZ.validate({"assets": ",".join(f"A{i:02d}" for i in range(35))})
    check("بیش از ۳۰ نماد متمایز → خطا", bool(e))

    print("validate — گام ۲ (بودجه)")
    w, e = WZ.validate({"assets": "BTC", "budget_mode": "fixed",
                        "budget_amount": 5, "budget_currency": "USDT"})
    check("بودجه < ۱۰ USDT → خطا", bool(e))
    w, e = WZ.validate({"assets": "BTC", "budget_mode": "fixed",
                        "budget_amount": 500000, "budget_currency": "IRT"})
    check("بودجه < ۱۰م ریال → خطا", bool(e))
    w, e = WZ.validate({"assets": "BTC", "budget_mode": "all"})
    check("کل موجودی → بدون خطا بودجه", not any("بودجه" in x for x in e))
    w, e = WZ.validate({"assets": "BTC", "budget_mode": "fixed",
                        "budget_amount": 500, "budget_currency": "rls"})
    check("rls → IRT نرمال", w["budget_currency"] == "IRT")

    print("validate — گام ۳ (مجوزها)")
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "permissions": []})
    check("بدون مجوز → خطا", bool(e))
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "permissions": ["spot_sell"]})
    check("فقط-فروش → خطا", bool(e))
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "permissions": ["spot_sell", "margin_buy", "جعلی"]})
    check("مجوز نامعتبر فیلتر شد", w["permissions"] == ["spot_sell", "margin_buy"])

    print("validate — گام ۴ (افق)")
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "horizon": "بلند"})
    check("افق نامعتبر → daily", w["horizon"] == "daily")
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "horizon": "hourly"})
    check("hourly → res 240 entry 20", w["horizon"] == "hourly")
    cfg = WZ.engine_cfg_from_wizard(w)
    check("نگاشت hourly", cfg["horizon_res"] == "240" and cfg["entry_n"] == 20)
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "horizon": "monthly"})
    cfg = WZ.engine_cfg_from_wizard(w)
    check("نگاشت monthly", cfg["horizon_res"] == "30D" and cfg["entry_n"] == 6)

    print("validate — گام ۵ (ضرر)")
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "max_total_loss_pct": 200})
    check("ضرر کل clamp به 80", w["max_total_loss_pct"] == 80.0)
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500,
                        "max_total_loss_pct": 10, "daily_loss_limit_pct": 60})
    check("روزانه > کل → clamp به کل", w["daily_loss_limit_pct"] == 10.0)
    w, e = WZ.validate({"assets": "BTC", "budget_amount": 500, "leverage": 9})
    check("اهرم clamp به 5", w["leverage"] == 5)

    print("─" * 64)
    print("پیش‌فرض‌ها")
    w, e = WZ.validate({})
    check("ویزارد خالی → پیش‌فرض بدون خطا", not e and
          w["assets"] == WZ.DEFAULTS["assets"] and w["horizon"] == "daily")
    check("پیش‌فرض مجوز = اسپات خرید+فروش",
          set(w["permissions"]) == {"spot_buy", "spot_sell"})

    print("─" * 64)
    print("summarize_fa")
    s = WZ.summarize_fa(w)
    check("خلاصه ۵ گام دارد", all(k in s for k in ("۱)", "۲)", "۳)", "۴)", "۵)")))
    check("خلاصه افق فارسی", "چندروزه" in s)

    print("─" * 64)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
