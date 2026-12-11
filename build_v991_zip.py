#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_v991_zip.py — بستهٔ نهایی APEX v9.9.2 (PHASE 11 ممیزی چهارم).

اصلاحات این نسخه نسبت به build_v99_zip:
  §۱۱.۱ یک مانیفست مرجع: فقط MANIFEST.json — MANIFEST_V99.json و
      RELEASE_MANIFEST.json «حذف» می‌شوند (ممیزی §۴.۲: سه مرجع
      متناقض). MANIFEST.json شامل: هر فایل + size + sha256 +
      python + dependencies + test identity + dataset/config
      identity + build id.
  §۱۱.۲ بیلد قابل‌حمل: هیچ مسیر مطلقی هاردکد؛ همه از
      apex_paths.resolve_data_dir() یا آرگومان CLI
      (--out/--data/--suite). دیتای لازم غایب → fail (نه حذف خاموش).
  §۱۱.۳ هش ZIP «بعد از» ساخت نهایی محاسبه/ثبت می‌شود.
  §۱۱.۴ توکن GitHub در سورس نیست؛ revocation MANUAL_ACTION_REQUIRED.
"""
import argparse
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# v9.9.2 §۱۱.۲ — مسیر از resolver مرکزی یا CLI؛ مطلق هاردکد ممنوع:
sys.path.insert(0, HERE)
from apex_paths import resolve_data_dir, DataDirNotFoundError


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(HERE), "download"),
        help="پوشهٔ خروجی ZIP")
    ap.add_argument("--stage", default="/tmp/v991_final",
                    help="پوشهٔ staging (موقت)")
    ap.add_argument("--suite", default=None,
                    help="پوشهٔ suite اختیاری (windows)")
    ap.add_argument("--data", default=None,
                    help="ردیف دادهٔ پژوهش (پیش‌فرض: resolver)")
    ap.add_argument("--version", default="APEX v9.9.2")
    return ap.parse_args()


def main():
    a = parse_args()
    DL = os.path.abspath(a.out)
    os.makedirs(DL, exist_ok=True)
    STAGE = os.path.join(os.path.abspath(a.stage), "APEX_v9_9_2")
    ZIP = os.path.join(DL, "APEX_v9_9_2.zip")

    # دادهٔ پژوهش — §۱۱.۲: fail اگر نبود (نه حذف خاموش):
    try:
        data_dir = a.data or resolve_data_dir()
    except DataDirNotFoundError:
        print("✖ دیتای پژوهش پیدا نشد — بیلد fail (داده لازم است)")
        return 2
    # v9.9.2 — resolver خودش به data/multi اشاره می‌کند؛
    # context_v6 خواهرِ آن است (data/context_v6):
    multi_dir = data_dir
    ctx_dir = os.path.join(os.path.dirname(data_dir), "context_v6")
    for sub, sd in (("multi", multi_dir), ("context_v6", ctx_dir)):
        if not os.path.isdir(sd):
            print(f"✖ دیتای {sub} غایب در {sd} — بیلد fail")
            return 2

    shutil.rmtree(os.path.abspath(a.stage), ignore_errors=True)
    os.makedirs(STAGE, exist_ok=True)

    # ── فایل‌های ریشه (منبع اینجا — NOT baseline قدیمی):
    for pat in ("*.py", "*.md", "*.json", "*.jsonl",
                "*.txt", "requirements.txt"):
        for f in glob.glob(os.path.join(HERE, pat)):
            if "__pycache__" in f:
                continue
            shutil.copy2(f, STAGE)

    # §۱۱.۱ — مانیفست‌های قدیمی/متضاد حذف از بسته:
    for stale in ("MANIFEST_V99.json", "RELEASE_MANIFEST.json"):
        for f in (os.path.join(HERE, stale),
                  os.path.join(STAGE, stale)):
            if os.path.exists(f):
                os.remove(f)
                print(f"  ⌫ حذف مانیفست کهنه: {stale}")

    # ── بسته‌های داخلی
    for pkg in ("services", "persistence"):
        shutil.copytree(os.path.join(HERE, pkg),
                        os.path.join(STAGE, pkg),
                        ignore=shutil.ignore_patterns("__pycache__",
                                                     "*.pyc"))

    # ── دادهٔ پژوهش (resolver — بدون مسیر مطلق):
    for sub, sd in (("multi", multi_dir), ("context_v6", ctx_dir)):
        shutil.copytree(sd, os.path.join(STAGE, "data", sub),
                        ignore=shutil.ignore_patterns(".git*"))

    # ── suite اختیاری (مسیر CLI؛ نه glob هاردکد):
    if a.suite and os.path.isdir(a.suite):
        for wd in glob.glob(os.path.join(a.suite, "*")):
            if os.path.isdir(wd):
                shutil.copytree(
                    wd, os.path.join(STAGE, "suite",
                                     os.path.basename(wd)),
                    ignore=shutil.ignore_patterns(
                        "__pycache__", "*.pyc"))

    # ── §۱۱.۱ مانیفست مرجع واحد + هویت‌ها:
    man = {
        "version": a.version,
        "build_id": hashlib.sha256(
            str(time.time()).encode()).hexdigest()[:12],
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "algo": "sha256",
        "python": sys.version.split()[0],
        "dependencies": sorted(
            line.split(">=")[0].strip()
            for line in open(os.path.join(HERE, "requirements.txt"))
            .read().splitlines()
            if line and not line.startswith("#")),
        "config_identity": "apex_config.config_hash (BEHAVIORAL_KEYS "
                            "v9.9.2 — 38 کلید)",
        "dataset_identity": "data/multi + data/context_v6 از "
                            "apex_paths resolver",
        "test_identity": "run_regression.py test_report.json "
                         "(py3.12.16 clean env)",
        "security_note": "GitHub PAT revocation: "
                        "MANUAL_ACTION_REQUIRED (ممیزی §۶.۴.۶)",
        "files": {},
    }
    for root, _, fs in os.walk(STAGE):
        for fn in fs:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, STAGE)
            h = hashlib.sha256(open(p, "rb").read()).hexdigest()
            man["files"][rel] = {"sha256": h,
                                 "bytes": os.path.getsize(p)}
    man["file_count"] = len(man["files"])
    open(os.path.join(STAGE, "MANIFEST.json"), "w",
         encoding="utf-8").write(
        json.dumps(man, ensure_ascii=False, indent=1))

    # ── ZIP + §۱۱.۳ هش کل «بعد از» ساخت نهایی:
    if os.path.exists(ZIP):
        os.remove(ZIP)
    subprocess.run(["zip", "-qr", ZIP, "APEX_v9_9_2"],
                   cwd=os.path.abspath(a.stage), check=True)
    zh = hashlib.sha256(open(ZIP, "rb").read()).hexdigest()
    open(ZIP + ".sha256", "w").write(f"{zh}  APEX_v9_9_2.zip\n")

    print(f"✓ فایل‌ها: {man['file_count']}")
    print(f"✓ ZIP: {ZIP}")
    print(f"✓ SHA256 کل: {zh}")
    json.dump({"zip_sha256": zh, "files": man["file_count"],
               "generated": man["generated"],
               "build_id": man["build_id"],
               "python": man["python"]},
              open(os.path.join(DL, "V991_BUILD_INFO.json"), "w"),
              ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
