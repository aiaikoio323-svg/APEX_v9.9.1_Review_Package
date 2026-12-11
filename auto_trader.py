#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9 — موتور معامله خودکار: پل سیگنال APEX → سفارش نوبیتکس، منقّط به ویزارد کاربر.

جدید v9 (علاوه بر v8):
  - ویزارد ۵-گامی: دارایی‌ها / بودجه (USDT|IRT یا کل موجودی) / مجوز نوع معامله
    (اسپات خرید/فروش، تعهدی خرید/فروش) / افق معامله‌گری (ساعتی→بلندمدت→نامحدود)
    / حداکثر ضرر (کل + روزانه) — همهٔ سقف‌ها غیرقابل‌تجاوز.
  - سایز سفارش: min(رisk-مدار APEX، سقف ٪ بودجه ویزارد) + چک موجودی واقعی کیف.
  - توقف خودکار: ضرر کل ≥ سقف ویزارد → خاموشی خودکار + اطلاع بله/ژورنال؛
    ضرر روزانه ≥ سقف روز → توقف تا پایان امروز (فردا خودکار برمی‌گردد).
  - فروش از موجودی: سیگنال فروش روی داراییِ موجود در کیف → سفارش sell کل/بخشی
    از موجودی واقعی (نه شورت خالی).
  - last_cards: هر اسکن کارت‌ها را نگه می‌دارد (GUI/بله/مشاور پورتفوی مصرف می‌کنند).
  - خروج اسپات درست: بازگشت به dst درست بازار (rls/usdt) نه همیشه usdt.

جریان سیگنال (عین v4.1، بدون تغییر منطق):
  کندل افق انتخابی → analyze با پارامترهای افق → تریگر دونچیان/ATR + گیت EMA200.

حفاظ‌ها (غیرقابل‌تجاوز):
  - dry_run پیش‌فرض روشن؛ سقف ریسک هر معامله؛ سقف پوزیشن باز؛ سقف exposure؛
    سقف ارزش هر سفارش از بودجه؛ گرد‌سازی رسمی؛ حداقل ارزش سفارش بازار.
  - هر خطای API → ژورنال، بدون retry پشت‌سرهمی (ضد DuplicateOrder).
  - ژورنال JSON-lines همهٔ رویدادها + baseline دارایی برای محاسبهٔ ضرر کل.
"""
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from nobitex_client import (APEX_NOBITEX_MARKETS, NobitexAPIError,
                            NobitexClient, NobitexUnknownOrder)
from apex_core_v4 import PARAMS, BASE_STOPS, analyze, freshness, read_csv_ohlcv
from signal_channel import build_signal_from_card   # v9.9.2 PHASE 13
import wizard as WZ
import execution_sm as ESM          # v9.3 — ماشین حالت اجرا

DAY_MS = 86_400_000


class TradeEngine:
    def __init__(self, client: NobitexClient, state_dir, cfg=None):
        self.client = client
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.journal_path = os.path.join(state_dir, "engine_journal.jsonl")
        # v9.8.1 (ممیزی دوم P0-6) — منبع حقیقت واحد: apex_config.
        # قبلاً سه مسیر اجرا سه پیش‌فرض متفاوت داشتند (۲/۳ پوزیشن،
        # ۴/۷ نماد). اکنون TradeEngine/Runner/Terminal همگی از
        # apex_config.DEFAULTS می‌خوانند؛ هیچ پیش‌فرضی اینجا هاردکد نیست.
        import apex_config as _AC
        self.cfg = dict(_AC.DEFAULTS)
        # اعتبارسنجی سخت‌گیرانه: پیکربندی نامعتبر → fail-fast
        _AC.validate(self.cfg)
        self.cfg.update({
            # ── ویزارد v9 (پیش‌فرض = DEFAULTS ویزارد)
            "budget_currency": "USDT",    # USDT | IRT
            "budget_mode": "fixed",       # fixed | all
            "budget_amount": 100.0,
            "max_order_pct": 25.0,        # سقف ارزش هر سفارش ٪ از بودجه
            "permissions": ["spot_buy", "spot_sell"],
            "horizon": "daily",
            "horizon_res": "D", "entry_n": 24, "exit_n": 18,
            "s_entry_n": 8, "s_exit_n": 12,
            "max_total_loss_pct": 10.0,
            "daily_loss_limit_pct": 5.0,
            "max_fresh_h": 24.0,      # v9.1: کندل کهنه‌تر از این → معامله نه
            "fee_pct": 0.001,         # v9.1: کارمزد paper (۰.۱٪ هر سمت)
            "funding_rate_hour": 0.00005,  # v9.2 — P1-5: فاندینگ ساعتی margin
        })
        # پیکربندی کاربر (cfg) — اعتبارسنجی دوسطحی v9.8.1:
        # ۱) ساختار (نماد ناشناخته/مقادیر خارج محدوده) همیشه fail-fast
        # ۲) سیاست‌های live (مارجین/حالت اجرایی) فقط وقتی dry_run=False
        #    بسته می‌شوند — تست‌های ESM مارجین با mock مجازند Engine
        #    بسازند؛ live واقعی (dry_run=False) هرگز.
        if cfg:
            self.cfg.update(cfg)
            # v9.8.1 — دو سطح: ساخت همیشه ساختاری؛ سیاست live در
            # «مسیر پول» (execution_service submit) بسته می‌شود تا
            # تست‌های ESM مارجین با mock ممکن بمانند و live واقعی
            # مارجین همچنان غیرقابل‌اجرا باشد.
            _AC.validate_struct(self.cfg)
        # v9.8.1 (P0-6) — هش پیکربندی در ساخت Engine ثبت می‌شود
        # (ممیزی: «Hash و نسخهٔ Config هنگام شروع موتور ثبت شود»)
        self._config_hash = _AC.config_hash(self.cfg)
        # v9.8.1 (P0-1) — نمادهای بستهٔ گیت تهران (fail-closed)
        self._tehran_closed = set()
        self.state = {"open": {}, "history": [], "last_cards": {},
                      "halt": None, "day_pnl": {}, "baseline": None,
                      # v9.9 PHASE 8 — hash پیکربندی در state (ماندگار)
                      "config_hash": self._config_hash}
        self._lock = threading.RLock()
        self._entry_lock = threading.Lock()   # v9.2 — P1-4: اتمیک ورود
        self._equity_ok = True     # v9.4 Phase14 (P0-3) — زنده تا ابطال
        self._stop = threading.Event()
        self._thread = None
        self._wallets_cache = None      # [(cur, balance, wtype)]
        self._wallets_ts = 0.0
        self.on_halt = None             # callback اطلاع‌رسانی (بله/تلگرام)
        # v9.9.2 PHASE 13 — کانال سیگنال (اختیاری؛ apex_runner
        # نصبش می‌کند). جدا از مسیر پول: None → بسته.
        self.signal_registry = None
        self.signal_notifier = None
        self._signal_stats = {}        # win_rate اختیاری per-symbol
        # v9.3 Stabilization — سرویس‌ها: ریسک مستقل + ledger رخداد
        from services.risk_engine import RiskEngine
        from persistence.store import Store
        self.risk = RiskEngine(self.cfg, self.state, self.log)
        self.store = Store(state_dir, journal=self.log)
        # v9.6 فاز ۶ (§7 ممیزی) — گیت Live مرکزی: APEX_LIVE_ENABLED
        # در «ساخت Engine» اعمال می‌شود (نه فقط Runner) — دورزدن GUI
        # ممکن نیست؛ بدون env، dry_run قفل می‌شود (fail-safe).
        if not self.cfg.get("dry_run", True) and \
                os.environ.get("APEX_LIVE_ENABLED") != "1":
            self.log("live_gate_engine",
                     why="APEX_LIVE_ENABLED != 1 → paper اجباری")
            self.cfg["dry_run"] = True
        # v9.6 P0-4 (ممیزی) — قرنطینهٔ Ledger → fail-closed واقعی:
        # دیتابیس تازه با دفتر نامعلوم یعنی «معامله ممنوع»؛ این
        # وضعیت به RiskEngine هم می‌رسد (rebind پایین‌تر). قبل از آن
        # دسترسی، درخواست همان intent_id قبلی توسط DB خالی پذیرفته
        # می‌شد — بازتولید ممیز.
        if self.store.ledger_quarantined():
            self.state.setdefault("recovery", {})
            self.state["recovery"]["__ledger_quarantined__"] = {
                "reason": "ledger_corrupt_quarantined",
                "t": time.time()}
            self.log("ledger_quarantined_fail_closed")
        # v9.6 P1-1 (ممیزی) — engine lease: دو TradeEngine روی یک
        # state_dir هم‌زمان ممنوع. برنده: ادامه؛ بازنده: fail-closed
        # قفل recovery (نه کرش) — dedup intent آخرین خط دفاع است،
        # نه اولین. lease با heartbeat در scan زنده می‌ماند.
        self._lease_owner = "engine-" + uuid.uuid4().hex[:12]
        got, prev_owner = self.store.acquire_engine_lease(
            self._lease_owner)
        if not got:
            self.state.setdefault("recovery", {})
            self.state["recovery"]["__engine_lease__"] = {
                "reason": "another_engine_alive",
                "owner": prev_owner, "t": time.time()}
            self.log("engine_lease_conflict", owner=prev_owner,
                     action="fail-closed")
        self._load_state()
        self.risk.rebind(self.state, why="load_state")
        # v9.4 Phase7 (F7) — بازیابی startup (Phase-12): رکوردهای
        # ENTRY_SUBMITTED در ledger که دفتر را ندارد (کرش بین ثبت
        # و save_state) → order_status با client_order_id → ادامهٔ
        # ESM یا RECOVERY_REQUIRED. بدون این، سفارش live یتیم روی
        # صرافی می‌مانَد و هیچ‌کس reconcile نمی‌کند.
        try:
            self._startup_recovery()
        except Exception as e:            # بازیابی نباید startup را بکشد
            self.log("startup_recovery_error", err=str(e))
            # v9.4 Phase22 (P0-3 ممیزی) — Fail Closed: شکست بازیابی
            # فقط log نمی‌شود؛ قفل بازیابی مهر می‌خورد تا ورود جدید
            # (خودکار/دستی) مسدود شود و مدیریت پوزیشن‌های باز ادامه
            # یابد. رفع فقط با resolve صریح/بازیابی موفق بعدی.
            with self._lock:
                rec = self.state.setdefault("recovery", {})
                rec["__startup__"] = {
                    "reason": "startup_recovery_failed",
                    "err": str(e), "t": time.time()}
                self._save_state()
            self.log("recovery_fail_closed", scope="startup")

    # ───────────────────────── ژورنال و state
    def log(self, kind, **kw):
        rec = {"t": datetime.now(timezone.utc).isoformat(),
               "kind": kind, **kw}
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def _load_state(self):
        p = os.path.join(self.state_dir, "engine_state.json")
        loaded = None
        if os.path.exists(p):
            try:
                loaded = json.load(open(p, encoding="utf-8"))
            except Exception:
                # v9.5 Phase23 — JSON خراب: بکاپ چرخشی ledger
                try:
                    from persistence.store import load_json
                    loaded = load_json(p, None)
                except Exception:
                    loaded = None
        if loaded is None and getattr(self, "store", None):
            # v9.5 Phase23 (P1 ممیزی §6.1) — JSON گم/ناخوانا:
            # بازسازی از Ledger (snapshot → intents)؛ در نبود هر دو
            # اگر ledger رخداد دارد ولی وضعیت بازسازی‌نشده → قفل
            # fail-closed (وضعیت مالی نامعلوم). ledger خالی = اجرای
            # نخست واقعی → شروع تازه.
            rebuilt, source = self.store.rebuild_state()
            if rebuilt is not None:
                loaded = rebuilt
                with self._lock:
                    rec = loaded.setdefault("recovery", {})
                    rec["__state_rebuild__"] = {
                        "reason": f"state_rebuilt_from_{source}",
                        "t": time.time()}
                self.log("state_rebuilt_from_ledger", source=source,
                         open_oids=sorted(loaded.get("open") or {}))
            elif self.store.events(limit=1):
                self.log("state_missing_ledger_present")
                loaded = {}
                with self._lock:
                    rec = loaded.setdefault("recovery", {})
                    rec["__state_missing__"] = {
                        "reason": "state_lost_ledger_present",
                        "t": time.time()}
        if loaded is not None:
            # v9.7 (ممیزی دوم P0-R1) — قفل‌های Recovery ماندگارند:
            # قبلاً self.state = loaded کل دیکشنری را جایگزین می‌کرد
            # و قفل‌های قرنطینه/lease/استارتاپِ همین اجرا (که قبل
            # از _load_state مهر خورده‌اند) را می‌ریخت — بازتولید
            # ممیز: SQLite خراب + state سالم → قفل حذف می‌شد.
            # اکنون: state بارگذاری‌شده «ادغام» می‌شود، نه جایگزین؛
            # کلیدهای قفل (__…) هرگز بازنویسی نمی‌شوند.
            locks = {k: v for k, v in
                     (self.state.get("recovery") or {}).items()
                     if k.startswith("__")}
            loaded_rec = loaded.get("recovery") or {}
            merged_rec = {**loaded_rec, **locks}   # قفل این اجرا برنده
            loaded["recovery"] = merged_rec
            self.state = loaded
            self.state.setdefault("open", {})
            self.state.setdefault("history", [])
            self.state.setdefault("last_cards", {})
            self.state.setdefault("day_pnl", {})
            self.state.setdefault("halt", None)
            self.state.setdefault("baseline", None)
            self.state.setdefault("manual_recent", [])
            # v9.4 Phase1 (F1/F6) — قفل بازیابی ماندگار است؛
            # باز شدن مجدد برنامه قفل را رفع نمی‌کند (فقط
            # resolve صریح/بسته‌شدن تأییدشده).
            self.state.setdefault("recovery", {})
            if locks:
                self.log("recovery_locks_preserved",
                         locks=sorted(locks))

    def _save_state(self):
        p = os.path.join(self.state_dir, "engine_state.json")
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        # v9.5 Phase23 (P1 ممیزی §6.1) — منبع قطعی دوم: snapshot
        # وضعیت در ledger meta (تراکنشی). اگر JSON گم/خراب شد،
        # rebuild_state از همین snapshot وضعیت کامل برمی‌گرداند.
        try:
            if getattr(self, "store", None):
                self.store.save_state_snapshot(self.state)
        except Exception as e:
            self.log("state_snapshot_error", err=str(e))

    def _startup_recovery(self):
        """v9.4 Phase7 (F7) — بازیابی رکوردهای کرش‌شده از ledger.

        store.recover(state["open"]) رکوردهای ENTRY_SUBMITTED ثبت‌شده
        در ledger را می‌دهد که دفتر ندارد (کرش بین ثبت esm و
        save_state). برای هر missing:
          ۱) رکورد seed از payload آخرین رخداد → state["open"]
          ۲) order_status با api_id → Filled/فعال/رد:
             Filled → همان چرخهٔ _reconcile_orders استقرار می‌کند؛
             ناموفق/نامعلوم → RECOVERY_REQUIRED (fail-closed) + آلارم.
        idempotent: رکورد که در open است دوباره ساخته نمی‌شود.
        """
        try:
            missing = self.store.recover(self.state.get("open") or {}) \
                if getattr(self, "store", None) else []
        except Exception as e:
            self.log("startup_recover_error", err=str(e))
            # v9.4 Phase22 (P0-3 ممیزی) — return خام = fail-open؛
            # دفتر/لجر خوانده نشد و ابهام واقعی وجود دارد → قفل
            # fail-closed ورود جدید تا resolve صریح.
            with self._lock:
                rec = self.state.setdefault("recovery", {})
                rec["__startup__"] = {
                    "reason": "ledger_recover_failed",
                    "err": str(e), "t": time.time()}
                self._save_state()
            self.log("recovery_fail_closed", scope="ledger_recover")
            return
        # v9.4 Phase15 (P0-1) — intent های UNKNOWN از لجر: سفارش
        # که ارسال شد ولی پاسخش گم شد (تایم‌اوت/کرش). تا reconcile
        # نشده، ورود جدید ممنوع (قفل بازیابی) — ضد سفارش تکراری.
        # v9.5.1 P0-2 (ممیزی) — «همهٔ intentهای غیرنهایی» قفل
        # می‌شوند: PENDING_SEND/SENT/ORDER_UNKNOWN. سناریوی کرش
        # بین record_intent و _save_state (پنجرهٔ PENDING_SEND)
        # قبلاً بی‌پوشش بود — سفارش ممکن بود روی صرافی باشد ولی
        # دفتر هیچ ردی نداشت و reconcile آن را هرگز نمی‌دید.
        # v9.6 P0-3 (ممیزی) — قفل کردن ممنوعیت تکرار را می‌گیرد؛
        # اما Recovery واقعی است: هر intent نامعلوم همین‌جا با
        # client_order_id probe می‌شود (api_id نبود → جست‌وجوی
        # شناسهٔ داخلی). یافته → استقرار مسیر عادی؛ نامعلوم → قفل.
        try:
            unfinal = self.store.intents_in_state(
                *self.store.INTENT_UNFINALIZED) \
                if getattr(self, "store", None) else []
        except Exception:
            unfinal = []
        still_unknown = []
        for it in unfinal or []:
            oid = it.get("oid")
            if not oid:
                continue
            view, api_id = self.probe_order_by_client_id(
                oid, it.get("api_id"))
            if view is None:
                still_unknown.append(it)   # ابهام واقعی — قفل
                continue
            if api_id and not it.get("api_id"):
                try:
                    self.store.set_intent_state(oid, "SENT",
                                                api_id=api_id,
                                                detail="probe_linked")
                except ValueError:
                    self.log("intent_probe_link_skip", oid=oid,
                             err="duplicate-key")
            # سفارش بسته/لغو قطعی → نهایی‌سازی، بدون قفل
            if view["filled"] <= 0 or view["state"] == "CLOSED":
                self._finalize_intent(
                    oid, "CANCELED" if view["filled"] <= 0
                    else "CLOSED", api_id=api_id,
                    detail="startup_probe_resolved")
                continue
            # زنده/پرشده — seed به open تا مسیر استاندارد ادامه دهد
            if oid not in (self.state.get("open") or {}):
                with self._lock:
                    self.state["open"][oid] = {
                        "symbol": it.get("symbol") or "BTCUSDT",
                        "market": it.get("market") or "BTCUSDT",
                        "signal": "LONG" if it.get("side") in
                        ("buy", "LONG") else "SHORT",
                        "price": float(it.get("price") or 0) or None,
                        "amount": float(it.get("amount") or 0),
                        "order_amount": float(it.get("amount") or 0),
                        "filled": float(view.get("filled") or 0),
                        "value": float(it.get("notional") or 0),
                        "dst": "usdt" if (it.get("market") or "")
                        .upper().endswith("USDT") else "rls",
                        "mode": it.get("mode") or "spot",
                        "leverage": int(it.get("leverage") or 1),
                        "stop_px": it.get("stop_px"),
                        "api_id": api_id or it.get("api_id"),
                        "dry_run": False,
                        "t": float(it.get("t") or time.time()),
                        "esm": ESM.ENTRY_SUBMITTED,
                        "recovered": True,
                    }
                    self._save_state()
                self.log("startup_probe_seeded", oid=oid,
                         api_id=api_id or it.get("api_id"),
                         filled=view.get("filled"))
        if still_unknown:
            with self._lock:
                rec = self.state.setdefault("recovery", {})
                for it in still_unknown:
                    oid = it.get("oid")
                    if oid and oid not in rec and \
                            oid not in (self.state.get("open") or {}):
                        rec[oid] = {
                            "reason": "intent_unfinalized:"
                                      + str(it.get("state")),
                            "intent": it, "t": time.time()}
                self._save_state()
            self.log("unfinalized_intents_locked",
                     oids=[i.get("oid") for i in still_unknown],
                     states=[str(i.get("state")) for i in still_unknown])
        for m in missing or []:
            oid = m.get("oid")
            if not oid or oid in self.state["open"]:
                continue
            last = m.get("last") or {}
            with self._lock:
                self.state["open"][oid] = {
                    "symbol": last.get("symbol") or "BTCUSDT",
                    "market": last.get("market") or "BTCUSDT",
                    "signal": last.get("signal") or "LONG",
                    "price": float(last.get("price") or 0),
                    "amount": float(last.get("order_amount")
                                    or last.get("amount") or 0),
                    "order_amount": float(last.get("order_amount")
                                          or last.get("amount") or 0),
                    "filled": float(last.get("filled") or 0),
                    "value": float(last.get("price") or 0) *
                    float(last.get("order_amount")
                          or last.get("amount") or 0),
                    "mode": last.get("mode") or self.cfg.get("mode",
                                                             "spot"),
                    "dst": last.get("dst") or "usdt",
                    "stop_px": last.get("stop_px"),
                    "api_id": last.get("api_id"),
                    "t": time.time(),
                    "esm": ESM.ENTRY_SUBMITTED,
                    "recovered": True,
                }
                self._save_state()
            self.log("startup_recovered", oid=oid,
                     api_id=last.get("api_id"))
            # پرسش وضعیت سفارش یتیم — fail-closed
            api_id = last.get("api_id")
            verified = False
            if api_id:
                try:
                    # v9.4 Phase10 (adaptor) — پارس واحد
                    from services import exchange_adaptor as AD
                    r = self.client.order_status(order_id=api_id)
                    v = AD.parse_order_status(r)
                    if v["state"] == AD.ORDER_CLOSED or v["filled"] > 0:
                        verified = True    # reconcile استقرار را می‌گیرد
                        self.log("startup_recovery_verified", oid=oid,
                                 status=AD.raw_status_str(r))
                except NobitexAPIError as e:
                    self.log("startup_recovery_status_error", oid=oid,
                             code=e.code, msg=e.message)
            if not verified:
                self._recovery_lock(oid, self.state["open"][oid],
                                    "startup_unverified_orphan")


    # ───────────────────────── کنترل کاربر (روشن/خاموش)
    def set_auto_trade(self, on: bool):
        with self._lock:
            # اگر توقف ضرر فعال است، روشن‌کردن دوباره خودکار مجاز نیست مگر ریست صریح
            if on and self.state.get("halt") == "total_loss":
                self.log("auto_trade_blocked", why="halt_total_loss")
                return False
            self.cfg["auto_trade"] = bool(on)
            self.log("auto_trade_switch", on=bool(on), dry_run=self.cfg["dry_run"],
                     mode=self.cfg["mode"])
            return self.cfg["auto_trade"]

    def reset_halt(self):
        """ریست دستی توقف ضرر (GUI) — با احتیاط."""
        with self._lock:
            self.state["halt"] = None
            self.state["baseline"] = None
            self._save_state()
        self.log("halt_reset")
        return True

    def set_dry_run(self, on: bool):
        with self._lock:
            self.cfg["dry_run"] = bool(on)
            self.log("dry_run_switch", on=bool(on))
        return self.cfg["dry_run"]

    def update_cfg(self, **kw):
        with self._lock:
            self.cfg.update(kw)
            self.log("cfg_update", **kw)
        return self.cfg

    def apply_wizard(self, w, equity_usdt=None):
        """اعمال ویزارد اعتبارسنجی‌شده → cfg موتور (auto_trade/dry_run دست‌نخورده)."""
        w2, errs = WZ.validate(w)
        if errs:
            return errs
        patch = WZ.engine_cfg_from_wizard(w2, equity_usdt)
        self.update_cfg(**patch)
        return []

    # ───────────────────────── کیف‌های واقعی (کش کوتاه)
    def wallets(self, max_age=60):
        """[(cur, balance, wtype)] — فقط موجودی > صفر، کش ۶۰ ثانیه‌ای."""
        now = time.time()
        if self._wallets_cache and now - self._wallets_ts < max_age:
            return self._wallets_cache
        try:
            ws = []
            for wtype in ("spot", "margin"):
                r = self.client.wallets_list(wtype=wtype)
                for w in (r.get("wallets") or []):
                    try:
                        bal = float(w.get("balance") or 0)
                    except (TypeError, ValueError):
                        continue
                    cur = (w.get("currency") or "").strip().lower()
                    if bal > 0:
                        ws.append((cur, bal, wtype))
            self._wallets_cache = ws
            self._wallets_ts = now
            return ws
        except NobitexAPIError:
            return self._wallets_cache or []

    def _wallet_balance(self, cur, wtype=None):
        cur = cur.lower()
        for c, bal, wt in self.wallets():
            if c == cur and (wtype is None or wt == wtype):
                return bal
        return 0.0

    # ───────────────────────── بودجه و equity
    def _usdtirt(self):
        try:
            r = self.client.market_stats(src="usdt", dst="rls")
            st = (r.get("stats") or {}).get("usdt-rls", {})
            rate = float(st.get("latest") or 0)
            # v9.4 Phase3 (F3) — سن نرخ ثبت می‌شود تا گیت stale_rate
            # (execution_service) بتواند نرخ کهنه را رد کند
            if rate > 0:
                with self._lock:
                    self.state["usdtirt_t"] = time.time()
            return rate
        except (NobitexAPIError, ValueError, TypeError):
            return 0.0

    def budget_usdt(self):
        """بودجهٔ ویزارد به USDT — کل موجودی یا مقدار ثابت."""
        cur = self.cfg.get("budget_currency", "USDT")
        amt = float(self.cfg.get("budget_amount") or 0)
        if self.cfg.get("budget_mode") == "all":
            total = 0.0
            usdtirt = self._usdtirt()
            for c, bal, _wt in self.wallets():
                if c == "usdt":
                    total += bal
                elif c == "rls" and usdtirt:
                    total += bal / usdtirt
                else:
                    p = self._price_usdt_of(c)
                    if p:
                        total += p * bal
            if total > 0:
                return total
        # ثابت
        if cur == "USDT":
            return amt
        usdtirt = self._usdtirt()
        return amt / usdtirt if usdtirt else 0.0

    def _equity(self):
        """v9.4 Phase14 (P0-3) — equity واقعی یا توقف.

        مقدار فرضی ۱۰۰۰۰$ فقط برای paper/backtest مجاز است؛ در live،
        equity ناموجود (کیف ناخوانا/نرخ گم) باید ورود جدید را متوقف
        کند نه اینکه سایز سفارش را از سرمایه‌ای که نداریم بگیرد.
        خروج: _equity_ok=False → گیت‌های ورود رد می‌کنند.
        """
        if self.cfg["equity_override"]:
            return float(self.cfg["equity_override"])
        b = self.budget_usdt()
        if b > 0:
            return b
        if self.cfg.get("dry_run"):
            return 10000.0          # paper: شبیه‌سازی با سرمایهٔ فرضی
        self._equity_ok = False
        self.log("equity_unavailable", action="no_new_entries",
                 hint="equity واقعی صفر/ناموجود — سایز محاسبه نمی‌شود")
        return 0.0

    # ───────────────────────── حفاظ حد ضرر روی صرافی (v9.2 — P0-4)
    def _place_exchange_stop(self, nb, sig, amount, stop_px, mode):
        """ثبت حد ضرر stop-market مستقل روی صرافی در لحظهٔ ورود.

        اگر برنامه متوقف شود یا ارتباط قطع شود، استاپ روی صرافی زنده
        می‌ماند. خطا → None + ژورنال (ورود ادامه می‌یابد؛ موتور داخلی
        هم هر اسکن استاپ را چک می‌کند — این لایهٔ دوم است).
        """
        if not stop_px or not amount:
            return None
        # v9.9 PHASE 6 — پوزیشن paper: گاردِ صرافی واقعی بی‌معنی
        # است (هیچ سفارشی روی صرافی نیست). گارد داخلی موتور همان
        # چک استاپ هر اسکن است؛ id داخلی PG برای ردیابی ثبت
        # می‌شود و هیچ endpoint جهش صدا نمی‌شود.
        if self.cfg.get("dry_run"):
            gid = "PG" + uuid.uuid4().hex[:10]
            self.log("stop_guard_paper_internal", side=(
                "sell" if sig == "LONG" else "buy"),
                stop_price=stop_px, amount=amount, api_id=gid,
                mode=mode)
            return gid
        side = "sell" if sig == "LONG" else "buy"
        try:
            if mode == "margin":
                r = self.client.margin_add_order(
                    side, nb["src"], nb["dst"], amount, None,
                    execution="stop_market", stop_price=stop_px,
                    leverage=self.cfg["leverage"],
                    client_order_id=("G" + uuid.uuid4().hex[:10]))
            else:
                r = self.client.spot_add_order(
                    side, nb["src"], nb["dst"], amount, None,
                    execution="stop_market", stop_price=stop_px,
                    client_order_id=("G" + uuid.uuid4().hex[:10]))
            # v9.4 Phase10 (adaptor) — id از آداپتور واحد (فرض O1)
            from services import exchange_adaptor as ADG
            gid = ADG.parse_order_id(r)
            if gid:
                self.log("stop_guard_placed", market=nb["market"], side=side,
                         stop_price=stop_px, amount=amount, api_id=gid,
                         mode=mode)
            return gid
        except NobitexAPIError as e:
            self.log("stop_guard_error", market=nb["market"], code=e.code,
                     msg=e.message)
            return None

    def _find_position_id(self, p):
        """v9.4 (F6) — هویت سختگیرانهٔ موقعیت تعهدی.

        بازگشت: (pid, status) که status یکی از:
          "ok"       → دقیقاً یک تطبیق یک‌به‌یک (نماد+جهت+مقدار دقیق)
          "none"     → هیچ تطبیق (موقعیت روی صرافی نیست)
          "ambiguous"→ بیش از یک کاندید — انتخاب ممنوع (بستن پوزیشن غلط)
          "unverified"→ دادهٔ صرافی ناقص/خطا

        «تطبیق تقریبی» (±۱٪ مقدار v9.2) به‌عنوان مرجع هویت حذف شد:
        چند موقعیت هم‌مقدار → ambiguous → RECOVERY_REQUIRED.
        جهت (isClosed/نوع سفارش) اگر صرافی بدهد اعمال می‌شود؛
        تطبیق فقط با «همهٔ صفات موجود» معتبر است، نه حدس.
        """
        try:
            nb = self._symbol_nobitex(p.get("symbol") or "")
            src = (nb or {}).get("src")
            want = float(p.get("amount") or p.get("filled") or 0)
            if want <= 0:
                return None, "unverified"
            # 0) pid ثبت‌شده → تأیید مستقیم همان pid از position_status؛
            # معتبرترین مرجع (مستقل از صفحه‌بندی/فیلتر positions_list)
            known = p.get("position_id")
            if known is not None:
                try:
                    # v9.4 Phase10 (adaptor) — پارس واحد
                    from services import exchange_adaptor as AD
                    ps = self.client.position_status(int(known))
                    v = AD.parse_position_status(ps)
                    if v["state"] not in (AD.POSITION_CLOSED,):
                        return int(known), "ok"
                except (NobitexAPIError, TypeError, ValueError):
                    pass          # خطای وضعیت → ادامه با positions_list
            cands = []
            for pos in (self.client.positions_list(src=src,
                                                    status="active")
                        .get("positions") or []):
                pid = pos.get("id") or pos.get("positionId")
                if pid is None:
                    continue
                try:
                    amt = float(pos.get("openAmount") or
                               pos.get("amount") or 0)
                except (TypeError, ValueError):
                    continue
                # صفات موجود همه باید بخورند؛ مقدار دقیقاً (نه ≈)
                if abs(amt - want) <= max(1e-12, amt * 1e-6):
                    side = (pos.get("isClosed") is None
                            and True or not pos.get("isClosed"))
                    if side:
                        cands.append(pid)
            if len(cands) == 1:
                return cands[0], "ok"
            if not cands:
                return None, "none"
            return None, "ambiguous"
        except (NobitexAPIError, AttributeError, ValueError):
            return None, "unverified"

    def _cancel_order_safe(self, api_id):
        """لغو سفارش حد ضرر صرافی هنگام خروج موتور (خطا → ژورنال، بی‌صدا)."""
        if not api_id:
            return False
        # v9.9 PHASE 6 — گارد paper داخلی (PG-*) لغو API ندارد؛
        # فقط ژورنال (هیچ سفارشی روی صرافی نیست)
        if str(api_id).startswith("PG"):
            self.log("stop_guard_canceled", api_id=api_id,
                     mode="paper-internal")
            return True
        try:
            self.client.update_order_status(order_id=api_id, status="canceled")
            self.log("stop_guard_canceled", api_id=api_id)
            return True
        except NobitexAPIError as e:
            self.log("stop_guard_cancel_error", api_id=api_id, code=e.code,
                     msg=e.message)
            return False

    def _price_usdt_of(self, cur):
        """قیمت دلاری یک ارز (از بازار <CUR>USDT؛ برای تتر خودش ۱)."""
        cur = cur.lower()
        if cur == "usdt":
            return 1.0
        try:
            r = self.client.market_stats(src=cur, dst="usdt")
            st = (r.get("stats") or {}).get(f"{cur}-usdt", {})
            p = float(st.get("latest") or 0)
            return p or None
        except (NobitexAPIError, ValueError, TypeError):
            return None

    # ───────────────────────── نگاشت نماد
    def _symbol_nobitex(self, apex_symbol):
        """نگاشت نماد APEX به بازار نوبیتکس — جدول استاتیک + fallback داینامیک.

        اولویت: market_pref صریح کاربر؛ در غیر این صورت اگر بودجهٔ ویزارد
        تتری است بازار USDT انتخاب می‌شود.
        """
        prefs = APEX_NOBITEX_MARKETS.get(apex_symbol)
        pref = self.cfg.get("market_pref")
        want_usdt = (pref == "USDT" if pref in ("USDT", "IRT")
                     else self.cfg.get("budget_currency") == "USDT")
        if prefs:
            market = prefs[1] if want_usdt and len(prefs) > 1 else prefs[0]
        else:
            base = apex_symbol[:-4] if apex_symbol.upper().endswith("USDT") else apex_symbol
            base = base[:-3] if base.upper().endswith("IRT") else base
            if not base:
                return None
            if want_usdt:
                market = base.upper() + "USDT" if base.upper() != "USDT" else "USDTIRT"
            else:
                market = base.upper() + "IRT" if base.upper() != "USDT" else "USDTIRT"
        if market == "USDTIRT":
            return {"market": "USDTIRT", "src": "usdt", "dst": "rls"}
        src = market[:-3].lower() if market.endswith("IRT") else market[:-4].lower()
        dst = "rls" if market.endswith("IRT") else "usdt"
        return {"market": market, "src": src, "dst": dst}

    def build_card(self, apex_symbol, equity=None):
        """کندل زندهٔ نوبیتکس (تایم‌فریم افق ویزارد) → کارت APEX."""
        nb = self._symbol_nobitex(apex_symbol)
        if not nb:
            return None, None
        res = self.cfg.get("horizon_res", "240")
        # بلندمدت: کندل D واقعی — نوبیتکس رزولوشن‌های استاندارد
        try:
            df = self.client.ohlc_df(nb["market"], res, countback=700)
        except NobitexAPIError:
            df = self.client.ohlc_df(nb["market"], "240", countback=700)
        try:
            # v9.9 PHASE 2 — سابقهٔ روزانه باید برای همگرایی EMA200
            # کافی باشد: alpha=2/201 → 260 روز فقط تا 1-0.99^؟ ~۶۷٪
            # همگرا؛ 520 روز > 99.9٪ (با EMA200_DAILY_MIN_BARS=200
            # سازگار؛ بقیهٔ تاریخچه برای گرم بودن سری).
            dfd = self.client.ohlc_df(nb["market"], "D", countback=520)
        except NobitexAPIError:
            dfd = None
        if df is None or len(df["ts"]) < 60:
            return None, None
        # v9.4 Phase15 (P0-3/P0-4) — اعتبارسنجی fail-closed + پاک‌سازی:
        # ۱) کرش خود validator → NO TRADE (قبلاً except → None →
        # ادامهٔ تحلیل = fail-open؛ ممیزی بیرونی بازتولیدش کرد).
        # ۲) ماسک ردیف‌های سالم روی df اعمال می‌شود — کندل خراب
        # حذف نمی‌شد و وارد استراتژی می‌رفت. ۳) بعد از حذف، حداقل
        # ۶۰ کندل سالم لازم است. هیچ داده‌ای «ترمیم» نمی‌شود.
        from data_hub import DataHub
        vres = DataHub.validate_ohlcv(df)      # بدون try/except swallow
        mask = vres.get("clean_mask") or []
        issues = vres.get("issues") or []
        rows_ok = int(vres.get("rows_ok") or 0)
        if rows_ok < 60 or any(i in issues for i in
                                ("no_data", "future_ts", "ragged_columns")):
            self.log("data_quality_reject", symbol=apex_symbol,
                     rows_ok=rows_ok, issues=issues[:5])
            return None, None
        if any(":" in i for i in issues):
            # حذف موقعیتی ردیف‌های خراب — تحلیل فقط روی سالم
            n_total = len(df["ts"])
            if len(mask) != n_total:
                self.log("data_quality_reject", symbol=apex_symbol,
                         rows_ok=rows_ok, issues=["mask_mismatch"])
                return None, None
            df = {k: [x for x, m in zip(df[k], mask) if m]
                  for k in df}
            if len(df["ts"]) < 60:
                self.log("data_quality_reject", symbol=apex_symbol,
                         rows_ok=len(df["ts"]), issues=["too_few_clean"])
                return None, None
            self.log("data_quality_filtered", symbol=apex_symbol,
                     removed=n_total - len(df["ts"]),
                     issues=issues[:5])
        else:
            if issues:
                self.log("data_quality_warn", symbol=apex_symbol,
                         rows_ok=rows_ok, issues=issues[:5])
        eq = equity if equity is not None else (self._equity())
        # پارامترهای افق: override موقت PARAMS بدون آلودگی global
        params = dict(PARAMS.get(apex_symbol) or PARAMS["BTCUSDT"])
        params.update({k: self.cfg[k] for k in
                       ("entry_n", "exit_n", "s_entry_n", "s_exit_n")
                       if self.cfg.get(k)})
        import apex_core_v4 as core
        orig = core.PARAMS.get(apex_symbol)
        core.PARAMS[apex_symbol] = params
        try:
            card = analyze(apex_symbol, df, df_daily=dfd,
                          risk_pct=self.cfg["risk_pct"], equity=eq)
        finally:
            if orig is None:
                core.PARAMS.pop(apex_symbol, None)
            else:
                core.PARAMS[apex_symbol] = orig
        fr = freshness(df)
        if card is not None:
            card["fresh_h"] = fr
            # v9.9 PHASE 9 §9.3 — گپ فعال دنبالهٔ دادهٔ ۴h (ساعت).
            # سیاست: سیگنال متوقف تا دادهٔ تازه؛ قیمت ساخته نمی‌شود.
            try:
                _ts = df["ts"] if df else []
                _gap_h = None
                if len(_ts) >= 2:
                    _d = _ts[-1] - _ts[-2]
                    _H4 = 4 * 3600 * 1000
                    if _d > 3 * _H4:        # گپ بزرگ‌تر از ۳ کندل
                        _gap_h = round(_d / 3600000.0, 1)
                card["data_gap_h"] = _gap_h
            except (TypeError, KeyError):
                card["data_gap_h"] = None
            # v9.7 (ممیزی دوم P0-R2) — سه زمان مستقل؛ مهر جعلی ممنوع:
            # قبلاً اگر کندل کهنه بود، زمان «سیستم» به‌عنوان زمان قیمت
            # ثبت می‌شد → قیمت ۳ ساعت پیش با مهر الان به گیت ریسک
            # می‌رفت (بازتولید ممیز). اکنون:
            #   price_ts_ms   = زمان واقعی کندل مبدأ قیمت (کهنه اگر کهنه)
            #   quote_recv_ms = زمان دریافت داده (برای تفکیک در ledger)
            # گیت تازگی (fresh_h / max_fresh_h) تصمیم می‌گیرد؛
            # price_stale فقط وقتی است که کندل «بستهٔ جاری» هم نباشد:
            # آستانه = یک دورهٔ کندل (4h) + 15 دقیقه ابهام بستن.
            # (آستانهٔ ۱۵ دقیقهٔ خالی برای کندل ۴h هر سیگنال تازه‌ای
            # را stale می‌کرد — کندل جاری ذاتاً تا ۴ ساعت قدم دارد.)
            try:
                ts_last = float(df["ts"][-1])
                # v9.7 دستور ۳-B5 — مهر نامعتبر (NaN/Inf) = fail-stale:
                # NaN در مقایسهٔ abs(...)>=آستانه False می‌داد و کندلِ
                # نامعتبر «تازه» تشخیص داده می‌شد (کشف تأیید مستقل).
                if not (ts_last == ts_last and
                        abs(ts_last) != float("inf")):
                    raise ValueError("non-finite ts")
                card["price_ts_ms"] = ts_last
                card["quote_recv_ms"] = time.time() * 1000.0
                card["price_stale"] = abs(
                    card["quote_recv_ms"] - ts_last) >= \
                    (4 * 3600 * 1000 + 15 * 60_000)
            except (TypeError, ValueError, IndexError):
                card["price_ts_ms"] = None
                card["quote_recv_ms"] = time.time() * 1000.0
                card["price_stale"] = True
        return card, fr

    # ───────────────────────── سایز سفارش با حفاظ‌ها
    def _position_value(self, dst_unit=None):
        """ارزش کل پوزیشن‌های باز — در واحد قیمت بازار (v9.2).

        پوزیشن‌ها ممکن است در بازارهای IRT و USDT مخلوط باشند؛ هر پوزیشن
        با واحد خودش جمع می‌شود و نتیجه به dst_unit (اگر داده شود) تبدیل
        نمی‌شود — بلکه فقط پوزیشن‌های هم‌واحد جمع می‌شوند تا سیب‌های
        دلار/ریال قاطی نشوند. caller یک واحد را صریح می‌دهد.
        """
        dst_unit = (dst_unit or "usdt").lower()
        total = 0.0
        for p in self.state["open"].values():
            pd = (p.get("dst") or ("rls" if "IRT" in p.get("market", "")
                                   else "usdt")).lower()
            v = float(p.get("value", 0) or 0)
            if pd == dst_unit:
                total += v
            elif pd == "rls" and dst_unit == "usdt":
                usdtirt = self._usdtirt()
                total += v / usdtirt if usdtirt else 0.0
            elif pd == "usdt" and dst_unit == "rls":
                usdtirt = self._usdtirt()
                total += v * usdtirt if usdtirt else 0.0
        return total

    def compute_order(self, card, nb, sig=None):
        """سایز = min(رisk-مدار APEX، سقف ٪ بودجه) + چک نقدی کیف + گرد‌سازی.

        v9.2 — یکسان‌سازی واحد کامل: تمام محدودکننده‌ها به واحد قیمتِ
        همان بازار (rls یا usdt) تبدیل می‌شوند تا دلار با ریال قاطی نشود:
          ریسک: equity(USDT) → × usdtirt در بازار IRT
          سقف بودجه: budget_usdt → × usdtirt
          نقدی کیف: rls → rls (مستقیم) — v9.1 هنوز دلار-ریال را مقایسه می‌کرد
        """
        sig = sig or self._signal_of(card)
        price = card["price"]
        stop = card["stop_long"] if sig == "LONG" else card["stop_short"]
        # واحد تبدیل این بازار: ۱=usdt ، usdtirt=rls
        unit = self._usdtirt() if nb.get("dst") == "rls" else 1.0
        # ۱) ریسک‌مدار عین APEX — در واحد بازار
        risk_amount = self._equity() * unit * self.cfg["risk_pct"] / 100.0
        dist = abs(price - stop) or (price * 0.02)
        amount_risk = risk_amount / max(dist, 1e-9)
        # ۲) سقف ارزش هر سفارش از بودجهٔ ویزارد — در واحد بازار
        budget_usdt = self.budget_usdt()
        cap_value = budget_usdt * unit * \
            float(self.cfg.get("max_order_pct", 25.0)) / 100.0
        amount_cap = cap_value / price if price else 0.0
        amount = min(amount_risk, amount_cap) if amount_cap else amount_risk
        # ۳) خرید اسپات: سقف نقدی واقعی کیف — در واحد قیمت بازار (v9.2)
        if sig == "LONG" and self.cfg["mode"] == "spot" and \
                nb.get("dst") in ("usdt", "rls"):
            cash = self._wallet_balance(nb["dst"], "spot")
            if cash > 0 and amount * price > cash:
                amount = cash / price * 0.995   # حاشیهٔ کارمزد
        price_n, amount_n = self.client.normalize_order(nb["market"], price, amount)
        notional = price_n * amount_n
        minv = self.client.min_order_value(nb["dst"])
        ok = notional >= minv
        return {"price": price_n, "amount": amount_n, "notional": notional,
                "min_value": minv, "size_ok": ok,
                "budget": budget_usdt, "cap_value": cap_value,
                "reason": "" if ok else f"ارزش سفارش {notional:,.0f} < حداقل {minv:,.0f}"}

    # ───────────────────────── توقف ضرر (ویزارد گام ۵)
    def _today_key(self):
        return datetime.now(timezone.utc).astimezone(
            timezone.utc).strftime("%Y-%m-%d")

    def _tehran_day_key(self):
        from datetime import timedelta
        tz = timezone(timedelta(hours=3, minutes=30))
        return datetime.now(tz).strftime("%Y-%m-%d")

    def _portfolio_value_usdt(self):
        """ارزش کل لحظه‌ای کیف‌ها (نقد + دارایی‌ها) به USDT."""
        total = 0.0
        usdtirt = self._usdtirt()
        for c, bal, _wt in self.wallets():
            if c == "usdt":
                total += bal
            elif c == "rls" and usdtirt:
                total += bal / usdtirt
            else:
                p = self._price_usdt_of(c)
                if p:
                    total += p * bal
        return total

    def check_loss_halts(self):
        """توقف خودکار در ضرر — هر اسکن صدا زده می‌شود. → halt|None

        v9.1: زیان تحقق‌نیافتهٔ موقعیت‌های باز (spot دفتر داخلی + margin
        واقعی positions_list) در ارزش پرتفوی لحاظ می‌شود تا حد توقف
        با زیان بازِ در حال رشد، دیرتر از واقع فعال نشود.
        v9.2 (P1-2): سود/زیان تحقق‌یافتهٔ Paper (مجموع pnl_net تاریخچه)
        به ارزش پرتفوی اضافه می‌شود — زیان‌های بسته‌شدهٔ paper هم سقف
        ضرر کل/روزانه را می‌بینند. v9.2 (P1-3): توقف روزانه در روز
        جدید (کلید تهرانِ امروز در day_pnl نباشد) خودکار آزاد می‌شود.
        """
        # P1-3 — آزادسازی توقف روزانه در روز جدید
        if self.state.get("halt") == "daily_loss":
            dkey = self._tehran_day_key()
            if dkey not in (self.state.get("day_pnl") or {}):
                self.state["halt"] = None
                self.state.pop("halt_info", None)
                self.cfg["auto_trade"] = True
                self._save_state()
                self.log("daily_halt_released", day=dkey)
            else:
                return "daily_loss"
        if self.state.get("halt") == "total_loss":
            return "total_loss"
        total = self._portfolio_value_usdt() + self._unrealized_usdt() \
            + self._realized_paper_pnl()
        if total <= 0:
            return self.state.get("halt")
        base = self.state.get("baseline")
        dkey = self._tehran_day_key()
        changed = False
        if base is None or base <= 0:
            self.state["baseline"] = total
            base = total
            changed = True
        # ضرر روزانه (baseline روز)
        day_base = (self.state.get("day_pnl") or {}).get(dkey)
        if day_base is None:
            self.state.setdefault("day_pnl", {})[dkey] = total
            day_base = total
            changed = True
        if changed:
            self._save_state()
        loss_pct = (base - total) / base * 100.0
        day_loss = (day_base - total) / day_base * 100.0 if day_base > 0 else 0.0
        if loss_pct >= float(self.cfg.get("max_total_loss_pct", 10.0)):
            reason = f"total_loss {loss_pct:.1f}% ≥ سقف {self.cfg['max_total_loss_pct']:g}%"
            self._halt("total_loss", reason, total, base)
            return "total_loss"
        if day_loss >= float(self.cfg.get("daily_loss_limit_pct", 5.0)):
            # فقط برای امروز — فردا baseline روز تازه می‌شود
            reason = (f"daily_loss {day_loss:.1f}% ≥ سقف "
                      f"{self.cfg['daily_loss_limit_pct']:g}%")
            self._halt("daily_loss", reason, total, day_base)
            return "daily_loss"
        # به‌روزرسانی سقف در سود (trailing روی baseline: فقط بالا)
        if total > base:
            self.state["baseline"] = total
            self._save_state()
        return None

    def _realized_paper_pnl(self):
        """v9.2 — P1-2: مجموع سود/زیان تحقق‌یافتهٔ معاملات Paper (USDT).

        با هر خروج paper به history اضافه می‌شود (pnl_net). این مقدار
        به ارزش پرتفوی در check_loss_halts اضافه می‌شود تا زیان‌های
        بسته‌شدهٔ شبیه‌سازی هم در سقف ضرر لحاظ شوند.
        v9.3 — P1: pnl معاملات بازار IRT ریالی است؛ این‌جا به USDT
        تبدیل می‌شود (باگ v9.2: جمع مستقیم ریال با دلار).
        """
        total = 0.0
        usdtirt = None
        try:
            for h in self.state.get("history", []):
                if not h.get("dry_run"):
                    continue
                v = float(h.get("pnl_net") or 0)
                if (h.get("dst") or "").lower() == "rls":
                    if usdtirt is None:
                        usdtirt = self._usdtirt()
                    v = v / usdtirt if usdtirt else 0.0
                total += v
        except (TypeError, ValueError) as e:
            self.log("portfolio_value_error",
                     err=f"{type(e).__name__}: {e}")
        return total

    def _unrealized_usdt(self):
        """زیان تحقق‌نیافتهٔ مجموع پوزیشن‌های باز (به USDT، منفی = زیان).

        spot (دفتر داخلی، paper یا live): مقدار×(قیمت فعلی − قیمت ورود)
        با علامت جهت؛ قیمت از بازار واقعی همان نماد.
        margin واقعی: از positions_list (فقط-خواندنی) — v9.2 فیلدهای
        رسمی مستندات: `unrealizedPNL` و `dstCurrency` (v9.1 به فیلدهای
        غلط unrealizedProfit/profitCurrency نگاه می‌کرد → همیشه صفر).
        """
        total = 0.0
        try:
            usdtirt = None
            for p in list(self.state["open"].values()):
                if p.get("mode", self.cfg.get("mode")) == "margin" and \
                        not p.get("dry_run"):
                    continue          # margin واقعی از positions_list می‌آید
                sym = p.get("symbol")
                if not sym or not p.get("amount"):
                    continue
                nb = self._symbol_nobitex(sym)
                px_now = self._price_usdt_of(nb["src"]) if nb else None
                if not px_now:
                    continue
                d = (px_now - p["price"]) if p.get("signal") != "SHORT" \
                    else (p["price"] - px_now)
                total += d * float(p["amount"])
        except Exception as e:
            self.log("unrealized_value_error",
                     err=f"{type(e).__name__}: {e}")
        try:
            for pos in (self.client.positions_list(src=None,
                                                    status="active")
                        .get("positions") or []):
                up = pos.get("unrealizedPNL", pos.get("unrealizedProfit"))
                if up is None:
                    continue
                try:
                    upf = float(up)
                except (TypeError, ValueError):
                    continue
                # v9.2 — ارز سود از فیلد رسمی dstCurrency (پشتیبان:
                # profitCurrency)؛ rls → usdt با نرخ لحظه‌ای
                cur = (pos.get("dstCurrency") or
                       pos.get("profitCurrency") or "usdt").lower()
                if cur == "rls":
                    if usdtirt is None:
                        usdtirt = self._usdtirt()
                    upf = upf / usdtirt if usdtirt else 0.0
                total += upf
        except (NobitexAPIError, AttributeError) as e:
            self.log("unrealized_funding_value_error",
                     err=f"{type(e).__name__}")
        return total

    def _halt(self, kind, reason, total, base):
        was_auto = self.cfg["auto_trade"]
        with self._lock:
            self.cfg["auto_trade"] = False
            self.state["halt"] = kind
            self.state["halt_info"] = {"reason": reason, "total": total,
                                       "base": base, "t": time.time()}
            self._save_state()
        self.log("halt", halt_kind=kind, reason=reason, total=total,
                 base=base, auto_was=was_auto)
        if self.on_halt:
            try:
                self.on_halt(kind, reason)
            except Exception as e:
                self.log("on_halt_callback_error",
                         err=f"{type(e).__name__}: {e}")

    # ───────────────────────── چرخهٔ اصلی
    def scan_once(self):
        """یک چرخهٔ کامل: سیگنال همهٔ دارایی‌ها + اجرای سفارش‌های مجاز.

        v9.4 (F1/F6) — قفل بازیابی (fail-closed): تا وقتی
        state["recovery"] خالی نشده، ورود جدید بلوکه است؛ مدیریت
        پوزیشن‌های باز ادامه دارد (بازیابی/تأیید خروج نباید متوقف شود).
        """
        out = []
        with self._lock:
            auto = self.cfg["auto_trade"]
            halt = self.state.get("halt")
            recovery = dict(self.state.get("recovery") or {})
            self._equity_ok = True   # v9.4 Phase14 (P0-3) — ریست هر اسکن
        # v9.6 P1-1 — lease زنده نگه‌داشته شود (heartbeat)؛ اگر این
        # Engine مالک lease است، تازگی‌اش تازه می‌ماند
        st_ = getattr(self, "store", None)
        if st_ is not None and getattr(self, "_lease_owner", None):
            st_.heartbeat_engine_lease(self._lease_owner)
        # v9.6 P0-2b — sweep نهایی‌سازی: intentهای SENTِ بسته‌شده
        # (در history) → CLOSED؛ جدول intents هرچرخه «در جریان» واقعی
        if st_ is not None:
            try:
                self.finalize_closed_order_intents()
            except Exception as e:
                self.log("intent_finalize_error", err=str(e)[:120])
        if recovery:
            self.log("scan_blocked", why="recovery_lock",
                     oids=sorted(recovery))
        if auto and halt is None and not recovery:
            halt = self.check_loss_halts() or None
        # v9.4 Phase14 (P0-2) → v9.8.1 (ممیزی دوم P0-1) بازطراحی کامل:
        # گیت تهران فقط برای دارایی‌های بازار تهران (per-symbol)،
        # Fail-Closed در خطای گیت، و خروج/مدیریت همیشه آزاد.
        if auto:
            from apex_core_v4 import tehran_market_gate, ASSET_META
            tehran_assets = {s for s, m in ASSET_META.items()
                             if m[1] == "tehran"}
            for apex_sym in list(self.cfg["assets"]):
                if apex_sym not in tehran_assets:
                    continue
                try:
                    g = tehran_market_gate()
                    sym_closed = bool(g.get("closed_day")) or \
                        not bool(g.get("in_window"))
                    if sym_closed:
                        self.log("scan_blocked",
                                 symbol=apex_sym,
                                 why=("tehran_market_closed"
                                      if g.get("closed_day")
                                      else "tehran_out_of_window"),
                                 tehran_now=g.get("tehran_now"))
                        self._tehran_closed.add(apex_sym)
                    else:
                        self._tehran_closed.discard(apex_sym)
                except Exception as e:
                    # Fail-Closed (v9.8.1): گیت خطا خورد → داراییِ
                    # تهران بسته می‌ماند تا محاسبه سالم شود.
                    self.log("tehran_gate_error", symbol=apex_sym,
                             err=str(e)[:120])
                    self._tehran_closed.add(apex_sym)
        for apex_sym in self.cfg["assets"]:
            # v9.7 (ممیزی دوم P0-R4) — مرز exception هر نماد مستقل:
            # قبلاً فقط NobitexAPIError گرفته می‌شد؛ ValueError/TypeError
            # دادهٔ خراب (مثلاً float نامعتبر) کل اسکن را می‌کشت. اکنون
            # هر خطای نماد ثبت و ادامه می‌دهد؛ مدیریت پوزیشن‌ها (که در
            # try جدا اجرا می‌شود) اصلاً متأثر نمی‌شود.
            try:
                card, fr = self.build_card(apex_sym)
            except NobitexAPIError as e:
                self.log("scan_error", symbol=apex_sym, code=e.code, msg=e.message)
                out.append({"symbol": apex_sym, "error": e.code})
                continue
            except Exception as e:
                self.log("scan_error_unexpected", symbol=apex_sym,
                         err=f"{type(e).__name__}: {e}")
                out.append({"symbol": apex_sym,
                            "error": type(e).__name__})
                continue
            if not card:
                continue
            nb = self._symbol_nobitex(apex_sym)
            sig = self._signal_of(card)
            # v9.8.1 (P0-1) — گیت تهران per-symbol: دارایی تهرانِ
            # بسته (تعطیل/خارج پنجره/خطای گیت) → سیگنال ورود حذف؛
            # کارت گزارش می‌ماند ولی ورود اجرا نمی‌شود.
            if sig and apex_sym in getattr(self, "_tehran_closed", ()):
                self.log("order_rejected", symbol=apex_sym,
                         reason="tehran_gate_closed")
                sig = None
            row = {"symbol": apex_sym, "name": card["name_fa"], "market": nb["market"],
                   "price": card["price"], "bucket": card["bucket_fa"],
                   "signal": sig or "—", "fresh_h": (round(fr, 1) if fr is not None else "—"),
                   "dist_trigger": card.get("dist_trigger_pct"),
                   "position_open": card["position"] is not None}
            # last_cards برای مشاور پورتفوی / پیشنهادهای بله
            with self._lock:
                self.state["last_cards"] = self.state.get("last_cards") or {}
                self.state["last_cards"][apex_sym] = {
                    "symbol": apex_sym, "name": card["name_fa"],
                    "signal": sig, "price": card["price"],
                    "stop": (card["stop_long"] if sig == "LONG"
                             else card["stop_short"]),
                    "bucket": card["bucket_fa"], "t": time.time()}
                self._save_state()
            # v9.9.2 PHASE 13 (دستور کاربر ۲۰۲۶-۱۲-۱۱) — هر
            # سیگنال تازه → انتشار کانال ۶-سطری با آیدی یکتا؛
            # اعلان بله/آنلاین + پایش TP/SL/تریل با همان آیدی.
            # هر چرخه، سیگنال‌های ACTIVE با قیمت تازه پایش می‌شوند.
            if sig:
                self._publish_and_monitor_signal(apex_sym, card, sig)
            if auto and sig and not halt and not recovery:
                res = self._execute_signal(apex_sym, card, nb, sig)
                row.update(res)
            out.append(row)
        self.log("scan_done", rows=out)
        return out

    def _publish_and_monitor_signal(self, apex_sym, card, sig):
        """v9.9.2 PHASE 13 — انتشار/پایش کانال سیگنال (اگر نصب است).

        SignalRegistry جدا از مسیر پول است: خطای آن هرگز اجرای
        معامله را نمی‌کشد (paper/live دست‌نخورده)؛ فقط لاگ می‌شود.
        notifier = callable(text) که apex_runner به آن بله/اعلان
        را وصل می‌کند (قابل‌تزریق در تست).
        """
        reg = getattr(self, "signal_registry", None)
        if reg is None:
            return
        try:
            sc = self._signal_stats.get(apex_sym) \
                if isinstance(getattr(self, "_signal_stats", None),
                             dict) else None
            sd = build_signal_from_card(card, sig, sc)
            # publish خودش اعلان انتشار را می‌فرستد (کانون
            # یکپارچه ضد دو-ارسال)؛ اینجا فقط متنِ برگشتی
            # مصرف نمی‌شود دوباره.
            reg.publish(sd)
            reg.write_online_state(
                os.path.join(self.state_dir, "signal_state.json"))
            # پایش سیگنال‌های ACTIVE این نماد با قیمت تازهٔ کارت
            evs = reg.monitor({apex_sym: card["price"]})
            if evs:
                reg.notify_events(evs)
                reg.write_online_state(
                    os.path.join(self.state_dir,
                                 "signal_state.json"))
        except Exception as e:
            self.log("signal_channel_error", symbol=apex_sym,
                     err=f"{type(e).__name__}: {str(e)[:120]}")

    def _signal_of(self, card):
        """سیگنال لحظه‌ای عین منطق ورود APEX (بدون lookahead)."""
        px = card["price"]
        if card["trigger_long"] and px >= card["trigger_long"]:
            return "LONG"
        if card["trigger_short"] and card["bear_regime"] and \
                card["trigger_short"] and px <= card["trigger_short"]:
            return "SHORT"
        return None

    def _perm_ok(self, sig):
        """مجوز نوع معامله ویزارد گام ۳ — غیرقابل‌تجاوز."""
        perms = set(self.cfg.get("permissions") or
                    ["spot_buy", "spot_sell"])
        mode = self.cfg.get("mode", "spot")
        if mode == "margin":
            return ("margin_buy" if sig == "LONG" else "margin_sell") in perms
        return ("spot_buy" if sig == "LONG" else "spot_sell") in perms

    def _execute_signal(self, apex_sym, card, nb, sig):
        # v9.2 — P1-4: کل مسیر «بررسی تکراری → ثبت پوزیشن» زیر
        # _entry_lock اتمیک است؛ دو اسکن/رشتهٔ هم‌زمان نمی‌توانند هر دو
        # از گیت تکراری عبور کنند و دو پوزیشن روی یک نماد بسازند.
        with self._entry_lock:
            return self._execute_signal_inner(apex_sym, card, nb, sig)

    def _execute_signal_inner(self, apex_sym, card, nb, sig):
        # v9.9 PHASE 5 (ممیزی سوم P0-07) — هم‌ارزی بک‌تست/live:
        # در بک‌تست spot_close، سیگنال SHORT روی LONG باز = بستن
        # فوری. مسیر زنده قبلاً این را «ورود تکراری» رد می‌کرد →
        # اختلاف خروج/عملکرد. اکنون: SHORT + LONG بازِ همان نماد
        # → CLOSE_LONG (بستن کامل پوزیشن)؛ شورت جدید ساخته نمی‌شود.
        if sig == "SHORT" and self.cfg.get("mode", "spot") == "spot":
            with self._lock:
                mine = [oid for oid, p in self.state["open"].items()
                        if p.get("symbol") == apex_sym
                        and p.get("signal") == "LONG"]
            if mine:
                self.log("signal_short_closes_long", symbol=apex_sym,
                         positions=len(mine))
                from services import execution_service as XS
                return XS.submit_close_position(
                    self, mine[0], card,
                    reason="signal_reversal_spot_close")
        # v9.4 Phase14 (P0-3) — equity ناموجود در live → ورود ممنوع
        # (سایز از سرمایهٔ فرضی گرفته نمی‌شود؛ فقط paper مجاز بود)
        if not getattr(self, "_equity_ok", True):
            self.log("order_rejected", symbol=apex_sym,
                     reason="equity ناموجود (live)")
            return {"executed": False,
                    "reason": "equity واقعی در دسترس نیست — ورود جدید متوقف شد"}
        # گام ۳ ویزارد: مجوز نوع معامله
        if not self._perm_ok(sig):
            self.log("order_rejected", symbol=apex_sym,
                     reason="نوع معامله در ویزارد مجاز نیست")
            return {"executed": False, "reason": "این نوع معامله در ویزارد مجاز نیست"}
        # v9.9 PHASE 9 §9.3 — سیاست گپ: pause_signals_until_fresh.
        # اگر دادهٔ نماد گپ فعال دنباله دارد (فاصلهٔ دو کندل آخر >
        # ۳× گام ۴h)، سیگنال رد می‌شود تا دادهٔ تازه بیاید؛ قیمت
        # «ساخته» نمی‌شود (ممیزی سوم: do not fabricate prices).
        gap_h = card.get("data_gap_h")
        if gap_h is not None and gap_h > 0:
            self.log("order_rejected", symbol=apex_sym,
                     reason="gap_policy_pause",
                     gap_h=gap_h)
            return {"executed": False,
                    "reason": f"گپ دادهٔ فعال ({gap_h:.1f}h) — "
                              f"سیگنال متوقف تا دادهٔ تازه"}
        # v9.1 — گیت تازگی داده: کندل کهنه → معامله ممنوع
        if card.get("fresh_h") is not None and \
                card["fresh_h"] > self.cfg.get("max_fresh_h", 24.0):
            self.log("order_rejected", symbol=apex_sym, reason="داده کهنه",
                     fresh_h=card["fresh_h"])
            return {"executed": False,
                    "reason": f"دادهٔ کهنه ({card['fresh_h']} ساعت) — معامله نه"}
        # v9.7 (ممیزی دوم P0-R2) — مهر زمانی قیمت واقعی همان کندل
        # است؛ اگر سیگنال از کندل کهنه آمده (price_stale) وگیت بالا
        # هنوز عبورش داده (مثلاً fresh_h گم‌شده)، ورود ممنوع.
        # قیمت قدیمی هرگز با مهر تازه به گیت ریسک نمی‌رسد.
        # محدوده: فقط live — در paper/mock، دادهٔ تاریخی/کش به‌طور
        # طبیعی stale است و گیت تازگی دیگری (fresh_h) تصمیم می‌گیرد؛
        # بستن مسیر شبیه‌سازی تست‌ها را می‌کشت.
        if card.get("price_stale") and not self.cfg.get("dry_run", True):
            self.log("order_rejected", symbol=apex_sym,
                     reason="price_stamp_stale",
                     price_ts_ms=card.get("price_ts_ms"))
            return {"executed": False,
                    "reason": "مهر زمانی قیمت کهنه است — معامله نه"}
        # v9.1 — ورود تکراری ممنوع: نماد با پوزیشن باز → رد
        with self._lock:
            if any(p.get("symbol") == apex_sym for p in self.state["open"].values()):
                self.log("order_rejected", symbol=apex_sym,
                         reason="پوزیشن باز همان نماد")
                return {"executed": False,
                        "reason": "این نماد پوزیشن باز دارد — ورود تکراری ممنوع"}
            if len(self.state["open"]) >= self.cfg["max_open_positions"]:
                return {"executed": False, "reason": "سقف پوزیشن باز"}
        # v9.1 — سقف exposure پیش/پس سفارش: ارزش جدید هم باید زیر سقف بماند
        order = self.compute_order(card, nb, sig)
        if not order["size_ok"]:
            self.log("order_rejected", symbol=apex_sym, reason=order["reason"])
            return {"executed": False, "reason": order["reason"]}
        with self._lock:
            # v9.2 — exposure در واحد بازار: equity(USDT)×unit در کنار
            # notional ریالی؛ مقایسهٔ دلار با ریال (باگ v9.1) رفع شد.
            unit = self._usdtirt() if nb.get("dst") == "rls" else 1.0
            cap = self._equity() * unit * \
                self.cfg["max_exposure_pct"] / 100.0
            pos_val = self._position_value(nb.get("dst"))
            if pos_val + order["notional"] > cap:
                self.log("order_rejected", symbol=apex_sym, reason="سقف exposure",
                         exposure_after=pos_val + order["notional"], cap=cap)
                return {"executed": False,
                        "reason": "سقف exposure (پس از این سفارش عبور می‌شد)"}
        # فروش اسپات از موجودی واقعی: اگر سیگنال فروش و دارایی در کیف هست،
        # کل موجودی آن ارز را بفروش (تبدیل به USDT/ریال) — نه شورت خالی.
        # v9.2 — بدون موجودی، اسپات SHORT به‌کلی رد می‌شود (سفارش sell
        # خالی با سایز ریسک‌مدار = شورت خالی بود — باگ v9.2-unit-fix).
        if (sig == "SHORT" and self.cfg["mode"] == "spot"):
            have = self._wallet_balance(nb["src"], "spot")
            if have > 0:
                # v9.4 Phase14 (P0-5) — فروش موجودی هم از سرویس اجرای
                # واحد می‌گذرد: ریسک (op=CLOSE) + idempotency + قفل
                # submit. سفارش مستقیم بدون گیت ممنوع (ممیزی بیرونی).
                from services import execution_service as XS
                return XS.submit_sell_holdings(self, apex_sym, nb,
                                              have, card)
            self.log("order_rejected", symbol=apex_sym,
                     reason="شورت اسپات بدون موجودی")
            return {"executed": False,
                    "reason": "موجودی این دارایی صفر — شورت اسپات ممکن نیست"}
        oid = "APX" + uuid.uuid4().hex[:10]
        # v9.4 Phase15 (P0-5) — شاخهٔ dry-run زود-return حذف شد:
        # paper و live هر دو از سرویس اجرای واحد می‌گذرند؛
        # سرویس داخل paper_fill وضعیت پرشدگی/جزئی/رد را شبیه‌سازی
        # می‌کند و رکورد همان چرخهٔ ESM را می‌سازد (ممیزی بیرونی:
        # «تنها تفاوت Paper و Live باید Adapter باشد»). ثبت مستقیم
        # state بدون ESM ممنوع.
        # ── اجرای واحد (paper + live) — v9.3 Stabilization:
        # ریسک مستقل + idempotency + همان چرخهٔ ESM؛ هیچ منطق
        # سفارش خارج از سرویس اجرا نمی‌شود.
        from services import execution_service as XS
        stop_px = card["stop_long"] if sig == "LONG" else card["stop_short"]
        order["client_order_id"] = oid
        # v9.5.1 P0-1 (ممیزی) — ترد per-order برای مسیر خودکار هم:
        # mode/leverage/op صریح؛ _submit از این‌ها می‌خواند نه cfg.
        order["mode"] = self.cfg["mode"]
        order["leverage"] = self.cfg.get("leverage", 1) \
            if self.cfg["mode"] == "margin" else 1
        order["op"] = "OPEN"
        order["origin"] = "auto"
        r = XS.submit_auto(self, apex_sym, card, nb, sig, order, stop_px)
        if r.get("executed"):
            self.store.record("order_submitted", oid=oid, payload={
                "origin": "auto", "symbol": apex_sym,
                "market": nb["market"], "side": sig,
                "amount": order["amount"], "price": order["price"],
                "api_id": r.get("order_id"), "dry_run": r.get("dry_run")})
        return r

    def _sell_holdings(self, apex_sym, nb, have, card):
        """سیگنال فروش + دارایی در کیف → فروش واقعی موجودی (کل آن ارز)."""
        amount = have
        price = card["price"]
        oid = "APXS" + uuid.uuid4().hex[:8]
        try:
            price_n, amount_n = self.client.normalize_order(nb["market"], price, amount)
        except NobitexAPIError:
            return {"executed": False, "reason": "گرد‌سازی ناموفق"}
        minv = self.client.min_order_value(nb["dst"])
        notional = price_n * amount_n
        if notional < minv:
            return {"executed": False,
                    "reason": "موجودی کمتر از حداقل سفارش"}
        if self.cfg["dry_run"]:
            self.log("sell_holdings_dryrun", symbol=apex_sym, market=nb["market"],
                     amount=amount_n, price=price_n, client_order_id=oid)
            return {"executed": True, "dry_run": True, "order_id": oid,
                    "reason": "فروش موجودی (dry-run)", "amount": amount_n}
        try:
            r = self.client.spot_add_order(
                "sell", nb["src"], nb["dst"], amount_n, price_n,
                execution="limit", client_order_id=oid)
            # v9.4 Phase10 (adaptor) — id از آداپتور واحد (فرض O1)
            from services import exchange_adaptor as ADA
            api_id = ADA.parse_order_id(r) or oid
            self.log("sell_holdings_live", symbol=apex_sym, market=nb["market"],
                     amount=amount_n, price=price_n, api_id=api_id,
                     client_order_id=oid)
            return {"executed": True, "dry_run": False, "order_id": api_id,
                    "reason": f"فروش موجودی {nb['src'].upper()}", "amount": amount_n}
        except NobitexUnknownOrder as e:
            # v9.7 (ممیزی دوم P0-R3) — وضعیت نامعلوم: سفارش ممکن است
            # ثبت شده باشد. ارسال مجدد ممنوع؛ قفل recovery مهر می‌خورد
            # تا استعلام با همان client_order_id تعیین‌تکلیف کند.
            uoid = e.client_order_id or oid
            self.log("order_unknown", symbol=apex_sym,
                     client_order_id=uoid, action="fail_closed")
            with self._lock:
                rec = self.state.setdefault("recovery", {})
                rec[uoid] = {"reason": "order_unknown_network",
                             "symbol": apex_sym, "t": time.time()}
                self._save_state()
            self.critical_alert(
                "order_unknown",
                f"وضعیت سفارش فروش {apex_sym} نامعلوم است ({uoid}) — "
                f"ورود جدید بلوکه شد تا استعلام شود", oid=uoid,
                symbol=apex_sym)
            return {"executed": False, "unknown": True,
                    "reason": "وضعیت سفارش نامعلوم — استعلام لازم است"}
        except NobitexAPIError as e:
            self.log("order_error", symbol=apex_sym, code=e.code, msg=e.message,
                     client_order_id=oid)
            return {"executed": False, "reason": f"[{e.code}] {e.message}"}

    # ───────────────────────── معاملهٔ دستی (GUI + ربات بله)
    def place_manual(self, symbol, action, amount, mode="spot", leverage=1,
                     price=None, price_ts_ms=None, intent_id=None):
        """اجرای سفارش دستی انتخابی کاربر — همان مسیر امن _execute_signal.

        action: 'buy'/'sell'؛ mode: 'spot'/'margin'؛ مقدار و اهرم از کاربر.
        dry-run لحظه‌ای رعایت می‌شود؛ بازار تعهدی باید مجاز باشد (buy/sellEnabled).
        مجوزهای ویزارد عمداً چک نمی‌شوند (دستی = تصمیم خود کاربر)، ولی سقف
        بودجهٔ هر سفارش و کیف واقعی چک می‌شوند.
        v9.5 Phase24: intent_id صریح از فراخوان (GUI/بله) پاس می‌شود —
        همان intent در TTL ۱۲۰s بازپخش نتیجه می‌شود، نه سفارش دوم.
        قیمت لحظه‌ای مهر fetch_tx_ms می‌گیرد → سن واقعی قیمت در ریسک.
        """
        if action not in ("buy", "sell"):
            return {"ok": False, "err": "جهت نامعتبر"}
        try:
            amount = float(amount)
        except (TypeError, ValueError):
            return {"ok": False, "err": "مقدار نامعتبر"}
        if amount <= 0:
            return {"ok": False, "err": "مقدار باید مثبت باشد"}
        leverage = max(1, min(int(leverage or 1), 5))
        nb = self._symbol_nobitex(symbol)
        if not nb:
            return {"ok": False, "err": "نماد شناخته نشد"}
        # بازار تعهدی: مجوز جهت را از /margin/markets/list بگیر
        if mode == "margin":
            try:
                mk = (self.client.margin_markets().get("markets") or {}).get(nb["market"])
                if not mk:
                    return {"ok": False, "err": "این بازار تعهدی نیست"}
                if action == "buy" and not mk.get("buyEnabled"):
                    return {"ok": False, "err": "خرید تعهدی این بازار مجاز نیست"}
                if action == "sell" and not mk.get("sellEnabled"):
                    return {"ok": False, "err": "فروش تعهدی این بازار مجاز نیست"}
            except NobitexAPIError as e:
                return {"ok": False, "err": f"[{e.code}] {e.message}"}
        oid = "APXM" + uuid.uuid4().hex[:8]
        sig = "LONG" if action == "buy" else "SHORT"
        # قیمت: از کاربر یا لحظه‌ای بازار
        # v9.5 Phase24 — مهر سن قیمت: قیمت کاربر مهر خودش را دارد
        # (price_ts_ms از فراخوان GUI: لحظهٔ کلید کاربر)؛ قیمت لحظه‌ای
        # مهر fetch_tx_ms می‌گیرد → ریسک سن واقعی را می‌بیند.
        if price is None:
            fetch_tx_ms = time.time() * 1000.0
            try:
                stats = self.client.market_stats(src=nb["src"], dst=nb["dst"])
                st = (stats.get("stats") or {}).get(
                    f"{nb['src']}-{nb['dst']}", {})
                price = float(st.get("latest") or 0) or None
            except (NobitexAPIError, ValueError):
                price = None
            # مهر فقط برای قیمت واقعاً تازه از بازار؛ لحظه‌ایِ ناموفق مهر نمی‌شود
            if price is not None and price_ts_ms is None:
                price_ts_ms = fetch_tx_ms
        # فروش اسپات: سقف = موجودی واقعی کیف
        if action == "sell" and mode == "spot":
            have = self._wallet_balance(nb["src"], "spot")
            if have <= 0:
                return {"ok": False,
                        "err": "موجودی این دارایی در کیف اسپات صفر است"}
            if amount > have:
                amount = have
        # خرید اسپات: سقف نقدی کیف
        if action == "buy" and mode == "spot" and price:
            cash = self._wallet_balance(nb["dst"], "spot") if nb["dst"] != "rls" \
                else self._wallet_balance("rls", "spot")
            if cash > 0 and amount * price > cash:
                amount = cash / price * 0.995   # کمی حاشیه برای کارمزد
        # v9.5.1 P1-1 (ممیزی) — شاخهٔ dry_run زود-return حذف شد:
        # سفارش دستی paper هم از سرویس واحد می‌گذرد (ریسک + intent_id
        # + ESM + paper_fill) — همان مسیر live، فقط Adapter فرق دارد.
        # bypass قبلی idempotency را دور می‌زد (دو intent یکسان → دو
        # سفارش paper) و با فلسفهٔ «Paper == Live» تناقض داشت.
        # v9.3 Stabilization — هستهٔ اجرای دستی از سرویس واحد: همان ریسک
        # مستقل + idempotency + چرخهٔ ESM (گارد پس از پرشدن، تأیید خروج)
        # که مسیر خودکار دارد. هیچ سفارش live جدا از سرویس نیست (B5).
        from services import execution_service as XS
        r = XS.submit_manual(self, symbol, action, amount, mode,
                             leverage, price, price_ts_ms, intent_id)
        if r.get("ok"):
            self.store.record("order_submitted", oid=r.get("oid"), payload={
                "origin": "manual", "symbol": symbol, "market": nb["market"],
                "side": action, "amount": r.get("amount", amount),
                "price": r.get("price", price), "mode": mode,
                "leverage": leverage, "dry_run": bool(r.get("dry_run"))})
        return r

    # ───────────────────────── مدیریت پوزیشن باز (استاپ/تریل عین APEX)
    def _migrate_legacy(self, oid, p, esm):
        """v9.3 — مهاجرت رکوردهای v9.2 (بدون esm) به ماشین حالت.

        live با api_id → ENTRY_SUBMITTED ثبت و همان چرخهٔ reconcile
        طی می‌شود (پرشدگی از صرافی پرسیده می‌شود؛ گارد/position_id
        همان‌جا درست ثبت می‌شوند). live بدون api_id (دستی) یا paper →
        POSITION_OPEN با رفتار v9.2. نتیجه: حالت فعلی برگردانده می‌شود.
        """
        try:
            if p.get("api_id"):
                esm.entry_submitted(
                    p["api_id"], float(p.get("amount") or 0),
                    float(p.get("price") or 0), p.get("mode", "spot"),
                    p.get("leverage") or 1, p.get("dst") or "usdt",
                    p.get("stop_px"), None)
                with self._lock:
                    self._save_state()
                self.log("esm_legacy_migrated", oid=oid,
                         to=ESM.ENTRY_SUBMITTED, has_api_id=True)
                return ESM.ENTRY_SUBMITTED
            # v9.4 (F6) — رکورد live margin بدون api_id: هویت باید
            # سختگیرانه تأیید شود، نه «ورود مستقیم به POSITION_OPEN».
            # paper/spot بدون api_id: رفتار v9.2 (ورود مستقیم) حفظ شد.
            if p.get("mode") == "margin" and not p.get("dry_run"):
                pid, match = self._find_position_id(p)
                if match == "ok":
                    # هویت تأیید شد؛ گارد اگر نبود → این چرخه نصب می‌شود
                    # (لازم نیست رکورد را قفل کنیم؛ استاپ موتور همان
                    # چرخهٔ مدیریت گارد را می‌گذارد؛ آلارم صرفاً اطلاع).
                    if not p.get("stop_guard_id"):
                        self.log("legacy_guard_missing", oid=oid,
                                 position_id=pid,
                                 action="installing_guard_next_cycle")
                    esm.position_open(float(p.get("amount") or 0),
                                      float(p.get("price") or 0),
                                      position_id=pid,
                                      guard_id=p.get("stop_guard_id"))
                    with self._lock:
                        p["position_id"] = pid
                        self._save_state()
                    self.log("esm_legacy_migrated", oid=oid,
                             to=ESM.POSITION_OPEN, has_api_id=False,
                             position_id=pid)
                    return ESM.POSITION_OPEN
                reason = {"none": "موقعیت تعهدی روی صرافی یافت نشد",
                          "ambiguous": "چند موقعیت هم‌مقدار — تطبیق مبهم",
                          "unverified": "دادهٔ موقعیت صرافی ناقص/خطا"}[match]
                self._recovery_lock(oid, p, f"legacy_identity:{match}",
                                    match=match)
                return ESM.RECOVERY_REQUIRED
            esm.position_open(float(p.get("amount") or 0),
                              float(p.get("price") or 0),
                              position_id=p.get("position_id"),
                              guard_id=p.get("stop_guard_id"))
            with self._lock:
                self._save_state()
            self.log("esm_legacy_migrated", oid=oid,
                     to=ESM.POSITION_OPEN, has_api_id=False)
            return ESM.POSITION_OPEN
        except ESM.TransitionError:
            return esm.state

    def _esm(self, oid, p):
        """درایور ماشین حالت اجرا (v9.3) برای رکورد دفتر oid.

        v9.5.1 P0-2 (ممیزی) — گذارهای ESM علاوه بر JSONL در جدول
        Events لجر SQLite هم ثبت می‌شوند (recover() از همین جدول
        می‌خواند؛ قبلاً فقط JSONL می‌رفت و recover همیشه خالی بود).
        """
        def dual_journal(kind, **kw):
            self.log(kind, **kw)
            st = getattr(self, "store", None)
            if st is not None:
                try:
                    st.record(kind, oid=kw.get("oid"), payload={
                        k: v for k, v in kw.items() if k != "oid"})
                except Exception:
                    pass          # لجر ناتوان: JSONL کافی می‌مانَد
        return ESM.ExecutionSM(oid, p, dual_journal)

    def _reconcile_orders(self):
        """v9.3 — درایور ESM: همگام‌سازی وضعیت واقعی سفارش ورود.

        مرجع قطعی وضعیت = فیلد `esm` دفتر (ماشین حالت اجرا). قبل از هر
        manage_positions صدا زده می‌شود؛ فقط رکوردهای ENTRY_SUBMITTED /
        ENTRY_PENDING را با order_status صرافی همگام می‌کند:

          - Canceled/Rejected بدون پرشدگی → ENTRY→CLOSED + حذف دفتر.
          - Active با پرشدگی جزئی + سن ≥ pending_ttl_min → لغوی باقی‌مانده
            و «قفل» پرشدگی؛ سپس استقرار پوزیشن.
          - Filled (کامل یا قفل‌شده) → استخراج position_id واقعی (margin)
            + ثبت گارد با مقدارِ پرشده → POSITION_OPEN.

        گارد فقط پس از پرشدن ثبت می‌شود (باگ v9.2: گاردِ مقدار کامل روی
        سفارش اجرا‌نشده). Fail-safe: اگر ثبت گارد شکست خورد → خروج فوری
        (پوزیشن بدون حفاظ روی صرافی باز نمی‌مانَد).
        """
        for oid, p in list(self.state["open"].items()):
            # v9.4 Phase4 (F4): رکورد paper_adapter همان چرخهٔ ESM را
            # طی می‌کند (api_id=P…)؛ paper قدیمی بدون api_id skip می‌شود
            if (p.get("dry_run") and not p.get("paper_adapter")) \
                    or not p.get("api_id"):
                continue
            esm = self._esm(oid, p)
            st0 = esm.sync()
            if st0 == ESM.SIGNAL_CREATED:
                # مهاجرت legacy v9.2 — همان چرخه طی می‌شود
                st0 = self._migrate_legacy(oid, p, esm)
            if st0 not in (ESM.ENTRY_SUBMITTED, ESM.ENTRY_PENDING):
                continue          # POSITION_OPEN/EXIT_* توسط مسیر خروج اداره می‌شوند
            try:
                # v9.4 Phase4 (F4): paper_adapter — وضعیت پرشدگی از
                # رکورد (که adapter در submit تعیین کرد)؛ نه API صرافی
                from services import exchange_adaptor as AD
                if p.get("paper_adapter"):
                    orig_ = float(p.get("order_amount")
                                  or p.get("amount") or 0)
                    f0 = float(p.get("filled") or 0)
                    r = {"status": {
                        "status": ("Filled" if f0 >= orig_ * 0.999 else
                                   "PartiallyFilled" if f0 > 0 else
                                   "Rejected"),
                        "executedAmount": f0,
                        "averagePrice": float(p.get("avg_price") or
                                              p.get("price") or 0)}}
                else:
                    r = self.client.order_status(order_id=p["api_id"])
                    # v9.4 Phase10 (adaptor) — پارس واحد از آداپتور
                v = AD.parse_order_status(r)
                if v["state"] == AD.UNKNOWN:
                    # v9.4 Phase9 (R3) — پاسخ نامعلوم/خالی/Unknown:
                    # شمارنده؛ نه سکوت ابدی
                    st_raw = AD.raw_status_str(r)
                    why = ("blank" if st_raw == ""
                           else "unrecognized_state"
                           if st_raw != "unknown" else "unknown")
                    self._entry_stale_bump(oid, p, esm, why)
                    continue
                st = v["state"]
                filled = v["filled"]
                avg_px = v["avg_px"]
                orig = float(p.get("order_amount") or p.get("amount") or 0)
                if p.get("entry_stale"):
                    with self._lock:
                        p.pop("entry_stale", None)
                        self._save_state()
                if st == AD.ORDER_CLOSED and filled <= 0 and \
                        AD.closed_reject(r):
                    esm.entry_canceled(reason=AD.closed_reason(r))
                    with self._lock:
                        self.state["open"].pop(oid, None)
                        self._save_state()
                    self.log("order_reconciled", oid=oid,
                             result="removed", status=AD.closed_reason(r))
                    continue
                if st0 == ESM.ENTRY_SUBMITTED and 0 < filled < orig * 0.999:
                    esm.entry_pending()
                    esm.fill_update(filled, avg_px)
                    self.log("order_reconciled", oid=oid, result="pending",
                             filled=filled, order_amount=orig)
                ttl = float(self.cfg.get("pending_ttl_min", 120)) * 60
                # v9.4 Phase8 (R2) — پرشدگی جزئی روی سفارش فعال: باقی‌
                # مانده بلافاصله قفل می‌شود (نه انتظار TTL): در بازهٔ
                # pending→TTL ریسک قیمتیِ سقفِ سفارشِ اجرا‌نشده بی‌گارد
                # می‌مانَد و سقف اکسپوژر مقدارِ سفارش‌شده را نمی‌بیند.
                immediate = (st == AD.ORDER_OPEN and filled > 0 and
                             0 < filled < orig * 0.999 and
                             not p.get("remnant_locked"))
                if filled >= orig * 0.999 or (ttl and st == "active" and
                                              filled > 0 and
                                              time.time() - float(p.get("t") or 0)
                                              >= ttl) or immediate:
                    if 0 < filled < orig * 0.999:
                        # قفل پرشدگی: باقی سفارش لغو می‌شود
                        # v9.9 PHASE 6 (P0-05) — سفارش paper (api_id
                        # با پیشوند P) هرگز به API صرافی نمی‌رود؛ لغو
                        # داخلی paper adapter است. قبلاً client.
                        # update_order_status با id ساختگی صدا
                        # می‌شد (مسیر شبکه‌ای غلط برای paper).
                        if p.get("paper_adapter") or str(
                                p.get("api_id") or "").startswith("P"):
                            with self._lock:
                                p["remnant_locked"] = True
                            self.log("entry_remnant_canceled", oid=oid,
                                     filled=filled,
                                     remnant=orig - filled,
                                     mode="paper-internal")
                        else:
                            try:
                                self.client.update_order_status(
                                    order_id=p["api_id"],
                                    status="canceled")
                                with self._lock:
                                    p["remnant_locked"] = True
                                self.log("entry_remnant_canceled",
                                         oid=oid, filled=filled,
                                         remnant=orig - filled,
                                         mode="immediate")
                            except NobitexAPIError as e:
                                self.log("entry_remnant_cancel_error",
                                         oid=oid, code=e.code,
                                         msg=e.message)
                                continue
                    self._establish_position(oid, p, esm, filled, avg_px)
                if st == "" and filled <= 0 and orig <= 0:
                    # پاسخ بی‌محتوا — دست‌نخورده (ادامهٔ چرخه‌ها)
                    st = ""
            except NobitexAPIError as e:
                self.log("order_reconcile_error", oid=oid, code=e.code,
                         msg=e.message)
                self._entry_stale_bump(oid, p, esm, "api_error")
            except (TypeError, ValueError):
                self._entry_stale_bump(oid, p, esm, "bad_payload")

    def _entry_stale_bump(self, oid, p, esm, why):
        """v9.4 Phase9 (R3) — وضعیت ورود نامعلوم هرگز بی‌صدا ابدی نمی‌مانَد.

        هر چرخهٔ ناموفق reconcile (خطای API / Unknown / پاسخ خالی)
        شمارندهٔ entry_stale را بالا می‌برد؛ از آستانهٔ
        entry_unknown_max_cycles (پیش‌فرض ۳) → RECOVERY_REQUIRED +
        آلارم + قفل ورود (همان fail-closed بقیهٔ ESM). موفقیت reconcile
        (هر مسیر قطعی) شمارنده را صفر می‌کند.
        """
        with self._lock:
            n = int(p.get("entry_stale") or 0) + 1
            p["entry_stale"] = n
            self._save_state()
        limit = int(self.cfg.get("entry_unknown_max_cycles", 3) or 3)
        if n < limit:
            self.log("entry_status_unknown", oid=oid, cycle=n, why=why)
            return
        self._recovery_lock(oid, p, f"entry_unknown:{why}:{n}")
        self.critical_alert(
            "entry_unknown",
            f"وضعیت سفارش ورود {oid} پس از {n} چرخهٔ اسکن نامعلوم "
            f"({why}) — سفارش یا پذیرفته نشده یا پاسخ صرافی قابل تعیین "
            f"نیست. رکورد قفل شد تا تعیین وضعیت دستی؛ ورودهای جدید "
            f"بلوکه.", oid=oid, cycles=n, why=why)

    # ── v9.4 Phase1 — آلارم بحرانی (F1/F6) و قفل بازیابی
    def critical_alert(self, kind, text, **kw):
        """هشدار بحرانی — ژورنال + callback اطلاع‌رسانی موجود (on_halt-like).

        از build_engine/callbacks موجود استفاده می‌کند؛ چارچوب جدید
        نمی‌سازد. متن باید «وضعیت واقعی» را بگوید، نه ادعای موفقیت.
        """
        self.log(f"critical_{kind}", **kw)
        text = f"🚨 APEX بحرانی [{kind}]: {text}"
        cb = getattr(self, "on_critical", None)
        if cb:
            try:
                cb(kind, text)
            except Exception as e:
                self.log("critical_alert_callback_error",
                         err=f"{type(e).__name__}: {e}")
        return text

    def _recovery_lock(self, oid, p, reason, **kw):
        """ورود سیستم به RECOVERY_REQUIRED + بلوک ورود جدید (fail-closed).

        state["recovery"] در risk_engine/scan خوانده می‌شود؛ idempotent.
        """
        try:
            esm = self._esm(oid, p)
            esm.recovery_required(reason=reason)
        except ESM.TransitionError:
            pass        # مثلاً EXIT_PENDING هم‌زمان — حالت رکورد همان می‌مانَد
        with self._lock:
            rec = self.state.setdefault("recovery", {})
            rec[oid] = {"reason": reason, "symbol": p.get("symbol"),
                        "t": time.time(), **kw}
            self._save_state()
        self.critical_alert(
            "recovery_required",
            f"پوزیشن {oid} ({p.get('symbol')}) نیازمند بازیابی دستی است — "
            f"ورودهای جدید بلوکه شد. دلیل: {reason}", oid=oid,
            symbol=p.get("symbol"), reason=reason)

    def _establish_position(self, oid, p, esm, filled, avg_px):
        """پرشدگی تأییدشده → هویت سختگیرانه + گارد → POSITION_OPEN.

        v9.4 (F6): هویت margin باید «یک‌به‌یک و بدون ابهام» تأیید شود؛
        none/ambiguous/unverified → RECOVERY_REQUIRED (نه HOLD بی‌نهایت).
        v9.4 (F1): شکست گارد → PROTECTION_FAILED → خروج اضطراری از
        همان چرخهٔ تأیید خروج (بدون بسته‌سازی خوش‌بینانه).
        """
        nb = self._symbol_nobitex(p["symbol"])
        sig = p.get("signal")
        px = float(avg_px or p.get("price") or 0)
        position_id = None
        if p.get("mode") == "margin":
            position_id, match = self._find_position_id(p)
            if match != "ok":
                # F6 — هویت مبهم/غایب: گارد «وابسته به هیچ» ممنوع
                reason = {"none": "موقعیت تعهدی روی صرافی یافت نشد",
                          "ambiguous": "چند موقعیت هم‌مقدار — تطبیق مبهم",
                          "unverified": "دادهٔ موقعیت صرافی ناقص/خطا"}[match]
                self.log("position_identity_failed", oid=oid, match=match,
                         reason=reason)
                self._recovery_lock(oid, p, f"identity:{match}",
                                    match=match)
                return
        # گارد حد ضرر با مقدارِ پرشده — فقط پس از پرشدن (باگ v9.2)
        guard_id = None
        stop_px = p.get("stop_px")
        # v9.9 PHASE 6 — paper: گارد داخلی موتور (چک استاپ هر اسکن)
        # همیشه موجود است؛ شکست «گارد صرافی» در paper معنا ندارد و
        # چرخهٔ خروج اضطراری/جهش صرافی نباید فعال شود. POSITION_OPEN
        # با گارد داخلی مجاز است (استاپ در دفتر: stop_px).
        if p.get("paper_adapter") or self.cfg.get("dry_run"):
            guard_id = "PG-INTERNAL"
        elif filled > 0 and stop_px and nb:
            guard_id = self._place_exchange_stop(
                nb, sig, filled, stop_px, mode=p.get("mode"))
            if guard_id is None:
                # F1 — Fail-safe: بدون حفاظ، POSITION_OPEN ممنوع؛
                # چرخهٔ خروج اضطراری همان ESM تأیید را می‌گیرد
                self.log("guard_fail_safe", oid=oid, market=nb["market"],
                         action="emergency_exit")
                self._emergency_exit(oid, p, esm, px)
                return
        esm.position_open(filled, px, position_id=position_id,
                          guard_id=guard_id)
        with self._lock:
            if guard_id is not None:
                p["guard_stop_px"] = stop_px
            self._save_state()
        self.log("position_established", oid=oid, filled=filled,
                 avg_price=px, position_id=position_id, guard_id=guard_id)

    def _emergency_exit(self, oid, p, esm, px):
        """v9.4 (F1) — خروج اضطراری «همان چرخهٔ ESM»، بدون بسته‌سازی.

        پیش از ارسال: PROTECTION_FAILED + قصد خروج (مقدار/شناسهٔ
        کلاینت) ماندگار می‌شود (کرش بین ارسال و تأیید → reconcile
        اسکن بعدی، نه سفارش دوم).
        پس از ارسال: EXIT_PENDING — بستن/PnL/حذف دفتر فقط در
        _confirm_exit با تأیید صرافی. رد/تایم‌اوت → EXIT_REJECTED/
        EXIT_UNKNOWN + آلارم + (در صورت حل‌نشده) بازیابی.
        """
        qty = float(p.get("filled") or p.get("amount") or 0)
        client_oid = p.get("exit_client_order_id") or \
            ("EF" + uuid.uuid4().hex[:8])
        # F1-A — قصد را قبل از هر API ثبت کن (idempotency/کرش)؛
        # فوراً PROTECTION_FAILED: گارد نیست، پرشدگی هست — واقعیت
        # قطعی مستقل از نتیجهٔ ارسال بعدی
        try:
            esm.protection_failed(reason="guard_missing")
        except ESM.TransitionError:
            pass        # (مثلاً EXIT_PENDING از قبل)
        with self._lock:
            p["exit_qty_requested"] = qty
            p["exit_client_order_id"] = client_oid
            self._save_state()
        try:
            if p.get("mode") == "margin":
                pid = p.get("position_id")
                if pid is None:
                    pid, match = self._find_position_id(p)
                    if match != "ok":
                        # F6 — بدون هویت قطعی، بستن ممنوع (پوزیشن غلط!)
                        self._recovery_lock(
                            oid, p, f"emergency_no_pid:{match}", match=match)
                        return
                r = self.client.position_close(
                    int(pid), qty, execution="market")
                # v9.4 Phase10 (adaptor) — id از آداپتور (فرض PO1)
                from services import exchange_adaptor as ADE
                exit_api = ADE.parse_position_id(r) or pid
            else:
                nb = self._symbol_nobitex(p["symbol"])
                r = self.client.spot_add_order(
                    "sell" if p.get("signal") == "LONG" else "buy",
                    nb["src"], nb["dst"], qty, None,
                    execution="market", client_order_id=client_oid)
                exit_api = r.get("order", {}).get("id")
            esm.emergency_exit_submitted(exit_api_id=exit_api,
                                         client_order_id=client_oid,
                                         qty=qty)
            esm.exit_pending()
            with self._lock:
                p["exit_api_id"] = exit_api
                self._save_state()
            self.critical_alert(
                "emergency_exit_submitted",
                f"خروج اضطراری ارسال شد (تأیید بسته‌شدن هنوز "
                f"دریافت نشده): {oid} مقدار={qty} — "
                f"نتیجهٔ نهایی با reconcile بعدی تعیین می‌شود.",
                oid=oid, exit_api_id=exit_api, qty=qty)
            self.log("emergency_exit_submitted", oid=oid,
                     exit_api_id=exit_api, qty=qty,
                     client_order_id=client_oid)
        except NobitexUnknownOrder as e:
            # v9.7 (ممیزی دوم P0-R3) — خروج اضطراری نامعلوم: سفارش
            # ممکن است رفته باشد؛ قفل recovery + بازتلاورِ استعلامی
            # در چرخهٔ بعد (reconcile با client_order_id).
            self._recovery_lock(
                oid, p, "emergency_exit_unknown_network",
                client_order_id=(e.client_order_id or client_oid))
            try:
                esm.exit_rejected(reason="network_unknown")
            except ESM.TransitionError:
                self.log("esm_transition_skip", oid=oid,
                         where="exit_rejected_network_unknown")
        except NobitexAPIError as e:
            # رد قطعی صرافی → پوزیشن زنده ماند؛ بازتلاور در چرخهٔ بعد
            # (esm در PROTECTION_FAILED است — exit_rejected از آن مجاز)
            try:
                esm.exit_rejected(reason=f"[{e.code}] {e.message}")
            except ESM.TransitionError:
                self.log("esm_transition_skip", oid=oid,
                         where="pnl_finalize")        # حالت‌هایی که گذار نامعتبر است — همان می‌مانَد
            with self._lock:
                self._save_state()
            self.log("emergency_exit_error", oid=oid, code=e.code,
                     msg=e.message)
            self.critical_alert(
                "emergency_exit_rejected",
                f"خروج اضطراری {oid} از صرافی رد شد "
                f"[{e.code}] — پوزیشن بدون حفاظ روی صرافی زنده است؛ "
                f"چرخهٔ بعد بازتلاور می‌کند. مداخلهٔ دستی ممکن است لازم باشد.",
                oid=oid, code=e.code)

    # ───────────────────────── v9.5 Phase24 (§9.1) — reconcile-probe
    def reconcile_probe(self):
        """حالت فقط-خواندنی: تطابق دفتر داخلی با صرافی، بدون هیچ تغییر.

        v9.6 §4 (ممیزی) — بازنویسی کامل با Adapter استاندارد:
          - parse_order_status()/parse_position_status() واحد است؛
            دورزدن آن یعنی st.get() روی رشتهٔ "ok" → AttributeError
            (بازتولید ممیز: orders OID1: error 'str' has no
            attribute 'get').
          - Margin «Open» → پوزیشن باز (semantics آداپتور)؛ قبلاً
            فقط "active" پذیرفته می‌شد → پوزیشن باز، position_closed
            گزارش می‌شد.
          - نبود api_id در رکورد Live → unverified (ابهام)، نه
            skip_paper — رکورد Live بدون شناسهٔ صرافی نتیجهٔ نامعلوم
            است، نه Paper.
        خروجی: orders/positions/mismatch/unverified/errors/ok.
        """

        from services import exchange_adaptor as AD
        out = {"orders": {}, "positions": {}, "mismatch": [],
               "unverified": [], "errors": 0}
        for oid, p in list((self.state.get("open") or {}).items()):
            api_id = p.get("api_id")
            if p.get("dry_run") and not p.get("paper_adapter"):
                out["orders"][oid] = "skip_paper"
                continue
            if not api_id:
                # v9.6 §4 — رکورد Live بدون شناسهٔ صرافی = ابهام
                out["orders"][oid] = "unverified_no_api_id"
                out.setdefault("unverified", []).append(oid)
                continue
            try:
                r = self.client.order_status(order_id=api_id)
                v = AD.parse_order_status(r)
                if v["state"] == AD.UNKNOWN:
                    out["orders"][oid] = \
                        "unknown_state:" + AD.raw_status_str(r)
                    out.setdefault("unverified", []).append(oid)
                    continue
                filled = float(v["filled"] or 0)
                st_raw = AD.raw_status_str(r)
                if v["state"] == AD.ORDER_CLOSED:
                    if filled > 0:
                        v_name = "live_filled"
                    elif AD.closed_reject(r):
                        v_name = "live_canceled"
                    else:
                        v_name = "live_closed"
                else:
                    v_name = "live_active"
                    if 0 < filled < float(p.get("order_amount")
                                           or p.get("amount") or 0):
                        v_name = "live_partially"
                # اختلاف مقدار پرشده دفتر/صرافی (v9.5.1 P1-2 باقی)
                book_filled = float(p.get("filled") or 0)
                if p.get("esm") == "POSITION_OPEN" and \
                        abs(filled - book_filled) > max(
                            1e-9, 0.001 * max(filled, book_filled)):
                    v_name = ("fill_mismatch:book="
                              + f"{book_filled:g}"
                              + "/live=" + f"{filled:g}")
                    out["mismatch"].append(oid)
                # رکورد باز با سفارش لغو/ردشدهٔ بی‌پرشدگی → mismatch
                if st_raw in ("canceled", "rejected", "expired") and \
                        filled <= 0:
                    out["mismatch"].append(oid)
                out["orders"][oid] = v_name
            except NobitexAPIError as e:
                out["orders"][oid] = f"error:{e.code}"
                out["errors"] += 1
            except Exception as e:
                out["orders"][oid] = "error:" + str(e)[:40]
                out["errors"] += 1
            pid = p.get("position_id")
            if p.get("mode") == "margin" and pid:
                try:
                    ps = self.client.position_status(int(pid))
                    pv = AD.parse_position_status(ps)
                    if pv["state"] == AD.POSITION_OPEN:
                        out["positions"][str(pid)] = "position_open"
                    elif pv["state"] == AD.POSITION_CLOSED:
                        # v9.6 §4 — دفتر-باز ولی صرافی بسته → mismatch
                        out["positions"][str(pid)] = "position_closed"
                        out["mismatch"].append(oid)
                    else:
                        out["positions"][str(pid)] = "position_unknown"
                        out.setdefault("unverified", []).append(oid)
                except Exception as e:
                    out["positions"][str(pid)] = \
                        "position_error:" + str(e)[:40]
                    out.setdefault("unverified", []).append(oid)
        out.setdefault("unverified", [])
        out["ok"] = not out["mismatch"] and out["errors"] == 0 \
            and not out["unverified"]
        self.log("reconcile_probe", ok=out["ok"],
                 mismatch=out["mismatch"],
                 orders=len(out["orders"]),
                 positions=len(out["positions"]),
                 errors=out["errors"])
        return out

    # ── v9.6 P0-3 (ممیزی) — probe سفارش نامعلوم با client_order_id
    def probe_order_by_client_id(self, oid, api_id=None):
        """جست‌وجوی وضعیت سفارش با شناسهٔ داخلی (client_order_id).

        پنجرهٔ گم‌شدن پاسخ (بزرگ‌ترین سناریوی Intent-first): کرش بعد
        از پذیرش صرافی و پیش از ذخیرهٔ api_id. تا حالا فقط
        order_status(api_id) بود — بدون api_id سفارش یتیم می‌ماند.
        اکنون: api_id هست → همان؛ نبود → جست‌وجو با client_order_id
        (خود oid). خروجی: (view آداپتور یا None, api_id یا None).
        """

        from services import exchange_adaptor as AD
        try:
            if api_id:
                r = self.client.order_status(order_id=api_id)
            else:
                r = self.client.order_status(client_order_id=oid)
            v = AD.parse_order_status(r)
            if v["state"] == AD.UNKNOWN:
                return None, None
            return v, AD.parse_order_id(r)
        except NobitexAPIError:
            return None, None

    def _finalize_intent(self, oid, state, api_id=None, detail=None):
        """v9.6 P0-2b — نهایی‌سازی intent با گارد ماتریس.

        گذار نامعتبر (مثلاً SENT→FAILED) → ثبت ژورنال ولی نه کرش:
        وضعیت واقعی از صرافی می‌آید و اگر نامعتبر بود، مستقیم به
        نهایی‌شدنی منطقی (CANCELED/CLOSED/…) می‌رویم.
        """
        st_ = getattr(self, "store", None)
        if st_ is None:
            return False
        try:
            st_.set_intent_state(oid, state, api_id=api_id,
                                 detail=detail)
            return True
        except ValueError as e:
            self.log("intent_transition_rejected", oid=oid,
                     state=state, err=str(e)[:120])
            # مسیر جایگزین منطقی نهایی برای خروج از وضعیت‌های میانی
            try:
                st_.set_intent_state(oid, "CANCELED",
                                     api_id=api_id, detail=detail)
                return True
            except ValueError:
                return False

    def finalize_closed_order_intents(self):
        """v9.6 P0-2b (ممیزی) — intentهای SENTِ پوزیشنِ بسته → CLOSED.

        ممیز: intent روزها-old SENT با معاملهٔ بسته همچنان غیرنهایی؛
        rebuild_state همان سه وضعیت را می‌خواند و «در جریان»
        تلقی می‌کند. این sweep پس از هر reconcile: هر oid که در
        history است (خروج تأییدشده) → intent→CLOSED (ماتریس
        SENT→CLOSED مجاز). شبیه‌سازی‌ها هم SIMULATED→CLOSED.
        """
        st_ = getattr(self, "store", None)
        if st_ is None:
            return []
        closed = []
        hist_ids = {h.get("client_order_id") or h.get("oid")
                    for h in (self.state.get("history") or [])}
        try:
            rows = st_.intents_in_state(*st_.INTENT_UNFINALIZED)
        except Exception:
            return []
        for it in rows:
            oid = it.get("oid")
            if not oid:
                continue
            if oid in hist_ids:
                if self._finalize_intent(oid, "CLOSED",
                                         api_id=it.get("api_id"),
                                         detail="history_confirmed"):
                    closed.append(oid)
        if closed:
            self.log("intents_finalized_closed", oids=closed)
        return closed

    # ── v9.6 فاز ۶ (§5 ممیزی) — فرایند رسمی حل قفل Recovery
    def resolve_recovery(self, resolved_by="cli", probe_uncertain=True):
        """فرایند رسمی تعیین‌تکلیف Recovery — قابل اجرا از CLI/GUI/بله.

        گام‌ها (طبق §5 ممیزی):
          ۱) probe همهٔ ORDER_UNKNOWN با client_order_id؛
          ۲) probe همهٔ پوزیشن‌های باز (تطبیق وضعیت)؛
          ۳) ثبت نتیجه + شناسهٔ مسئول تأیید (recovery_resolution)؛
          ۴) پاک‌کردن sentinelها فقط وقتی صفر ابهام/اختلاف باقی است.
        خروجی: dict وضعیت (ok, resolved, remaining…). هیچ «ok»
        ساده‌ای بدون سند صادر نمی‌شود.
        """
        out = {"resolved": False, "checked_orders": 0,
               "unknown_orders": [], "position_mismatches": [],
               "cleared": [], "remaining": []}
        rec = self.state.get("recovery") or {}
        # ۱) سفارش‌های نامعلوم → probe با client_order_id
        uncertain = {oid for oid, r in rec.items()
                     if isinstance(r, dict) and
                     "order_unknown" in str(r.get("reason", ""))}
        for oid in sorted(uncertain):
            out["checked_orders"] += 1
            view, api_id = self.probe_order_by_client_id(oid)
            if view is None:
                out["unknown_orders"].append(oid)
                continue
            if view["state"] == "CLOSED" or view["filled"] <= 0:
                # صرافی می‌گوید سفارش بسته/بی‌پرشدگی → قطعی نهایی
                self._finalize_intent(
                    oid, "CANCELED" if view["filled"] <= 0
                    else "CLOSED", api_id=api_id,
                    detail="probe_resolved")
                out["cleared"].append(oid)
            else:
                # v9.6 — سفارش «زنده روی صرافی» هم قطعی است: probe
                # پذیرش را ثابت کرد؛ SENT لینک می‌شود و استقرار مسیر
                # استاندارد (reconcile چرخه) را طی می‌کند. قفلِ ابهام
                # برداشته می‌شود؛ «در جریان» دیگر ناشناخته نیست.
                self._finalize_intent(
                    oid, "SENT", api_id=api_id,
                    detail="probe_confirmed_live")
                out["cleared"].append(oid)
        # ۲) تطبیق پوزیشن‌ها — probe فقط-خواندنی
        try:
            pr = self.reconcile_probe()
            out["position_mismatches"] = pr.get("mismatch", [])
            out["unverified"] = pr.get("unverified", [])
        except Exception as e:
            out["probe_error"] = str(e)[:120]
            out["unverified"] = ["probe_failed"]
        # ۳) نهایی‌سازی intentهای بسته (history-تأییدشده)
        self.finalize_closed_order_intents()
        # ۴) تصمیم: فقط با صفر ابهام/اختلاف، sentinelها پاک می‌شوند
        blockers = (out["unknown_orders"] + out["position_mismatches"]
                    + out.get("unverified", []))
        if not blockers:
            for k in ("__state_rebuild__", "__state_missing__",
                      "__startup__", "__ledger_quarantined__",
                      "__engine_lease__"):
                if k in rec:
                    rec.pop(k)
                    out["cleared"].append(k)
            # قفل‌های oid که probe آن‌ها را قطعی کرد هم آزاد می‌شوند
            for oid in out["cleared"]:
                if oid in rec:
                    rec.pop(oid, None)
            remaining = [k for k in rec if k.startswith("__") or
                         k in uncertain and k not in out["cleared"]]
            out["remaining"] = sorted(set(remaining))
            out["resolved"] = not out["remaining"]
            if out["resolved"]:
                if not blockers:
                    self.state["recovery"] = rec
                    with self._lock:
                        self._save_state()
                st_ = getattr(self, "store", None)
                if st_ is not None:
                    st_.record_recovery_resolution(resolved_by, {
                        "cleared": out["cleared"],
                        "checked_orders": out["checked_orders"]})
                self.log("recovery_resolved", by=resolved_by,
                         cleared=out["cleared"])
            else:
                self.log("recovery_resolve_blocked",
                         remaining=out["remaining"])
        else:
            out["remaining"] = sorted(set(blockers))
            self.log("recovery_resolve_blocked", blockers=blockers[:5])
        return out

    def manage_positions(self):
        """برای هر پوزیشن باز: استاپ تریل ATR → سفارش stop_market؛ خروج کانالی → market.

        v9.2: ابتدا _reconcile_orders وضعیت واقعی صرافی را اعمال می‌کند
        (pending/partial)، سپس خروج margin با position_close(position_id)
        انجام می‌شود (P0-1) و حد ضرر صرافی لغو می‌شود (P0-4).
        """
        actions = []
        # v9.4 Phase4 (F4): در paper هم reconcile لازم است تا رکوردهای
        # paper_adapter همان چرخهٔ ESM را طی کنند (چرخهٔ عمر Paper=Live)
        self._reconcile_orders()
        for oid, p in list(self.state["open"].items()):
            # v9.9 PHASE 7 §7.2 (ممیزی سوم P0-08) — مرز exception
            # هر پوزیشن: خطای داده/شبکهٔ یک پوزیشن نباید مدیریت
            # بقیه را بکشد. قبلاً هر خطای غیر-Nobitex (ValueError/
            # TypeError) کل چرخه را می‌برد؛ اکنون ثبت + ادامه.
            try:
                self._manage_one(oid, p, actions)
            except Exception as e:
                self.log("manage_position_error", oid=oid,
                         err=f"{type(e).__name__}: {e}")
                self.critical_alert(
                    "manage_position_error",
                    f"مدیریت پوزیشن {oid} با خطا متوقف شد "
                    f"({type(e).__name__}) — بقیهٔ پوزیشن‌ها ادامه "
                    f"می‌دهند؛ رکورد دست‌نخورده ماند.",
                    oid=oid, err=f"{type(e).__name__}: {e}")
        return actions

    def _manage_one(self, oid, p, actions):
        """v9.9 — بدنهٔ مدیریت یک پوزیشن (جدا از حلقه برای ایزوله‌سازی)."""
        # v9.3 — ESM: فقط POSITION_OPEN مدیریت می‌شود؛
        # v9.4 (F4): paper_adapter هم از همین ESM می‌گذرد؛ paper
        # قدیمی بدون esm رفتار v9.2 را دارد (بدون این بلوک)
        if not p.get("dry_run") or p.get("paper_adapter"):
            esm = self._esm(oid, p)
            st = esm.sync()
            if st == ESM.SIGNAL_CREATED:
                # مهاجرت legacy v9.2 (بدون esm): با api_id → چرخهٔ
                # reconcile از وضعیت صرافی؛ بدون api_id (دستی live) →
                # POSITION_OPEN با رفتار v9.2
                st = self._migrate_legacy(oid, p, esm)
            if st == ESM.RECOVERY_REQUIRED:
                # v9.4 (F6) — قفل بازیابی: مشاهده‌پذیر، نه HOLD خاموش
                actions.append({"oid": oid, "action": "recovery-required",
                                "reason": p.get("recovery_reason")})
                return
            if st in (ESM.EXIT_PENDING, ESM.EMERGENCY_EXIT_SUBMITTED,
                      ESM.EXIT_UNKNOWN):
                # v9.4 (F1) — خروج اضطراری هم از همان تأیید عبور می‌کند
                self._confirm_exit(oid, p, esm)
                # v9.4 Phase11 (R7) — residual خروج جزئی: exit_api_id
                # پاک شده (سفارش قدیمی دیگر مرجع نیست)؛ اگر رکورد
                # هنوز باز است و سقف تلاش نرسیده، همین چرخه برای
                # باقی‌مانده بازارسال می‌شود (نه گیر در EXIT_PENDING).
                if oid in self.state["open"] and \
                        not p.get("exit_api_id") and \
                        p.get("exit_partial") and \
                        p.get("mode") != "margin":
                    tries = int(p.get("exit_residual_tries") or 0)
                    max_tries = int(self.cfg.get(
                        "exit_residual_max_cycles", 5) or 5)
                    if tries >= max_tries:
                        self._recovery_lock(
                            oid, p,
                            f"exit_residual_stuck:{p.get('amount')}")
                        self.critical_alert(
                            "exit_residual_stuck",
                            f"بازارسال residual {oid} بعد {tries} چرخه "
                            f"همگرا نشد — قفل بازیابی (fail-closed).",
                            oid=oid)
                    else:
                        with self._lock:
                            p["exit_residual_tries"] = tries + 1
                            self._save_state()
                        self._retry_exit(oid, p, esm)
                return
            if st == ESM.EXIT_REJECTED:
                # v9.4 (F1) — بازتلاور یک‌بار در هر چرخه (نه رگبار)
                self._retry_exit(oid, p, esm)
                return
            if st == ESM.PROTECTION_FAILED:
                # چرخهٔ تأیید قبلاً خروج اضطراری را درایو کرده؛ اگر
                # این‌جا مانده یعنی ارسال شکست خورده → بازتلاور
                self._retry_exit(oid, p, esm, emergency=True)
                return
            if st != ESM.POSITION_OPEN:
                actions.append({"oid": oid, "action": "awaiting-entry",
                                "esm": st})
                return
        try:
            card, _ = self.build_card(p["symbol"])
        except NobitexAPIError:
            return
        if not card:
            return
        nb = self._symbol_nobitex(p["symbol"])
        sig = p.get("signal")
        px = card["price"]
        # استاپ تریل لحظه‌ای عین APEX (برای نمایش و سفارش حد ضرر)
        stop = card["stop_long"] if sig == "LONG" else card["stop_short"]
        exit_lvl = card["exit_long"] if sig == "LONG" else card["exit_short"]
        hit_stop = (px <= stop) if sig == "LONG" else (px >= stop)
        hit_exit = (exit_lvl is not None and
                    ((px < exit_lvl) if sig == "LONG" else (px > exit_lvl)))
        # v9.1 — مرجع اسلیپیج: سطح قیمتی که دلیل خروج روی آن است
        # v9.3 — دلیل/مرجع خروج در دفتر می‌مانَد تا _confirm_exit
        # (اسکن بعدی) همان PnL/دلیل را ببیند
        if hit_stop or hit_exit:
            p["_slip_ref"] = stop if hit_stop else (exit_lvl or px)
            p["exit_reason"] = "stop/trail" if hit_stop else "channel-exit"
        if not (hit_stop or hit_exit):
            # v9.3 — P1 تریل گارد: اگر استاپ تریلِ تازه از گاردِ
            # روی صرافی جلوتر رفته، گارد قدیمی لغو و گارد جدید
            # (مقدار پرشده) جایگزین می‌شود؛ صرافی همیشه
            # جدیدترین استاپ موتور را دارد (باگ v9.2: گارد اولیه
            # تا ابد می‌ماند).
            if not p.get("dry_run"):
                self._trail_guard(oid, p, nb, sig, stop)
            actions.append({"oid": oid, "action": "hold", "stop": round(stop, 2),
                            "price": px})
            return
        side_exit = "sell" if sig == "LONG" else "buy"
        reason = "stop/trail" if hit_stop else "channel-exit"
        if p.get("dry_run") and not p.get("paper_adapter"):
            # v9.1 — حسابداری کامل paper قدیمی (بدون adapter):
            # رفتار v9.2 حفظ شد (رکوردهای موجود سازگار می‌مانند)
            # v9.1 — حسابداری کامل paper: PnL خالص/کارمزد/اسلیپیج
            pnl = self._pnl_of(p, px, reason)
            self.log("exit_dryrun", oid=oid, reason=reason, price=px,
                     pnl_net=round(pnl["net"], 6), fee=pnl["fee"],
                     slippage=pnl["slippage"])
            with self._lock:
                self.state["open"].pop(oid, None)
                self.state["history"].append(
                    {**p, "exit": px, "exit_reason": reason,
                     # v9.4 Phase22 (P1) — oid در رکورد بسته نگه
                     # داشته می‌شود تا idempotency بعد از بسته‌شدن
                     # هم کار کند (submit همان oid → duplicate؛
                     # ممیز: تکرار در دو فراخوانی جدا).
                     "oid": oid, "client_order_id": oid,
                     "pnl_net": round(pnl["net"], 6),
                     "pnl_ccy": pnl["pnl_ccy"], "fee": pnl["fee"],
                     "slippage": pnl["slippage"], "funding": pnl["funding"],
                     "t_exit": time.time()})
                self._save_state()
            actions.append({"oid": oid, "action": "dryrun-exit", "reason": reason,
                            "pnl_net": round(pnl["net"], 6)})
        else:
            try:
                # v9.3 — ESM: خروج ارسال → EXIT_PENDING؛ دفتر/History/
                # لغو گارد فقط پس از تأییدِ واقعی بسته‌شدن (باگ v9.2:
                # حذف بلافاصله پس از ارسال، بدون تأیید پرشدن خروج).
                side_exit = "sell" if sig == "LONG" else "buy"
                if p.get("paper_adapter"):
                    # v9.4 Phase4 (F4) — خروج paper: همان گذار ESM؛
                    # id خروج = PX…؛ تأیید از adapter در _confirm_exit
                    exit_api = "PX" + uuid.uuid4().hex[:10]
                    p["paper_exit"] = True
                elif p.get("mode") == "margin":
                    # v9.2 — P0-1: خروج تعهدی با بستنِ خودِ موقعیت
                    # (positions/{id}/close) نه سفارش جدید — مطابق مستندات.
                    pid = p.get("position_id")
                    if pid is None:
                        # v9.4 (F6) — هویت سختگیرانه: بدون pid قطعی،
                        # خروج ممنوع (بستن پوزیشن غلط)؛ recovery lock
                        pid, match = self._find_position_id(p)
                        if match == "ok":
                            with self._lock:
                                p["position_id"] = pid
                                self._save_state()
                    if pid is None:
                        self._recovery_lock(oid, p, "exit_no_pid",
                                            match=match)
                        actions.append({"oid": oid,
                                        "action": "recovery-required",
                                        "code": "no_pid"})
                        return
                    r = self.client.position_close(
                        int(pid), p["amount"], execution="market")
                    # v9.4 Phase10 (adaptor) — id از آداپتور
                    from services import exchange_adaptor as ADX
                    exit_api = ADX.parse_position_id(r) or pid
                else:
                    # خروج اسپات با بازگشت به dst درست بازار
                    r = self.client.spot_add_order(
                        side_exit, nb["src"], nb["dst"], p["amount"], None,
                        execution="market", client_order_id=("X" + uuid.uuid4().hex[:10]))
                    from services import exchange_adaptor as ADX
                    exit_api = ADX.parse_order_id(r)
                esm = self._esm(oid, p)
                esm.exit_submitted(exit_api_id=exit_api, partial=False)
                esm.exit_pending()
                self.log("exit_submitted", oid=oid, reason=reason,
                         price=px, exit_api_id=exit_api)
                actions.append({"oid": oid, "action": "exit-submitted",
                                "reason": reason, "exit_api_id": exit_api})
            except NobitexUnknownOrder as e:
                # v9.7 (ممیزی دوم P0-R3) — خروج نامعلوم: قفل
                # recovery؛ reconcile با client_order_id تعیین‌تکلیف
                # می‌کند. ارسال مجدد خودکار ممنوع.
                self._recovery_lock(oid, p, "exit_unknown_network",
                                    client_order_id=e.client_order_id)
                actions.append({"oid": oid,
                                "action": "recovery-required",
                                "code": "order_unknown"})
            except NobitexAPIError as e:
                self.log("exit_error", oid=oid, code=e.code, msg=e.message)
                actions.append({"oid": oid, "action": "error", "code": e.code})

    def _trail_guard(self, oid, p, nb, sig, stop_new):
        """v9.3 — هماهنگ‌سازی گارد حد ضرر صرافی با استاپ تریل موتور.

        فقط وقتی گارد لازم است (POSITION_OPEN، filled>0): اگر استاپِ
        تریل تازه بهتر از گارد روی صرافی باشد (LONG: بالاتر؛ SHORT:
        پایین‌تر)، گارد قدیمی لغو و گارد جدید با مقدار پرشده ثبت
        می‌شود.

        v9.4 Phase5 (F5) — ترتیب امن Phase-7 + دفتر dual-guard:
        ۱) گارد جدید ثبت → ۲) لغو قدیم → ۳) اگر لغو شکست خورد:
        «هر دو id» در رکورد می‌مانَند (`dual_guard_ids`) + آلارم
        بحرانی + `state["dual_guard"]` (قفل ورود جدید تا resolve
        دستی/reconcile) — فرض «فقط یک استاپ مانده» ممنون.
        """
        try:
            filled = float(p.get("filled") or p.get("amount") or 0)
            if filled <= 0 or not nb or not stop_new:
                return
            old = p.get("stop_guard_id")
            old_px = float(p.get("guard_stop_px") or p.get("stop_px") or 0)
            better = ((stop_new > old_px) if sig == "LONG"
                      else (stop_new < old_px)) if old_px else False
            if not better:
                return
            # ۱) گارد جدید (اول ثبت؛ اگر این شکست خورد گارد قدیم سالم است)
            new_id = self._place_exchange_stop(
                nb, sig, filled, stop_new, mode=p.get("mode"))
            if not new_id:
                return
            # ۲) لغو قدیم — تنها بعد از ثبت موفق جدید
            cancel_ok = True
            if old and old != new_id:
                cancel_ok = self._cancel_order_safe(old)
            with self._lock:
                p["stop_guard_id"] = new_id
                p["guard_stop_px"] = stop_new
                if not cancel_ok and old and old != new_id:
                    # ۳) F5 — dual-guard: هر دو id در دفتر + قفل ورود
                    p["dual_guard_ids"] = sorted([old, new_id])
                    self.state.setdefault("dual_guard", {})[oid] = {
                        "guards": [old, new_id], "t": time.time()}
                    self._save_state()
                else:
                    p.pop("dual_guard_ids", None)
                    (self.state.get("dual_guard") or {}).pop(oid, None)
                    self._save_state()
            if not cancel_ok and old and old != new_id:
                self.critical_alert(
                    "dual_guard",
                    f"گارد قدیمی {old} لغو نشد ولی گارد جدید {new_id} "
                    f"ثبت شد — دو حد ضرر فعال برای {oid}! لغو دستی/رconcile "
                    f"لازم؛ تا حل شدن، ورود جدید بلوکه است.",
                    oid=oid, old_guard=old, new_guard=new_id)
                self.log("stop_guard_dual", oid=oid, old_guard=old,
                         new_guard=new_id, old_stop=old_px,
                         new_stop=stop_new)
                return
            self.log("stop_guard_trailed", oid=oid, old_stop=old_px,
                     new_stop=stop_new, new_guard=new_id, old_guard=old)
        except (TypeError, ValueError):
            return

    def _rearm_guard_after_partial(self, oid, p, remain):
        """v9.4 Phase11 (R7) — بازتنظیم گارد residual پس از خروج جزئی.

        بعد از پرشدگی جزئیِ خروج، holdings = remain ولی گارد صرافی
        هنوز به اندازهٔ مقدار اولیه است (گزارش فاز ۱: residual هرگز
        re-arm نمی‌شد). ترتیب امن الگوی F5/dual-guard:
          ۱) گارد جدید به اندازهٔ remain با قیمت استاپ رکورد؛
          ۲) لغو گارد قدیم — شکست لغو → dual_guard_ids + قفل ورود.
        شکست ثبت گارد جدید → گارد قدیم (اندازهٔ کامل) سالم می‌ماند:
        بیش‌فروش در حد ضرر — محافظه‌کارانه اما ایمن؛ آلارم می‌رود.
        """
        try:
            nb = self._symbol_nobitex(p["symbol"])
            sig = p.get("signal")
            stop_px = float(p.get("guard_stop_px")
                            or p.get("stop_px") or 0)
            if not nb or not sig or remain <= 0 or not stop_px:
                return
            old = p.get("stop_guard_id")
            new_id = self._place_exchange_stop(
                nb, sig, remain, stop_px, mode=p.get("mode"))
            if not new_id:
                self.critical_alert(
                    "guard_rearm_failed",
                    f"گارد residual برای {oid} ثبت نشد — گارد قدیم "
                    f"(اندازهٔ کامل) فعال ماند؛ بازرس دستی توصیه می‌شود.",
                    oid=oid, remain=remain)
                return
            cancel_ok = True
            if old and old != new_id:
                cancel_ok = self._cancel_order_safe(old)
            with self._lock:
                p["stop_guard_id"] = new_id
                p["guard_stop_px"] = stop_px
                p["guard_amount"] = remain
                if not cancel_ok and old and old != new_id:
                    p["dual_guard_ids"] = sorted([old, new_id])
                    self.state.setdefault("dual_guard", {})[oid] = {
                        "guards": [old, new_id], "t": time.time()}
                    self._save_state()
                else:
                    p.pop("dual_guard_ids", None)
                    (self.state.get("dual_guard") or {}).pop(oid, None)
                    self._save_state()
            if not cancel_ok and old and old != new_id:
                self.critical_alert(
                    "dual_guard",
                    f"گارد قدیمی {old} لغو نشد ولی گارد residual "
                    f"{new_id} ثبت شد — دو حد ضرر فعال برای {oid}! "
                    f"لغو دستی/reconcile لازم است؛ ورود جدید قفل شد.",
                    oid=oid, old_guard=old, new_guard=new_id)
            else:
                self.log("guard_rearmed_after_partial", oid=oid,
                         new_guard=new_id, remain=remain,
                         stop=stop_px)
        except (TypeError, ValueError):
            return

    def _confirm_exit(self, oid, p, esm):
        """v9.4 Phase1 — تأیید خروج از صرافی → POSITION_CLOSED.

        margin: position_status(pid) باید status != active بدهد؛
        spot: order_status(exit_api) باید Filled با پرشدگی کامل بدهد.
        تأیید نشد → EXIT_PENDING می‌مانَد (اسکن بعدی دوباره می‌پرسد)؛
        تأیید شد → لغو گارد + PnL نهایی + History + حذف دفتر.

        v9.4 (F1) اضافه شد:
          - خروج اضطراری (EMERGENCY_EXIT_SUBMITTED/EXIT_UNKNOWN) هم
            از همین تأیید عبور می‌کند — مسیر «بسته‌سازی خوش‌بینانه» حذف شد.
          - خطای وضعیت سفارش → EXIT_UNKNOWN (نه بمان‌بی‌صدا؛ چرخهٔ بعد
            دوباره می‌پرسد؛ اگر دوباره خطا → UNKNOWN خودش رکورد را نگه
            می‌دارد و آلارم «وضعیت نامعلوم» می‌دهد).
          - پرشدگی جزئی خروج (spot): باقی‌مانده در دفتر می‌مانَد و
            مقدار پوزیشن به باقی‌مانده کاهش می‌یابد (EXIT_PARTIAL_UNRESOLVED
            → ادامهٔ تأیید)؛ بسته‌شدن کامل فقط با پرشدگی کامل.
        """
        try:
            px = None
            if p.get("paper_exit") or str(
                    p.get("exit_api_id") or "").startswith("PX"):
                # v9.9 PHASE 6 (P0-03 ممیزی سوم) — چهار وضعیت
                # paper_fill هر یک رفتار «واقعی» خود را می‌گیرد؛
                # قبلاً New/PartiallyFilled مثل Filled رفتار می‌کردند
                # و پوزیشن بدون پرشدگی بسته اعلام می‌شد.
                from services import execution_service as XS4
                sim = XS4.paper_fill(
                    self, str(p.get("exit_api_id") or oid), None,
                    p.get("signal") or "LONG",
                    {"price": p.get("exit_ref_px") or p.get("price") or 0,
                     "amount": p.get("amount") or p.get("filled") or 0},
                    None)
                st_ = (sim.get("status") or "").lower()
                sim_filled = float(sim.get("executedAmount") or 0)
                want_qty = float(p.get("amount")
                                 or p.get("filled") or 0)
                if st_ == "rejected":
                    esm.exit_rejected(reason="paper-adapter-reject")
                    # v9.9 — رد قطعی: id مرجع دیگر معتبر نیست؛
                    # پاک شود تا retry چرخهٔ بعد سفارش تازه بفرستد
                    with self._lock:
                        p.pop("exit_api_id", None)
                        self._save_state()
                    return
                if st_ == "new":
                    # سفارش خروج پر نشده → EXIT_PENDING می‌مانَد؛
                    # پوزیشن بسته نمی‌شود (ممیزی: «New → remain
                    # EXIT_PENDING»)
                    self.log("paper_exit_unfilled", oid=oid)
                    return
                if st_ == "partiallyfilled" and sim_filled < \
                        want_qty * 0.999:
                    # فقط همان‌قدر که پر شد کاهش؛ باقی در دفتر می‌مانَد
                    remain = max(want_qty - sim_filled, 0.0)
                    avg_px = float(sim.get("averagePrice") or 0) \
                        or None
                    # v9.9.1 PHASE 2 (P0-2) — fill جزئی در Fill Ledger:
                    # PnL همین‌جا ثبت می‌شود (یک‌بار)؛ بستن نهایی فقط
                    # مانده را تسویه می‌کند (تجمیع در _pnl_of).
                    if avg_px and sim_filled > 0 and self.store is not None:
                        _fee_pct = float(self.cfg.get("fee_pct", 0.001))
                        _dir = 1 if p.get("signal") != "SHORT" else -1
                        _pnl_part = (avg_px - float(p.get("price") or 0)) \
                            * sim_filled * _dir - \
                            (float(p.get("price") or 0) + avg_px) * \
                            sim_filled * _fee_pct
                        self.store.record_fill(
                            fill_id=f"{p.get('exit_api_id') or oid}:part:"
                                    f"{sim_filled:.10g}:{avg_px:.10g}",
                            order_id=str(p.get("exit_api_id") or oid),
                            position_oid=str(oid),
                            symbol=p.get("symbol"),
                            market=p.get("market"),
                            side="sell" if p.get("signal") != "SHORT"
                                 else "buy",
                            direction="exit", qty=sim_filled, px=avg_px,
                            fee=(float(p.get("price") or 0) + avg_px) *
                                sim_filled * _fee_pct,
                            spread_cost=float(sim.get("spread_cost") or 0),
                            slippage=float(sim.get("slippage") or 0),
                            remaining_qty=remain,
                            realized_pnl=_pnl_part)
                    with self._lock:
                        p["partial_exit_filled"] = (
                            p.get("partial_exit_filled", 0.0)
                            + sim_filled)
                        p["amount"] = remain
                        p["filled"] = remain
                        p["exit_partial"] = True
                        p.pop("exit_api_id", None)
                        p["exit_qty_requested"] = remain
                        if avg_px:
                            p["partial_exit_px"] = avg_px
                        self._save_state()
                    self.log("paper_exit_partial", oid=oid,
                             filled=sim_filled, remaining=remain)
                    self.critical_alert(
                        "exit_partial",
                        f"خروج paper {oid} فقط {sim_filled} از "
                        f"{want_qty} پر شد — باقی {remain} در دفتر "
                        f"می‌مانَد (بدون ادعای بسته‌شدن).",
                        oid=oid, filled=sim_filled, remaining=remain)
                    return      # EXIT_PENDING؛ چرخهٔ بعد residual
                px = float(sim.get("averagePrice") or 0) or None
                if st_ == "filled" and want_qty > 0 and \
                        sim_filled < want_qty * 0.999:
                    # status=Filled ولی مقدار < خواسته (دیفنس عمیق)
                    px = None
            elif p.get("mode") == "margin":
                # v9.4 Phase9 (R1) — فقط position_id قطعی؛ حذف fallback
                # «exit_api_id به‌عنوان pid»: آن id سفارش/پاسخ است نه
                # موقعیت — position_status روی موجودیت غلط صدا می‌شد.
                pid = p.get("position_id")
                if pid is None:
                    # بدون pid قطعی: هویت سخت‌گیرانه بقیهٔ ESM — نه
                    # حدس با شناسهٔ نامربوط، نه بسته‌سازی خوش‌بینانه
                    pid2, match = self._find_position_id(p)
                    if pid2 is not None and match == "ok":
                        pid = pid2
                        with self._lock:
                            p["position_id"] = pid
                            self._save_state()
                    else:
                        self._recovery_lock(
                            oid, p, f"exit_confirm_no_pid:{match}",
                            match=match)
                        return
                # v9.4 Phase10 (adaptor) — پارس پاسخ از آداپتور واحد؛
                # فرض‌های شکل پاسخ در services/exchange_adaptor.py
                from services import exchange_adaptor as AD
                r = self.client.position_status(int(pid))
                v = AD.parse_position_status(r)
                st = v["state"]
                # v9.4 Phase10 (R3 هم‌خانواده) — ساختار نامعلوم پاسخ:
                # نه حدس باز/بسته؛ آلارم + ماند تا چرخهٔ بعد/دستی
                if st == AD.UNKNOWN:
                    self.log("exit_confirm_unknown_payload", oid=oid,
                             pid=pid)
                    self.critical_alert(
                        "exit_unknown_payload",
                        f"پاسخ position_status برای {oid} قابل تعیین "
                        f"نیست (pid={pid}) — ساختار ناشناخته؛ تأیید "
                        f"خروج متوقف شد تا resolve دستی.",
                        oid=oid, pid=pid)
                    return
                # v9.4 Phase9 (R5) — بسته‌شدگی جزئی: closedAmount < amount
                # یعنی residual هنوز باز است؛ پوزیشن «نیمه‌فعال» است نه
                # بسته. باقی‌مانده با position_close(idempotent) دوباره
                # بسته می‌شود؛ POSITION_CLOSED فقط با بسته‌شدن کامل.
                if st == AD.POSITION_OPEN:
                    rem = v["open_amount"]
                    if rem and rem > 1e-12:
                        # residual: دوباره close برای همان pid — فقط یک
                        # بار در هر چرخه (idempotent با exit_retry guard)
                        # v9.4 Phase9 (R5) — محافظ حلقهٔ بی‌نهایت:
                        # همگرایی جزئی مکرر (مثلاً صرافی هر بار بخشی
                        # می‌بندد و باقی dust می‌ماند) بعد از آستانهٔ
                        # exit_partial_max_cycles → recovery (نه چرخهٔ
                        # بی‌پایان EXIT_PENDING).
                        tries = int(p.get("exit_partial_tries") or 0) + 1
                        with self._lock:
                            p["exit_partial_tries"] = tries
                            self._save_state()
                        max_tries = int(self.cfg.get(
                            "exit_partial_max_cycles", 5) or 5)
                        if tries > max_tries and rem < float(
                                p.get("filled") or
                                p.get("amount") or 0) * 0.01:
                            # residual < ۱٪ مقدار → dust عملاً؛ بستن
                            # نهایی منطقی است ولی «تأیید صرافی» لازم است:
                            # رکورد با پرچم dust می‌مانَد تا resolve دستی
                            self._recovery_lock(
                                oid, p,
                                f"exit_residual_dust:{rem:.8f}",
                                residual=rem)
                            return
                        try:
                            self.client.position_close(
                                int(pid), rem, execution="market")
                            self.log("exit_residual_reclosed", oid=oid,
                                     pid=pid, residual=rem, tries=tries)
                            return          # اسکن بعدی وضعیت تازه
                        except NobitexAPIError as ex:
                            self.log("exit_residual_close_error", oid=oid,
                                     code=ex.code, msg=ex.message)
                            return
                    return          # هنوز باز — اسکن بعدی دوباره
                px = v["close_px"] or None
            else:
                if not p.get("exit_api_id"):
                    return
                # v9.4 Phase10 (adaptor) — پارس از آداپتور واحد
                from services import exchange_adaptor as AD
                r = self.client.order_status(order_id=p["exit_api_id"])
                v = AD.parse_order_status(r)
                st = v["state"]
                filled = v["filled"]
                want = float(p.get("amount") or
                             p.get("exit_qty_requested") or 0)
                if st == AD.UNKNOWN:
                    # ساختار نامعلوم — نه حدس؛ ماند تا resolve
                    self.log("exit_confirm_unknown_payload", oid=oid)
                    return
                if st == AD.ORDER_CLOSED and filled <= 0 and \
                        AD.closed_reject(r):
                    # v9.4 (F1) — رد قطعی خروج: بازتلاور چرخهٔ بعد
                    esm.exit_rejected(reason=AD.closed_reason(r))
                    with self._lock:
                        self._save_state()
                    self.critical_alert(
                        "exit_rejected",
                        f"خروج {oid} از صرافی رد شد "
                        f"({AD.closed_reason(r)}) "
                        f"— پوزیشن هنوز باز است؛ چرخهٔ بعد بازتلاور "
                        f"می‌کند.",
                        oid=oid, status=AD.closed_reason(r))
                    return
                if st != AD.ORDER_CLOSED or filled < want * 0.999:
                    if 0 < filled < want * 0.999:
                        remain = want - filled
                        # v9.9.1 PHASE 2 (P0-2) — fill جزئی live در
                        # Fill Ledger: PnL همین‌جا یک‌بار ثبت می‌شود.
                        if self.store is not None:
                            _avg = float(v.get("avg_px") or 0) or None
                            if _avg and filled > 0:
                                _fee_pct = float(self.cfg.get(
                                    "fee_pct", 0.001))
                                _dir = 1 if p.get("signal") != "SHORT" \
                                    else -1
                                _pnl_part = (_avg - float(p.get("price")
                                                    or 0)) * filled * _dir - \
                                    (float(p.get("price") or 0) + _avg) * \
                                    filled * _fee_pct
                                self.store.record_fill(
                                    fill_id=f"{p.get('exit_api_id')}:part:"
                                            f"{filled:.10g}:{_avg:.10g}",
                                    order_id=str(p.get("exit_api_id")),
                                    position_oid=str(oid),
                                    symbol=p.get("symbol"),
                                    market=p.get("market"),
                                    side="sell" if p.get("signal") != \
                                        "SHORT" else "buy",
                                    direction="exit", qty=filled, px=_avg,
                                    fee=(float(p.get("price") or 0) + _avg) *
                                        filled * _fee_pct,
                                    remaining_qty=remain,
                                    realized_pnl=_pnl_part)
                        with self._lock:
                            p["amount"] = remain
                            p["filled"] = remain
                            p["partial_exit_filled"] = (
                                p.get("partial_exit_filled", 0) + filled)
                            p["exit_partial"] = True
                            # v9.4 Phase11 (R7) — سفارش قدیمی دیگر
                            # مرجع نیست: چرخهٔ بعد با want جدید با
                            # «پرشدگی سفارش قدیمی» مقایسه می‌شد و
                            # residual باز بسته اعلام می‌شد (false
                            # closure). id پاک؛ ESM همان EXIT_PENDING
                            # می‌مانَد و _retry_exit بدون exit_api_id
                            # برای residual بازارسال می‌کند.
                            p.pop("exit_api_id", None)
                            p.pop("exit_client_order_id", None)
                            p["exit_qty_requested"] = remain
                            self._save_state()
                        self.log("exit_partial", oid=oid, filled=filled,
                                 remaining=remain)
                        self.critical_alert(
                            "exit_partial",
                            f"خروج {oid} فقط {filled} از {want} پر شد — "
                            f"باقی‌مانده {remain} در دفتر باقی می‌مانَد و "
                            f"مدیریت ادامه دارد (بدون ادعای بسته‌شدن).",
                            oid=oid, filled=filled, remaining=remain)
                        # v9.4 Phase11 (R7) — گارد residual: بعد از
                        # فروش جزئی holdings = remain ولی گارد صرافی هنوز
                        # مقدار اولیه است. بازتنظیم «امن» (الگوی F5):
                        # اول گارد جدید به اندازهٔ remain، بعد لغو قدیم؛
                        # شکست لغو → dual_guard + قفل ورود.
                        self._rearm_guard_after_partial(oid, p, remain)
                        return          # چرخهٔ بعد: _retry_exit residual
                    # سفارش هنوز باز/ناقص (Filled<خواسته یا OPEN):
                    # بسته‌شدن ممنوع — EXIT_PENDING می‌مانَد
                    return
                px = v["avg_px"] or None
            # ── v9.9.1 PHASE 1 (ممیزی چهارم P0-1) — تأیید قیمت خروج:
            # فقط قیمت «اجرا» معتبر (fill/تأیید صرافی) پذیرفته می‌شود.
            # مسیر fallback قبلی (build_card → قیمت ورود) حذف شد:
            # قیمت جایگزین هرگز «مدرک اجرا» نیست.
            if not px:
                # بدون قیمت اجرای معتبر → بسته‌شدن ممنوع؛ EXIT_PENDING
                # می‌مانَد (چرخهٔ بعد دوباره reconcile می‌کند)؛ آلارم
                # «fill_price_missing» می‌رود (نه سکوت، نه حدس).
                self.log("exit_fill_price_missing", oid=oid,
                         state=str(p.get("esm")))
                self.critical_alert(
                    "exit_fill_price_missing",
                    f"خروج {oid} پر شد ولی قیمت اجرای معتبر نیست — "
                    f"بسته‌شدن ممنوع؛ EXIT_PENDING می‌مانَد تا قیمت fill "
                    f"واقعی به دست آید (قیمت جایگزین ثبت نمی‌شود).",
                    oid=oid)
                return
            reason = p.get("exit_reason") or "stop/trail"
            pnl = self._pnl_of(p, px, reason)
            # v9.9.1 PHASE 2 — fill نهایی در Fill Ledger (idempotent:
            # fill_id از order/px/qty ساخته می‌شود؛ تکرار → no-op)
            if self.store is not None and px:
                _fee_pct2 = float(self.cfg.get("fee_pct", 0.001))
                _dir2 = 1 if p.get("signal") != "SHORT" else -1
                _qty2 = float(p.get("amount") or 0)
                self.store.record_fill(
                    fill_id=f"final:{oid}:{_qty2:.10g}:{px:.10g}",
                    order_id=str(p.get("exit_api_id") or oid),
                    position_oid=str(oid),
                    symbol=p.get("symbol"), market=p.get("market"),
                    side="sell" if p.get("signal") != "SHORT" else "buy",
                    direction="exit", qty=_qty2, px=float(px),
                    fee=(float(p.get("price") or 0) + float(px)) * _qty2 *
                        _fee_pct2,
                    remaining_qty=0.0,
                    realized_pnl=float(pnl["net"]) - float(
                        self.store.position_exit_totals(
                            oid).get("exit_realized_pnl") or 0)
                    if self.store else float(pnl["net"]))
            esm.position_closed(pnl)
            # لغو گارد فقط پس از تأیید خروج (باگ v9.2: لغو بلافاصله)
            self._cancel_order_safe(p.get("stop_guard_id"))
            self.log("exit_confirmed", oid=oid, price=px,
                     pnl_net=round(pnl["net"], 6), fee=pnl["fee"],
                     slippage=pnl["slippage"], funding=pnl["funding"])
            with self._lock:
                self.state["open"].pop(oid, None)
                self.state["recovery"] = self.state.get("recovery") or {}
                self.state["recovery"].pop(oid, None)
                self.state["history"].append(
                    {**p, "exit": px, "exit_reason": reason,
                     # v9.4 Phase22 (P1) — idempotency بعد از بسته‌شدن
                     "oid": oid, "client_order_id": oid,
                     "pnl_net": round(pnl["net"], 6),
                     "pnl_ccy": pnl["pnl_ccy"],
                     "fee": pnl["fee"], "slippage": pnl["slippage"],
                     "funding": pnl["funding"],
                     "t_exit": time.time()})
                self._save_state()
        except NobitexAPIError as e:
            # v9.4 (F1) — وضعیت نامعلوم: رکورد نگه داشته می‌شود و
            # EXIT_UNKNOWN علامت می‌خورد (نه بسته‌سازی، نه سکوت)
            try:
                esm.exit_unknown(reason=f"[{e.code}] {e.message}")
                with self._lock:
                    self._save_state()
            except ESM.TransitionError:
                self.log("esm_transition_skip", oid=oid,
                         where="exit_unknown_confirm")
            self.log("exit_confirm_error", oid=oid, code=e.code, msg=e.message)
            self.critical_alert(
                "exit_unknown",
                f"وضعیت سفارش خروج {oid} قابل تعیین نیست "
                f"[{e.code}] — پوزیشن دست‌نخورده در دفتر می‌مانَد؛ "
                f"اسکن بعدی دوباره reconcile می‌کند. سفارش تکراری ارسال نمی‌شود.",
                oid=oid, code=e.code)
        except (TypeError, ValueError):
            return

    def _retry_exit(self, oid, p, esm, emergency=False):
        """v9.4 (F1) — بازتلاور امن خروج پس از رد/شکست (یک‌بار در چرخه).

        idempotency: اگر سفارش خروج قبلی هنوز live است (exit_api_id موجود
        و وضعیت Active) بازارسال نمی‌کنیم — فقط status می‌پرسیم. یعنی
        «رد قطعی → بازارسال» و «وضعیت نامعلوم → فقط پرسش» (قاعدهٔ
        Phase-4/6 پرامپت: تایم‌اوت ≠ رد؛ بازارسال کور ممنوع).
        """
        try:
            # اگر سفارش خروج زنده است → فقط تأیید (بازارسال = تکرار!)
            if p.get("exit_api_id"):
                self._confirm_exit(oid, p, esm)
                return
            px = None
            try:
                card, _ = self.build_card(p["symbol"])
                px = card["price"]
            except (NobitexAPIError, TypeError):
                px = float(p.get("price") or 0)
            if emergency:
                self._emergency_exit(oid, p, esm, px)
                return
            # خروج عادی بازتلاور: همان مسیر manage (ساده‌شده، بدون
            # بازمحاسبهٔ شرط خروج — شرط قبلی معتبر است چون رکورد در
            # حالت خروج بوده)
            qty = float(p.get("amount") or 0)
            if qty <= 0:
                return
            nb = self._symbol_nobitex(p["symbol"])
            sig = p.get("signal")
            client_oid = p.get("exit_client_order_id") or \
                ("X" + uuid.uuid4().hex[:10])
            # v9.9 PHASE 6 — retry در paper: سفارش PX داخلی (نه
            # spot_add_order واقعی)؛ همان قرارداد submit خروج paper
            if p.get("paper_adapter") or p.get("paper_exit"):
                exit_api = "PX" + uuid.uuid4().hex[:10]
                with self._lock:
                    p["paper_exit"] = True
                esm.emergency_exit_submitted(
                    exit_api_id=exit_api,
                    client_order_id=client_oid, qty=qty)
                esm.exit_pending()
                with self._lock:
                    p["exit_api_id"] = exit_api
                    p["exit_client_order_id"] = client_oid
                    self._save_state()
                self.log("exit_retry_submitted", oid=oid,
                         exit_api_id=exit_api, qty=qty, mode="paper")
                return
            if p.get("mode") == "margin":
                pid = p.get("position_id")
                if pid is None:
                    pid, match = self._find_position_id(p)
                    if match == "ok":
                        with self._lock:
                            p["position_id"] = pid
                            self._save_state()
                    if pid is None:
                        self._recovery_lock(oid, p, "retry_exit_no_pid",
                                            match=match)
                        return
                r = self.client.position_close(int(pid), qty,
                                               execution="market")
                # v9.4 Phase10 (adaptor) — id از آداپتور (فرض PO1)
                from services import exchange_adaptor as ADR
                exit_api = ADR.parse_position_id(r) or pid
            else:
                r = self.client.spot_add_order(
                    "sell" if sig == "LONG" else "buy",
                    nb["src"], nb["dst"], qty, None,
                    execution="market", client_order_id=client_oid)
                from services import exchange_adaptor as ADR
                exit_api = ADR.parse_order_id(r)
            # v9.4 Phase11 (R7) — بازارسال residual از EXIT_PENDING:
            # گذار بحرانی نیست؛ exit_submitted (نه emergency) — ثبت
            # سفارش جدید residual، سپس همان چرخهٔ تأیید
            if p.get("exit_partial"):
                esm.exit_submitted(exit_api_id=exit_api, partial=True)
            else:
                esm.emergency_exit_submitted(exit_api_id=exit_api,
                                            client_order_id=client_oid,
                                            qty=qty)
            esm.exit_pending()
            with self._lock:
                p["exit_api_id"] = exit_api
                p["exit_client_order_id"] = client_oid
                # v9.4 Phase11 (R7) — residual: پرچم بماند تا چرخهٔ
                # بعد دوباره residual-guard/بازارسال را درایو کند
                if p.get("exit_partial"):
                    p["exit_residual_tries"] = \
                        int(p.get("exit_residual_tries") or 0) + 1
                self._save_state()
            self.log("exit_retry_submitted", oid=oid, exit_api_id=exit_api,
                     qty=qty)
        except NobitexUnknownOrder as e:
            # v9.7 (ممیزی دوم P0-R3) — بازتلاور خروج نامعلوم: قفل
            # recovery + exit_rejected؛ reconcile بعدی با همان
            # client_order_id تعیین‌تکلیف می‌کند (ارسال مجدد ممنوع).
            self._recovery_lock(
                oid, p, "exit_retry_unknown_network",
                client_order_id=(e.client_order_id or client_oid))
            try:
                esm.exit_rejected(reason="network_unknown")
            except ESM.TransitionError:
                self.log("esm_transition_skip", oid=oid,
                         where="exit_rejected_network_unknown")
        except NobitexAPIError as e:
            try:
                esm.exit_rejected(reason=f"[{e.code}] {e.message}")
            except ESM.TransitionError:
                self.log("esm_transition_skip", oid=oid,
                         where="exit_rejected_api_error")
            with self._lock:
                self._save_state()
            self.log("exit_retry_error", oid=oid, code=e.code, msg=e.message)
            self.critical_alert(
                "exit_retry_rejected",
                f"بازتلاور خروج {oid} رد شد [{e.code}] — پوزیشن زنده "
                f"مانَد؛ چرخهٔ بعد دوباره تلاش می‌کند.",
                oid=oid, code=e.code)

    def _pnl_of(self, p, px_exit, reason):
        """حسابداری خروج (v9.3 → v9.9.1 PHASE 2).

        paper: (خروج − ورود)×مقدار با علامت جهت؛ کارمزد ورود+خروج
        (fee_pct ٪ از notional ورود و خروج)؛ اسلیپیج = انحراف خروج از
        سطح قیمتی که دلیل خروج روی آن تعریف شده (استاپ/کانال)؛
        فاندینگ (P1-5): هزینهٔ نگهداری margin — نرخ ساعتی × ساعت×
        notional×اهرم برای margin (paper مدل‌سازی می‌شود).
        v9.3 — P1: نتیجه در واحد پوزیشن محاسبه و `pnl_ccy` ثبت
        می‌شود؛ مصرف‌کننده‌های USDT (`_realized_paper_pnl`) ریال را
        با نرخ لحظه‌ای تبدیل می‌کنند (باگ v9.2: rls مستقیم مثل USDT).

        v9.9.1 (ممیزی چهارم P0-2) — سود/زیان خروج‌های جزئیِ قبلی
        از Fill Ledger وارد نتیجهٔ نهایی می‌شود: قبلاً فقط مقدار
        «باقی‌مانده» محاسبه می‌شد و PnL خروج‌های قبلی (۳۰+۲۰ واحد
        در سناریوی ممیز) در بستن نهایی گم می‌شد. اکنون:
          net = Σ PnL(forex fills قبلی) + PnL(این خروج) − همهٔ کارمزدها.
        مقدار «amount» در رکورد بعد از هر خروج جزئی به باقی‌مانده
        کاهش یافته و exit_totals از store می‌آید — تک‌منبع حقیقت.
        """
        amt = float(p.get("amount") or 0)
        px_in = float(p.get("price") or 0)
        direction = 1 if p.get("signal") != "SHORT" else -1
        gross = (px_exit - px_in) * amt * direction
        fee_pct = float(self.cfg.get("fee_pct", 0.001))
        fee = (px_in + px_exit) * amt * fee_pct
        slip = float(p.get("_slip_ref") or 0)
        slippage = (px_exit - slip) * amt * direction if slip else 0.0
        # P1-5 — فاندینگ نگهداری تعهدی (paper)
        funding = 0.0
        if p.get("mode") == "margin" or \
                (p.get("mode") is None and self.cfg.get("mode") == "margin"):
            rate_h = float(self.cfg.get("funding_rate_hour", 0.00005))
            hours = max(0.0, (time.time() - float(p.get("t") or 0)) / 3600.0)
            lev = float(p.get("leverage") or 1)
            funding = px_in * amt * lev * rate_h * hours
        # v9.9.1 P0-2 — خروج‌های جزئی قبلی از Fill Ledger:
        prev = {"exit_realized_pnl": 0.0, "exit_fee": 0.0,
                "exit_spread": 0.0, "exit_slip": 0.0, "exit_qty": 0.0}
        if self.store is not None and p.get("oid"):
            try:
                got = self.store.position_exit_totals(p.get("oid"))
                if got:
                    prev = got
            except Exception:
                # ledger در دسترس نیست → محاسبهٔ نهایی فقط مانده؛
                # PnL قبلی در رکورد partial_exit_* موجود است (legacy)
                prev = {
                    "exit_qty": float(p.get("partial_exit_filled") or 0),
                    "exit_fee": 0.0, "exit_spread": 0.0,
                    "exit_slip": 0.0,
                    "exit_realized_pnl": float(
                        p.get("partial_exit_pnl") or 0)}
        prev_pnl = float(prev.get("exit_realized_pnl") or 0)
        prev_fee = float(prev.get("exit_fee") or 0)
        return {"gross": gross, "fee": round(fee + prev_fee, 6),
                "slippage": round(slippage, 6),
                "funding": round(funding, 6),
                "net": gross - fee - funding + prev_pnl,
                "pnl_ccy": (p.get("dst") or
                            ("rls" if "IRT" in (p.get("market") or "")
                             else "usdt")).lower()}

    # ─────────────────......... حلقهٔ پس‌زمینه
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self.log("engine_start")

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.log("engine_stop")

    def _loop(self):
        # v9.9 PHASE 7 §7.1 (ممیزی سوم P0-08) — آشتی‌سازی فوری در
        # Start: چرخهٔ اول «قبل از» wait اجرا می‌شود تا پوزیشن‌های
        # باز بلافاصله مدیریت شوند (قبلاً اولین اسکن بعد از کل
        # فاصلهٔ scan_interval اتفاق می‌افتاد؛ GUI == CLI == سرویس).
        try:
            self.scan_once()
        except Exception as e:
            self.log("startup_scan_error",
                     err=f"{type(e).__name__}: {e}")
        try:
            self.manage_positions()
        except Exception as e:
            self.log("startup_manage_error",
                     err=f"{type(e).__name__}: {e}")
        while not self._stop.wait(self.cfg["scan_interval_min"] * 60):
            # v9.7 (ممیزی دوم P0-R4) — اسکن و مدیریت پوزیشن مستقل:
            # قبلاً هر دو در یک try بودند؛ خطای دادهٔ یک نمادِ حتی
            # بدون پوزیشن، manage_positions را می‌بلید (بازتولید
            # ممیز). اکنون هر کدام مرز exception خودش را دارد —
            # خطای اسکن هرگز رسیدگی به پوزیشن‌های باز را متوقف نمی‌کند.
            try:
                self.scan_once()
            except Exception as e:
                self.log("scan_error_global",
                         err=f"{type(e).__name__}: {e}")
            try:
                self.manage_positions()
            except Exception as e:
                self.log("manage_positions_error",
                         err=f"{type(e).__name__}: {e}")
                time.sleep(30)
