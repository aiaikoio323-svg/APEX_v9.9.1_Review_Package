#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9 — ویزارد ۵-گامی معامله خودکار (منطبق بر درخواست کاربر).

گام‌ها:
  ۱) دارایی‌هایی که ربات حق خرید/فروش خودکار رویشان دارد
  ۲) بودجه: مقدار USDT یا IRT، یا «کل موجودی» + سقف درصدی از equity هر سفارش
  ۳) نوع معاملات مجاز: اسپات خرید / اسپات فروش / تعهدی خرید / تعهدی فروش
  ۴) افق معامله‌گری: چندساعته / چندروزه / ماهانه / بلندمدت / نامحدود → پارامتر موتور
  ۵) حداکثر ضرر: درصد ضرر قابل‌تحمل روی کل equity (توقف کامل خودکار)

خروجی: dict قابل ذخیره در settings.json با کلید "wizard".
موتور (auto_trader) این محدودیت‌ها را غیرقابل‌تجاوز اعمال می‌کند.
"""
import re

# ── افق‌ها → (timeframe نوبیتکس برای کندل entry، entry_n، exit_n، و در اینورس)
HORIZONS = {
    "hourly":  {"fa": "چندساعته (۴h)", "res": "240", "entry_n": 20, "exit_n": 10,
                "s_entry_n": 8, "s_exit_n": 6},
    "daily":   {"fa": "چندروزه (1d)", "res": "D", "entry_n": 24, "exit_n": 18,
                "s_entry_n": 8, "s_exit_n": 12},
    "weekly":  {"fa": "ماهانه (1w)", "res": "7D", "entry_n": 8, "exit_n": 5,
                "s_entry_n": 4, "s_exit_n": 4},
    "monthly": {"fa": "بلندمدت (1M)", "res": "30D", "entry_n": 6, "exit_n": 4,
                "s_entry_n": 3, "s_exit_n": 3},
    "unlimited": {"fa": "نامحدود (۴h)", "res": "240", "entry_n": 24, "exit_n": 18,
                  "s_entry_n": 8, "s_exit_n": 12},
}
HORIZON_KEYS = list(HORIZONS.keys())

TRADE_PERMISSIONS = ("spot_buy", "spot_sell", "margin_buy", "margin_sell")
PERM_FA = {"spot_buy": "خرید اسپات", "spot_sell": "فروش اسپات",
           "margin_buy": "خرید تعهدی", "margin_sell": "فروش تعهدی"}

DEFAULTS = {
    "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"],
    "budget_currency": "USDT",     # USDT | IRT
    "budget_mode": "fixed",       # fixed | all
    "budget_amount": 100.0,
    "max_order_pct": 25.0,        # سقف ارزش هر سفارش: ٪ از بودجه
    "permissions": ["spot_buy", "spot_sell"],
    "horizon": "daily",
    "max_total_loss_pct": 10.0,   # توقف کامل خودکار روی این ضرر کل
    "daily_loss_limit_pct": 5.0,  # توقف تا پایان امروز
    "leverage": 1,
}


def normalize_assets(raw):
    """«BTC,ETH» یا «BTCUSDT ETHUSDT» → لیست نماد APEX استاندارد."""
    if isinstance(raw, str):
        toks = re.split(r"[,\s؛;]+", raw.strip())
    elif isinstance(raw, list):
        toks = [str(x) for x in raw]
    else:
        return []
    out = []
    for t in toks:
        t = t.strip().upper().rstrip("،,")
        if not t:
            continue
        if not t.endswith("USDT"):
            t = t + "USDT"
        if t not in out:
            out.append(t)
    return out


def validate(w):
    """اعتبارسنجی کامل ویزارد → (wizardِ تمیز، لیست خطاها).

    فیلدهای غایب با DEFAULTS پر می‌شوند (نه با صفر/خالی) — یعنی
    validate({}) = پیش‌فرض معتبر.
    """
    errs = []
    # فیلدهای غایب (None یا "") با DEFAULTS پر می‌شوند؛ لیست خالی صریح
    # یعنی «کاربر هیچ دارایی نخواسته» → خطا (نه پیش‌فرض)
    given = {k: v for k, v in (w or {}).items()
             if not (v is None or (isinstance(v, str) and v.strip() == ""))}
    w = dict(DEFAULTS, **given)
    # گام ۱ — دارایی‌ها
    assets = normalize_assets(w.get("assets", DEFAULTS["assets"]))
    if not assets:
        errs.append("گام ۱: حداقل یک دارایی انتخاب کن")
    if len(assets) > 30:
        errs.append("گام ۱: حداکثر ۳۰ دارایی")
    w["assets"] = assets
    # گام ۲ — بودجه
    cur = str(w.get("budget_currency") or "USDT").upper()
    if cur not in ("USDT", "IRT", "RLS"):
        cur = "USDT"
    if cur == "RLS":
        cur = "IRT"
    mode = w.get("budget_mode") or "fixed"
    if mode not in ("fixed", "all"):
        mode = "fixed"
    try:
        amt = float(w.get("budget_amount") or 0)
    except (TypeError, ValueError):
        amt = 0.0
    if mode == "fixed" and amt <= 0:
        errs.append("گام ۲: مقدار بودجه باید مثبت باشد (یا «کل موجودی» را انتخاب کن)")
    if mode == "fixed" and cur == "USDT" and amt < 10:
        errs.append("گام ۲: بودجهٔ تتری حداقل ۱۰ USDT است (سقف حداقل سفارش نوبیتکس)")
    if mode == "fixed" and cur == "IRT" and amt < 1_000_000:
        errs.append("گام ۲: بودجهٔ ریالی حداقل ۱۰٬۰۰۰٬۰۰۰ ریال (حداقل سفارش IRT)")
    w["budget_currency"], w["budget_mode"], w["budget_amount"] = cur, mode, amt
    try:
        mop = float(w.get("max_order_pct") or DEFAULTS["max_order_pct"])
    except (TypeError, ValueError):
        mop = DEFAULTS["max_order_pct"]
    mop = min(max(mop, 1.0), 100.0)
    w["max_order_pct"] = mop
    # گام ۳ — مجوزها
    perms = [p for p in (w.get("permissions") or [])
             if p in TRADE_PERMISSIONS]
    if not perms:
        errs.append("گام ۳: حداقل یک نوع معامله مجاز انتخاب کن")
    if set(perms) == {"spot_sell"}:
        errs.append("گام ۳: فروش خالی (بدون خرید) جالب نیست — حداقل یک خرید را هم بزن")
    w["permissions"] = perms
    # گام ۴ — افق
    h = w.get("horizon") or DEFAULTS["horizon"]
    if h not in HORIZONS:
        h = DEFAULTS["horizon"]
    w["horizon"] = h
    # گام ۵ — ضرر
    for k, lo, hi in (("max_total_loss_pct", 1.0, 80.0),
                      ("daily_loss_limit_pct", 1.0, 40.0)):
        try:
            v = float(w.get(k) or DEFAULTS[k])
        except (TypeError, ValueError):
            v = DEFAULTS[k]
        w[k] = min(max(v, lo), hi)
    if w["daily_loss_limit_pct"] > w["max_total_loss_pct"]:
        w["daily_loss_limit_pct"] = w["max_total_loss_pct"]
    try:
        lev = int(w.get("leverage") or 1)
    except (TypeError, ValueError):
        lev = 1
    w["leverage"] = min(max(lev, 1), 5)
    return w, errs


def summarize_fa(w):
    """خلاصهٔ فارسی ویزارد برای تأیید (GUI/بله)."""
    b = ("کل موجودی " + w["budget_currency"]) if w["budget_mode"] == "all" \
        else f"{w['budget_amount']:,.0f} {w['budget_currency']}"
    L = ["🧾 خلاصهٔ تنظیمات معامله خودکار:",
         f"۱) دارایی‌ها ({len(w['assets'])}): " + "، ".join(w["assets"]),
         f"۲) بودجه: {b} | سقف هر سفارش: {w['max_order_pct']:g}٪ از بودجه",
         "۳) مجاز: " + "، ".join(PERM_FA[p] for p in w["permissions"]),
         f"۴) افق: {HORIZONS[w['horizon']]['fa']}",
         f"۵) حداکثر ضرر کل: {w['max_total_loss_pct']:g}٪ | سقف ضرر روزانه: "
         f"{w['daily_loss_limit_pct']:g}٪",
         f"   اهرم تعهدی: {w['leverage']}"]
    return "\n".join(L)


def engine_cfg_from_wizard(w, equity_usdt=None):
    """نگاشت ویزارد → پچ cfg موتور (بدون auto_trade/dry_run — جدا)."""
    h = HORIZONS[w["horizon"]]
    cfg = {
        "assets": w["assets"],
        "budget_currency": w["budget_currency"],
        "budget_mode": w["budget_mode"],
        "budget_amount": float(w["budget_amount"] or 0),
        "max_order_pct": float(w["max_order_pct"]),
        "permissions": list(w["permissions"]),
        "horizon": w["horizon"],
        "horizon_res": h["res"],
        "entry_n": h["entry_n"], "exit_n": h["exit_n"],
        "s_entry_n": h["s_entry_n"], "s_exit_n": h["s_exit_n"],
        "max_total_loss_pct": float(w["max_total_loss_pct"]),
        "daily_loss_limit_pct": float(w["daily_loss_limit_pct"]),
        "leverage": int(w["leverage"]),
    }
    return cfg
