#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""به‌روزرسانی RELEASE_MANIFEST.json به v9.8 (بعد از رگرسیون نهایی)."""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# اعداد رگرسیون از test_report.json (خروجی run_regression.py)
rep = json.load(open(os.path.join(HERE, "test_report.json"),
                     encoding="utf-8"))
total_ok = rep["total_ok"]
total_fail = rep["total_fail"]
n_suites = len(rep["suites"])
runtime = round(sum(r["sec"] or 0 for r in rep["suites"]), 1)


def h16(path):
    p = os.path.join(HERE, path)
    if not os.path.exists(p):
        return None
    return hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]


man = {
    "manifest_version": 5,
    "version": "9.8",
    "name": "APEX v9.8 — Research-Driven Strategy Upgrade & Tehran Gate",
    "base": "9.7 + پژوهش دوعاملی WFA (90+108 ترکیب) + گواهی holdout ۲۲ماهه + P0-1.3 نهایی",
    "generated": "2026-12-04",
    "language": "fa",
    "python": "3.12.16",
    "dependencies": {
        "required": ["cryptography>=41", "numpy>=1.24"],
        "note": "هستهٔ اجرا با استاندارد کتابخانه‌ای؛ cryptography برای امضای Ed25519؛ numpy فقط پژوهش"
    },
    "tests": {
        "runner": "run_regression.py — بازتولید: python run_regression.py",
        "total_ok": total_ok,
        "total_fail": total_fail,
        "suites": n_suites,
        "runtime_sec": runtime,
        "all_pass": total_fail == 0,
        "new_v98_checks": 20,
        "new_suites_v98": ["test_v98_regression.py (20/0)"],
        "live_suite_separate": "test_v7_integration.py — شبکهٔ واقعی؛ خارج از رگرسیون آفلاین",
        "fault_injection": "test_v96_fault_injection.py + test_v951 (از رگرسیون)"
    },
    "research_v98": {
        "method": "WFA ۵پنجره‌ای + embargo + warmup؛ گرید ۹۰ (ورود/خروج) سپس ۱۰۸ (استاپ/تریل)؛ امتیاز IS = CAGR − جریمهٔ MDD؛ انتخاب نهایی = modal پنجره‌ها",
        "train_end": "2025-01-01",
        "holdout": "2025-01-01 → 2026-11-13 (مصرف یک‌باره)",
        "holdout_results": {
            "LIVE_v97_mo2": {"cagr_pct": -3.1, "mdd_pct": 22.5, "pf": 0.89},
            "LIVE_v97_mo3": {"cagr_pct": 2.1, "mdd_pct": 30.9, "pf": 0.97},
            "NEW_v98_mo2": {"cagr_pct": 14.1, "mdd_pct": 15.2, "pf": 1.13},
            "NEW_v98_mo3": {"cagr_pct": 20.1, "mdd_pct": 24.0, "pf": 1.13}
        },
        "deflated_sharpe": "NEW mo=2: 0.021 (N=208) — لبه هنوز آماری-قابل‌اتکا نیست (آستانهٔ متعارف 0.95)",
        "monte_carlo_22m": {"p50": 12299, "p5": 7297, "p95": 22786,
                            "prob_loss_pct": 26.4, "ror50_pct": 0.2,
                            "mdd_p50_pct": 24.5, "mdd_p95_pct": 41.4},
        "cost_stress": "کارمزد/اسلیپیج ×2 → سود ~صفر؛ ×3 → منفی",
        "rejected": "گیت FNG (شورت در FNG 25-60): فقط 20/35 پنجره در WFA انتخاب شد → غیرفعال",
        "evidence_files": ["research_v98_stage1.json", "research_v98_stage2.json",
                           "research_v98_stage3.json", "research_v98_final_cfg.json",
                           "research_v98_holdout.json", "research_v98_montecarlo.json"],
        "doc": "RESEARCH_v98.md"
    },
    "file_hashes_sha256_16": {
        p: h16(p) for p in [
            "auto_trader.py", "nobitex_client.py",
            "services/risk_engine.py", "services/execution_service.py",
            "backtest_engine.py", "backtest_metrics.py",
            "persistence/store.py", "data_hub.py",
            "apex_core_v4.py", "execution_sm.py",
            "portfolio_engine.py", "test_v98_regression.py"]
    },
    "capabilities": {
        "tehran_gate_closed_day": "VERIFIED",
        "tehran_gate_in_window": "VERIFIED — v9.8: scan_once هر دو مؤلفه (test_v98 F1/F2 + audit2 31/0)",
        "portfolio_backtest": "VERIFIED — portfolio_engine (تک‌نمادی سازگار با موتور مستقل؛ سقف پوزیشن بدون هم‌پوشانی)",
        "context_entry_gate": "VERIFIED-AS-OPTIONAL — پیش‌فرض خاموش؛ fail-closed (test_v98 C1-C3)",
        "params_v98": "VERIFIED — PARAMS == research_v98_final_cfg.json (test_v98 A1×7)",
        "order_execution_engine_esm": "VERIFIED",
        "recovery_fail_closed": "VERIFIED",
        "engine_lease_singleton": "VERIFIED",
        "price_freshness_real_stamp": "VERIFIED",
        "order_idempotency": "VERIFIED",
        "scan_manage_isolation": "VERIFIED",
        "risk_engine_all_paths": "VERIFIED",
        "backtest_full_fees": "VERIFIED",
        "backtest_equity_consistency": "VERIFIED",
        "backtest_annualization": "VERIFIED",
        "golden_trade_test": "VERIFIED",
        "redaction_secrets": "VERIFIED",
        "paper_trading": "VERIFIED",
        "bale_bot": "PARTIALLY_VERIFIED",
        "telegram_notify": "UNVERIFIED",
        "margin_liquidation_calc": "NOT_IMPLEMENTED",
        "margin_equity_monitoring": "NOT_IMPLEMENTED",
        "collateral_computation": "NOT_IMPLEMENTED",
        "live_trading_e2e": "UNVERIFIED — همه Offline/Mock/Paper",
        "auto_live": "NOT_ENABLED — قفل عمدی APEX_LIVE_ENABLED"
    },
    "known_limitations": [
        "لبهٔ آماری: DSR=0.021 با ۲۰۸ آزمون — قابل‌اتکا تلقی نمی‌شود؛ holdout مصرف شد؛ معیار بعدی paper زنده",
        "حساسیت هزینه: ×2 کارمزد/اسلیپیج → سود صفر؛ فقط limit-order و کارمزد ≤0.1%",
        "مونت‌کارلو ۲۲ماهه: 26.4% مسیرها زیان‌ده؛ MDD بدترین ۵٪ = 41%",
        "Liquidation/Margin Equity/Collateral پیاده نشده — مارجین live توصیه نمی‌شود",
        "تلگرام UNVERIFIED؛ بله PARTIALLY_VERIFIED",
        "suite زندهٔ v7 به شبکه وابسته — جدا از رگرسیون قطعی",
        "گیت شورت TRX با حسابداری صحیح بسته (pf=0.995<1.0)"
    ],
    "auto_live_lock": {
        "enabled": False,
        "mechanism": "APEX_LIVE_ENABLED != 1 → dry_run اجباری در TradeEngine سازنده (دورزدن GUI غیرممکن)",
        "recommended_path": "Paper ≥۲ماه با پیکربندی v9.8 (۷ نماد، max_open=2) → لایو با ۵-۱۰٪ سرمایه"
    }
}

out = os.path.join(HERE, "RELEASE_MANIFEST.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(man, f, ensure_ascii=False, indent=1)
print(f"✓ RELEASE_MANIFEST.json v9.8 — رگرسیون: {total_ok}/{total_fail} در {n_suites} suite ({runtime}s)")
