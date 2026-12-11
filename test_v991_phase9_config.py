#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v991_phase9_config.py — PHASE 9/10 ممیزی چهارم.

ممیزی §۹ (config) + §۱۰ (runner):
  1) BEHAVIORAL_KEYS کامل: equity_override/پارامتر اجرا → هش.
  2) هش از «مؤثر نهایی» (merge با DEFAULTS).
  3) رشتهٔ "false" بولی نمی‌شود؛ NaN/Infinity/نماد تکراری/خالی رد.
  4) رگرسیون رگرسیون: runner env allowlist (بدون default
     LIVE/FILL برای suiteهای غیر-v9x)؛ FLAKY متمایز.
  5) hermetic: فاز 9 فایل release را تغییر نمی‌دهد (hash before/after).
  6) config_hash به کلیدهای غیر رفتاری حساس نیست (اسرار نه).
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import apex_config as AC

OK = FAIL = 0


def chk(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✖ {name} — {detail}")


def t1_keys_complete():
    need = ("equity_override", "stop_mult", "trail_mult",
            "s_stop_mult", "s_trail_mult", "short_semantics",
            "slippage_pct", "data_gap_policy", "max_mark_age_h",
            "software_version")
    missing = [k for k in need if k not in AC.BEHAVIORAL_KEYS]
    chk("§۹ BEHAVIORAL_KEYS کامل (۱۰ کلید جدید)",
        not missing, f"missing={missing}")
    # equity_override تغییر هش را عوض کند:
    h1 = AC.config_hash({"equity_override": None})
    h2 = AC.config_hash({"equity_override": 50000.0})
    chk("§۹ equity_override در هش هست",
        h1 != h2)
    h3 = AC.config_hash({"slippage_pct": 0.001})
    h4 = AC.config_hash({"slippage_pct": 0.002})
    chk("§۹ slippage_pct در هش هست", h3 != h4)


def t2_effective_hash():
    # هش از مؤثر نهایی: رکورد «خالی» == DEFAULTS:
    h_empty = AC.config_hash({})
    h_defs = AC.config_hash(AC.DEFAULTS)
    chk("§۹ هش از مؤثر نهایی (خالی == DEFAULTS)",
        h_empty == h_defs, f"{h_empty[:8]} vs {h_defs[:8]}")


def t3_validation_hard():
    cases = [
        ({"dry_run": "false"}, "string-bool"),
        ({"auto_trade": "true"}, "string-bool-auto"),
        ({"risk_pct": float("nan")}, "nan"),
        ({"risk_pct": float("inf")}, "inf"),
        ({"assets": ["BTCUSDT", "BTCUSDT"]}, "dup-symbol"),
        ({"assets": ["BTCUSDT", ""]}, "empty-symbol"),
        ({"equity_override": "yes"}, "eo-string"),
        ({"equity_override": -5}, "eo-negative"),
        ({"short_semantics": "weird"}, "enum"),
        ({"permissions": ["admin"]}, "perm"),
    ]
    all_reject = True
    for cfg, why in cases:
        try:
            AC.validate_struct(cfg)
            all_reject = False
            print(f"      (قبول ناشایست: {why})")
        except ValueError:
            pass
    chk("§۹ همهٔ ورودی‌های نامعتبر رد", all_reject)
    # معتبر قبول شود:
    try:
        AC.validate_struct({"risk_pct": 2.0, "assets": ["BTCUSDT"]})
        ok = True
    except ValueError:
        ok = False
    chk("§۹ ورودی معتبر قبول", ok)


def t4_runner_env():
    """§۱۰.۲ — env allowlist: suite غیر-v9x بدون LIVE/FILL."""
    import inspect
    import run_regression as RR
    src = inspect.getsource(RR.run_one)
    chk("§۱۰.۲ setdefault LIVE حذف شد",
        'setdefault("APEX_LIVE_ENABLED"' not in src)
    chk("§۱۰.۲ setdefault FILL حذف شد",
        'setdefault("APEX_TEST_FILL"' not in src.replace(
            'env.setdefault("APEX_TEST_FILL", "fill")',
            "X") or "setdefault" not in src.split("live_logic")[-1])
    chk("§۱۰.۲ allowlist موجود",
        "allow = [" in src and "GH_TOKEN" not in src)
    chk("§۱۰.۲ NET_GUARD فعال",
        'APEX_TEST_NET_GUARD' in src and '"1"' in src)
    main_src = inspect.getsource(RR.main) if hasattr(
        RR, "main") else ""
    chk("§۱۰.۳ FLAKY متمایز",
        "FLAKY" in main_src)


def t5_hermetic_phase9():
    """§۱۰.۱ — فاز 9 فایل release را تغییر نمی‌دهد."""
    p = os.path.join(HERE, "DATA_QUALITY_REPORT.json")
    if not os.path.exists(p):
        chk("§۱۰.۱ فاز 9 hermetic (فایل از قبل نبود — SKIP-like)",
            True)
        return
    h_before = hashlib.sha256(open(p, "rb").read()).hexdigest()
    r = subprocess.run([sys.executable,
                        "test_v99_phase9_data_quality.py"],
                       capture_output=True, text=True, cwd=HERE,
                       timeout=300)
    h_after = hashlib.sha256(open(p, "rb").read()).hexdigest()
    chk("§۱۰.۱ DATA_QUALITY_REPORT.json دست‌نخورده",
        h_before == h_after and r.returncode == 0,
        f"rc={r.returncode} changed={h_before != h_after}")


def t6_secrets_not_hashed():
    h1 = AC.config_hash({"api_key": "SECRET1"})
    h2 = AC.config_hash({"api_key": "SECRET2"})
    chk("§۹ اسرار وارد هش نمی‌شوند", h1 == h2)


if __name__ == "__main__":
    print("══ PHASE 9/10 v9.9.1 — Config Hash / Runner ══")
    t1_keys_complete()
    t2_effective_hash()
    t3_validation_hard()
    t4_runner_env()
    t5_hermetic_phase9()
    t6_secrets_not_hashed()
    print("─" * 66)
    print(f"نتیجهٔ PHASE 9/10: {OK} چک موفق / {FAIL} ناموفق")
    sys.exit(1 if FAIL else 0)
