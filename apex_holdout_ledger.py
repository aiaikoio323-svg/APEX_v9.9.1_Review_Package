"""apex_holdout_ledger — حاکمیت Holdout (APEX v9.9.1 · PHASE 6).

ممیزی چهارم §6 (P0-3/P0-7) — بازطراحی امنیتی کامل:
  ۶.۱ SEALED pre-check: reserve() «قبل از هر محاسبه» بازهٔ
      2025-01-01..2026-11-13 را رد می‌کند (قبلاً فقط consume
      چک می‌کرد — ممیز: «باید پیش از محاسبهٔ پژوهش بررسی شود»).
  ۶.۲ تطبیق consume↔reserve: همهٔ فیلدهای هویتی (dataset_sha,
      config_sha, range) باید «دقیقاً» با رزروِ موجود بخوانَند —
      رزرو با Config A با Config B مصرف نمی‌شود (بازتولید ممیز).
  ۶.۳ هم‌زمانی: چک duplicate و append «در همان قفل انحصاری» —
      دو پردازش هم‌زمان فقط یکی موفق.
  ۶.۴ خرابی JSON: خط خراب «شکست صریح» است، نه فیلتر شدن؛
      verify_chain() روی هر عیب (JSON خراب، خط ناقص، prev_hash
      شکسته، seq تکراری/جاافتاده/به‌هم‌ریخته) False می‌دهد.
  ۶.۵ تاریخ legacy: نرمال‌سازی فرمت‌های تاریخ قبل از مقایسه.
  ۶.۶ چندسکویی: fcntl فقط در POSIX؛ در Windows قفل جایگزین —
      به‌جای import بی‌قید fcntl، _try_fcntl با fallback قفل
      اتمیک O_EXCL دایرکتوری + retry.

فرمت: JSONL append-only هش‌زنجیره — hash = H(prev || canon(entry)).
هر رکورد: seq, type (reserve/consume/consume_legacy),
prev_hash, entry_hash.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

SEALED_RANGE = ("2025-01-01", "2026-11-13")   # برای همیشه قفل

LEDGER_LOCK = "holdout_ledger.lock"

# ── v9.9.1 §6.6 — چندسکویی: fcntl فقط در POSIX (P0-7 ممیز:
# «fcntl در Windows Python به‌صورت استاندارد وجود ندارد»).
HAVE_FCNTL = False
try:
    import fcntl as _fcntl           # POSIX فقط
    HAVE_FCNTL = True
except ImportError:                    # pragma: no cover (Windows)
    _fcntl = None


def _canon(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def _hash(prev, entry):
    return hashlib.sha256(
        (str(prev) + "|" + _canon(entry)).encode("utf-8")).hexdigest()


def _norm_date(s):
    """v9.9.1 §6.5 — نرمال‌سازی فرمت‌های legacy تاریخ.

    پشتیبانی: 'YYYY-MM-DD'، 'YYYY-MM-DD..YYYY-MM-DD' (legacy
    بازهٔ رشته‌ای)، None → ''. مقایسه‌ها همیشه روی نرمال‌شده.
    """
    s = str(s or "").strip()
    if not s:
        return ""
    if ".." in s:                    # legacy 'a..b' → بازهٔ جدید
        parts = s.split("..", 1)
        return _norm_date(parts[0])
    return s[:10]                     # فقط تاریخ (زمان بی‌خیال)


def _norm_range(rng):
    """نرمال‌سازی بازهٔ داده (لیست/تاپل/رشتهٔ legacy) → (a, b)."""
    if rng is None:
        return ("", "")
    if isinstance(rng, str):
        if ".." in rng:
            a, b = rng.split("..", 1)
            return (_norm_date(a), _norm_date(b))
        return (_norm_date(rng), _norm_date(rng))
    try:
        a, b = list(rng)[:2]
    except (TypeError, ValueError):
        return ("", "")
    return (_norm_date(a), _norm_date(b))


def _ranges_overlap(a, b):
    (a0, a1), (b0, b1) = _norm_range(a), _norm_range(b)
    if not a0 or not b0:
        return False
    return a0 <= b1 and a1 >= b0


def _same_range(x, y):
    return _norm_range(x) == _norm_range(y)


class _CrossLock:
    """قفل انحصاری چندسکویی (POSIX: flock؛ Windows: O_EXCL dir).

    timeout: ثانیه — شکست قفل → exception (نه silence).
    """

    def __init__(self, path, timeout=10.0):
        self.path = str(path) + ".lockdir"
        self.timeout = timeout
        self._lk = None
        self._dir = None

    def __enter__(self):
        if HAVE_FCNTL:
            self._lk = open(self.path + ".flock", "w")
            _fcntl.flock(self._lk, _fcntl.LOCK_EX)
        else:                          # Windows fallback — O_EXCL
            t0 = time.time()
            while True:
                try:
                    os.mkdir(self.path)
                    self._dir = self.path
                    return self
                except FileExistsError:
                    if time.time() - t0 > self.timeout:
                        raise TimeoutError(
                            f"lock acquire timeout: {self.path}")
                    time.sleep(0.05)
        return self

    def __exit__(self, *exc):
        if self._lk is not None:
            _fcntl.flock(self._lk, _fcntl.LOCK_UN)
            self._lk.close()
        if self._dir is not None:
            try:
                os.rmdir(self._dir)
            except OSError:
                pass
        return False


class HoldoutLedger:
    def __init__(self, path):
        self.path = str(path)
        self.lock_path = self.path + ".lock"

    # ── خواندن: خط خراب «علامت» می‌خورد نه حذف (§6.4)
    def read(self):
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    out.append(json.loads(ln))
                except json.JSONDecodeError:
                    out.append({"corrupt_line": True,
                                "raw": ln[:100]})
        return out

    def verify_chain(self):
        """§6.4 — صحت زنجیره؛ هر عیب → (False, عیب).

        عیب‌های صریح: خط JSON خراب، seq تکراری/جاافتاده/غیرصعودی،
        prev_hash/entry_hash نادرست، ترتیب به‌هم‌ریخته. خطوط
        خراب دیگر «فیلتر» نمی‌شوند — شکست است (ممیزی: «Do not
        ignore malformed JSON lines»).
        """
        recs = self.read()
        prev = "GENESIS"
        expect_seq = 1
        for r in recs:
            if r.get("corrupt_line"):
                return False, "corrupt_json_line"
            if r.get("seq") != expect_seq:
                return False, f"seq_break:{r.get('seq')}≠{expect_seq}"
            h = _hash(prev, {k: v for k, v in r.items()
                             if k not in ("entry_hash",)})
            if h != r.get("entry_hash"):
                return False, f"hash_break@seq{r.get('seq')}"
            prev = r["entry_hash"]
            expect_seq += 1
        return True, None

    # ── افزودن اتمیک: چک‌ها و append «در همان قفل» (§6.3)
    def _append_locked(self, entry):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with _CrossLock(self.path):
            recs = [r for r in self.read()
                    if not r.get("corrupt_line")]
            prev = recs[-1]["entry_hash"] if recs else "GENESIS"
            entry = dict(entry)
            entry["seq"] = (recs[-1]["seq"] + 1) if recs else 1
            entry["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            entry["entry_hash"] = _hash(prev, entry)
            # v9.9.1 §6.4 — ماندگاری قبل از بازگشت موفق:
            # write + flush + fsync (durability)؛ append-only.
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(_canon(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return entry

    # ── رزرو: نیت مصرف «قبل از اجرا» — SEALED pre-check (§6.1)
    def reserve(self, dataset_sha, config_sha, rng, meta=None):
        """ثبت نیت مصرف.

        v9.9.1 §6.1 — بازهٔ SEALED در «همین‌جا» رد می‌شود (قبل از
        هر محاسبهٔ پژوهش؛ ممیز: «reserve قبول شد» در بازهٔ مصرف‌شده
        بازتولید شد). duplicate هم داخل قفل چک می‌شود (§6.3).
        """
        if _ranges_overlap(rng, SEALED_RANGE):
            return {"ok": False, "reason": "range_sealed",
                    "sealed": list(SEALED_RANGE)}
        with _CrossLock(self.path):
            recs = [r for r in self.read()
                    if not r.get("corrupt_line")]
            for r in recs:
                if r.get("type") == "reserve" and \
                        r.get("dataset_sha256") == dataset_sha and \
                        r.get("config_sha256") == config_sha and \
                        _same_range(r.get("range"), rng):
                    return {"ok": False, "reason": "duplicate_reserve",
                            "existing_seq": r.get("seq")}
            # v9.9.1 §6.2 — بازهٔ «مصرف‌شده» دیگر رزرو نمی‌شود،
            # حتی با config دیگر (ممیزی: «a consumed dataset/date
            # range must not become eligible again merely because
            # the strategy configuration changed»).
            for r in recs:
                if r.get("type") in ("consume", "consume_legacy") \
                        and _same_range(r.get("range"), rng):
                    return {"ok": False, "reason":
                            "range_already_consumed",
                            "existing_seq": r.get("seq")}
            entry = {"type": "reserve", "dataset_sha256": dataset_sha,
                     "config_sha256": config_sha,
                     "range": list(_norm_range(rng)),
                     "meta": meta or {}}
            recs2 = [r for r in recs
                     if not r.get("corrupt_line")]
            prev = recs2[-1]["entry_hash"] if recs2 else "GENESIS"
            entry["seq"] = (recs2[-1]["seq"] + 1) if recs2 else 1
            entry["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            entry["entry_hash"] = _hash(prev, entry)
            os.makedirs(os.path.dirname(self.path) or ".",
                        exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(_canon(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return {"ok": True, "entry": entry}

    # ── مصرف: نتیجه پس از اجرا؛ تطبیق کامل با رزرو (§6.2)
    def consume(self, dataset_sha, config_sha, rng, results, meta=None):
        """ثبت نتیجهٔ مصرف holdout.

        v9.9.1 §6.2 — «همهٔ» فیلدهای هویتی باید با یک رزرو موجود
        بخوانند: dataset_sha + config_sha + range. رزرو Config A با
        Config B مصرف نمی‌شود (بازتولید ممیز: قبول شد!). بازهٔ
        مصرف‌شده با «هر» config دوباره مصرف نمی‌شود (ممیزی: «consumed
        dataset/date range must not become eligible again merely
        because configuration changed»).
        """
        with _CrossLock(self.path):
            recs = [r for r in self.read()
                    if not r.get("corrupt_line")]
            # بازهٔ مهر و موم — در consume هم (دفاع در عمق)
            if _ranges_overlap(rng, SEALED_RANGE):
                return {"ok": False, "reason": "range_sealed",
                        "sealed": list(SEALED_RANGE)}
            # مصرف قبلی «همان بازه/داده» → ممنوع — مستقل از config
            for r in recs:
                if r.get("type") in ("consume", "consume_legacy") \
                        and r.get("dataset_sha256") == dataset_sha \
                        and _same_range(r.get("range"), rng):
                    return {"ok": False, "reason": "already_consumed",
                            "existing_seq": r.get("seq")}
            # رزرو متناظر — «تطبیق کامل» (§6.2)
            matched = None
            for r in recs:
                if r.get("type") == "reserve" and \
                        r.get("dataset_sha256") == dataset_sha and \
                        r.get("config_sha256") == config_sha and \
                        _same_range(r.get("range"), rng):
                    matched = r
                    break
            if matched is None:
                # ممیز: رزرو Config A با Config B → ردِ صریح
                partial = any(
                    r.get("type") == "reserve"
                    and r.get("dataset_sha256") == dataset_sha
                    and _same_range(r.get("range"), rng)
                    for r in recs)
                return {"ok": False, "reason":
                        "no_matching_reservation"
                        if not partial else
                        "config_mismatch_vs_reservation"}
            entry = {"type": "consume", "dataset_sha256": dataset_sha,
                     "config_sha256": config_sha,
                     "range": list(_norm_range(rng)),
                     "results": results, "meta": meta or {}}
            prev = recs[-1]["entry_hash"] if recs else "GENESIS"
            entry["seq"] = (recs[-1]["seq"] + 1) if recs else 1
            entry["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            entry["entry_hash"] = _hash(prev, entry)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(_canon(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return {"ok": True, "entry": entry}


# ── سازگاری: مهاجرت لجر قدیمی JSON-array به JSONL هش‌زنجیره
def migrate_legacy_json(ledger_json_path, ledger):
    """مهاجرت لجر قدیمی [entries] به JSONL هش‌زنجیره.

    رکوردهای قدیمی به‌عنوان type=consume_legacy با هش کامل
    زنجیره می‌شوند؛ متن اصلی حفظ می‌شود (append-only).
    """
    if not os.path.exists(ledger_json_path):
        return 0
    try:
        old = json.load(open(ledger_json_path, encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return 0
    n = 0
    for rec in old:
        entry = {"type": "consume_legacy",
                 "dataset_sha256": rec.get("dataset_sha256"),
                 "config_sha256": rec.get("config_sha256"),
                 "range": list(_norm_range(
                     rec.get("holdout_range",
                             "2025-01-01..2026-11-13"))),
                 "results": rec.get("results"),
                 "research_version": rec.get("research_version"),
                 "meta": {"migrated_from": "v981_json_array",
                          "original_ts": rec.get("ts")}}
        ledger._append_locked(entry)
        n += 1
    return n
