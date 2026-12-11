"""apex_data_quality — گزارش کیفیت داده (APEX v9.9 · PHASE 9).

ممیزی سوم §۹/PHASE 9: «Verify per asset and per timeframe: gaps,
duplicates, out-of-order, missing values. Publish a data-quality
report in the ZIP. Document a policy for handling gaps (e.g.,
pause signals until fresh data) — do not fabricate prices».

خروجی: گزارش ماشینی JSON + سازندهٔ متن خلاصه — per (asset, tf):
  - rows, valid_rows, first/last ts
  - duplicate_ts, out_of_order (count + sample)
  - nulls per ستون (o/h/l/c/v)
  - gaps: فاصله‌های بزرگ‌تر از k×expected_step (۴h/۱d) با بازه و
    نمونه‌ها؛ هیچ قیمتی «ساخته» نمی‌شود — فقط گزارش.
  - stale_last: آخرین کندل چند ساعت قدیم است (سیاست گیت تازگی)
سیاست گپ (مستند در POLICY):
  GAP_POLICY = "pause_signals": اگر سن آخرین کندل > max_lag_h یا گپ
  فعال (گپ بین دو کندل اخیر)، سیگنال‌های آن نماد تا دادهٔ تازه رد
  می‌شوند؛ قیمت جعل نمی‌شود.
"""

from __future__ import annotations

import math
import time

H4_MS = 4 * 3600 * 1000
D1_MS = 24 * 3600 * 1000

# سیاست مستند برای گپ‌ها (PHASE 9 §9.3)
GAP_POLICY = "pause_signals_until_fresh"
DEFAULT_MAX_LAG_H = 24.0       # سن مجاز آخرین کندل (ساعت)
DEFAULT_GAP_TOL = 3.0          # گپ بزرگ = فاصله > ۳× گام مورد انتظار


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def report_symbol_tf(df, tf="4h", now_ms=None, symbol="?", *,
                     max_lag_h=DEFAULT_MAX_LAG_H,
                     gap_tol=DEFAULT_GAP_TOL):
    """گزارش کیفیت یک (نماد، تایم‌فریم). هیچ داده‌ای دست نمی‌خورد."""
    step = {"4h": H4_MS, "1d": D1_MS, "240": H4_MS,
            "D": D1_MS, "d": D1_MS}.get(tf, H4_MS)
    now_ms = now_ms or time.time() * 1000
    r = {"symbol": symbol, "tf": tf, "rows": 0, "valid_rows": 0,
         "duplicate_ts": 0, "out_of_order": 0, "null_cells": {},
         "gaps": [], "gap_count": 0, "first_ts": None,
         "last_ts": None, "last_lag_h": None,
         "policy": GAP_POLICY, "signal_allowed": True,
         "signal_block_reasons": []}
    if not isinstance(df, dict) or not df.get("ts"):
        r["signal_allowed"] = False
        r["signal_block_reasons"].append("no_data")
        return r
    ts_raw = [_f(t) for t in df["ts"]]
    r["rows"] = len(ts_raw)
    ts = [t for t in ts_raw if t is not None]
    r["valid_rows"] = len(ts)
    if not ts:
        r["signal_allowed"] = False
        r["signal_block_reasons"].append("all_ts_invalid")
        return r
    r["first_ts"], r["last_ts"] = ts[0], ts[-1]
    r["last_lag_h"] = round((now_ms - ts[-1]) / 3600000.0, 2)
    # تکراری/نامرتب
    dup = sum(1 for i in range(1, len(ts)) if ts[i] == ts[i - 1])
    back = [i for i in range(1, len(ts)) if ts[i] < ts[i - 1]]
    r["duplicate_ts"] = dup
    r["out_of_order"] = len(back)
    r["out_of_order_samples"] = [
        {"i": i, "ts": ts[i]} for i in back[:5]]
    # null ستون‌ها
    for col in ("open", "high", "low", "close", "volume"):
        vals = df.get(col) or []
        nulls = sum(1 for i in range(min(len(vals), len(ts_raw)))
                    if _f(vals[i]) is None)
        if nulls:
            r["null_cells"][col] = nulls
    # گپ‌ها (روی سری مرتب‌شدهٔ منطقی: نامرتی‌ها را کنار می‌گذاریم
    # تا گپ «ساختگی» گزارش نشود؛ خودشان جدا گزارش می‌شوند)
    srt = sorted(ts)
    gaps = []
    for i in range(1, len(srt)):
        d = srt[i] - srt[i - 1]
        if d > step * gap_tol:
            gaps.append({"from_ts": srt[i - 1], "to_ts": srt[i],
                         "span_h": round(d / 3600000.0, 1),
                         "missing_bars_est": max(0, int(d // step) - 1)})
    r["gaps"] = gaps[:50]            # نمونه‌ها؛ مجموع کامل جدا:
    r["gap_count"] = len(gaps)
    r["gap_total_h"] = round(sum(g["span_h"] for g in gaps), 1)
    r["gap_coverage_pct"] = round(
        100.0 * (r["gap_total_h"] / max(1e-9, (ts[-1] - ts[0])
                                        / 3600000.0)), 2)
    # ── سیاست سیگنال (pause_signals_until_fresh)
    reasons = []
    if r["last_lag_h"] is not None and r["last_lag_h"] > max_lag_h:
        reasons.append(f"stale_last:{r['last_lag_h']}h")
    if gaps and gaps[-1]["to_ts"] >= ts[-1] - step * gap_tol:
        reasons.append("active_gap_at_tail")
    if dup or back:
        reasons.append(f"integrity:{dup}dup/{len(back)}ooo")
    if r["null_cells"].get("close"):
        reasons.append("null_close")
    r["signal_allowed"] = not reasons
    r["signal_block_reasons"] = reasons
    return r


def report_research_dataset(data_dir, symbols=None, now_ms=None):
    """گزارش کامل per (asset, tf) برای دایرکتوری دادهٔ پژوهش."""
    import os
    from apex_core_v4 import read_csv_ohlcv
    now_ms = now_ms or time.time() * 1000
    data_dir = str(data_dir)
    if symbols is None:
        names = set(os.listdir(data_dir)) if os.path.isdir(data_dir) \
            else set()
        symbols = sorted({n.rsplit("_", 1)[0] for n in names
                          if n.endswith((".csv",)) and "_" in n})
    out = {"generated_at_ms": now_ms,
           "data_dir": os.path.abspath(data_dir),
           "gap_policy": GAP_POLICY,
           "symbols": symbols,
           "entries": []}
    for sym in symbols:
        for tf, suffix in (("4h", "4h"), ("1d", "1d")):
            p = os.path.join(data_dir, f"{sym}_{suffix}.csv")
            if not os.path.exists(p):
                out["entries"].append({"symbol": sym, "tf": tf,
                                       "missing_file": True,
                                       "signal_allowed": False,
                                       "signal_block_reasons":
                                           ["file_missing"]})
                continue
            df = read_csv_ohlcv(p)
            out["entries"].append(
                report_symbol_tf(df, tf=tf, now_ms=now_ms, symbol=sym))
    # خلاصه
    ent = out["entries"]
    out["summary"] = {
        "files": sum(1 for e in ent if not e.get("missing_file")),
        "missing_files": sum(1 for e in ent if e.get("missing_file")),
        "total_rows": sum(e.get("rows", 0) for e in ent),
        "with_gaps": sum(1 for e in ent if e.get("gap_count")),
        "total_gap_bars_est": sum(e.get("gap_total_h", 0) for e in ent),
        "blocked_symbols": sorted({e["symbol"] for e in ent
                                   if not e.get("signal_allowed")}),
    }
    return out


def render_markdown(rep):
    """متن خلاصهٔ فارسی از گزارش ماشینی (برای مستندات ZIP)."""
    lines = ["# گزارش کیفیت داده — APEX v9.9 (PHASE 9)", "",
             f"سیاست گپ: `{GAP_POLICY}` "
             "(توقف سیگنال تا دادهٔ تازه؛ قیمت ساخته نمی‌شود)", "",
             "| نماد | tf | ردیف | گپ‌ها | پوشش گپ٪ | سن آخرین (h) "
             "| مجاز سیگنال | دلیل رد |",
             "|---|---|---|---|---|---|---|---|"]
    for e in rep.get("entries", []):
        if e.get("missing_file"):
            lines.append(f"| {e['symbol']} | {e['tf']} | — | — | — "
                         f"| — | ✖ | فایل مفقود |")
            continue
        why = "; ".join(e.get("signal_block_reasons", [])) or "—"
        ok = "✔" if e.get("signal_allowed") else "✖"
        lines.append(
            f"| {e['symbol']} | {e['tf']} | {e.get('rows', 0)} "
            f"| {e.get('gap_count', 0)} "
            f"| {e.get('gap_coverage_pct', 0):.2f} "
            f"| {e.get('last_lag_h', 0):.1f} | {ok} | {why} |")
    s = rep.get("summary", {})
    lines += ["", "## خلاصه", "",
              f"- فایل‌ها: {s.get('files', 0)}"
              f" (مفقود: {s.get('missing_files', 0)})",
              f"- کل ردیف‌ها: {s.get('total_rows', 0):,}",
              f"- نمادهای دارای گپ: {s.get('with_gaps', 0)}",
              f"- نمادهای ردِ سیگنال: "
              f"{', '.join(s.get('blocked_symbols', [])) or 'هیچ'}"]
    return "\n".join(lines)
