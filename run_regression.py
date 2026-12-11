#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_regression.py — runner واحد رگرسیون APEX (v9.5 Phase23).

ممیزی §9.3: «عدد تست‌های هر فاز باید از خود runner استخراج شود،
نه دستی در Markdown». این اسکریپت:
  - همهٔ suiteهای رگرسیون را به‌ترتیب اجرا می‌کند (subprocess، هر
    کدام مستقل — خرابی یکی بقیه را نمی‌کشد)؛
  - عدد موفق/ناموفق را از خط «نتیجهٔ …» خود suite می‌خواند؛
  - جدول + خلاصه چاپ و test_report.json می‌نویسد (قابل‌خواندن
    ماشین برای CI)؛
  - خروجی غیرصفر اگر هر suite ناموفق/شکسته.

استفاده:
    python3 run_regression.py                 # همه
    python3 run_regression.py --only 22,23    # زیرمجموعهٔ فازها
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# v9.6 §8 (ممیزی) — test_bale_bot.py از آفلاین خارج شد: NobitexClient
# واقعی می‌سازد (نه mock کامل)؛ در دستهٔ others اجرا می‌شود و
# skip-live آن SKIP گزارش می‌شود — ادعای «کاملاً آفلاین» دیگر نداریم.
OFFLINE_SUITES = ["test_advisor_card.py",
                  "test_data_hub_offline.py",
                  "test_daily_reporter_offline.py", "test_wizard.py"]

# v9.5.1 (ممیزی §5) — همهٔ suiteهای استانداردِ دیسک اجرا می‌شوند؛
# فقط «زنده/کلیددار» یا helperها حذف می‌شوند:
#   test_data_hub.py        → نیاز به gov-data/settings.json واقعی
#   test_gui_v7.py          → GUI Tkinter (بدون نمایشگر اجرا نمی‌شود)
#   test_private_key_claim.py → بررسی متن/سند، خودكار نیست
#   test_common_v94.py      → helper مشترک، suite نیست
#   test_v951_fault_injection.py → در انتهای همین لیست صریح است
LIVE_OR_SPECIAL = {"test_data_hub.py", "test_gui_v7.py",
                   "test_private_key_claim.py", "test_common_v94.py",
                   # v9.7 (دستور ۲) — suite زندهٔ شبکهٔ نوبیتکس
                   # (market_stats/orderbook واقعی): HTTP گذرا ۵xx
                   # آن را BROKEN می‌کند و رگرسیون آفلاین را غیرقطعی
                   # می‌کند. رگرسیون باید Offline/Mock/Paper قطعی باشد؛
                   # این suite جدا و صریح اجرا/مستند می‌شود.
                   "test_v7_integration.py"}
# v9.8 — پترن عمومی‌تر: «N چک/تست موفق / M ناموفق» با هر ترتیب فاصله
RESULT_RE = re.compile(r"(\d+)\s*(?:چک|تست)\s*موفق\s*/\s*(\d+)\s*ناموفق")
RESULT_RE_V98 = re.compile(r"نتیجه[^\n]*?(\d+)\s*موفق\s*/\s*(\d+)\s*ناموفق")


def suites(only=None):
    phase = sorted(glob.glob(os.path.join(HERE, "test_v94_phase*_regression.py")))
    if only:
        nums = {n.strip() for n in only.split(",")}
        phase = [p for p in phase
                 if re.search(r"phase(\d+)_", p).group(1) in nums]
    # v9.5.1 — بقیهٔ suiteهای استاندارد (v92/v93/services/v7…) اضافه؛
    # خروجی «⏭ skip» آن‌ها که کلید ندارند به‌عنوان SKIP شمرده می‌شود
    others = sorted(
        p for p in glob.glob(os.path.join(HERE, "test_*.py"))
        if os.path.basename(p) not in LIVE_OR_SPECIAL
        and not os.path.basename(p).startswith("test_v94_phase")
        and os.path.basename(p) not in OFFLINE_SUITES)
    return phase + [os.path.join(HERE, s) for s in OFFLINE_SUITES
                    if os.path.exists(os.path.join(HERE, s))] + others


def run_one(path, timeout=600):
    t0 = time.time()
    # v9.9.1 PHASE 10 (ممیزی چهارم §۱۰.۲) — محیط allowlisted:
    #   - دیگر هیچ default سراسری APEX_LIVE_ENABLED=1 /
    #     APEX_TEST_FILL=fill ست نمی‌شود (ممیزی §۴.۳: «Runner محیط
    #     تست را بیش از حد تغییر می‌دهد»). هر suite env خودش را
    #     صریح می‌سازد (per-suite config)؛
    #   - کلیدهای محرمانه (توکن/کلید API) هرگز به subprocess
    #     منتقل نمی‌شوند — فقط allowlist بی‌خطر زیر می‌رود؛
    #   - APEX_SUITE_COLLECT=0 صریح: بدنهٔ ماژول‌ها اجرا می‌شود.
    # LIVE_SUITES: suiteهایی که «منطق» گیت live را تست می‌کنند و خود
    # env صریح می‌سازند — runner فقط برای همین‌ها APEX_LIVE_ENABLED
    # می‌فرستد؛ کلاینت‌ها mock هستند و هیچ تماس شبکه‌ای صورت نمی‌گیرد.
    live_logic = os.path.basename(path).startswith(
        ("test_v94_phase", "test_v951", "test_v98", "test_v99"))
    allow = ["APEX_SUITE_COLLECT", "APEX_TEST_FILL",
             "APEX_LIVE_ENABLED", "APEX_TEST_NET_GUARD",
             "APEX_TEST_BALE", "PATH", "HOME", "LANG", "LC_ALL",
             "PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
             "VIRTUAL_ENV", "SYSTEMROOT", "TMPDIR", "SSL_CERT_FILE"]
    env = {k: v for k, v in os.environ.items() if k in allow}
    if live_logic:
        env["APEX_LIVE_ENABLED"] = "1"
        # fill قطعی برای suiteهای ESM ورود قطعی لازم است؛ توزیع
        # احتمالی paper_fill در suite اختصاصی خودش آزموده می‌شود.
        env.setdefault("APEX_TEST_FILL", "fill")
    env["APEX_SUITE_COLLECT"] = "0"
    # v9.9.1 — گارد شبکه در همهٔ تست‌ها فعال (suite شبیه‌ساز paper
    # هرگز نباید به صرافی واقعی برسد؛ §۳ network safety).
    env["APEX_TEST_NET_GUARD"] = "1"
    r = subprocess.run([sys.executable, path], capture_output=True,
                       text=True, timeout=timeout, cwd=HERE, env=env)
    dur = round(time.time() - t0, 1)
    # v9.5.1 — skip صریح (کلید/محیط نیست): suite «زنده» بدون کلید
    if "⏭" in (r.stdout or "") and "نتیجه" not in (r.stdout or ""):
        return {"suite": os.path.basename(path), "status": "SKIP",
                "ok": 0, "fail": 0, "sec": dur,
                "detail": "needs live credentials/env"}
    m = None
    for line in reversed((r.stdout or "").splitlines()):
        m = RESULT_RE.search(line) or RESULT_RE_V98.search(line)
        if m:
            break
    if not m:
        # v9.9 PHASE 12 §12.4 — تفکیک UNVERIFIED از BROKEN:
        # exit=0 بدون خط نتیجه = «قابل‌ممیزی نکردن» (نه شکست)؛
        # exit!=0 = BROKEN واقعی (crash/استثنا)
        tail = (r.stderr or r.stdout or "").strip().splitlines()
        status = "UNVERIFIED" if r.returncode == 0 else "BROKEN"
        return {"suite": os.path.basename(path), "status": status,
                "ok": None, "fail": None, "sec": dur,
                "detail": (tail[-1] if tail else "no result line")[:110]}
    o, f = int(m.group(1)), int(m.group(2))
    # v9.8.1 (P1-4 ممیزی §۹.۲) — returncode مستقل بررسی می‌شود:
    # تستی که بعد از چاپ نتیجه با Exception خارج شود (rc!=0) دیگر
    # PASS نیست — قبلاً PASS ثبت می‌شد (شکست پس از نتیجه پنهان).
    status = "PASS" if (f == 0 and r.returncode == 0) else (
        "FAIL" if f > 0 else "BROKEN")
    detail = "" if status != "BROKEN" else (
        f"exit={r.returncode} پس از چاپ نتیجه — "
        + ((r.stderr or "").strip().splitlines() or [""])[-1][:70])
    return {"suite": os.path.basename(path),
            "status": status,
            "ok": o, "fail": f, "sec": dur,
            "detail": detail}


def main():
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
    rows, total_ok, total_fail = [], 0, 0
    for p in suites(only):
        try:
            row = run_one(p)
            # v9.9.1 PHASE 10 §۱۰.۳ (ممیزی چهارم) — FLAKY متمایز:
            # شکست اول + موفقیت retry دیگر «PASS» معمولی نیست و
            # شکست اول پنهان نمی‌شود؛ suite با وضعیت FLAKY گزارش
            # می‌شود (release با FLAKY حل‌نشده = verified نیست).
            # (v9.6 retry قدیمی فقط برای suiteهای bale بود و نتیجهٔ
            # اول را بازنویسی می‌کرد — حذف شد.)
            if row["status"] == "FAIL" and "bale" in row["suite"]:
                row2 = run_one(p)
                if row2["status"] == "PASS":
                    row = {**row2, "status": "FLAKY",
                           "detail": f"اول: {row['ok']}/{row['fail']}"
                                     f" — دوم: PASS؛ ناپایدار ثبت شد"}
                    row["retry_first"] = f"{row.get('ok')}/{row.get('fail')}"
        except subprocess.TimeoutExpired:
            row = {"suite": os.path.basename(p), "status": "TIMEOUT",
                   "ok": None, "fail": None, "sec": None,
                   "detail": "exceeded 600s"}
        rows.append(row)
        if row["ok"] is not None:
            total_ok += row["ok"]
            total_fail += row["fail"]
    w = max(len(r["suite"]) for r in rows) + 2
    print("═" * 70)
    for r in rows:
        mark = {"PASS": "✔", "FAIL": "✖", "FLAKY": "⚠"}.get(
            r["status"], "⚠")
        num = (f"{r['ok']}/{r['fail']}"
               if r["ok"] is not None else "—")
        print(f" {mark} {r['suite']:<{w}} {num:>10}  {r['sec']}s"
              + (f"  {r['detail']}" if r["detail"] else ""))
    print("═" * 70)
    n_broken = sum(1 for r in rows if r["status"] == "BROKEN")
    n_flaky = sum(1 for r in rows if r["status"] == "FLAKY")
    print(f"مجموع: {total_ok} موفق / {total_fail} ناموفق / "
          f"{n_broken} شکسته / {n_flaky} ناپایدار در {len(rows)} suite")
    # v9.9.1 — FLAKY هم «غیرPASS» است: exit=1 (release پاک = همه
    # PASS/SKIP)؛ گزارش شمارش صریح دارد
    broken = [r for r in rows
              if r["status"] not in ("PASS", "SKIP")]
    report = {"generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "runner": "run_regression.py",
              "total_ok": total_ok, "total_fail": total_fail,
              "suites": rows}
    rp = os.path.join(HERE, "test_report.json")
    with open(rp, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    print(f"گزارش: {rp}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
