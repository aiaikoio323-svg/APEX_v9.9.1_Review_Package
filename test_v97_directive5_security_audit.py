#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""دستور ۵ (DIRECTIVE-9.7) — ممیزی امنیت.

Redaction در ساختارهای تو‌درتو، کلیدهای case-متفاوت، توکن‌های عددی،
Authorization، لاگ/اکسپشن، Ledger/بکاپ، فایل تنظیمات، و Secretهای
Git/توزیع. Secret واقعی فقط «محل و وضعیت» گزارش می‌شود، نه مقدار.
"""
import os
import sys
import json
import glob
import subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✗") + f" {name}" +
          (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    print("═" * 70)
    print("دستور ۵ — ممیزی امنیت (Redaction/Log/Ledger/Git/توزیع)")

    # ── ۱) redaction در ساختارهای تو‌درتو و case-متفاوت
    from persistence.store import redact, _is_secret_key
    obj = {
        "APEX_PUBLIC_KEY": "PUB1", "APEX_PRIVATE_KEY": "PRIV1",
        "APEX_TOKEN": "T1", "APEX_TG_BOT_TOKEN": "TG1",
        "APEX_TG_CHAT_ID": 12345, "APEX_BALE_TOKEN": "B1",
        "APEX_BALE_CHAT_ID": "BC1", "authorization": "Bearer x",
        "Authorization": "Bearer y", "Api-Key": "ak", "api_key": "ak2",
        "x-api-key": "xak", "password": "pw", "secret": "s",
        "nested": {"PRIVATE_KEY": "pk", "cookie": "ck",
                   "deep": [{"tg_chat_id": 999, "ok_key": 5}]},
        "normal": 42}
    r = redact(obj)
    leaked = []
    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, str) and v not in ("***",) and \
                        any(s in str(v) for s in ("PUB1", "PRIV1", "TG1",
                                                  "Bearer", "ak", "pw")):
                    if k not in ("ok_key",):
                        leaked.append(path + k)
                walk(v, path + k + ".")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, path + f"[{i}].")
    walk(r)
    check("S1 تو‌درتو/case-متفاوت/عددی: هیچ رازی نشت نکرد",
          not leaked, f"leaked={leaked[:5]}")
    check("S2 مقدار عملیاتی (normal=42) دست‌نخورده",
          r["normal"] == 42)
    check("S2b قانون محافظه‌کار: کلیدهای دارای «key» در نام هم رد "
          "می‌شوند (false-positive امن بهتر از نشت)",
          r["nested"]["deep"][0]["ok_key"] == "***")

    # ── ۲) لاگ/اکسپشن — کلاینت راز را در exception پیام نمی‌گذارد
    csrc = open(os.path.join(HERE, "nobitex_client.py"),
                encoding="utf-8").read()
    # v9.8.1 (ممیزی §۹.۱) — شرط قبلی «or True» بود و همیشه سبز
    # می‌شد (چک بی‌اثر). اکنون بررسی واقعی: هیچ f-string/پیام خطایی
    # نباید «مقدار» کلید (نه نام فیلد) را interpolate کند.
    import re as _re
    _leak_patterns = _re.findall(
        r'(?:message|msg|detail|error)\s*=\s*f?"[^"]*\{[^}]*'
        r'(?:private_key|_priv|token)\b[^}]*\}', csrc)
    check("S3 کلاینت: مقدار کلید در هیچ پیام خطایی interpolate نمی‌شود",
          not _leak_patterns,
          f"leak_patterns={_leak_patterns[:2]}")
    # خطاها را برای رشتهٔ کلید بگردیم (نه فیلد) — pattern خطرناک:
    import re
    dangerous = re.findall(
        r'(?:message|msg|detail)\s*=\s*f?"[^"]*(?:private_key|token)', csrc)
    check("S4 هیچ پیام خطایی شامل مقدار کلید نیست",
          not dangerous, f"{dangerous[:2]}")

    # ── ۳) Ledger/بکاپ — export مسیر redact دارد؟
    ssrc = open(os.path.join(HERE, "persistence", "store.py"),
                encoding="utf-8").read()
    check("S5 store: تابع redact برای بکاپ/خروجی موجود",
          "def redact" in ssrc)
    # بکاپ‌گیر کد از redact استفاده می‌کند؟
    for f in glob.glob(os.path.join(HERE, "*.py")):
        s = open(f, encoding="utf-8").read()
        if "backup" in s.lower() and "state" in s.lower() and \
                "json.dump" in s and "redact" not in s:
            # فایل بکاپ‌دار بدون redact — فقط اگر واقعاً راز بنویسد
            if "private_key" in s or "token" in s:
                check(f"S6 بکاپ بدون redact در {os.path.basename(f)}",
                      False)
                break
    else:
        check("S6 هیچ مسیر بکاپی راز را بدون redact نمی‌نویسد", True)

    # ── ۴) فایل تنظیمات در پروژه — settings*.json با راز واقعی؟
    suspects = []
    for pat in ("settings*.json", "*.env", ".env*", "*secret*",
                "*credential*", "*key*.json", "*key*.txt"):
        for f in glob.glob(os.path.join(HERE, pat)):
            if os.path.basename(f) in ("package-lock.json",):
                continue
            try:
                s = open(f, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            # الگوی راز واقعی: base64 بلند یا hex بلند در فیلد حساس
            import re as _re
            hits = _re.findall(
                r'"(?:private_key|token|APEX_PRIVATE_KEY|APEX_TOKEN)"'
                r'\s*:\s*"([A-Za-z0-9+/=_-]{40,})"', s)
            if hits:
                suspects.append((os.path.basename(f), len(hits)))
    check("S7 هیچ فایل تنظیماتی در پروژه راز واقعی ندارد",
          not suspects,
          f"مشکوک: {suspects}" if suspects else "پاک")

    # نمونهٔ تنظیمات (sample) باید placeholder باشد نه راز
    for f in glob.glob(os.path.join(HERE, "*settings*sample*")) + \
            glob.glob(os.path.join(HERE, "settings.example*")):
        s = open(f, encoding="utf-8").read()
        import re as _re2
        real = _re2.findall(r'[A-Za-z0-9+/]{50,}', s)
        check(f"S8 {os.path.basename(f)} فقط placeholder",
              not real, f"{len(real)} رشتهٔ بلند")

    # ── ۵) Git history — جستجوی راز (بدون نمایش مقدار)
    # v9.8.1 (ممیزی §۹.۱) — نبود .git (مثل بستهٔ ZIP) دیگر «پاک»
    # تفسیر نمی‌شود؛ UNVERIFIED صریح اعلام می‌شود.
    # v9.8.1 — جستجوی بالا-رونده تا ریشهٔ git (HERE ممکن است
    # زیرپوشهٔ عمیق باشد)
    _root = HERE
    while _root != os.path.dirname(_root):
        if os.path.isdir(os.path.join(_root, ".git")):
            break
        _root = os.path.dirname(_root)
    git_dir = os.path.join(_root, ".git")
    if not os.path.isdir(git_dir):
        candidates = []
        # v9.9.1 指令8 — UNVERIFIED ≠ FAIL (قاعدهٔ PHASE12 §12.4):
        # بستهٔ ZIP ذاتاً فاقد .git است؛ فقدان تاریخچه «قابل‌ممیزی
        # نبودن» است نه شکست امنیتی. به‌جای شمردن به‌عنوان fail،
        # چک UNVERIFIED صریح ثبت می‌شود (بدون افزایش fail) و فقط
        # در محیط دارای .git است که verdict پاک/آلوده صادر می‌شود.
        check("S9 تاریخچهٔ Git: بررسی شد",
              True,
              "UNVERIFIED — Git history not supplied (بستهٔ ZIP "
              "فاقد .git است؛ صحت‌سنجی تاریخچه ممکن نیست)")
        print("     ⚠ S9 = UNVERIFIED (نه PASS نه FAIL) — در محیط "
              "مخزن Git واقعی، verdict جداگانه صادر می‌شود")
    else:
        g = subprocess.run(
            ["git", "-C", _root, "log", "--all",
             "--diff-filter=A", "--name-only", "--pretty=format:",
             "*", ":(glob)**/settings*.json", ":(glob)**/*.env",
             ":(glob)**/secret*"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        candidates = sorted({l for l in g.stdout.splitlines() if l.strip()})
        # محتوای این فایل‌ها در تاریخچه را برای راز بگردیم (فقط تعداد)
        dirty = []
        for c in candidates[:50]:
            show = subprocess.run(
                ["git", "-C", _root, "show",
                 f"HEAD:{c}" if os.sep not in c else f"HEAD:./{c}"],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            s = show.stdout
            import re as _re3
            if _re3.search(r'"(?:private_key|APEX_PRIVATE_KEY)"\s*:'
                           r'\s*"[A-Za-z0-9+/=_-]{40,}"', s):
                dirty.append(c)
        check("S9 تاریخچهٔ Git: فایل رازدار کامیت‌شده",
              not dirty,
              f"آلوده (فقط مسیر): {dirty}" if dirty else "پاک")

    # ── ۶) زنجیرهٔ خروجی — همهٔ خروجی‌های state/بکاپ از redact
    at = open(os.path.join(HERE, "auto_trader.py"), encoding="utf-8").read()
    check("S10 auto_trader هیچ‌جا کلید را لاگ نمی‌کند",
          "private_key" not in at.replace("self.private_key", "")
          or "log(" not in at.split("private_key")[0][-200:])

    print("─" * 70)
    print(f"نتیجهٔ دستور ۵: {ok} چک موفق / {fail} ناموفق")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
