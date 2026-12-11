#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apex_config.py — منبع حقیقت واحد پیکربندی v9.8.1 (ممیزی دوم P0-6).

مشکل (ممیزی دوم §۶): سه مسیر اجرا سه پیش‌فرض متفاوت داشتند:
  auto_trader.py        max_open=2, assets=7نماد v9.8
  apex_runner.py        max_open=3, assets=4نماد قدیمی
  apex_terminal_v7.py   max_open=3, assets=4نماد قدیمی

راه‌حل: این ماژول تنها منبع رسمی DEFAULTS است؛ همهٔ مسیرها
(CLI/GUI/Engine/Paper) باید از همین‌جا بخوانند. هیچ فایلی حق
هاردکدکردن پیش‌فرض پیکربندی را ندارد.

قواعد:
  - DEFAULT_CONFIG_VERSION: هر تغییر پیکربندی → +1
  - config_hash(): اثر انگشت پایدار پیکربندی (برای ثبت در ژورنال)
  - migrate(old): تنظیمات قدیمی → جدید با ثبت مهاجرت‌ها
  - validate(): پیکربندی نامعتبر → خطا (قبل از ساخت Engine)
"""

import hashlib
import json
import math

CONFIG_SCHEMA_VERSION = 2
DEFAULT_CONFIG_VERSION = 2

# ── پیش‌فرض رسمی v9.8.1 (هم‌راستا با پژوهش v9.8: ۷ نماد، سقف ۲)
DEFAULTS = {
    "auto_trade": False,            # کلید کاربر — پیش‌فرض خاموش
    "dry_run": True,                # پیش‌فرض: شبیه‌سازی
    "mode": "spot",                 # spot | margin
    "risk_pct": 2.0,
    "max_open_positions": 2,        # پژوهش v9.8: بهترین Calmar
    "max_exposure_pct": 60.0,
    "scan_interval_min": 30,
    # ۷ نماد دارای گواهی OOS (V98_VALIDATED در apex_core_v4)
    "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT",
               "ADAUSDT", "DOGEUSDT", "ZECUSDT"],
    "market_pref": "IRT",
    "leverage": 1,
    "equity_override": None,
}

# نسخه‌های تاریخی برای مهاجرت (ممیزی: «نصب قبلی نباید با تنظیمات
# قدیمی ادامه دهد»)
_V1_ASSETS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]


# v9.9 PHASE 8 (ممیزی سوم §۸) + v9.9.1 PHASE 9 (ممیزی چهارم §۹):
# همهٔ کلیدهای مؤثر بر «رفتار». قبلاً فقط ۱۰ کلید پایه هش می‌شد؛
# افق دونچیان (entry_n/exit_n/…)، سقف سفارش، حد تازگی، کارمزد
# paper، سقف‌های ضرر و مجوزها نبودند → دو پیکربندی با رفتار
# متفاوت هش یکسان می‌دادند.
# v9.9.1 اضافه شد (ممیزی §۹: «equity_override و برخی تنظیمات
# مدل اجرا/تخصیص باید در Fingerprint نهایی باشند»):
#   equity_override (سرمایهٔ مؤثر sizing)، stop/trail_mult و
#   s_* (پارامتر استراتژی)، short_semantics (اجرا)، slippage_pct
#   (هزینه/اجرا)، data_gap_policy/max_mark_age_h (سیاست گپ داده)،
#   software_version.
BEHAVIORAL_KEYS = (
    "auto_trade", "dry_run", "mode", "risk_pct",
    "max_open_positions", "max_exposure_pct", "max_order_pct",
    "scan_interval_min", "assets", "market_pref", "leverage",
    "horizon", "horizon_res", "entry_n", "exit_n",
    "s_entry_n", "s_exit_n", "max_total_loss_pct",
    "daily_loss_limit_pct", "max_fresh_h", "fee_pct",
    "funding_rate_hour", "permissions", "budget_currency",
    "budget_mode", "budget_amount",
    # ── v9.9.1 PHASE 9 — اضافه‌شده‌ها:
    "equity_override", "stop_mult", "trail_mult",
    "s_stop_mult", "s_trail_mult", "short_semantics",
    "slippage_pct", "data_gap_policy", "max_mark_age_h",
    "software_version")


def config_hash(cfg=None):
    """اثر انگشت SHA256 پیکربندی — همهٔ کلیدهای مؤثر بر رفتار.

    v9.9: لیست کامل BEHAVIORAL_KEYS + نسخهٔ اسکیمای پیکربندی در
    payload تا تغییرات ساختاری آینده هش را عوض کنند.
    v9.9.1 PHASE 9 (ممیزی چهارم §۹): «هش از تنظیمات مؤثر نهایی
    پس از defaults+migrations» — این تابع اگر cfg تنها رکورد خام
    کاربر باشد، «پیش از اعمال پیش‌فرض» هش می‌سازد. callگر باید
    migrate() را قبل از این فراخوانی اجرا کرده باشد. برای جلوگیری
    از «فراموشی»، اگر کلیدهای پایه غایب‌اند از DEFAULTS merge
    می‌شود (رفتار مؤثر واقعی).
    محروم از اسرار: کلیدهای secret (token/api_key/…) هرگز در
    BEHAVIORAL_KEYS نیستند و اگر در cfg باشند، چون فقط
    BEHAVIORAL_KEYS هش می‌شود، وارد payload نمی‌شوند.
    """
    if cfg is None:
        cfg = DEFAULTS
    # v9.9.1 — merge با DEFAULTS: «تنظیمات مؤثر نهایی» (ممیزی:
    # «hash must be computed from the normalized effective
    # configuration after defaults and migrations») — فقط کلیدهای
    # رفتاری که در cfg «هستند» جایگزین پیش‌فرض می‌شوند.
    effective = dict(DEFAULTS)
    for k in BEHAVIORAL_KEYS:
        if k in cfg:
            effective[k] = cfg[k]
    payload = json.dumps({
        "schema": CONFIG_SCHEMA_VERSION,
        "cfg": {k: effective.get(k) for k in BEHAVIORAL_KEYS},
    }, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_struct(cfg):
    """اعتبارسنجی ساختاری (بدون سیاست‌های live).

    فقط شکل مقادیر: mode معتبر، اعداد در محدوده، assets فهرست.
    نمادهای ناشناختهٔ «بازار مجاز صرافی» (مثل BTCIRT در تست‌ها)
    اینجا رد نمی‌شوند؛ validate کامل فقط مسیر live را می‌بندد.

    v9.9.1 PHASE 9 (ممیزی چهارم §۹) — سخت‌گیرانه:
      - رشتهٔ "false"/"true" (و هر رشتهٔ بولی‌نما) هرگز به‌عنوان
        بولی truthy پذیرفته نمی‌شود (TypeError صریح)؛
      - NaN/Infinity در هر عدد رفتاری → ValueError؛
      - نماد تکراری/خالی در assets → ValueError؛
      - permissions: فقط لیست از مقادیر مجاز؛
      - unknown policy values (short_semantics/data_gap_policy).
    """
    if not isinstance(cfg, dict):
        raise ValueError("cfg باید dict باشد")
    mode = cfg.get("mode", "spot")
    if mode not in ("spot", "margin"):
        raise ValueError(f"mode نامعتبر: {mode}")
    # ── v9.9.1 — بولی‌های صریح: رشته نه:
    for k in ("auto_trade", "dry_run"):
        v = cfg.get(k)
        if v is None:
            continue
        if isinstance(v, str):
            raise ValueError(
                f"{k} باید bool باشد — رشته {v!r} خاموش/روشن "
                f"تلقایی نیست (ممیزی §۹: 'string such as \"false\" "
                f"must not be silently treated as truthy')")
        if not isinstance(v, bool):
            raise ValueError(f"{k} باید bool باشد: {v!r}")
    mop = cfg.get("max_open_positions", 2)
    if not isinstance(mop, int) or isinstance(mop, bool) \
            or mop < 0 or mop > 10:
        raise ValueError(f"max_open_positions نامعتبر: {mop}")
    rp = cfg.get("risk_pct", 2.0)
    if not (0 < float(rp) <= 100.0):
        raise ValueError(f"risk_pct نامعتبر (۰ تا ۱۰۰): {rp}")
    assets = cfg.get("assets")
    if assets is not None:
        if not isinstance(assets, list) or not assets:
            raise ValueError("assets باید فهرست غیرخالی باشد")
        # v9.9.1 — نماد تکراری/خالی:
        if len(set(assets)) != len(assets):
            raise ValueError(f"نماد تکراری در assets: {assets}")
        empty = [a for a in assets
                 if not isinstance(a, str) or not a.strip()]
        if empty:
            raise ValueError(f"مدخل خالی/نامعتبر assets: {assets}")
    # v9.9 PHASE 8 — اعتبارسنجی سخت کلیدهای رفتاری (Start قبل از
    # گچ اولین چرخه fail-fast؛ ممیزی سوم §۸: «Validate hard
    # before starting the engine»)
    for k, lo, hi in (("entry_n", 1, 500), ("exit_n", 1, 500),
                      ("s_entry_n", 1, 500), ("s_exit_n", 1, 500)):
        v = cfg.get(k)
        if v is None:
            continue                 # پیش‌فرض موتور
        if not isinstance(v, int) or isinstance(v, bool) \
                or not (lo <= v <= hi):
            raise ValueError(f"{k} نامعتبر (عدد {lo}..{hi}): {v}")
    for k, lo, hi in (("risk_pct", 0.0, 100.0),
                      ("max_exposure_pct", 0.0, 100.0),
                      ("max_order_pct", 0.0, 100.0),
                      ("fee_pct", 0.0, 0.05),
                      ("max_total_loss_pct", 0.0, 100.0),
                      ("daily_loss_limit_pct", 0.0, 100.0),
                      ("max_fresh_h", 0.0, 720.0),
                      # v9.9.1 — پارامترهای اجرا/گپ:
                      ("slippage_pct", 0.0, 0.05),
                      ("stop_mult", 0.1, 20.0),
                      ("trail_mult", 0.1, 20.0),
                      ("s_stop_mult", 0.1, 20.0),
                      ("s_trail_mult", 0.1, 20.0),
                      ("max_mark_age_h", 0.0, 720.0)):
        v = cfg.get(k)
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{k} عدد نیست: {v!r}")
        # v9.9.1 — NaN/Infinity ممنوع:
        if math.isnan(fv) or math.isinf(fv):
            raise ValueError(f"{k} NaN/Infinity است: {v!r}")
        if not (lo <= fv <= hi):
            raise ValueError(f"{k} خارج محدوده ({lo}..{hi}): {fv}")
    perms = cfg.get("permissions")
    if perms is not None:
        valid = {"spot_buy", "spot_sell",
                 "margin_buy", "margin_sell"}
        if (not isinstance(perms, list)
                or not set(perms).issubset(valid)):
            raise ValueError(f"permissions نامعتبر: {perms}")
    # v9.9.1 — مقادیر enum سیاست:
    ss = cfg.get("short_semantics")
    if ss is not None and ss not in ("spot_close", "margin"):
        raise ValueError(f"short_semantics نامعتبر: {ss!r}")
    dgp = cfg.get("data_gap_policy")
    if dgp is not None and dgp not in ("stale_block",
                                       "stale_block_v991"):
        raise ValueError(f"data_gap_policy نامعتبر: {dgp!r}")
    eo = cfg.get("equity_override")
    if eo is not None:
        if isinstance(eo, str):
            raise ValueError(
                f"equity_override باید عدد/None باشد: {eo!r}")
        try:
            fe = float(eo)
        except (TypeError, ValueError):
            raise ValueError(f"equity_override عدد نیست: {eo!r}")
        if math.isnan(fe) or math.isinf(fe) or fe <= 0:
            raise ValueError(f"equity_override نامعتبر: {eo!r}")
    return True


def validate(cfg):
    """اعتبارسنجی سخت‌گیرانهٔ مسیر live — ValueError اگر نامعتبر.

    v9.8.1: فقط وقتی صدا زده شود که dry_run=False (اجرا واقعی).
    """
    if not isinstance(cfg, dict):
        raise ValueError("cfg باید dict باشد")
    mode = cfg.get("mode", "spot")
    if mode not in ("spot", "margin"):
        raise ValueError(f"mode نامعتبر: {mode}")
    if mode == "margin":
        raise ValueError(
            "مارجین در v9.8.1 مجاز نیست (liquidation/collateral "
            "پیاده نشده — KNOWN_ISSUES §۲)")
    mop = cfg.get("max_open_positions", 2)
    if not isinstance(mop, int) or mop < 1 or mop > 10:
        raise ValueError(f"max_open_positions نامعتبر: {mop}")
    rp = cfg.get("risk_pct", 2.0)
    if not (0 < float(rp) <= 5.0):
        raise ValueError(f"risk_pct نامعتبر (۰ تا ۵): {rp}")
    assets = cfg.get("assets") or DEFAULTS["assets"]
    if not isinstance(assets, list) or not assets:
        raise ValueError("assets باید فهرست غیرخالی باشد")
    # نمادها باید شناخته‌شده باشند
    from apex_core_v4 import PARAMS as _KNOWN
    unknown = [a for a in assets if a not in _KNOWN]
    if unknown:
        raise ValueError(f"نماد ناشناخته: {unknown}")
    return True


def migrate(old):
    """مهاجرت تنظیمات نسخه‌های قدیمی → ساختار فعلی.

    خروجی: (cfg_جدید, گزارش_مهاجرت‌ها)
    """
    cfg = dict(DEFAULTS)
    migrations = []
    if not isinstance(old, dict):
        return cfg, ["ورودی غیر-dict → پیش‌فرض کامل"]

    # مقادیر کاربر که معتبرند حفظ می‌شوند (به‌جز موارد مهاجرت‌شده)
    for k in ("auto_trade", "dry_run", "mode", "risk_pct",
              "max_exposure_pct", "scan_interval_min", "market_pref",
              "leverage", "equity_override", "permissions",
              "budget_amount", "budget_currency", "budget_mode"):
        if k in old and old[k] is not None:
            cfg[k] = old[k]

    # مهاجرت ۱: max_open_positions=3 قدیمی → 2 (تصمیم پژوهش v9.8).
    # مقدار صریح کاربر فقط اگر ≥1 و معتبر باشد می‌ماند؛ اما نسخهٔ
    # قدیمی که هیچگاه 2 را ندیده، به 2 مهاجرت می‌کند.
    if "max_open_positions" in old:
        v = old["max_open_positions"]
        if v == 3 and "config_version" not in old:
            cfg["max_open_positions"] = 2
            migrations.append("max_open_positions: 3→2 (سیاست v9.8)")
        elif isinstance(v, int) and 1 <= v <= 10:
            cfg["max_open_positions"] = v

    # مهاجرت ۲: لیست قدیمی ۴ نماد (با XRP که OOS منفی داشت) →
    # فقط اگر کاربر لیست را دستی نکرده باشد (مساوی V1) به ۷نماد
    if "assets" in old and old["assets"] == _V1_ASSETS:
        cfg["assets"] = list(DEFAULTS["assets"])
        migrations.append(
            "assets: لیست v1 (۴نماد با XRP) → ۷نماد معتبر v9.8")
    elif "assets" in old and old["assets"]:
        cfg["assets"] = old["assets"]  # انتخاب صریح کاربر می‌ماند

    cfg["config_version"] = DEFAULT_CONFIG_VERSION
    validate(cfg)
    return cfg, migrations
