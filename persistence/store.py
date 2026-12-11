#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""persistence/store.py — لایهٔ ماندگاری APEX v9.3 Stabilization.

اهداف (فاز ۳ پرامپت):
- ledger رخداد SQLite (orders/fills/positions/risk_events/halts/audit)
  با نوشتن تراکنشی؛ جدول state JSON برای بازیابی ساختارمند.
- atomic write با os.replace (بدون فایل نیمه‌کاره).
- بکاپ چرخشی که هرگز راز ندارد.
- بازیابی کرش: `recover()` دفتر را از ledger بازسازی می‌کند.

سازگاری: فایل‌های JSON موجود (engine_state/journal) سر جای خود می‌مانند
و همچنان مرجع runtime هستند؛ Store «حلقهٔ بازرسی» است نه جایگزین.
"""

import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  t REAL NOT NULL,
  kind TEXT NOT NULL,
  oid TEXT,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_oid ON events(oid);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY, v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS intents (
  oid TEXT PRIMARY KEY,
  t REAL NOT NULL,
  origin TEXT NOT NULL,
  symbol TEXT, market TEXT, side TEXT, op TEXT,
  mode TEXT, amount REAL, price REAL, notional REAL,
  stop_px REAL, leverage INTEGER,
  state TEXT NOT NULL,
  api_id TEXT,
  attempts INTEGER DEFAULT 0,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_intents_state ON intents(state);
-- v9.5.1 P0-3 (ممیزی): intent_id کاربر — رزرو قبل از ارسال.
-- UNIQUE روی intent_id: همان intent هرگز دو رکورد نمی‌سازد.
CREATE TABLE IF NOT EXISTS user_intents (
  intent_id TEXT PRIMARY KEY,
  oid TEXT NOT NULL,
  t REAL NOT NULL,
  origin TEXT, symbol TEXT, market TEXT, side TEXT,
  mode TEXT, amount REAL, price REAL, leverage INTEGER,
  state TEXT NOT NULL,
  api_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_user_intents_state ON user_intents(state);
-- v9.6 P1-1 — lease انحصاری Engine: یک state_dir، یک Engine زنده.
CREATE TABLE IF NOT EXISTS engine_lease (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  owner TEXT NOT NULL,
  heartbeat_ts REAL NOT NULL
);
-- v9.6 فاز ۶ (§5 ممیزی) — سند تعیین‌تکلیف Recovery: چه کسی،
-- کِی، با چه نتیجه‌ای sentinelها را رفع کرد.
CREATE TABLE IF NOT EXISTS recovery_resolution (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  t REAL NOT NULL,
  resolved_by TEXT NOT NULL,
  detail TEXT
);
-- v9.9.1 PHASE 2 (ممیزی چهارم P0-2) — Fill Ledger تغییرناپذیر:
-- هر پرشدگی واقعی/شبیه‌سازی‌شده یک رکورد با Fill ID یکتا.
-- UNIQUE(fill_id): idempotent — تکرار همان fill هرگز دوبار
-- PnL/کارمزد ثبت نمی‌کند. رکوردها فقط INSERT هستند (حذف/ویرایش ممنوع).
CREATE TABLE IF NOT EXISTS fill_ledger (
  fill_id TEXT PRIMARY KEY,
  t REAL NOT NULL,
  order_id TEXT NOT NULL,
  position_oid TEXT NOT NULL,
  symbol TEXT, market TEXT, side TEXT,
  direction TEXT NOT NULL,          -- entry | exit
  qty REAL NOT NULL,
  px REAL NOT NULL,
  fee REAL NOT NULL DEFAULT 0.0,
  spread_cost REAL NOT NULL DEFAULT 0.0,
  slippage REAL NOT NULL DEFAULT 0.0,
  remaining_qty REAL,                -- مقدار باقی‌ماندهٔ پوزیشن بعد این fill
  realized_pnl REAL                  -- برای exit fillها (تجمعی نیست؛ همان fill)
);
CREATE INDEX IF NOT EXISTS idx_fill_position ON fill_ledger(position_oid);
CREATE INDEX IF NOT EXISTS idx_fill_order ON fill_ledger(order_id);
"""


def atomic_write_json(path, obj):
    """نوشتن اتمیک JSON — tmp + os.replace (بدون حالت نیمه‌کاره)."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        # فایل خراب: نسخهٔ بکاپ چرخشی را امتحان کن
        for i in (3, 2, 1):
            bak = f"{path}.bak{i}"
            if os.path.exists(bak):
                try:
                    with open(bak, encoding="utf-8") as f:
                        return json.load(f)
                except (json.JSONDecodeError, OSError):
                    continue
        return default


def rotate_backup(path, keep=3):
    """چرخش بکاپ: path.bak1→bak2→bak3 (حذف)، path→bak1."""
    if not os.path.exists(path):
        return
    try:
        if os.path.exists(path + ".bak3"):
            os.remove(path + ".bak3")
        for i in (2, 1):
            src, dst = f"{path}.bak{i}", f"{path}.bak{i+1}"
            if os.path.exists(src):
                os.replace(src, dst)
        os.replace(path, path + ".bak1")
    except OSError:
        pass


# v9.7 (ممیزی دوم 5.2) — redaction مستقل از نام‌گذاری دقیق:
# قبلاً فقط ۹ کلید case-sensitive پوشش داده می‌شد؛ APEX_PUBLIC_KEY،
# APEX_TG_BOT_TOKEN، APEX_TG_CHAT_ID، APEX_BALE_TOKEN، Authorization
# و Api-Key نشت می‌کردند (بازتولید ممیز). اکنون:
#  ۱) تطبیق case-insensitive
#  ۲) زیررشته‌های حساس (token/key/secret/auth/password/credential)
#  ۳) بازگشتی روی dict/list تو‌درتو
# استثنا: کلیدهای عملیاتی حاوی «key» که مقدار عددی/بولی‌اند رد
# نمی‌شوند (فقط مقادیر رشته‌ای حساس‌اند).
SECRET_KEYS = ("private_key", "token", "tg_bot_token", "tg_chat_id",
               "bale_token", "bale_chat_id", "APEX_PRIVATE_KEY",
               "APEX_TOKEN", "public_key")

# الگوهای زیررشته‌ای (case-insensitive) — هر کلیدی که یکی از این‌ها
# را «شامل» باشد و مقدارش رشته باشد → راز فرض می‌شود.
_SECRET_SUBSTRINGS = ("key", "token", "secret", "password",
                      "authorization", "auth", "credential", "cookie",
                      "chat_id")


def _is_secret_key(k):
    if not isinstance(k, str):
        return False
    kl = k.lower()
    if kl in SECRET_KEYS:
        return True
    return any(s in kl for s in _SECRET_SUBSTRINGS)


def redact(obj):
    """نسخهٔ بدون راز — برای بکاپ/خروجی؛ مقادیر راز با «***» جایگزین.

    بازگشتی و case-insensitive. chat_id/شناسه‌های محرمانه حتی عددی هم
    رازند (APEX_TG_CHAT_ID نشت کرد در ممیزی دوم) — پس مقدارِ هر کلید
    حساس، هر نوعی که باشد (str/int/bytes) رد می‌شود.
    """
    if isinstance(obj, dict):
        return {k: ("***" if _is_secret_key(k) else redact(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    return obj


class Store:
    """SQLite ledger + ابزار بازیابی — thread-safe (lock)."""

    def __init__(self, state_dir, journal=None):
        self.dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, "apex_ledger.sqlite")
        self._lock = threading.RLock()
        self.journal = journal or (lambda *a, **k: None)
        # v9.5.1 (fault-injection FI-8) — فایل ledger خراب نباید
        # startup را بکشد: بکاپ قرنطینه + فایل تازه. رخداد در
        # journal می‌رود؛ caller (recovery fail-closed) ادامه می‌دهد.
        self.quarantined = False
        try:
            self._db = sqlite3.connect(self.path,
                                        check_same_thread=False)
            # v9.6 P1-1 — WAL + busy_timeout: چند پردازش/دو Engine
            # روی یک فایل بدون database-locked-fail؛ atomic-reserve
            # روی IMMEDIATE تراکنش‌ها تکیه می‌کند
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.executescript(SCHEMA)
            self._db.commit()
        except sqlite3.DatabaseError as e:
            self.quarantined = True
            q = self.path + ".corrupt." + str(int(time.time()))
            try:
                os.replace(self.path, q)
            except OSError:
                pass
            try:
                if os.path.exists(self.path):
                    os.remove(self.path)
            except OSError:
                pass
            self._db = sqlite3.connect(self.path,
                                      check_same_thread=False)
            self._db.executescript(SCHEMA)
            self._db.commit()
            self.journal("ledger_quarantined", err=str(e)[:120],
                          backup=os.path.basename(q) if q else None)

    # ── v9.6 P0-4 (ممیزی) — اتصال قرنطینه = fail-closed موتور
    # دیتابیس تازه یعنی «دفتر سابق نامعلوم»؛ NOT «اجازهٔ ادامه».
    # TradeEngine این فلگ را می‌خواند و ورود جدید را قفل می‌کند.
    def ledger_quarantined(self):
        """آیا این Store با قرنطینهٔ دفتر خراب شروع کرد؟ (P0-4)"""
        return bool(self.quarantined)

    # ── v9.6 P1-1 (ممیزی) — engine lease: یک DB، یک Engine زنده
    # دو TradeEngine مستقل روی یک state_dir → lease گرفتن در
    # startup؛ heartbeat تازه می‌شود؛ osc، تازگی 300s.
    ENGINE_LEASE_TTL = 300.0

    def acquire_engine_lease(self, owner, ttl=None):
        """تلاش برای lease انحصاری؛ False یعنی Engine دیگری زنده است.

        fail-closed: نبود lease به «تازه» تفسیر نمی‌شود اگر رکورد
        کهنه‌تر از TTL وجود داشته باشد؛ کهنه → بازپس‌گیری مجاز.
        """
        ttl = ttl or self.ENGINE_LEASE_TTL
        now = time.time()
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                cur = self._db.execute(
                    "SELECT owner, heartbeat_ts FROM engine_lease"
                    " WHERE id=1")
                r = cur.fetchone()
                if r and now - float(r[1] or 0) < ttl and \
                        r[0] != owner:
                    self._db.rollback()
                    return False, r[0]
                self._db.execute(
                    "INSERT OR REPLACE INTO engine_lease(id, owner,"
                    " heartbeat_ts) VALUES(1, ?, ?)", (owner, now))
                self._db.commit()
                return True, (r[0] if r and r[0] != owner else None)
            except sqlite3.DatabaseError:
                self._db.rollback()
                return False, None

    def heartbeat_engine_lease(self, owner):
        with self._lock:
            try:
                self._db.execute(
                    "UPDATE engine_lease SET heartbeat_ts=?"
                    " WHERE id=1 AND owner=?", (time.time(), owner))
                self._db.commit()
            except sqlite3.DatabaseError:
                pass

    def release_engine_lease(self, owner):
        with self._lock:
            try:
                self._db.execute(
                    "DELETE FROM engine_lease WHERE id=1 AND owner=?",
                    (owner,))
                self._db.commit()
            except sqlite3.DatabaseError:
                pass

    # ── v9.6 فاز ۶ (§5 ممیزی) — جدول تعیین‌تکلیف Recovery: ثبت
    # نتیجهٔ resolve با شناسهٔ مسئول؛ sentinelها فقط با سند اینجا
    # پاک می‌شوند (auto_trader.resolve_recovery).
    def record_recovery_resolution(self, resolved_by, detail):
        """ثبت نتیجهٔ بررسی/تأیید recovery — سند قابل ممیزی."""
        with self._lock:
            self._db.execute(
                "INSERT INTO recovery_resolution(t, resolved_by,"
                " detail) VALUES(?,?,?)",
                (time.time(), str(resolved_by), json.dumps(
                    detail or {}, ensure_ascii=False)))
            self._db.commit()

    def recovery_resolutions(self, limit=50):
        with self._lock:
            try:
                cur = self._db.execute(
                    "SELECT t, resolved_by, detail FROM"
                    " recovery_resolution ORDER BY t DESC LIMIT ?",
                    (limit,))
                return [{"t": r[0], "resolved_by": r[1],
                         "detail": json.loads(r[2] or "{}")}
                        for r in cur.fetchall()]
            except sqlite3.DatabaseError:
                return []

    # ── رخداد
    def record_fill(self, fill_id, order_id, position_oid, symbol, market,
                    side, direction, qty, px, fee=0.0, spread_cost=0.0,
                    slippage=0.0, remaining_qty=None, realized_pnl=None):
        """v9.9.1 PHASE 2 — ثبت fill تغییرناپذیر + idempotent.

        fill_id یکتا (PK): تکرار INSERT همان fill_id → no-op برمی‌گردد؛
        PnL/کارمزد هیچ‌وقت دوبار ثبت نمی‌شود (ممیزی P0-2).
        مقدار برگشتی: True = ثبت تازه؛ False = تکرار (idempotent).
        """
        with self._lock:
            cur = self._db.execute(
                "SELECT 1 FROM fill_ledger WHERE fill_id=?", (fill_id,))
            if cur.fetchone():
                return False
            self._db.execute(
                "INSERT INTO fill_ledger(fill_id,t,order_id,position_oid,"
                "symbol,market,side,direction,qty,px,fee,spread_cost,"
                "slippage,remaining_qty,realized_pnl) VALUES(?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?)",
                (str(fill_id), time.time(), str(order_id),
                 str(position_oid), symbol,
                 market, side, direction, float(qty), float(px),
                 float(fee or 0), float(spread_cost or 0),
                 float(slippage or 0),
                 (None if remaining_qty is None else float(remaining_qty)),
                 (None if realized_pnl is None else float(realized_pnl))))
            self._db.commit()
            return True

    def fills_for_position(self, position_oid):
        """همهٔ fillهای یک پوزیشن — ASC (ترتیب واقعی رخداد)."""
        with self._lock:
            cur = self._db.execute(
                "SELECT fill_id,t,order_id,direction,qty,px,fee,"
                "spread_cost,slippage,remaining_qty,realized_pnl "
                "FROM fill_ledger WHERE position_oid=? ORDER BY t, fill_id",
                (str(position_oid),))
            return [{"fill_id": r[0], "t": r[1], "order_id": r[2],
                     "direction": r[3], "qty": r[4], "px": r[5],
                     "fee": r[6], "spread_cost": r[7],
                     "slippage": r[8], "remaining_qty": r[9],
                     "realized_pnl": r[10]} for r in cur.fetchall()]

    def position_exit_totals(self, position_oid):
        """جمع دقیق خروج‌های ثبت‌شدهٔ یک پوزیشن از Fill Ledger.

        v9.9.1 P0-2 — «سود و زیان خروج‌های جزئی گم می‌شود»: این
        تابع تک‌منبع جمع PnL/کارمزد/مقدار خروج‌های قبلی است؛
        بستن نهایی فقط مانده را تسویه می‌کند.
        """
        with self._lock:
            cur = self._db.execute(
                "SELECT COALESCE(SUM(qty),0), COALESCE(SUM(fee),0), "
                "COALESCE(SUM(spread_cost),0), COALESCE(SUM(slippage),0), "
                "COALESCE(SUM(realized_pnl),0) FROM fill_ledger "
                "WHERE position_oid=? AND direction='exit'",
                (str(position_oid),))
            r = cur.fetchone()
            return {"exit_qty": float(r[0] or 0), "exit_fee": float(r[1] or 0),
                    "exit_spread": float(r[2] or 0),
                    "exit_slip": float(r[3] or 0),
                    "exit_realized_pnl": float(r[4] or 0)}

    def fills_all(self):
        """مطمئن‌سازی تست‌ها — شمارش کل fillهای ثبت‌شده."""
        with self._lock:
            cur = self._db.execute("SELECT COUNT(*) FROM fill_ledger")
            return int(cur.fetchone()[0])

    def record(self, kind, oid=None, payload=None):
        """ثبت رخداد ledger (تراکنشی). payload دیکشنری ساده."""
        with self._lock:
            self._db.execute(
                "INSERT INTO events(t, kind, oid, payload) VALUES(?,?,?,?)",
                (time.time(), kind, oid,
                 json.dumps(payload or {}, ensure_ascii=False)))
            self._db.commit()

    def events(self, kind=None, oid=None, limit=1000, order="ASC"):
        """v9.6 P0-2a (ممیزی) — ترتیب پیش‌فرض ASC (قدیم→جدید).

        ممیز بازتولید کرد: DESC در recover() یعنی رخداد قدیمی روی
        وضعیت جدیدتر می‌نشیند → معاملهٔ EXIT_CONFIRMED به ENTRY_SUBMITTED
        برگردد. پارامتر order فقط برای مصرف‌کنندهٔ بیرونی Desc-with-limit
        (UIهای «آخرین رخدادها»)؛ منطق بازیابی همیشه ASC می‌خواند.
        """
        q = "SELECT t, kind, oid, payload FROM events"
        cond, args = [], []
        if kind:
            cond.append("kind=?"); args.append(kind)
        if oid:
            cond.append("oid=?"); args.append(oid)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += f" ORDER BY id {order} LIMIT ?"
        args.append(limit)
        with self._lock:
            cur = self._db.execute(q, args)
            return [{"t": r[0], "kind": r[1], "oid": r[2],
                     "payload": json.loads(r[3] or "{}")}
                    for r in cur.fetchall()]

    # ── فراداده
    def set_meta(self, k, v):
        with self._lock:
            self._db.execute(
                "INSERT INTO meta(k, v) VALUES(?, ?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (k, json.dumps(v, ensure_ascii=False)))
            self._db.commit()

    def get_meta(self, k, default=None):
        with self._lock:
            cur = self._db.execute("SELECT v FROM meta WHERE k=?", (k,))
            row = cur.fetchone()
            return json.loads(row[0]) if row else default

    # ── بازیابی کرش
    def recover(self, live_open):
        """بازیابی دفتر از ledger — رکوردهای live که در دفتر نیستند.

        live_open: دیکشنری state["open"] فعلی. خروجی: لیست رکوردهای
        ENTRY_SUBMITTED ثبت‌شده در ledger که دفتر آن‌ها را ندارد (کرش
        بین ثبت و _save_state)؛ برای reconcile در اسکن بعدی.
        v9.5.1 P0-2 (ممیزی) — دو منبع:
          ۱) events esm_transition (حالا واقعاً ثبت می‌شود؛ قبلاً
             فقط JSONL می‌رفت → همیشه خالی)؛
          ۲) intentهای غیرنهایی PENDING_SEND/SENT/ORDER_UNKNOWN
             که دفتر آن‌ها را ندارد (پنجرهٔ کرش بین record_intent
             و save_state) — seed از خود intent ساخته می‌شود.
        """
        missing = []
        # v9.6 P0-2a (ممیزی) — وضعیت نهایی هر OID = آخرین Transition
        # معتبر در ترتیب زمانی (ASC). بازتولید ممیز: حلقهٔ DESC با
        # بازنویسی سادهٔ دیکشنری، EXIT_CONFIRMED را ENTRY_SUBMITTED
        # می‌کرد. اکنون events ASC است؛ در پیمایش ASC، آخرین نوشتهٔ
        # هر oid همان جدیدترین رخداد است — بدون ریسک بازنشانی.
        seen = {}
        for ev in self.events(kind="esm_transition", limit=10000):
            oid = ev["oid"]
            if not oid:
                continue
            esm = ev["payload"].get("esm")
            if esm:                     # esm خالی/None وضعیت را بی‌اثر رها می‌کند
                seen[oid] = esm
        for oid, st in seen.items():
            if st == "ENTRY_SUBMITTED" and oid not in live_open:
                # v9.6 P0-2a — آخرین رخدادِ همان oid (ASC → index -1)
                evs = self.events(oid=oid, limit=1000)
                if evs:
                    missing.append({"oid": oid, "esm": st,
                                    "last": evs[-1]["payload"]})
        # v9.5.1 P0-2 — پنجرهٔ intent بدون esm (PENDING_SEND):
        # seed مستقیم از جدول intents
        try:
            rows = self.intents_in_state(
                "PENDING_SEND", "SENT", "ORDER_UNKNOWN")
        except Exception:
            rows = []
        for it in rows:
            oid = it.get("oid")
            if oid and oid not in live_open and \
                    oid not in seen:
                rec = self._intent_seed_record(it)
                if rec is not None:
                    missing.append({
                        "oid": oid, "esm": "ENTRY_SUBMITTED",
                        "last": {
                            "symbol": rec["symbol"],
                            "market": rec["market"],
                            "signal": rec["signal"],
                            "price": rec["price"],
                            "amount": rec["amount"],
                            "order_amount": rec["order_amount"],
                            "mode": rec["mode"],
                            "dst": rec["dst"],
                            "stop_px": rec["stop_px"],
                            "api_id": rec.get("api_id") or
                            it.get("api_id"),
                        }})
        self.journal("store_recover", missing=len(missing))
        return missing

    # ── v9.5 Phase23 — منبع قطعی دوم: snapshot وضعیت در Ledger
    #
    # ممیزی (§6.1): «اگر JSON از بین برود یا خراب شود، وجود SQLite
    # به‌تنهایی تضمین نمی‌کند تمام پوزیشن‌ها/توقف‌ها بازیابی شوند» و
    # recover() عملاً بر esm_transition متکی بود که فقط در JSONL
    # می‌رود (هرگز در events ثبت نمی‌شد → همیشه خالی). اکنون:
    #   ۱) هر _save_state یک snapshot ساختاریافته در meta می‌نویسد
    #      (تراکنشی و fsync-دار با commit)؛
    #   ۲) rebuild_state() ترتیب بازیابی: snapshot → intents/events
    #      → None. فراخواننده (auto_trader._load_state) پس از
    #      بازسازی، قفل recovery fail-closed می‌گذارد چون halt/
    #      baseline/day_pnl قابل اطمینان نیستند.

    HISTORY_KEEP = 50          # سقف history در snapshot

    def save_state_snapshot(self, state):
        """ذخیرهٔ snapshot وضعیت موتور در meta ledger (تراکنشی)."""
        snap = dict(state or {})
        hist = snap.get("history") or []
        if len(hist) > self.HISTORY_KEEP:
            snap = dict(snap)
            snap["history"] = hist[-self.HISTORY_KEEP:]
        snap["snapshot_t"] = time.time()
        self.set_meta("engine_state_snapshot", snap)

    def load_state_snapshot(self):
        return self.get_meta("engine_state_snapshot")

    def rebuild_state(self):
        """بازسازی وضعیت مالی از Ledger — وقتی JSON گم/خراب است.

        ترتیب منابع:
          ۱) meta snapshot (کامل‌ترین: open/history/halt/baseline/…)
             — v9.5.1 P0-2 (ممیزی): intentهای غیرنهاییِ «جدیدتر از
             snapshot» با آن ادغام می‌شوند (پنجرهٔ کرش بین ثبت
             intent و save_state را می‌بندد؛ قبلاً snapshot موجود
             یعنی intentهای تازه نادیده).
          ۲) intents + events(order_submitted): رکوردهای باز ساختگی
             با esm=ENTRY_SUBMITTED برای هر intent OPEN در وضعیت
             SENT/UNKNOWN/PENDING_SEND (احتمال زنده‌بودن روی
             صرافی) — reconcile بعدی با order_status مسیرش را
             قطعی می‌کند.
        خروجی: (state dict، source) یا (None، None).
        """
        snap = self.load_state_snapshot()
        if isinstance(snap, dict) and snap:
            # v9.6 P0-2d (ممیزی) — باگ «اول pop، بعد read»: snapshot_t
            # همیشه صفر می‌شد و معیار ادغام زمانی بی‌اثر بود.
            # اکنون: اول بخوان، بعد حذف.
            snap_t = float(snap.get("snapshot_t") or 0)
            snap.pop("snapshot_t", None)
            try:
                rows = self.intents_in_state(
                    "PENDING_SEND", "SENT", "ORDER_UNKNOWN")
            except Exception:
                rows = []
            merged = []
            open_ = snap.setdefault("open", {})
            for it in rows:
                oid = it.get("oid")
                if oid and oid not in open_ and \
                        float(it.get("t") or 0) >= snap_t:
                    rec = self._intent_seed_record(it)
                    if rec is not None:
                        open_[oid] = rec
                        merged.append(oid)
            self.journal("state_rebuild_source", source="snapshot",
                         merged_intents=merged)
            return snap, "snapshot"
        # ── intents-first: سفارش‌های OPEN احتمالاً زنده
        try:
            rows = self.intents_in_state(
                "PENDING_SEND", "SENT", "ORDER_UNKNOWN")
        except Exception:
            rows = []
        submitted = {}
        for ev in self.events(kind="order_submitted", limit=10000):
            oid = ev.get("oid")
            if oid:
                submitted[oid] = ev["payload"] or {}
        open_rec = {}
        for it in rows:
            oid = it.get("oid")
            if not oid or it.get("op") not in ("OPEN", None):
                continue
            sub = submitted.get(oid, {})
            market = it.get("market") or ""
            dst = "usdt" if market.upper().endswith("USDT") else "rls"
            rec = {
                "symbol": it.get("symbol") or sub.get("symbol"),
                "market": market,
                "signal": "LONG" if it.get("side") in ("buy", "LONG")
                else "SHORT",
                "price": float(it.get("price") or 0) or None,
                "amount": float(it.get("amount") or 0),
                "order_amount": float(it.get("amount") or 0),
                "filled": 0.0,
                "value": float(it.get("notional") or 0),
                "dst": dst,
                "mode": it.get("mode") or "spot",
                "leverage": int(it.get("leverage") or 1),
                "stop_px": it.get("stop_px"),
                "api_id": it.get("api_id") or sub.get("api_id"),
                "dry_run": bool(sub.get("dry_run")),
                "esm": "ENTRY_SUBMITTED",
                "t": float(it.get("t") or time.time()),
                "recovered_from_ledger": True,
            }
            open_rec[oid] = rec
        if not open_rec:
            return None, None
        state = {"open": open_rec, "history": [], "last_cards": {},
                 "halt": None, "day_pnl": {}, "baseline": None,
                 "recovery": {}, "manual_recent": []}
        self.journal("state_rebuild_source", source="intents",
                     oids=sorted(open_rec))
        return state, "intents"

    def _intent_seed_record(self, it):
        """رکورد seed بازسازی‌شده از یک intent غیرنهایی (برای ادغام)."""
        if not it.get("oid") or it.get("op") not in ("OPEN", None):
            return None
        market = it.get("market") or ""
        dst = "usdt" if market.upper().endswith("USDT") else "rls"
        return {
            "symbol": it.get("symbol"),
            "market": market,
            "signal": "LONG" if it.get("side") in ("buy", "LONG")
            else "SHORT",
            "price": float(it.get("price") or 0) or None,
            "amount": float(it.get("amount") or 0),
            "order_amount": float(it.get("amount") or 0),
            "filled": 0.0,
            "value": float(it.get("notional") or 0),
            "dst": dst,
            "mode": it.get("mode") or "spot",
            "leverage": int(it.get("leverage") or 1),
            "stop_px": it.get("stop_px"),
            "api_id": it.get("api_id"),
            "dry_run": False,
            "esm": "ENTRY_SUBMITTED",
            "t": float(it.get("t") or time.time()),
            "recovered_from_ledger": True,
        }

    def close(self):
        with self._lock:
            self._db.close()

    # ── Order Intent (فاز ۱۵ — P0-1: intent-first)
    # v9.6 P0-2b (ممیزی) — ماتریس انتقال مجاز Intent: چرخهٔ کامل
    # RESERVED→SENDING→SENT/UNKNOWN→FILLED/PARTIAL/CANCELED/REJECTED/
    # CLOSED/FAILED. انتقال غیرمجاز → ValueError (نه سکوت ساده)؛
    # «حالت منطقی اما مجاز-نشده» را در آینده می‌بندد. FAILED فقط
    # از PENDING_SEND/SENDING مجاز است — SENT که رفت، خروج فقط از
    # طریق صرافی/پrobe قطعی می‌شود.
    INTENT_TRANSITIONS = {
        # v9.9 PHASE 6 — رد/بی‌پرشدگی paper «قبل از ارسال واقعی»:
        # نهایی‌سازی قطعی مجاز است (سفارشی به صرافی نرفته)
        "PENDING_SEND": {"SENDING", "SENT", "ORDER_UNKNOWN", "FAILED",
                        "SIMULATED", "REJECTED", "CANCELED"},
        "SENDING": {"SENT", "ORDER_UNKNOWN", "FAILED", "SIMULATED"},
        "SENT": {"ORDER_UNKNOWN", "FILLED", "PARTIAL", "CANCELED",
                 "REJECTED", "FAILED_RECOVERED", "CLOSED"},
        "ORDER_UNKNOWN": {"SENT", "FILLED", "PARTIAL", "CANCELED",
                           "REJECTED", "FAILED_RECOVERED", "CLOSED"},
        "FILLED": {"CLOSED"},
        "PARTIAL": {"CLOSED", "FILLED"},
        "SIMULATED": {"CLOSED"},
        # حالت‌های نهایی: هیچ خروجی
        "FAILED": set(), "CANCELED": set(), "REJECTED": set(),
        "FAILED_RECOVERED": set(), "CLOSED": set(),
    }
    # v9.6 P0-2b — وضعیت‌های غیرنهایی برای قفل بازیابی؛ جدول
    # intents حالا می‌تواند به «چه چیزی واقعاً در جریان است»
    # پاسخ بدهد (intent قدیمی SENT با پوزیشن بسته = CLOSED).
    INTENT_UNFINALIZED = ("PENDING_SEND", "SENDING", "SENT",
                          "ORDER_UNKNOWN")

    def record_intent(self, oid, origin, symbol, market, side, op,
                      mode, amount, price, notional, stop_px=None,
                      leverage=1):
        """ثبت intent سفارش «قبل از ارسال» — دائمی و تراکنشی.

        قاعدهٔ طلایی OMS: هر سفارشی که ممکن است به صرافی رسیده باشد،
        باید قبل از ارسال با oid یکتا ثبت شده باشد تا پس از کرش/
        تایم‌اوت بتوان با client_order_id وضعیتش را جست‌وجو کرد و
        سفارش تکراری فرستاد نشود. INSERT OR REPLACE: بازنویس intent
        همان oid ممنوع؛ این تابع فقط برای ثبت اولیه صدا می‌شود.
        """
        with self._lock:
            self._db.execute(
                "INSERT OR IGNORE INTO intents(oid, t, origin, symbol,"
                " market, side, op, mode, amount, price, notional,"
                " stop_px, leverage, state) VALUES(?,?,?,?,?,?,?,?,?,?,"
                "?,?,?,?)",
                (oid, time.time(), origin, symbol, market, side, op,
                 mode, float(amount or 0), float(price or 0),
                 float(notional or 0),
                 (float(stop_px) if stop_px is not None else None),
                 int(leverage or 1), "PENDING_SEND"))
            self._db.commit()

    def set_intent_state(self, oid, state, api_id=None, detail=None,
                         bump_attempt=False):
        """به‌روزرسانی وضعیت intent — v9.6 با ماتریس انتقال.

        انتقال غیرمجاز → ValueError (ممیزی P0-2b: چرخهٔ کامل intent
        با گذارهای مشخص؛ نه هر-به-هر). رکورد غایب → ValueError
        (به‌روزرسانی چیزی که ثبت نشده سکوت است). fsync-دار (commit).
        """
        with self._lock:
            cur = self._db.execute(
                "SELECT state FROM intents WHERE oid=?", (oid,))
            row = cur.fetchone()
            if not row:
                raise ValueError(
                    f"set_intent_state: intent {oid} ثبت نشده است")
            prev = row[0] or "PENDING_SEND"
            allowed = self.INTENT_TRANSITIONS.get(
                prev, set()) | ({prev} if prev == state else set())
            if state not in allowed:
                raise ValueError(
                    f"set_intent_state: انتقال غیرمجاز {prev}→{state}"
                    f" برای {oid} (ماتریس INTENT_TRANSITIONS)")
            self._db.execute(
                "UPDATE intents SET state=?, api_id=COALESCE(?, api_id),"
                " detail=?, attempts=attempts+? WHERE oid=?",
                (state, api_id, detail, 1 if bump_attempt else 0, oid))
            self._db.commit()

    def get_intent(self, oid):
        with self._lock:
            cur = self._db.execute(
                "SELECT oid, t, origin, symbol, market, side, op, mode,"
                " amount, price, notional, stop_px, leverage, state,"
                " api_id, attempts, detail FROM intents WHERE oid=?",
                (oid,))
            r = cur.fetchone()
            if not r:
                return None
            keys = ("oid", "t", "origin", "symbol", "market", "side",
                    "op", "mode", "amount", "price", "notional",
                    "stop_px", "leverage", "state", "api_id",
                    "attempts", "detail")
            return dict(zip(keys, r))

    def intents_in_state(self, *states):
        """intent های در وضعیت‌های داده‌شده — برای قفل بازیابی.

        v9.6 P0-2c (ممیزی) — SELECT کامل: بازتولید ممیز نشاند رکورد
        Margin/0.125/123456/3x پس از rebuild به Spot/0/None/1 تبدیل
        می‌شد چون t/amount/price/mode/leverage/notional/stop_px در
        کوئری نبودند. اکنون تمام فیلدهای seed برمی‌گردند (خوانندهٔ
        _intent_seed_record/rebuild_state هیچ مقداری از دست نمی‌دهد).
        """
        with self._lock:
            qmarks = ",".join("?" * len(states))
            cur = self._db.execute(
                "SELECT oid, t, origin, symbol, market, side, op, mode,"
                " amount, price, notional, stop_px, leverage, state,"
                " api_id, attempts FROM intents WHERE state IN ("
                + qmarks + ") ORDER BY t", tuple(states))
            keys = ("oid", "t", "origin", "symbol", "market", "side",
                    "op", "mode", "amount", "price", "notional",
                    "stop_px", "leverage", "state", "api_id",
                    "attempts")
            return [dict(zip(keys, r)) for r in cur.fetchall()]

    # ── v9.5.1 P0-3 (ممیزی) — intent_id کاربر به‌عنوان کلید
    # پایدار در دیتابیس، رزرو «قبل از ارسال». چرخهٔ intent:
    #   RESERVED (قبل از ارسال) → SENT/UNKNOWN → COMPLETED
    # قید UNIQUE روی intent_id: ارسال دوبارهٔ همان intent با هر
    # oid جدیدی هم به همان رکورد می‌رسد — سفارش دومی نمی‌سازد.
    def reserve_user_intent(self, intent_id, oid, origin, symbol,
                            market, side, mode, amount, price,
                            leverage=1):
        """رزرو intent_id کاربر قبل از ارسال سفارش.

        v9.6 P1-1 (ممیزی) — اتمیک واقعی: برنده با rowcount INSERT
        تعیین می‌شود، نه با فرض «رکورد نبود پس من برنده‌ام». سناریوی
        ممیز: دو پردازش هم‌زمان SELECT غایب می‌بینند؛ فقط یک INSERT
        موفق است؛ بازنده حالا (False, رکورد برنده) می‌گیرد — نه
        (False, None) که هر دو را برنده می‌کرد.
        تراکنش IMMEDIATE: شروعWRITE قفل DB-سطح می‌گیرد؛ WAL روشن.
        خروجی: (already, record) — already=False یعنی این اتصال
        برندهٔ INSERT است و ادامهٔ ارسال مجاز؛ already=True یعنی
        رکورد موجود (برندهٔ دیگری) + وضعیتش.
        """
        with self._lock:
            cur = self._db.execute("BEGIN IMMEDIATE")
            try:
                cur = self._db.execute(
                    "INSERT OR IGNORE INTO user_intents(intent_id, oid, t,"
                    " origin, symbol, market, side, mode, amount, price,"
                    " leverage, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (intent_id, oid, time.time(), origin, symbol, market,
                     side, mode, float(amount or 0), float(price or 0),
                     int(leverage or 1), "RESERVED"))
                if cur.rowcount == 1:        # من برندهٔ اتمیک هستم
                    self._db.commit()
                    return False, None
                # بازنده: رکورد برنده را در همان تراکنش بخوان
                c2 = self._db.execute(
                    "SELECT oid, state, api_id, t FROM user_intents"
                    " WHERE intent_id=?", (intent_id,))
                r = c2.fetchone()
                self._db.commit()
                if r:
                    return True, {"oid": r[0], "state": r[1],
                                  "api_id": r[2], "t": r[3]}
                # رکورد نیست و درج هم نکرد → بی‌ثباتی؛ fail-closed
                raise sqlite3.IntegrityError(
                    "reserve_user_intent: درج نشد و رکورد هم نیست")
            except sqlite3.DatabaseError:
                self._db.rollback()
                raise

    def set_user_intent_state(self, intent_id, state, api_id=None,
                              result=None):
        """RESERVED → SENDING → SENT/UNKNOWN → COMPLETED (تراکنشی).

        v9.6 P1-3 (ممیزی) — ماتریس انتقال کاربر-intent هم قطعی شد:
        FAILED مجاز از هر حالتِ غیرنهایی؛ UNKNOWN میانی مجاز؛
        COMPLETED نهایی. حالت‌های FAILED/COMPLETED/UNKNOWN را
        caller با منطق «ambiguity vs rejected» ممیز تمیز می‌دهد
        (execution_service): ریسک-رد → FAILED؛ خطای مبهم →
        UNKNOWN — دیگر یکی برای دیگری قالب نمی‌شود.
        """
        allowed = {
            "RESERVED": {"SENDING", "FAILED", "UNKNOWN", "COMPLETED"},
            "SENDING": {"SENT", "UNKNOWN", "FAILED", "COMPLETED"},
            "SENT": {"UNKNOWN", "COMPLETED", "FAILED"},
            "UNKNOWN": {"SENT", "COMPLETED", "FAILED"},
        }
        with self._lock:
            cur = self._db.execute(
                "SELECT state FROM user_intents WHERE intent_id=?",
                (intent_id,))
            row = cur.fetchone()
            if row:
                prev = row[0] or "RESERVED"
                if state not in allowed.get(prev, set()) and \
                        state != prev:
                    raise ValueError(
                        f"user_intent {intent_id}: انتقال غیرمجاز"
                        f" {prev}→{state}")
            if api_id is not None:
                self._db.execute(
                    "UPDATE user_intents SET state=?, api_id=? WHERE"
                    " intent_id=?", (state, api_id, intent_id))
            else:
                self._db.execute(
                    "UPDATE user_intents SET state=? WHERE intent_id=?",
                    (state, intent_id))
            if result is not None:
                self.set_meta(f"manual_intent:{intent_id}",
                              {"t": time.time(), "result": result})
            self._db.commit()

    def get_user_intent(self, intent_id):
        with self._lock:
            cur = self._db.execute(
                "SELECT intent_id, oid, t, state, api_id FROM"
                " user_intents WHERE intent_id=?", (intent_id,))
            r = cur.fetchone()
            if not r:
                return None
            return {"intent_id": r[0], "oid": r[1], "t": r[2],
                    "state": r[3], "api_id": r[4]}
