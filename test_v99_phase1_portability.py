"""test_v99_phase1_portability — PHASE 1 ممیزی سوم.

قابلیت حمل مسیر داده (ممیزی §۵.۱): بسته باید در «هر» دایرکتوری
استخراج‌شده کار کند؛ هیچ وابستگی به فایل‌سیستم نویسنده.

چهار حالت مشخصات:
  ۱) بدون env، داده کنار بسته → خودکار پیدا شود
  ۲) با APEX_DATA_DIR معتبر → همان استفاده شود
  ۳) مسیر نامعتبر (env یا صریح) → خطای صریح، نه None بی‌صدا
  ۴) هیچ داده‌ای نبود → خطای صریح (موتور پژوهش متوقف شود)

به‌علاوه: بارگذار واقعی دادهٔ پژوهش + موتور پرتفوی از همان
دایرکتوری اجرا می‌شوند (نه فقط import).
"""

import os
import sys
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


def run_py(code, env_extra=None, cwd=None):
    """اجرای قطعه‌کد در subprocess با env کنترل‌شده."""
    env = dict(os.environ)
    env.pop("APEX_DATA_DIR", None)
    env.pop("APEX_CTX_DIR", None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True,
        text=True, env=env, cwd=cwd, timeout=120)


print("═" * 66)
print("APEX v9.9 PHASE 1 — قابلیت حمل مسیر داده")
print("═" * 66)

# دایرکتوری استخراج تصادفی (مشخصات: randomly named temp dir)
tmp = tempfile.mkdtemp(prefix="apex_p1_")
extract = os.path.join(tmp, "pkg")
shutil.copytree(HERE, extract,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc",
                                               ".git", "data"))
# دادهٔ نمونه: فقط دو نماد کافی است برای تست بارگذاری
os.makedirs(os.path.join(extract, "data", "multi"), exist_ok=True)
src_data = None
for cand in (os.path.join(HERE, "data", "multi"),
             os.path.join(HERE, "..", "..", "data", "multi"),
             os.environ.get("APEX_DATA_DIR")):
    if cand and os.path.isdir(cand):
        src_data = os.path.abspath(cand)
        break
assert src_data, "دادهٔ مبدا برای ساخت بستهٔ تست نیست"
for f in ("BTCUSDT_4h.csv", "BTCUSDT_1d.csv", "ETHUSDT_4h.csv",
          "ETHUSDT_1d.csv"):
    shutil.copy2(os.path.join(src_data, f),
                 os.path.join(extract, "data", "multi", f))

try:
    print("P1-1) بدون env — data/multi کنار بسته خودکار پیدا شود")
    r = run_py(
        "import sys; sys.path.insert(0, r'%s')\n"
        "from apex_paths import resolve_data_dir\n"
        "d = resolve_data_dir()\n"
        "assert d == r'%s', d\n"
        "import os; assert os.path.isfile(os.path.join(d, "
        "'BTCUSDT_4h.csv'))\n"
        "print('OK', d)" % (extract,
                            os.path.join(extract, "data", "multi")),
        cwd=tmp)  # cwd عمداً خارج از بسته
    check("resolve بدون env = data/multi بسته",
          r.returncode == 0, r.stderr[-200:])
    check("cwd خارج بسته اثری ندارد", r.stdout.startswith("OK"))

    print("P1-2) با APEX_DATA_DIR معتبر")
    other = os.path.join(tmp, "otherdata")
    os.makedirs(other, exist_ok=True)
    shutil.copy2(os.path.join(src_data, "BTCUSDT_4h.csv"), other)
    r = run_py(
        "import sys; sys.path.insert(0, r'%s')\n"
        "from apex_paths import resolve_data_dir\n"
        "print('OK', resolve_data_dir())" % extract,
        env_extra={"APEX_DATA_DIR": other}, cwd=tmp)
    check("env معتبر → همان مسیر", r.returncode == 0
          and other in r.stdout, r.stderr[-200:])

    print("P1-3) مسیر نامعتبر → خطای صریح (نه None)")
    r = run_py(
        "import sys; sys.path.insert(0, r'%s')\n"
        "from apex_paths import resolve_data_dir, "
        "DataDirNotFoundError\n"
        "try:\n"
        "    resolve_data_dir()\n"
        "    print('NO-ERROR')\n"
        "except DataDirNotFoundError as e:\n"
        "    print('EXPLICIT-ERROR')" % extract,
        env_extra={"APEX_DATA_DIR": "/nonexistent/xyz"}, cwd=tmp)
    check("env نامعتبر → DataDirNotFoundError",
          "EXPLICIT-ERROR" in r.stdout, r.stdout + r.stderr[-150:])
    r = run_py(
        "import sys; sys.path.insert(0, r'%s')\n"
        "from apex_paths import resolve_data_dir, "
        "DataDirNotFoundError\n"
        "try:\n"
        "    resolve_data_dir('/bad/path')\n"
        "    print('NO-ERROR')\n"
        "except DataDirNotFoundError:\n"
        "    print('EXPLICIT-ERROR')" % extract, cwd=tmp)
    check("آرگومان صریح نامعتبر → خطا",
          "EXPLICIT-ERROR" in r.stdout)

    print("P1-4) هیچ داده‌ای نیست → خطای صریح")
    nodata = os.path.join(tmp, "nodata_pkg")
    shutil.copytree(extract, nodata,
                    ignore=shutil.ignore_patterns("data"))
    os.makedirs(os.path.join(tmp, "empty_cwd"), exist_ok=True)
    r = run_py(
        "import sys; sys.path.insert(0, r'%s')\n"
        "from apex_paths import resolve_data_dir, "
        "DataDirNotFoundError\n"
        "try:\n"
        "    resolve_data_dir()\n"
        "    print('NO-ERROR')\n"
        "except DataDirNotFoundError:\n"
        "    print('EXPLICIT-ERROR')" % nodata,
        cwd=os.path.join(tmp, "empty_cwd"))
    check("بدون هیچ داده → خطای صریح", "EXPLICIT-ERROR" in r.stdout,
          r.stdout + r.stderr[-150:])

    print("P1-5) بارگذار واقعی + موتور پرتفوی از بستهٔ منتقل‌شده")
    r = run_py(
        "import sys; sys.path.insert(0, r'%s')\n"
        "from backtest_engine import load_symbol_data\n"
        "df, dfd = load_symbol_data('BTCUSDT')\n"
        "assert df is not None and len(df['close']) > 500, 'داده خالی'\n"
        "assert dfd is not None and len(dfd['close']) > 200, 'روزانه خالی'\n"
        "import portfolio_engine as PE\n"
        "res = PE.run_portfolio(['BTCUSDT'], equity0=10000.0,\n"
        "                       max_open=1)\n"
        "assert res is not None and res.get('curve'), 'پرتفوی None'\n"
        "print('OK engine', len(res['curve']))" % extract,
        cwd=tmp)
    check("load_symbol_data + run_portfolio از بسته",
          r.returncode == 0 and "OK engine" in r.stdout,
          (r.stderr or r.stdout)[-300:])

    print("P1-6) هیچ مسیر مطلق نویسنده در کد توزیع‌شده نماند")
    # فایل‌های اصلی مهندسی (نه اسکریپت‌های ابزار dev قدیمی)
    core_files = ["apex_paths.py", "portfolio_engine.py",
                  "backtest_engine.py", "research_v98_harness.py",
                  "test_v98_regression.py",
                  "test_v981_audit2_remediation.py",
                  "research_v98_stage3_ctx.py"]
    bad = []
    for f in core_files:
        txt = open(os.path.join(HERE, f), encoding="utf-8").read()
        if "/home/z/" in txt or '"/tmp/data' in txt:
            bad.append(f)
    check("صفر مسیر مطلق در فایل‌های اصلی", not bad, str(bad))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("─" * 66)
print(f"نتیجهٔ PHASE 1: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
