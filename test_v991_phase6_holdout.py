#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v991_phase6_holdout.py — PHASE 6 ممیزی چهارم (P0-3/P0-7).

هر سه آزمایش مستقل ممیز + موارد §6.2/§6.3/§6.4/§6.6:
  1) SEALED pre-check: reserve() در بازهٔ 2025-01..2026-11 → رد
     (ممیزی: «قبول شد» بازتولید).
  2) خرابی لجر: خط JSON نامعتبر → verify_chain()=False (نه True).
  3) تغییر config میان رزرو و مصرف → رد (ممیزی: «قبول شد»).
  4) consume بدون رزرو → رد؛ با تطبیق کامل → موفق.
  5) مصرف تکراری همان بازه (حتی config دیگر) → رد.
  6) هم‌زمانی: دو پردازش reserve یکسان → فقط یکی موفق.
  7) تغییر رکورد تاریخی / حذف / seq به‌هم‌ریخته → شکست زنجیره.
  8) فرمت legacy تاریخ ('a..b') نرمال می‌شود.
  9) import بدون fcntl (شبیه‌سازی Windows) موفق (P0-7).
"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import apex_holdout_ledger as HL

OK = FAIL = 0


def chk(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✖ {name} — {detail}")


def _mk():
    d = tempfile.mkdtemp(prefix="v991_ho_")
    return HL.HoldoutLedger(os.path.join(d, "ledger.jsonl"))


def t1_sealed_precheck():
    L = _mk()
    r = L.reserve("ds1", "cfg1", ["2025-01-01", "2026-11-13"])
    chk("۶.۱ reserve در SEALED → رد (نه قبول)",
        r["ok"] is False and r["reason"] == "range_sealed", str(r))
    # بازهٔ جزئی هم‌پوشان:
    r2 = L.reserve("ds1", "cfg1", ["2026-01-01", "2026-06-01"])
    chk("۶.۱ بازهٔ هم‌پوشان SEALED → رد",
        r2["ok"] is False and r2["reason"] == "range_sealed", str(r2))
    # بازهٔ آزاد → موفق:
    r3 = L.reserve("ds2", "cfg1", ["2027-01-01", "2027-06-01"])
    chk("۶.۱ بازهٔ آزاد → reserve موفق",
        r3["ok"] is True, str(r3))


def t2_corrupt_json():
    L = _mk()
    L.reserve("ds", "cfg", ["2027-01-01", "2027-02-01"])
    # خط JSON نامعتبر append:
    with open(L.path, "a", encoding="utf-8") as f:
        f.write('{"type": "reserve", "broken json\n')
    ok, why = L.verify_chain()
    chk("۶.۴ خط JSON خراب → شکست (نه True)",
        ok is False, f"verify={ok} why={why}")
    # حذف خط خراب → زنجیره سالم:
    lines = open(L.path, encoding="utf-8").readlines()
    open(L.path, "w", encoding="utf-8").writelines(lines[:-1])
    ok2, _ = L.verify_chain()
    chk("۶.۴ بدون خط خراب → زنجیره سالم", ok2 is True)


def t3_config_mismatch():
    L = _mk()
    L.reserve("dsA", "cfgA", ["2027-01-01", "2027-02-01"])
    r = L.consume("dsA", "cfgB", ["2027-01-01", "2027-02-01"], {})
    chk("۶.۲ مصرف با Config B از رزرو Config A → رد",
        r["ok"] is False and
        r["reason"] in ("config_mismatch_vs_reservation",
                       "no_matching_reservation"), str(r))
    r2 = L.consume("dsA", "cfgA", ["2027-01-01", "2027-02-01"], {})
    chk("۶.۲ مصرف با Config A مطابق → موفق", r2["ok"] is True,
        str(r2))


def t4_no_reserve():
    L = _mk()
    r = L.consume("dsX", "cfgX", ["2027-01-01", "2027-02-01"], {})
    chk("۶.۲ مصرف بدون رزرو → رد",
        r["ok"] is False and r["reason"] == "no_matching_reservation",
        str(r))


def t5_reconsume_blocked():
    L = _mk()
    L.reserve("dsB", "cfgB", ["2027-01-01", "2027-02-01"])
    L.consume("dsB", "cfgB", ["2027-01-01", "2027-02-01"], {})
    # همان بازه با config دیگر — ممیز: «تغییر Config راهی برای
    # رزرو/مصرف مجدد باز می‌کند» → باید رد شود:
    r = L.consume("dsB", "cfgC", ["2027-01-01", "2027-02-01"], {})
    chk("۶.۲ مصرف مجدد همان بازه با config دیگر → رد",
        r["ok"] is False and r["reason"] == "already_consumed",
        str(r))
    r2 = L.reserve("dsB", "cfgD", ["2027-01-01", "2027-02-01"])
    chk("۶.۲ رزرو مجدد بازهٔ مصرف‌شده با config دیگر → رد",
        r2["ok"] is False, str(r2))


def t6_concurrent():
    """دو پردازش هم‌زمان reserve یکسان → فقط یکی موفق (§6.3)."""
    d = tempfile.mkdtemp(prefix="v991_hoc_")
    path = os.path.join(d, "ledger.jsonl")
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "import apex_holdout_ledger as HL\n"
        "L = HL.HoldoutLedger(%r)\n"
        "r = L.reserve('dsCC', 'cfgCC', ['2027-03-01',"
        " '2027-04-01'])\n"
        "print('OK' if r['ok'] else 'NO')\n" % (HERE, path))
    procs = [subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True) for _ in range(2)]
    outs = [p.communicate()[0].strip() for p in procs]
    n_ok = sum(1 for o in outs if o == "OK")
    chk("۶.۳ دو reserve هم‌زمان → فقط یکی موفق",
        n_ok == 1, f"outs={outs}")
    ok, _ = HL.HoldoutLedger(path).verify_chain()
    chk("۶.۳ زنجیره بعد از هم‌زمانی سالم", ok is True)


def t7_tamper():
    L = _mk()
    L.reserve("ds", "cfg", ["2027-01-01", "2027-02-01"])
    L.consume("ds", "cfg", ["2027-01-01", "2027-02-01"], {"r": 1})
    # تغییر رکورد تاریخی:
    lines = open(L.path, encoding="utf-8").readlines()
    rec = json.loads(lines[0])
    rec["meta"] = {"tampered": True}
    lines[0] = json.dumps(rec, sort_keys=True,
                          ensure_ascii=False,
                          separators=(",", ":")) + "\n"
    open(L.path, "w", encoding="utf-8").writelines(lines)
    ok, why = L.verify_chain()
    chk("۶.۴ تغییر رکورد تاریخی → شکست زنجیره",
        ok is False and "hash_break" in str(why), f"{ok}/{why}")
    # حذف رکورد (اولی):
    lines = open(L.path, encoding="utf-8").readlines()[1:]
    # بازسازی از صفر تمیزتر:
    L2 = _mk()
    L2.reserve("ds", "cfg", ["2027-01-01", "2027-02-01"])
    L2.consume("ds", "cfg", ["2027-01-01", "2027-02-01"], {"r": 1})
    ls = open(L2.path, encoding="utf-8").readlines()
    open(L2.path, "w", encoding="utf-8").writelines(ls[1:])  # حذف اول
    ok2, why2 = L2.verify_chain()
    chk("۶.۴ حذف رکورد → شکست (seq/hash)",
        ok2 is False, f"{ok2}/{why2}")
    # seq تکراری:
    L3 = _mk()
    L3.reserve("ds", "cfg", ["2027-01-01", "2027-02-01"])
    l3 = open(L3.path, encoding="utf-8").readlines()
    l3.append(l3[0])               # رکورد تکراری (seq دوباره)
    open(L3.path, "a", encoding="utf-8").write(l3[0])
    ok3, why3 = L3.verify_chain()
    chk("۶.۴ seq تکراری → شکست", ok3 is False, f"{ok3}/{why3}")


def t8_legacy_dates():
    L = _mk()
    # فرمت legacy رشته‌ای 'a..b':
    r = L.reserve("dsL", "cfgL", "2027-05-01..2027-06-01")
    chk("۶.۵ فرمت legacy 'a..b' نرمال → reserve موفق",
        r["ok"] is True, str(r))
    # مصرف همان بازه به‌صورت لیست → تطبیق نرمال‌شده:
    r2 = L.consume("dsL", "cfgL", ["2027-05-01", "2027-06-01"], {})
    chk("۶.۵ مصرف با فرمت جدید روی رزرو legacy → تطبیق",
        r2["ok"] is True, str(r2))


def t9_no_fcntl_import():
    """P0-7 — شبیه‌سازی Windows: import بدون fcntl."""
    code = (
        "import sys\n"
        "sys.modules['fcntl'] = None\n"
        "import builtins\n"
        "_real = builtins.__import__\n"
        "def _no(name, *a, **k):\n"
        "    if name == 'fcntl':\n"
        "        raise ImportError('no fcntl on windows')\n"
        "    return _real(name, *a, **k)\n"
        "builtins.__import__ = _no\n"
        f"sys.path.insert(0, {HERE!r})\n"
        "import apex_holdout_ledger as HL\n"
        "print('IMPORT_OK', HL.HAVE_FCNTL)\n"
        "L = HL.HoldoutLedger('/tmp/v991_win_test.jsonl')\n"
        "r = L.reserve('dsW', 'cfgW', ['2027-07-01',"
        " '2027-08-01'])\n"
        "print('RESERVE', r['ok'])\n")
    r = subprocess.run([sys.executable, "-c", code],
                       capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    chk("۶.۶ import/اجرا بدون fcntl (شبیه‌سازی Windows)",
        "IMPORT_OK False" in out and "RESERVE True" in out,
        f"rc={r.returncode} out={out[:80]} err={r.stderr[:80]}")
    for p in ("/tmp/v991_win_test.jsonl",):
        try:
            os.remove(p)
        except OSError:
            pass


def t10_dup_reserve_same_process():
    L = _mk()
    L.reserve("ds", "cfg", ["2027-09-01", "2027-10-01"])
    r = L.reserve("ds", "cfg", ["2027-09-01", "2027-10-01"])
    chk("۶.۳ duplicate_reserve (هم‌پردازش) → رد",
        r["ok"] is False and r["reason"] == "duplicate_reserve",
        str(r))


if __name__ == "__main__":
    print("══ PHASE 6 v9.9.1 — Holdout Security ══")
    t1_sealed_precheck()
    t2_corrupt_json()
    t3_config_mismatch()
    t4_no_reserve()
    t5_reconsume_blocked()
    t6_concurrent()
    t7_tamper()
    t8_legacy_dates()
    t9_no_fcntl_import()
    t10_dup_reserve_same_process()
    print("─" * 66)
    print(f"نتیجهٔ PHASE 6: {OK} چک موفق / {FAIL} ناموفق")
    sys.exit(1 if FAIL else 0)
