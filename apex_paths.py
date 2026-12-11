"""apex_paths — حل‌کنندهٔ مرکزی مسیر داده (APEX v9.9 · PHASE 1).

ممیزی سوم §۵.۱/PHASE 1: همهٔ بارگذاری‌های داده باید از همین یک
حل‌کننده بگذرند — نه مسیر مطلق، نه dirname زنجیره‌ای شکننده.

ترتیب حل (طبق مشخصات):
  ۱) آرگومان صریح تابع (بالاترین اولویت — callers می‌توانند بدهند)
  ۲) env APEX_DATA_DIR
  ۳) <PACKAGE_ROOT>/data/multi  (کنار سورس؛ حالت ZIP)
  ۴) fallback مستند: ./data/multi نسبت به cwd
  ۵) هیچ‌کدام معتبر نبود → خطای صریح (نه None بی‌صدا)

PACKAGE_ROOT = دایرکتوری همین فایل (بستهٔ ZIP هرجا استخراج شود
همان‌جا data/multi کنارش جستجو می‌شود).
"""

from __future__ import annotations

import os

PACKAGE_ROOT = os.path.dirname(os.path.abspath(__file__))

_DATA_SUBDIR = os.path.join("data", "multi")
_CTX_SUBDIR = os.path.join("data", "context_v6")

# خطای صریح به‌جای برگرداندن None — موتور پژوهش نباید با دادهٔ
# خالی ادامه دهد (ممیزی PHASE 1: «Do not return None silently»)
class DataDirNotFoundError(FileNotFoundError):
    """هیچ دایرکتوری دادهٔ معتیری یافت نشد."""


def _first_valid(candidates):
    for c in candidates:
        if c and os.path.isdir(c):
            return c
    return None


def resolve_data_dir(explicit=None, *, required=True):
    """دایرکتوری دادهٔ OHLCV را با ترتیب مشخصات برمی‌گرداند.

    explicit اگر داده شود و معتبر باشد، بدون جستجو برمی‌گردد؛
    اگر داده شود ولی وجود نداشته باشد، خطا می‌دهیم (آرگومان صریحِ
    اشتباه باید بلند شکست بخورد، نه بی‌صدا به env برود).
    """
    if explicit:
        if os.path.isdir(explicit):
            return os.path.abspath(explicit)
        raise DataDirNotFoundError(
            f"مسیر دادهٔ صریح معتبر نیست: {explicit!r}")
    env_dir = os.environ.get("APEX_DATA_DIR", "").strip()
    if env_dir:
        if os.path.isdir(env_dir):
            return os.path.abspath(env_dir)
        raise DataDirNotFoundError(
            f"APEX_DATA_DIR={env_dir!r} معتبر نیست "
            f"(دایرکتوری وجود ندارد)")
    found = _first_valid([
        os.path.join(PACKAGE_ROOT, _DATA_SUBDIR),   # ZIP / نصب کنار سورس
        os.path.join("data", "multi"),              # fallback مستند: cwd
        # سازگاری dev-tree قدیمی (ساختار کارگاه نویسنده) — سندی است
        # نه فرض: اگر جایی باشد استفاده می‌شود، وگرنه رد می‌شود
        os.path.join(os.path.dirname(os.path.dirname(PACKAGE_ROOT)),
                     "data", "multi"),
    ])
    if found:
        return os.path.abspath(found)
    if not required:
        return None
    raise DataDirNotFoundError(
        "هیچ دایرکتوری دادهٔ معتیر یافت نشد. یکی از این‌ها را فراهم "
        "کنید: (۱) data/multi کنار بسته، (۲) env APEX_DATA_DIR، "
        "(۳) ./data/multi در دایرکتوری جاری.")


def resolve_ctx_dir(explicit=None, *, required=False):
    """دایرکتوری دادهٔ کانتکست (FNG/فاندینگ/ETF).

    مثل resolve_data_dir ولی زیرشاخهٔ context_v6؛ در بستهٔ ZIP
    کنار data/multi قرار دارد. required=False چون همهٔ آزمایش‌ها
    کانتکست نمی‌خواهند (callers باید None را مدیریت کنند).
    """
    if explicit:
        if os.path.isdir(explicit):
            return os.path.abspath(explicit)
        raise DataDirNotFoundError(
            f"مسیر کانتکست صریح معتبر نیست: {explicit!r}")
    env_dir = os.environ.get("APEX_CTX_DIR", "").strip()
    if env_dir:
        if os.path.isdir(env_dir):
            return os.path.abspath(env_dir)
        raise DataDirNotFoundError(
            f"APEX_CTX_DIR={env_dir!r} معتبر نیست")
    found = _first_valid([
        os.path.join(PACKAGE_ROOT, _CTX_SUBDIR),
        os.path.join("data", "context_v6"),
        os.path.join(os.path.dirname(os.path.dirname(PACKAGE_ROOT)),
                     "data", "context_v6"),
    ])
    if found:
        return os.path.abspath(found)
    if not required:
        return None
    raise DataDirNotFoundError("دایرکتوری کانتکست یافت نشد.")
