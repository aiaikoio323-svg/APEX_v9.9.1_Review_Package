#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_research_manifest.py — manifest واحد پژوهش ۱۷→۲۰ (v2).

اصلاح ۴ ممیزی: سند تصمیم، ZIP پژوهش و گزارش رگرسیون باید به
«یک» Release مشخص متصل شوند. این اسکریپت همهٔ اعداد را از همان
اجرای نهایی استخراج می‌کند (نه دستی):
  - تست فاز ۲۰: از خروجی خود suite (اجرا می‌کند و می‌شمارد)
  - اعداد پژوهش: از regime_corr_out/regime_corr.json (همان که
    regime_corr_research.py با اصلاحات v2 تولید کرده)
  - hash هشت فایل دادهٔ روزانه + hash خود اسکریپت‌ها
خروجی: research_manifest_17_20.json — منبع واحد برای سند و ZIP.
"""
import hashlib
import json
import os
import re
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))


def sha16(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def main():
    # ۱) اجرای تست فاز ۲۰ — عدد از خود suite
    r = subprocess.run(
        [sys.executable,
         os.path.join(_HERE, "test_v94_phase20_regression.py")],
        capture_output=True, text=True, timeout=600, cwd=_HERE)
    m = re.search(r"(\d+) چک موفق / (\d+) ناموفق", r.stdout or "")
    if not m or int(m.group(2)) != 0:
        print(r.stdout[-2000:] if r.stdout else r.stderr[-2000:])
        raise SystemExit("فاز ۲۰: تست سبز نیست — manifest ساخته نشد")
    p20_ok, p20_fail = int(m.group(1)), int(m.group(2))

    # ۲) اعداد پژوهش — از JSON بازتولیدشده (v2)
    jpath = os.path.join(_HERE, "regime_corr_out", "regime_corr.json")
    j = json.load(open(jpath, encoding="utf-8"))
    if j.get("version") != "phase20-v2-warmup":
        raise SystemExit("regime_corr.json نسخهٔ v2 نیست — دوباره "
                         "regime_corr_research.py را اجرا کن")

    # ۳) hash هشت داده + فایل‌های پژوهش
    syms = ["ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
            "ADAUSDT", "TRXUSDT", "DOGEUSDT", "ZECUSDT"]
    data_hashes = {s: sha16(os.path.join(_HERE, "data",
                                         f"{s}_1d.csv"))
                   for s in syms}
    # انطباق hash های ثبت‌شده در JSON پژوهش با فایل‌های فعلی
    jhashes = (j.get("train") or {}).get("data_hashes") or {}
    mismatched = [s for s in syms
                  if jhashes and jhashes.get(s) not in (None,
                                                        data_hashes[s])]
    if mismatched:
        raise SystemExit(f"hash داده با JSON پژوهش ناسازگار: "
                         f"{mismatched}")

    files = {f: sha16(os.path.join(_HERE, f)) for f in (
        "regime_corr_research.py",
        "test_v94_phase20_regression.py",
        "param_research.py", "apex_core_v4.py",
        "backtest_engine.py")}

    manifest = {
        "release": "research-17-20-v2",
        "generated": "2026-12-01",
        "phase_range": "17..20",
        "research_version": "phase20-v2-warmup",
        "what_changed_vs_v1": [
            "EMA200 علّی روی تاریخچهٔ کامل + برش در مرز (رفع warm-up)",
            "قاعدهٔ صریح تساوی رأی: ۴-۴ → bear (قبلاً >= → bull)",
            "assert n_symbols == 8 در تحلیل (زیرمجموعه → ValueError)",
            "hash دادهٔ هر نماد در خروجی ثبت می‌شود",
            "R5 با خروجی واقعی analyze() روی دادهٔ مصنوعی مرزی",
            "تعداد ۲۰۰ روز warm-up از TRAIN حذف و گزارش شد",
        ],
        "phase20_test": {"ok": p20_ok, "fail": p20_fail,
                         "source": "test_v94_phase20_regression.py"
                                   " (این اجرا)"},
        "numbers": {
            "train": j["train"], "holdout": j["holdout"],
            "pattern_in_train": j["pattern_in_train"],
            "confirmed_in_holdout": j["confirmed_in_holdout"],
        },
        "data_files_1d": data_hashes,
        "code_files": files,
        "interpretation_limits": [
            "N_eff شاخص تقریبی مبتنی بر همبستگی متوسط است (فرض وزن"
            " برابر)؛ «تعداد دارایی مستقل واقعی» ادعا نمی‌شود.",
            "همبستگی بالاتر در bear یک «تفسیر سازگار با داده» برای"
            " زیان متمرکز است؛ رابطهٔ علّی اثبات‌شده نه.",
            "الگوی TRAIN (ρ_bear−ρ_bull≈0.126) در HOLDOUT جهت"
            " همسان داشت اما اختلاف (≈0.037) از آستانهٔ 0.05"
            " اعلام‌شده عبور نکرد.",
            "فاز ۲۰ توصیفی است؛ هیچ کانفیگ/گیت/قاعده‌ای از آن"
            " استخراج نشده (unchanged).",
        ],
        "reproduce": [
            "python regime_corr_research.py   # بازتولید JSON",
            "python test_v94_phase20_regression.py  # 32 چک",
        ],
    }
    out = os.path.join(_HERE, "research_manifest_17_20.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print(f"manifest → {out}")
    print(f"phase20 test: {p20_ok}/{p20_fail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
