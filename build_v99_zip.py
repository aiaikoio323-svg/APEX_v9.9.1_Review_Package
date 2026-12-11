#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_v99_zip.py — بستهٔ نهایی APEX v9.9 (PHASE FINAL).

بیلد ZIP پاکیزه (سورس + خدمات + داده + تست‌ها + آرتیفکت‌ها)،
با مانيفست SHA256 همهٔ فایل‌ها + هش کل آرشیو — قابل‌ممیزی کامل.
"""
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DL = "/home/z/my-project/download"
STAGE = "/tmp/v99_final/APEX_v9_9"
ZIP = os.path.join(DL, "APEX_v9_9.zip")

shutil.rmtree("/tmp/v99_final", ignore_errors=True)
os.makedirs(STAGE, exist_ok=True)

# ── فایل‌های ریشه
for f in glob.glob(os.path.join(HERE, "*.py")):
    if "__pycache__" in f:
        continue
    shutil.copy2(f, STAGE)
for f in glob.glob(os.path.join(HERE, "*.md")):
    shutil.copy2(f, STAGE)
for f in glob.glob(os.path.join(HERE, "*.json")):
    shutil.copy2(f, STAGE)
for f in glob.glob(os.path.join(HERE, "*.jsonl")):
    shutil.copy2(f, STAGE)
for f in glob.glob(os.path.join(HERE, "*.txt")):
    shutil.copy2(f, STAGE)

# ── بسته‌های داخلی
for pkg in ("services", "persistence"):
    shutil.copytree(os.path.join(HERE, pkg),
                    os.path.join(STAGE, pkg),
                    ignore=shutil.ignore_patterns("__pycache__",
                                                 "*.pyc"))

# ── دادهٔ پژوهش (multi + context_v6)
for sub in ("multi", "context_v6"):
    sd = f"/home/z/my-project/data/{sub}"
    if os.path.isdir(sd):
        shutil.copytree(sd, os.path.join(STAGE, "data", sub),
                        ignore=shutil.ignore_patterns(".git*"))

# ── ساختار windows (قالب‌های تنظیم موجود)
for wd in glob.glob("/home/z/my-project/download/apex_v9_suite/*"):
    if os.path.isdir(wd):
        dst = os.path.join(STAGE, "suite", os.path.basename(wd))
        shutil.copytree(wd, dst,
                        ignore=shutil.ignore_patterns(
                            "__pycache__", "*.pyc"))

# ── مانيفست نهایی (همهٔ فایل‌های ZIP)
man = {"version": "APEX v9.9",
       "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
       "algo": "sha256", "files": {}}
for root, _, fs in os.walk(STAGE):
    for fn in fs:
        p = os.path.join(root, fn)
        rel = os.path.relpath(p, STAGE)
        h = hashlib.sha256(open(p, "rb").read()).hexdigest()
        man["files"][rel] = {"sha256": h, "bytes": os.path.getsize(p)}
man["file_count"] = len(man["files"])
open(os.path.join(STAGE, "MANIFEST.json"), "w",
     encoding="utf-8").write(
    json.dumps(man, ensure_ascii=False, indent=1))

# ── ZIP + هش کل
subprocess.run(["zip", "-qr", ZIP, "APEX_v9_9"],
               cwd="/tmp/v99_final", check=True)
zh = hashlib.sha256(open(ZIP, "rb").read()).hexdigest()
open(ZIP + ".sha256", "w").write(f"{zh}  APEX_v9_9.zip\n")

print(f"✓ فایل‌ها: {man['file_count']}")
print(f"✓ ZIP: {ZIP}")
print(f"✓ SHA256 کل: {zh}")
json.dump({"zip_sha256": zh, "files": man["file_count"],
           "generated": man["generated"]},
          open(os.path.join(DL, "V99_BUILD_INFO.json"), "w"),
          ensure_ascii=False, indent=1)
