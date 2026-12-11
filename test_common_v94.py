#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ابزار مشترک تست‌های رگرسیون — v9.4 Phase22.

دو مشکل ممیزی/واقعی که تست‌ها را ناپایدار می‌کرد:

۱) زمان‌وابستگی: گیت بازار تهران پنجشنبه/جمعی بسته است؛ تست‌هایی
   که scan_once اجرا می‌کنند در این دو روزِ اجرا شکست می‌خورند
   بی‌آنکه کد عوض شده باشد (بازتولید: فاز۱۳ روی درخت دست‌نخورده
   در پنجشنبه ۲۰۲۶-۱۱-۲۶ → ۵ شکست). راه‌حل: patch_tehran_open()
   گیت را به «شنبهٔ باز» قفل می‌کند — تست زمان-مستقل می‌شود.

۲) مهر قیمت تازه (P0-2): گیت تازگی قیمت در Live سفارش بدون مهر
   را رد می‌کند (stale_price_unknown). تست‌های live-sim که کارت
   می‌سازند باید مهر تازه داشته باشند؛ fresh_price_ts() همین را
   می‌دهد و card_with_fresh_ts() کارت را مهردار می‌کند.

استفاده در تست:
    from test_common_v94 import patch_tehran_open
    patch_tehran_open()            # ابتدای فایل تست (شنبهٔ باز)

هیچ‌کدام در برنامهٔ اصلی import نمی‌شوند — فقط تست.
"""
import time as _time

_REAL_GATE = None


def patch_tehran_open():
    """قفل گیت تهران روی «باز» (شنبه) — زمان-مستقل‌سازی تست.

    scan_once گیت را runtime از apex_core_v4 می‌گیرد؛ این پچ
    همان ماژول را عوض می‌کند. برگشت با restore_tehran_gate().
    """
    global _REAL_GATE
    import apex_core_v4 as core
    if _REAL_GATE is None:
        _REAL_GATE = core.tehran_market_gate

    def _open_gate(now=None):
        return {"closed_day": False, "in_window": True, "open": True,
                "tehran_now": (now or _time.localtime()) and "2026-11-28 12:00"}
    core.tehran_market_gate = _open_gate
    return _REAL_GATE


def restore_tehran_gate():
    """بازگرداندن گیت واقعی ( teardown تست)."""
    global _REAL_GATE
    if _REAL_GATE is not None:
        import apex_core_v4 as core
        core.tehran_market_gate = _REAL_GATE
        _REAL_GATE = None


def fresh_price_ts_ms(age_sec=1.0):
    """مهر زمانی قیمت تازه — سن age_sec ثانیه (پیش‌فرض تازه)."""
    return int(_time.time() * 1000) - int(age_sec * 1000)


def card_with_fresh_ts(card, age_sec=1.0):
    """کارت با مهر قیمت تازه — برای submit_auto/sell در live-sim.

    None → کارت مینیمال با مهر (تست‌هایی که کارت نمی‌سازند).
    """
    if card is None:
        return {"price_ts_ms": fresh_price_ts_ms(age_sec)}
    card = dict(card)
    card["price_ts_ms"] = fresh_price_ts_ms(age_sec)
    return card


def stale_price_ts_ms(age_sec=3600.0):
    """مهر کهنه — برای تست رد stale_price."""
    return int(_time.time() * 1000) - int(age_sec * 1000)
