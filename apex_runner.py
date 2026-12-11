#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9 — اجراکنندهٔ بدون GUI (headless).

دو حالت:
  --once     یک چرخهٔ کامل: sync → اسکن سیگنال → اجرای مجازها → مدیریت
             پوزیشن‌ها → گزارش/اطلاع‌رسانی بله → خروج. برای GitHub Actions
             (cron هر ۱۰ دقیقه) و هر زمان‌بند بیرونی.
  --daemon   حلقهٔ بی‌نهایت محلی با scan_interval و پولینگ ربات بله (۲۴/۷
             بدون Actions — برای سرور/کامپیوتر همیشه‌روشن).
  --status   فقط وضعیت/پورتفوی را چاپ می‌کند (بدون معامله).

راز‌ها (secrets) از environment — تا در فایل settings چیزی ذخیره نشود:
  APEX_PUBLIC_KEY / APEX_PRIVATE_KEY / APEX_TOKEN
  APEX_BALE_TOKEN / APEX_BALE_CHAT_ID
  APEX_TG_BOT_TOKEN / APEX_TG_CHAT_ID
  APEX_AUTO (on|off) / APEX_DRY (on|off)  — پیش‌فرض: خاموش/آزمایشی
  APEX_STATE_DIR (مسیر state؛ پیش‌فرض gov-data کنار اسکریپت)

امنیت: state (کلید) در gov-data/settings.json با 600؛ در Actions فقط env.
در حالت Actions مسیر state را APEX_STATE_DIR بده یا از cache استفاده کن.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _env_flag(name, default="off"):
    v = (os.environ.get(name) or default).strip().lower()
    return v in ("on", "1", "true", "yes", "روشن")


def build_engine(state_dir=None):
    """کلاینت + دیتاهاب + موتور — با env override و settings محلی."""
    from auto_trader import TradeEngine
    from data_hub import DataHub
    from nobitex_client import NobitexClient

    if state_dir is None:
        state_dir = os.environ.get("APEX_STATE_DIR") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "gov-data")
    os.makedirs(state_dir, exist_ok=True)
    settings_path = os.path.join(state_dir, "settings.json")

    settings = {}
    if os.path.exists(settings_path):
        try:
            settings = json.load(open(settings_path, encoding="utf-8"))
        except (OSError, ValueError):
            settings = {}

    # env override — اولویت با secrets محیط
    pub = os.environ.get("APEX_PUBLIC_KEY") or settings.get("public_key", "")
    priv = os.environ.get("APEX_PRIVATE_KEY") or settings.get("private_key", "")
    tok = os.environ.get("APEX_TOKEN") or settings.get("token", "")
    bale_token = os.environ.get("APEX_BALE_TOKEN") or settings.get("bale_token", "")
    bale_chat = os.environ.get("APEX_BALE_CHAT_ID") or settings.get("bale_chat_id", "")
    tg_token = os.environ.get("APEX_TG_BOT_TOKEN") or settings.get("tg_bot_token", "")
    tg_chat = os.environ.get("APEX_TG_CHAT_ID") or settings.get("tg_chat_id", "")

    if not (priv and pub) and not tok:
        print("❌ کلید API نیست: APEX_PUBLIC_KEY+APEX_PRIVATE_KEY یا APEX_TOKEN "
              "(یا gov-data/settings.json)")
        sys.exit(2)
    client = NobitexClient(public_key=pub.strip(), private_key=priv.strip(),
                           token=tok.strip())

    # v9.8.1 (P0-6) — منبع واحد: پیش‌فرض‌ها از apex_config؛
    # تنظیمات ذخیره‌شدهٔ کاربر مهاجرت می‌شوند (max_open 3→2،
    # لیست v1 → ۷نماد) و نتیجه اعتبارسنجی می‌شود.
    import apex_config as AC
    cfg, migrations = AC.migrate(settings)
    for m in migrations:
        print(f"  ⚙ config-migration: {m}")
    AC.validate(cfg)
    print(f"  ⚙ config-hash: {AC.config_hash(cfg)[:16]}")
    # ویزارد ذخیره‌شده → cfg
    w = settings.get("wizard")
    if w:
        import wizard as WZ
        w2, errs = WZ.validate(w)
        if not errs:
            cfg.update(WZ.engine_cfg_from_wizard(w2))
        else:
            print("⚠ ویزارد settings نامعتبر بود:", "; ".join(errs))
    # env سوییچ‌ها
    cfg["auto_trade"] = _env_flag("APEX_AUTO", "on" if cfg["auto_trade"] else "off")
    cfg["dry_run"] = _env_flag("APEX_DRY", "on" if cfg["dry_run"] else "off")
    # فاز ۱۵ (P0-7) — دروازهٔ live: خاموش‌کردن dry_run (live واقعی)
    # فقط با APEX_LIVE_ENABLED=1 مجاز است؛ بدون آن، live-request به
    # paper برمی‌گردد و ژورنال می‌شود (fail-safe — ممیزی بیرونی).
    if not cfg["dry_run"] and \
            os.environ.get("APEX_LIVE_ENABLED") != "1":
        print("⛔ live درخواست شده ولی APEX_LIVE_ENABLED=1 تنظیم نیست —"
              " به paper (dry-run) برگردانده شد.")
        cfg["dry_run"] = True

    engine = TradeEngine(client, state_dir, cfg=cfg)
    hub = DataHub(client, state_dir)
    notify = {"bale_token": bale_token.strip(), "bale_chat_id": bale_chat.strip(),
              "tg_token": tg_token.strip(), "tg_chat_id": tg_chat.strip()}
    return client, engine, hub, notify, settings_path


def _send_bale(notify, text):
    if not (notify.get("bale_token") and notify.get("bale_chat_id")):
        return False
    try:
        import urllib.request
        import urllib.parse
        url = ("https://tapi.bale.ai/bot" + notify["bale_token"] + "/sendMessage")
        data = json.dumps({"chat_id": notify["bale_chat_id"],
                           "text": text[:3800]}).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as r:
            return bool(json.loads(r.read().decode()).get("ok"))
    except Exception:
        return False


def _send_tg(notify, text):
    if not (notify.get("tg_token") and notify.get("tg_chat_id")):
        return False
    try:
        import urllib.request
        url = ("https://api.telegram.org/bot" + notify["tg_token"] + "/sendMessage")
        data = json.dumps({"chat_id": notify["tg_chat_id"],
                           "text": text[:3800]}).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as r:
            return bool(json.loads(r.read().decode()).get("ok"))
    except Exception:
        return False


def notify_all(notify, text):
    ok = _send_bale(notify, text)
    ok2 = _send_tg(notify, text)
    return ok or ok2


def _fmt_scan(rows):
    L = ["🔄 چرخهٔ APEX (خودکار):"]
    for r in rows:
        if "error" in r:
            L.append(f"• {r['symbol']}: خطا {r['error']}")
            continue
        ex = ""
        if r.get("executed"):
            tag = "dry-run" if r.get("dry_run") else "زنده"
            ex = f" → سفارش {tag}"
            if r.get("reason"):
                ex += f" ({r['reason']})"
        elif r.get("reason"):
            ex = f" → {r['reason']}"
        L.append(f"• {r['symbol']} @ {r['price']:,.0f} | {r['bucket']} | "
                 f"سیگنال: {r['signal']}{ex}")
    return "\n".join(L)


class Events:
    """v9.3 — اعلان‌های ساختاری: نوع رخداد + کلید یکتا (ضد تکرار) + متن.

    رخدادها از منابع جدا جمع می‌شوند؛ «شروع توقف» فقط وقتی halt
    نسبت به آغاز چرخه تازه است (fix B2 — نه هر چرخه).
    """

    def __init__(self):
        self.items = []
        self._seen = set()

    def add(self, kind, key, text):
        if key in self._seen:
            return False          # ضد تکرار — هر رخداد یک اعلان
        self._seen.add(key)
        self.items.append({"kind": kind, "key": key, "text": text})
        return True


def _collect_events(engine, rows, actions, halt_before):
    """جمع رخدادهای اطلاع‌رسانی از یک چرخه — رخداد-محور نه شرط پراکنده."""
    ev = Events()
    # سفارش‌های اجراشدهٔ این چرخه
    executed = [r for r in rows if r.get("executed")]
    if executed:
        ev.add("orders_executed", "cycle_orders",
               _fmt_scan(rows))
    # شروع تازهٔ توقف مالی (فقط گذار false→true نسبت به آغاز چرخه)
    halt_after = (engine.state or {}).get("halt")
    if halt_after and halt_after != halt_before:
        info = (engine.state or {}).get("halt_info") or {}
        ev.add("risk_halt", f"halt_{halt_after}",
               "⛔ معامله خودکار متوقف شد: " +
               str(info.get("reason", halt_after)))
    # خروج‌ها (تأییدشده) این چرخه
    for a in actions:
        if a.get("action") in ("dryrun-exit", "exit-submitted"):
            ev.add("exit", f"exit_{a.get('oid')}",
                   f"🔁 خروج ارسال شد: {a.get('oid')} ({a.get('reason', '')})")
        if a.get("action") == "error":
            ev.add("exit_error", f"exiterr_{a.get('oid')}_{a.get('code')}",
                   f"⚠ خطای خروج {a.get('oid')}: {a.get('code')}")
    # ریسک-رد شدن ورودها
    for r in rows:
        if (r.get("reason") or "").startswith("risk:"):
            ev.add("risk_denied", f"rd_{r.get('symbol')}",
                   f"🛡 ورود {r.get('symbol')} رد شد: {r.get('reason')}")
    return ev.items


def _install_signal_channel(engine, notify):
    """v9.9.2 PHASE 13 — نصب کانال سیگنال روی engine.

    SignalRegistry جدا از مسیر پول؛ notifier = ارسال بله (و
    تلگرام به‌عنوان مسیر پشتیبان). خروجی state برنامهٔ آنلاین
    در state_dir/signal_state.json نوشته می‌شود و ژورنال کامل
    رخدادها در signal_journal.jsonl برای بررسی/اصلاح الگوریتم.
    """
    try:
        from signal_channel import SignalRegistry
        def _notify(text):
            if notify:
                notify_all(notify, text)
        reg = SignalRegistry(engine.state_dir, notifier=_notify)
        engine.signal_registry = reg
        engine.signal_notifier = _notify
        # win_rate اختیاری per-symbol از state انگین اگر موجود بود
        st = (engine.state or {}).get("signal_stats") or {}
        if isinstance(st, dict):
            engine._signal_stats = st
        return reg
    except Exception as e:
        print("⚠ کانال سیگنال نصب نشد:", e)
        return None


def run_once():
    client, engine, hub, notify, _sp = build_engine()
    _install_signal_channel(engine, notify)   # v9.9.2 PHASE 13
    halt_before = (engine.state or {}).get("halt")
    print("همگام‌سازی دیتاها…")
    hub.sync(assets=engine.cfg["assets"])
    print("اسکن سیگنال‌ها…")
    rows = engine.scan_once()
    for r in rows:
        print(" ", json.dumps(r, ensure_ascii=False)[:200])
    print("مدیریت پوزیشن‌های باز…")
    actions = engine.manage_positions()
    for a in actions:
        print(" ", json.dumps(a, ensure_ascii=False)[:160])
    # v9.3 — اعلان‌های رخداد-محور (شرط‌های پراکنده جای کلاس رویداد)
    ev = _collect_events(engine, rows, actions, halt_before)
    if notify:
        for e in ev:
            notify_all(notify, e["text"])
    # گزارش روزانه: در --once هر چرخه سر ساعت تنظیم‌شده چک می‌شود
    try:
        from daily_reporter import DailyReporter
        # v9.3 — fix B1: سازنده DailyReporter(client, state_dir, engine=…)
        rep = DailyReporter(client, engine.state_dir, engine=engine)
        rep.bale = None   # ارسال بله از همین runner (نه پولینگ)
        rep.telegram_send = lambda text: _send_tg(notify, text)
        now_h, now_m = rep.tehran_now().hour, rep.tehran_now().minute
        rh = int(getattr(rep, "report_h", 23))
        rm = int(getattr(rep, "report_m", 50))
        # اگر از ساعت گزارش گذشته و گزارش امروز ذخیره نشده → اجرا
        today = rep.tehran_now().strftime("%Y-%m-%d")
        import glob as _g
        already = _g.glob(os.path.join(
            getattr(rep, "daily_dir", os.path.join(engine.state_dir, "daily")),
            today + "_*.md"))
        if (now_h, now_m) >= (rh, rm) and not already:
            text = rep.run_now(demo=False)
            notify_all(notify, text)
    except Exception as e:
        print("⚠ گزارش روزانه:", e)
    print("✅ چرخهٔ تمام شد.")
    return rows


def run_status():
    client, engine, hub, notify, _sp = build_engine()
    hub.sync(assets=engine.cfg["assets"])
    print(hub.brief(engine=engine))
    try:
        from portfolio_advisor import PortfolioAdvisor
        print()
        print(PortfolioAdvisor(hub, engine).text_fa())
    except Exception as e:
        print("پورتفوی:", e)
    return 0


def run_probe():
    """v9.5 Phase24 — reconcile-probe فقط-خواندنی.

    تطابق دفتر داخلی با صرافی را «گزارش» می‌کند؛ هیچ سفارش ثبت/
    لغو/بستن ارسال نمی‌شود و state تغییر نمی‌کند. برای راستی‌آزمایی
    زندهٔ امن پس از restart / بازسازی وضعیت.
    """
    client, engine, hub, notify, _sp = build_engine()
    out = engine.reconcile_probe()
    print("═" * 58)
    print("reconcile-probe (فقط-خواندنی — هیچ سفارشی ارسال نشد)")
    print("═" * 58)
    for oid, v in sorted(out["orders"].items()):
        mark = "⚠" if oid in out["mismatch"] else \
            "?" if oid in (out.get("unverified") or []) else "•"
        print(f" {mark} سفارش {oid}: {v}")
    for pid, v in sorted(out["positions"].items()):
        print(f" • پوزیشن {pid}: {v}")
    if not out["orders"] and not out["positions"]:
        print(" (دفتری برای تطابق نیست — همه paper/skip)")
    print("─" * 58)
    unverified = out.get("unverified") or []
    if unverified:
        print(f"? راستی‌آزمایی‌نشده {len(unverified)} رکورد (وضعیت"
              f" نامعلوم/خطای پوزیشن): {', '.join(unverified)}")
    if out["mismatch"]:
        print(f"⚠ اختلاف {len(out['mismatch'])} رکورد (رد/لغو بی-پرشدگی،"
              f" اختلاف پرشدگی، یا پوزیشن بسته): "
              f"{', '.join(out['mismatch'])}")
        print("  → چرخهٔ عادی reconcile آن‌ها را می‌بندد؛ اینجا فقط گزارش شد.")
    if not out["mismatch"] and not unverified:
        print("✓ ناهماهنگی: هیچ")
    return 0 if out["ok"] else 2


def run_daemon():
    client, engine, hub, notify, settings_path = build_engine()
    _install_signal_channel(engine, notify)   # v9.9.2 PHASE 13
    interval = max(5, int(engine.cfg.get("scan_interval_min", 30))) * 60
    # ربات بله برای دستورهای گفت‌وگویمی
    bale = None
    if notify.get("bale_token") and notify.get("bale_chat_id"):
        try:
            from bale_bot import BaleBot
            bale = BaleBot(client, engine, hub, settings_path, mock=False)
            bale.start()
            print("ربات بله روشن شد (پولینگ).")
        except Exception as e:
            print("⚠ بله شروع نشد:", e)
    engine.on_halt = lambda kind, reason: notify_all(
        notify, f"⛔ توقف خودکار معامله ({kind}): {reason} — خودکار خاموش شد.")
    engine.start()
    print(f"daemon: اسکن هر {interval // 60} دقیقه — Ctrl+C برای خروج.")
    try:
        while True:
            import time
            time.sleep(3600)
    except KeyboardInterrupt:
        print("خروج…")
        engine.stop()
        if bale:
            bale.stop()
    return 0


def run_resolve_recovery():
    """v9.6 فاز ۶ (§5 ممیزی) — فرایند رسمی حل قفل Recovery از CLI.

    گام‌ها: probe سفارش‌های نامعلوم با client_order_id → تطبیق
    پوزیشن‌ها → ثبت سند (recovery_resolution) → پاک‌کردن sentinelها
    فقط با صفر ابهام/اختلاف. خروج با کد 0 فقط اگر resolved.
    """
    client, engine, hub, notify, _sp = build_engine()
    out = engine.resolve_recovery(resolved_by="cli")
    print("═" * 58)
    print("resolve-recovery (فرایند رسمی تعیین‌تکلیف قفل)")
    print("═" * 58)
    print(f" • سفارش‌های بررسی‌شده: {out.get('checked_orders', 0)}")
    print(f" • رفع‌شده: {len(out.get('cleared') or [])}"
          + (f" → {', '.join(out['cleared'][:8])}" if out.get('cleared') else ""))
    if out.get("unknown_orders"):
        print(f" ⚠ نامعلوم باقی‌مانده: {', '.join(out['unknown_orders'])}")
    if out.get("position_mismatches"):
        print(f" ⚠ اختلاف پوزیشن: {', '.join(out['position_mismatches'])}")
    if out.get("unverified"):
        print(f" ⚠ راستی‌آزمایی‌نشده: {', '.join(out.get('unverified'))}")
    if out.get("remaining"):
        print(f" ⚠ قفل باقی‌مانده: {', '.join(out['remaining'][:8])}")
    print("─" * 58)
    if out.get("resolved"):
        print("✅ قفل بازیابی برداشته شد — ورود جدید باز است")
        print("   سند تعیین‌تکلیف در جدول recovery_resolution ثبت شد")
        return 0
    print("⛔ هنوز ابهام/اختلاف هست — ورود جدید قفل می‌مانَد")
    print("   (probe با client_order_id / تطبیق پوزیشن / تعیین تکلیف دستی)")
    return 1


def main():
    ap = argparse.ArgumentParser(description="APEX v9 headless runner")
    ap.add_argument("--once", action="store_true", help="یک چرخهٔ کامل و خروج")
    ap.add_argument("--daemon", action="store_true", help="اجرای ۲۴/۷ محلی")
    ap.add_argument("--status", action="store_true", help="فقط وضعیت/پورتفوی")
    ap.add_argument("--probe", action="store_true",
                    help="reconcile-probe فقط-خواندنی (بدون سفارش)")
    ap.add_argument("--resolve-recovery", action="store_true",
                    help="فرایند رسمی حل قفل بازیابی (probe→تطبیق→سند)")
    a = ap.parse_args()
    if a.once:
        run_once()
    elif a.status:
        sys.exit(run_status())
    elif a.probe:
        sys.exit(run_probe())
    elif a.resolve_recovery:
        sys.exit(run_resolve_recovery())
    elif a.daemon:
        sys.exit(run_daemon())
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
