#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9 — ترمینال نوبیتکس + ربات بله + ویزارد + پورتفوی (tkinter، فارسی، RTL).

برگه‌ها:
  ۱) پرتفوی — کیف‌های اسپات/تعهدی + ارزش تقریبی به ریال + پنل سود/زیان نوبیتکس
  ۲) بازار — آمار لحظه‌ای بازارهای APEX + اردربوک منتخب
  ۳) سیگنال‌ها — کارت‌های APEX (تجهیزات موتور) + کلید «معامله خودکار: روشن/خاموش»
                + ژورنال اجرای سفارش‌ها + وضعیت dry-run/live
  ۴) سفارش‌ها — سفارش‌های باز/بسته + موقعیت‌های تعهدی + دکمهٔ لغو
  ۵) تنظیمات — کلید API (عمومی/خصوصی یا توکن)، ریسک، دارایی‌ها، mode اسپات/تعهدی
  ۶) گزارش روزانه — پایان هر شب: کل دارایی اسپات+تعهدی (ریال/دلار)، تغییر نسبت
                به دیروز، معاملات باز؛ ذخیرهٔ فایل + ارسال تلگرام/بله + سینک equity موتور
  ۷) ربات بله — توکن + chat_id مجاز + رمز منو (هش scrypt) + روشن/خاموش پولینگ
                + منوی دستی/خودکار از داخل بله (نیمهٔ دوم دوطرفه)
  ۸) کارت مشاوره — ادغام اپ دسکتاپ v4: طلا (اونس/۱۸ عیار)، دلار آزاد تهران،
                کریپتو، شاخص بورس (CSV)؛ آفلاین + به‌روزرسانی اختیاری آنلاین

ویندوز: با Run_Windows.bat اجرا می‌شود؛ با Build_APEXv8_EXE.bat فایل APEXv8.exe
ساخته می‌شود (state در gov-data کنار exe ذخیره می‌شود — نه فولدر موقت).

امنیت: کلید در gov-data/settings.json با دسترسی 600 ذخیره می‌شود؛
هیچ‌وقت در خروجی/لاگ چاپ نمی‌شود. حالت پیش‌فرض: dry-run روشن، معامله خودکار خاموش.
"""
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from advisor_card import fetch_update, gate as advisor_gate, import_csv_index, load_card
from apex_core_v4 import ASSET_META, PARAMS
from auto_trader import TradeEngine
from bale_bot import BaleBot
from daily_reporter import DailyReporter
from data_hub import DataHub
from nobitex_client import NobitexAPIError, NobitexClient

# ویندوز/exe: وقتی با PyInstaller بسته شده، state کنار exe ذخیره شود نه فولدر موقت
if getattr(sys, "frozen", False):
    _BASE_DIR = os.path.dirname(sys.executable)
else:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_TITLE = "APEX v9 — ترمینال نوبیتکس + ویزارد خودکار + پورتفوی"
STATE_DIR = os.path.join(_BASE_DIR, "gov-data")
SETTINGS = os.path.join(STATE_DIR, "settings.json")
DATA_DIR = os.path.join(_BASE_DIR, "data")
ABOUT = """APEX v9 — ترمینال کامل نوبیتکس + ربات بله + ویزارد + پورتفوی
• کل API نوبیتکس: اسپات، تعهدی، کیف پول، سود/زیان، دیتای بازار، دفتر آدرس.
• معامله خودکار: با کلید روشن/خاموش شما؛ پیش‌فرض آزمایشی (dry-run).
• ربات بله: منوی رمزدار، خرید/فروش دستی، کنترل خودکار، توصیهٔ ساده در همهٔ پیام‌ها.
• کارت مشاورهٔ v4: طلا (اونس/۱۸ عیار)، دلار آزاد تهران، کریپتو، شاخص بورس (CSV) — آفلاین.
• گزارش پایان روز + زمان‌بند + ارسال تلگرام/بله.
• ویزارد ۵-گامی + خرید/فروش دستی GUI + توقف ضرر خودکار + اجرای ۲۴/۷ (GitHub Actions).
هشدار: معامله با ریسک شماست؛ اول dry-run."""


def fmt_rial(x):
    try:
        return f"{float(x):,.0f}"
    except (TypeError, ValueError):
        return "—"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1120x720")
        self.minsize(960, 600)
        self.settings = self._load_settings()
        self.client = None
        self.engine = None
        self.reporter = None
        self.bale = None
        self.hub = None
        self._q = queue.Queue()
        self._build_ui()
        self._auto_connect()
        self.after(100, self._bg_loop)
        self.after(1500, self._tick)

    # ───────────────────────── تنظیمات/کلید
    def _load_settings(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        try:
            return json.load(open(SETTINGS, encoding="utf-8"))
        except Exception:
            # v9.8.1 (P0-6) — پیش‌فرض‌های سیاستی از apex_config
            # (منبع واحد). کلیدهای غیرسیاستی همین‌جا می‌مانند.
            import apex_config as _AC
            _d = dict(_AC.DEFAULTS)
            _d.update({
                    "public_key": "", "private_key": "", "token": "",
                    "tg_bot_token": "", "tg_chat_id": "",
                    "report_hour": 23, "report_min": 50,
                    "bale_token": "", "bale_chat_id": "",
                    "bale_menu_hash": None})
            return _d

    def _save_settings(self):
        tmp = SETTINGS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.settings, f, ensure_ascii=False, indent=1)
        os.replace(tmp, SETTINGS)
        try:
            os.chmod(SETTINGS, 0o600)
        except Exception:
            pass

    def _make_client(self):
        pub = self.settings.get("public_key", "").strip()
        priv = self.settings.get("private_key", "").strip()
        tok = self.settings.get("token", "").strip()
        if not (priv and pub) and not tok:
            return None
        return NobitexClient(public_key=pub, private_key=priv, token=tok)

    def _auto_connect(self):
        self.client = self._make_client() or NobitexClient()
        has_key = bool(self.settings.get("private_key") and
                       self.settings.get("public_key")) or self.settings.get("token")
        if has_key:
            self._init_engine()
            self._status(f"متصل (احراز {'کلید API' if self.client._priv else 'توکن'})"
                         " — معامله خودکار: " +
                         ("روشن" if self.settings["auto_trade"] else "خاموش") +
                         " — حالت: " + ("آزمایشی" if self.settings["dry_run"] else "زنده"))
        else:
            # بدون کلید: دیتای بازار عمومی + اسکن سیگنال فعال؛ سفارش‌ها ممنوع
            self._init_engine(public_only=True)
            self._status("بدون کلید API — بازار/سیگنال فعال؛ برای معامله، کلید را در تنظیمات وارد کنید")

    def _init_engine(self, public_only=False):
        cfg = {k: self.settings.get(k) for k in
               ("auto_trade", "dry_run", "mode", "risk_pct", "max_open_positions",
                "max_exposure_pct", "scan_interval_min", "assets", "market_pref",
                "leverage")}
        if public_only:
            cfg["auto_trade"] = False
        self.engine = TradeEngine(self.client, STATE_DIR, cfg=cfg)
        self.engine.start()
        self.hub = DataHub(self.client, STATE_DIR)
        # همگام‌سازی اولیهٔ همهٔ دیتاها در پس‌زمینه (خطا per-item امن)
        def _first_sync():
            try:
                self.hub.sync(assets=self.settings.get("assets"))
            except Exception:
                pass
        self._bg(_first_sync)
        self._init_reporter()
        self._init_bale()
        self._render_switch()

    def _init_reporter(self):
        """گزارشگر پایان روز: زمان‌بند + تلگرام + بله + سینک equity موتور."""
        self.reporter = DailyReporter(
            self.client, STATE_DIR, engine=self.engine,
            tg_token=self.settings.get("tg_bot_token", ""),
            tg_chat=self.settings.get("tg_chat_id", ""),
            report_h=int(self.settings.get("report_hour", 23) or 23),
            report_m=int(self.settings.get("report_min", 50) or 50),
            bale=getattr(self, "bale", None))
        self.reporter.start()
        if hasattr(self, "_var_rep_info"):
            self._var_rep_info.set(self._report_info_text())

    # ───────────────────────── UI
    def _build_ui(self):
        self._var_status = tk.StringVar(value="آماده")
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(6, 0))
        self.lbl_status = ttk.Label(bar, textvariable=self._var_status)
        self.lbl_status.pack(side="right")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tab_portfolio = ttk.Frame(nb)
        self.tab_market = ttk.Frame(nb)
        self.tab_signals = ttk.Frame(nb)
        self.tab_orders = ttk.Frame(nb)
        self.tab_report = ttk.Frame(nb)
        self.tab_bale = ttk.Frame(nb)
        self.tab_advisor = ttk.Frame(nb)
        self.tab_settings = ttk.Frame(nb)
        nb.add(self.tab_portfolio, text=" ۱ پرتفوی ")
        nb.add(self.tab_market, text=" ۲ بازار ")
        nb.add(self.tab_signals, text=" ۳ سیگنال‌ها و معامله خودکار ")
        nb.add(self.tab_orders, text=" ۴ سفارش‌ها و موقعیت‌ها ")
        nb.add(self.tab_report, text=" ۶ گزارش روزانه ")
        nb.add(self.tab_bale, text=" ۷ ربات بله ")
        nb.add(self.tab_advisor, text=" ۸ کارت مشاوره ")
        nb.add(self.tab_settings, text=" ۵ تنظیمات ")
        self._build_portfolio()
        self._build_market()
        self._build_signals()
        self._build_orders()
        self._build_report()
        self._build_bale()
        self._build_advisor()
        self._build_settings()

        self._build_menu()

    def _build_menu(self):
        m = tk.Menu(self)
        helpm = tk.Menu(m, tearoff=0)
        helpm.add_command(label="دربارهٔ APEX v8", command=self._about)
        m.add_cascade(label="راهنما", menu=helpm)
        self.config(menu=m)

    def _mk_tree(self, parent, headers):
        cols = [h[0] for h in headers]
        tree = ttk.Treeview(parent, columns=cols, show="headings", height=16)
        for cid, (txt, w, anchor) in headers:
            tree.heading(cid, text=txt)
            tree.column(cid, width=w, anchor=anchor)
        vs = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vs.set)
        tree.pack(side="right", fill="both", expand=True)
        vs.pack(side="left", fill="y")
        return tree

    # برگهٔ ۱: پرتفوی
    def _build_portfolio(self):
        f = self.tab_portfolio
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Button(top, text="به‌روزرسانی کیف‌ها", command=self._refresh_portfolio)\
            .pack(side="right", padx=4)
        ttk.Button(top, text="💼 توصیهٔ پورتفوی (منطبق بر کیف شما)",
                   command=self._portfolio_advice).pack(side="right", padx=4)
        self._var_pf_total = tk.StringVar(value="ارزش کل: —")
        ttk.Label(top, textvariable=self._var_pf_total).pack(side="right", padx=12)
        self.tree_wallets = self._mk_tree(f, [
            ("currency", ("ارز", 90, "center")),
            ("type", ("نوع", 80, "center")),
            ("balance", ("موجودی", 140, "e")),
            ("active", ("آزاد", 140, "e")),
            ("blocked", ("بلوکه", 130, "e")),
            ("rial", ("ارزش ریالی", 150, "e")),
        ])
        pnl = ttk.LabelFrame(f, text="سود و زیان (پرتقوی نوبیتکس)")
        pnl.pack(fill="x", pady=6)
        self._var_pnl = tk.StringVar(value="—")
        ttk.Label(pnl, textvariable=self._var_pnl, justify="right").pack(
            padx=10, pady=8, anchor="e")
        rec = ttk.LabelFrame(f, text="توصیهٔ منطبق بر پورتفوی شما (موجودی/سهم/سیگنال/پیشنهاد)")
        rec.pack(fill="both", expand=True, pady=6)
        self.txt_pf_advice = tk.Text(rec, wrap="word", height=10, bg="#fcfcfa",
                                     relief="flat")
        self.txt_pf_advice.pack(fill="both", expand=True, padx=6, pady=4)
        self.txt_pf_advice.tag_configure("h", font=("Tahoma", 11, "bold"),
                                         foreground="#1a3a6b")
        self.txt_pf_advice.tag_configure("g", foreground="#0a6b2f")
        self.txt_pf_advice.tag_configure("r", foreground="#a11")
        self.txt_pf_advice.tag_configure("m", foreground="#666")

    def _portfolio_advice(self):
        """توصیهٔ منطبق بر کیف واقعی — با اسکن تازهٔ سیگنال."""
        self._status("در حال گرفتن توصیهٔ پورتفوی…")

        def run():
            try:
                self.hub.sync(assets=None)
                from portfolio_advisor import PortfolioAdvisor
                text = PortfolioAdvisor(self.hub, self.engine).text_fa()
                self._post(lambda: self._render_pf_advice(text))
                self._post(lambda: self._status("توصیهٔ پورتفوی آماده شد"))
            except Exception as e:
                self._post(lambda: self._render_pf_advice(
                    f"خطا در توصیهٔ پورتفوی: {e}"))
        self._bg(run)

    def _render_pf_advice(self, text):
        self.txt_pf_advice.delete("1.0", "end")
        for i, line in enumerate(text.splitlines()):
            if line.startswith("💼"):
                self.txt_pf_advice.insert("end", line + "\n", "h")
            elif "پیشنهاد:" in line and ("فروش" in line or "کاهش" in line):
                self.txt_pf_advice.insert("end", line + "\n", "r")
            elif "پیشنهاد:" in line and "خرید" in line:
                self.txt_pf_advice.insert("end", line + "\n", "g")
            elif line.startswith("•"):
                self.txt_pf_advice.insert("end", line + "\n")
            else:
                self.txt_pf_advice.insert("end", line + "\n", "m")

    # برگهٔ ۲: بازار
    def _build_market(self):
        f = self.tab_market
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Button(top, text="به‌روزرسانی بازار", command=self._refresh_market)\
            .pack(side="right", padx=4)
        self.tree_market = self._mk_tree(f, [
            ("market", ("بازار", 110, "center")),
            ("latest", ("آخرین", 130, "e")),
            ("bestbuy", ("بهترین خرید", 130, "e")),
            ("bestsell", ("بهترین فروش", 130, "e")),
            ("daychange", ("تغییر روز ٪", 90, "center")),
            ("dayhigh", ("سقف روز", 120, "e")),
            ("daylow", ("کف روز", 120, "e")),
            ("volsrc", ("حجم", 110, "e")),
            ("closed", ("وضعیت", 90, "center")),
        ])
        book = ttk.LabelFrame(f, text="اردربوک (بهترین ۱۰ سطح)")
        book.pack(fill="x", pady=6)
        self._var_book = tk.StringVar(value="—")
        ttk.Label(book, textvariable=self._var_book, justify="right").pack(
            padx=10, pady=6, anchor="e")

    # برگهٔ ۳: سیگنال‌ها + کلید روشن/خاموش
    def _build_signals(self):
        f = self.tab_signals
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        self._var_auto = tk.StringVar()
        btn_auto = ttk.Button(top, textvariable=self._var_auto,
                              command=self._toggle_auto, width=26)
        btn_auto.pack(side="right", padx=6)
        self._var_dry = tk.StringVar()
        ttk.Button(top, textvariable=self._var_dry, command=self._toggle_dry)\
            .pack(side="right", padx=6)
        ttk.Button(top, text="اسکن تازهٔ سیگنال‌ها",
                   command=self._scan_now).pack(side="right", padx=6)
        ttk.Button(top, text="🧙 ویزارد خودکار (۵ گام)",
                   command=self._wizard_dialog).pack(side="left", padx=6)
        self._var_wz_info = tk.StringVar(value="")
        ttk.Label(f, textvariable=self._var_wz_info, foreground="#555")\
            .pack(fill="x", padx=10, pady=(2, 0))
        self.tree_signals = self._mk_tree(f, [
            ("symbol", ("دارایی", 110, "center")),
            ("market", ("بازار نوبیتکس", 110, "center")),
            ("price", ("قیمت لحظه‌ای", 130, "e")),
            ("signal", ("سیگنال", 70, "center")),
            ("dist", ("فاصله تا تجهیز ٪", 110, "center")),
            ("bucket", ("رژیم", 110, "center")),
            ("position", ("پوزیشن جاری", 90, "center")),
            ("fresh", ("تازگی (ساعت)", 90, "center")),
            ("executed", ("اجرا", 150, "w")),
        ])
        jf = ttk.LabelFrame(f, text="ژورنال اجرا (۵۰ رویداد آخر)")
        jf.pack(fill="x", pady=6)
        self.txt_journal = tk.Text(jf, height=8, wrap="word")
        self.txt_journal.pack(fill="x", padx=6, pady=4)
        self._render_switch()

    # برگهٔ ۴: سفارش‌ها/موقعیت‌ها
    def _build_orders(self):
        f = self.tab_orders
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Button(top, text="به‌روزرسانی سفارش‌ها",
                   command=self._refresh_orders).pack(side="right", padx=4)
        ttk.Button(top, text="لغو سفارش انتخاب‌شده",
                   command=self._cancel_order).pack(side="right", padx=4)
        # ── خرید/فروش دستی (v9)
        mf = ttk.LabelFrame(f, text="خرید/فروش دستی (مستقیم روی بازار نوبیتکس)")
        mf.pack(fill="x", pady=6)
        mrow = ttk.Frame(mf)
        mrow.pack(fill="x", padx=8, pady=4)
        ttk.Label(mrow, text="نماد:").pack(side="right")
        self._var_m_sym = tk.StringVar(value="BTCUSDT")
        ttk.Entry(mrow, width=12, textvariable=self._var_m_sym).pack(side="right", padx=4)
        self._var_m_mode = tk.StringVar(value="spot")
        ttk.Radiobutton(mrow, text="اسپات", variable=self._var_m_mode,
                        value="spot").pack(side="right", padx=4)
        ttk.Radiobutton(mrow, text="تعهدی", variable=self._var_m_mode,
                        value="margin").pack(side="right", padx=4)
        ttk.Label(mrow, text="مقدار:").pack(side="right", padx=(14, 2))
        self._var_m_amt = tk.StringVar(value="0.001")
        ttk.Entry(mrow, width=12, textvariable=self._var_m_amt).pack(side="right", padx=4)
        ttk.Label(mrow, text="قیمت (خالی = لحظه‌ای):").pack(side="right", padx=(14, 2))
        self._var_m_px = tk.StringVar(value="")
        ttk.Entry(mrow, width=12, textvariable=self._var_m_px).pack(side="right", padx=4)
        ttk.Label(mrow, text="اهرم (تعهدی):").pack(side="right", padx=(14, 2))
        self._var_m_lev = tk.StringVar(value="1")
        ttk.Spinbox(mrow, from_=1, to=5, width=4,
                    textvariable=self._var_m_lev).pack(side="right", padx=4)
        brow = ttk.Frame(mf)
        brow.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Button(brow, text="🟢 خرید دستی", width=16,
                   command=lambda: self._manual_trade("buy")).pack(side="right", padx=6)
        ttk.Button(brow, text="🔴 فروش دستی", width=16,
                   command=lambda: self._manual_trade("sell")).pack(side="right", padx=6)
        self._var_m_info = tk.StringVar(value="")
        ttk.Label(brow, textvariable=self._var_m_info, foreground="#555").pack(
            side="right", padx=10)

        self.tree_orders = self._mk_tree(f, [
            ("id", ("شناسه", 80, "center")),
            ("market", ("بازار", 100, "center")),
            ("type", ("جهت", 60, "center")),
            ("execution", ("اجرا", 90, "center")),
            ("tradeType", ("نوع", 70, "center")),
            ("price", ("قیمت", 120, "e")),
            ("amount", ("مقدار", 100, "e")),
            ("matched", ("پرشده", 100, "e")),
            ("status", ("وضعیت", 90, "center")),
            ("created", ("زمان", 150, "center")),
        ])
        pf = ttk.LabelFrame(f, text="موقعیت‌های تعهدی")
        pf.pack(fill="both", expand=True, pady=6)
        self.tree_positions = self._mk_tree(pf, [
            ("id", ("شناسه", 60, "center")),
            ("market", ("بازار", 100, "center")),
            ("side", ("جهت", 60, "center")),
            ("lev", ("اهرم", 60, "center")),
            ("entry", ("ورود", 120, "e")),
            ("mark", ("معیار", 120, "e")),
            ("liq", ("لیکویید", 120, "e")),
            ("upnl", ("سود/زیان لحظه‌ای", 120, "e")),
            ("status", ("وضعیت", 90, "center")),
        ])
    def _manual_trade(self, action):
        """خرید/فروش دستی GUI → مسیر امن TradeEngine.place_manual.

        v9.5 Phase24 — intent_id یکتا به‌ازای هر کنش تأییدشدهٔ کاربر:
        اگر همان کنش (خطای شبکه/ارسال مجدد) دوباره اجرا شود، سرویس
        نتیجهٔ ثبت‌شده را بازپخش می‌کند و سفارش دومی ساخته نمی‌شود.
        """
        sym = self._var_m_sym.get().strip().upper()
        try:
            amt = float(self._var_m_amt.get().replace("٫", "."))
        except ValueError:
            messagebox.showerror("دستی", "مقدار عددی معتبر بزن")
            return
        px = self._var_m_px.get().strip()
        px = float(px.replace("٫", ".")) if px else None
        try:
            lev = int(float(self._var_m_lev.get()))
        except ValueError:
            lev = 1
        mode = self._var_m_mode.get()
        fa = "خرید" if action == "buy" else "فروش"
        if not messagebox.askyesno(
                "تأیید معاملهٔ دستی",
                f"{fa} {amt:g} {sym} ({'تعهدی، اهرم ' + str(lev) if mode == 'margin' else 'اسپات'})"
                + (f" @ {px:,.0f}" if px else " (قیمت لحظه‌ای)")
                + "\n\ndry-run فعال است مگر اینکه خاموشش کرده باشی. ادامه؟"):
            return
        # v9.6 §6 (ممیزی) — مهر قیمت = لحظهٔ «نمایش/تأیید»، نه لحظهٔ
        # کلیک ثبت: کاربر قیمت را در فرم نگه می‌داشت و ساعت‌ها بعد
        # ثبت می‌زد؛ زمان کلیک مال مشاهدهٔ قیمت نیست. مهر همین‌جا
        # (لحظهٔ پرسش تأیید) ثبت می‌شود؛ execution_service سن را
        # محاسبه می‌کند و ts آینده را رد می‌کند (گیت مرکزی).
        import time as _t
        px_ts_ms = _t.time() * 1000.0 if px else None
        # v9.6 P1-2 (ممیزی) — intent_id به «عملیات منطقی فرم» متصل
        # است، نه به کلیک: تا تعیین‌تکلیف نتیجه (قطعی/رد) همان
        # شناسه re-submit می‌شود — دکمهٔ دوم idempotent است. شناسهٔ
        # تازه فقط با تأیید فرمِ (دستی) جدید.
        if not (isinstance(getattr(self, "_pending_intent", None), dict)
                and self._pending_intent
                and self._pending_intent.get("sig") == (
                    sym, action, amt, mode, lev, px)):
            import secrets as _sec
            self._pending_intent = {
                "intent_id": "gui-" + _sec.token_hex(8),
                "sig": (sym, action, amt, mode, lev, px)}
        intent_id = self._pending_intent["intent_id"]
        self._status(f"ارسال سفارش دستی {fa} {sym}…")

        def run():
            res = self.engine.place_manual(
                symbol=sym, action=action, amount=amt,
                mode=mode, leverage=lev, price=px,
                price_ts_ms=px_ts_ms, intent_id=intent_id)
            # v9.6 P1-2 — نتیجهٔ قطعی (هر دو جهت): شناسهٔ منطقی آزاد
            if res.get("ok") or res.get("code") in (
                    "risk", "duplicate-manual") or \
                    not res.get("order_unknown"):
                self._pending_intent = None
            self._post(lambda: self._manual_result(res, fa, sym))
        self._bg(run)

    def _manual_result(self, res, fa, sym):
        if res.get("ok"):
            tag = " (dry-run)" if res.get("dry_run") else ""
            self._var_m_info.set(f"✅ {fa} {sym} ثبت شد — شناسه {res.get('oid', '—')}"
                                 f"{tag} | قیمت {res.get('price') or 'لحظه‌ای'}")
            self._status(f"سفارش دستی {fa} {sym} ثبت شد{tag}")
            self._refresh_orders()
        else:
            self._var_m_info.set("❌ " + str(res.get("err", ""))[:120])
            self._status("سفارش دستی ناموفق")

    # ── ویزارد ۵-گامی معامله خودکار (v9)
    def _wizard_dialog(self):
        """دیالوگ ۵-گامی: دارایی‌ها → بودجه → مجوزها → افق → سقف ضرر."""
        import wizard as WZ
        w = dict(self.settings.get("wizard") or WZ.DEFAULTS)
        dlg = tk.Toplevel(self)
        dlg.title("🧙 ویزارد معامله خودکار — ۵ گام")
        dlg.geometry("620x640")
        dlg.transient(self)
        dlg.grab_set()
        step_lbl = ttk.Label(dlg, font=("Tahoma", 11, "bold"), foreground="#1a3a6b")
        step_lbl.pack(pady=(10, 4))

        # ── گام ۱: دارایی‌ها
        f1 = ttk.Labelframe(dlg, text="گام ۱ — دارایی‌هایی که ربات رویشان معامله می‌کند")
        f1.pack(fill="x", padx=12)
        ttk.Label(f1, text="نمادها با کاما (مثل BTC, ETH, SOL):").pack(pady=4)
        v_assets = tk.StringVar(value=", ".join(
            a[:-4] for a in w.get("assets", [])))
        ttk.Entry(f1, textvariable=v_assets, width=40).pack(pady=(0, 8))

        # ── گام ۲: بودجه
        f2 = ttk.Labelframe(dlg, text="گام ۲ — بودجهٔ مجاز ربات")
        f2.pack(fill="x", padx=12, pady=4)
        r1 = ttk.Frame(f2)
        r1.pack(fill="x", pady=3)
        v_mode = tk.StringVar(value=w.get("budget_mode", "fixed"))
        ttk.Radiobutton(r1, text="مقدار ثابت:", variable=v_mode,
                        value="fixed").pack(side="right", padx=4)
        v_amt = tk.StringVar(value=str(w.get("budget_amount", 100)))
        ttk.Entry(r1, textvariable=v_amt, width=12).pack(side="right", padx=4)
        v_cur = tk.StringVar(value=w.get("budget_currency", "USDT"))
        ttk.Combobox(r1, textvariable=v_cur, values=["USDT", "IRT"],
                     state="readonly", width=6).pack(side="right")
        r2 = ttk.Frame(f2)
        r2.pack(fill="x", pady=3)
        ttk.Radiobutton(r2, text="کل موجودی حساب", variable=v_mode,
                        value="all").pack(side="right", padx=4)
        r3 = ttk.Frame(f2)
        r3.pack(fill="x", pady=3)
        ttk.Label(r3, text="سقف ارزش هر سفارش:").pack(side="right", padx=4)
        v_pct = tk.StringVar(value=str(w.get("max_order_pct", 25)))
        ttk.Spinbox(r3, from_=5, to=100, increment=5, width=5,
                    textvariable=v_pct).pack(side="right")
        ttk.Label(r3, text="٪ از بودجه").pack(side="right")
        ttk.Label(f2, foreground="#666", text="IRT = ریال).").pack(anchor="e", padx=8)

        # ── گام ۳: مجوزها
        f3 = ttk.Labelframe(dlg, text="گام ۳ — نوع معاملات مجاز")
        f3.pack(fill="x", padx=12, pady=4)
        perms = {p: tk.BooleanVar(value=p in w.get("permissions", []))
                 for p in WZ.TRADE_PERMISSIONS}
        pr = ttk.Frame(f3)
        pr.pack(pady=4)
        for i, (p, var) in enumerate(perms.items()):
            ttk.Checkbutton(pr, text=WZ.PERM_FA[p], variable=var)\
                .grid(row=i // 2, column=i % 2, padx=10, pady=3, sticky="e")

        # ── گام ۴: افق
        f4 = ttk.Labelframe(dlg, text="گام ۴ — افق معامله‌گری")
        f4.pack(fill="x", padx=12, pady=4)
        v_hz = tk.StringVar(value=w.get("horizon", "daily"))
        hr = ttk.Frame(f4)
        hr.pack(pady=4)
        for i, k in enumerate(WZ.HORIZON_KEYS):
            ttk.Radiobutton(hr, text=WZ.HORIZONS[k]["fa"], variable=v_hz,
                            value=k).grid(row=i // 3, column=i % 3, padx=8,
                                          pady=3, sticky="e")

        # ── گام ۵: ضرر
        f5 = ttk.Labelframe(dlg, text="گام ۵ — حداکثر ضرر (توقف خودکار)")
        f5.pack(fill="x", padx=12, pady=4)
        lr = ttk.Frame(f5)
        lr.pack(pady=4)
        ttk.Label(lr, text="ضرر کل:").pack(side="right", padx=4)
        v_tot = tk.StringVar(value=str(w.get("max_total_loss_pct", 10)))
        ttk.Spinbox(lr, from_=1, to=80, increment=1, width=5,
                    textvariable=v_tot).pack(side="right")
        ttk.Label(lr, text="٪").pack(side="right")
        ttk.Label(lr, text="سقف ضرر روزانه:").pack(side="right", padx=(16, 4))
        v_day = tk.StringVar(value=str(w.get("daily_loss_limit_pct", 5)))
        ttk.Spinbox(lr, from_=1, to=40, increment=1, width=5,
                    textvariable=v_day).pack(side="right")
        ttk.Label(lr, text="٪").pack(side="right")
        ttk.Label(f5, foreground="#666",
                  text="اگر ضرر کل به سقف برسد، خودکار خاموش می‌شود (بعد از «ریست توقف»).\n"
                       "سقف روزانه فقط تا پایان امروز است — فردا خودکار برمی‌گردد.").pack(
                          pady=4)
        lv = ttk.Frame(f5)
        lv.pack(pady=2)
        ttk.Label(lv, text="اهرم تعهدی:").pack(side="right", padx=4)
        v_lev = tk.StringVar(value=str(w.get("leverage", 1)))
        ttk.Spinbox(lv, from_=1, to=5, width=4,
                    textvariable=v_lev).pack(side="right")

        def collect():
            return {
                "assets": v_assets.get(),
                "budget_mode": v_mode.get(),
                "budget_amount": v_amt.get(),
                "budget_currency": v_cur.get(),
                "max_order_pct": v_pct.get(),
                "permissions": [p for p, var in perms.items() if var.get()],
                "horizon": v_hz.get(),
                "max_total_loss_pct": v_tot.get(),
                "daily_loss_limit_pct": v_day.get(),
                "leverage": v_lev.get(),
            }

        def on_save():
            raw = collect()
            w2, errs = WZ.validate(raw)
            if errs:
                messagebox.showerror("ویزارد", "خطاها:\n• " + "\n• ".join(errs),
                                     parent=dlg)
                return
            errs2 = self.engine.apply_wizard(w2)
            if errs2:
                messagebox.showerror("ویزارد", "خطا در اعمال: " + "; ".join(errs2),
                                     parent=dlg)
                return
            self.settings["wizard"] = w2
            self._save_settings()
            step_lbl.config(text="✅ ذخیره شد و روی موتور اعمال شد")
            messagebox.showinfo("ویزارد", WZ.summarize_fa(w2) +
                                "\n\nذخیره شد. برای شروع، کلید «معامله خودکار» "
                                "را روشن کن.", parent=dlg)
            self._status("ویزارد اعمال شد — " + str(len(w2["assets"])) + " دارایی")
            self._render_switch()

        def on_preview():
            raw = collect()
            w2, errs = WZ.validate(raw)
            step_lbl.config(text=("⚠ " + " | ".join(errs)) if errs
                            else WZ.summarize_fa(w2).replace("\n", "  ‖  ")[:200])

        step_lbl.config(text="پنج گام را پر کن، بعد «پیش‌نمایش» و «ذخیره».")
        btns = ttk.Frame(dlg)
        btns.pack(pady=8)
        ttk.Button(btns, text="پیش‌نمایش/اعتبارسنجی", command=on_preview)\
            .pack(side="right", padx=6)
        ttk.Button(btns, text="💾 ذخیره و اعمال", command=on_save)\
            .pack(side="right", padx=6)
        ttk.Button(btns, text="بستن", command=dlg.destroy).pack(side="right", padx=6)

    # برگهٔ ۶: گزارش روزانه
    def _build_report(self):
        f = self.tab_report
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Button(top, text="گزارش واقعی همین حالا",
                   command=self._report_now).pack(side="right", padx=4)
        ttk.Button(top, text="گزارش نمایشی (دادهٔ آزمایشی، قیمت واقعی)",
                   command=self._report_demo).pack(side="right", padx=4)
        ttk.Button(top, text="بازخوانی آخرین گزارش ذخیره‌شده",
                   command=self._report_load_last).pack(side="right", padx=4)
        self._var_rep_info = tk.StringVar(value=self._report_info_text())
        ttk.Label(top, textvariable=self._var_rep_info).pack(side="right", padx=10)
        box = ttk.LabelFrame(f, text="متن گزارش پایان روز")
        box.pack(fill="both", expand=True, pady=6)
        self.txt_report = tk.Text(box, height=24, wrap="word")
        self.txt_report.pack(fill="both", expand=True, padx=6, pady=6)
        self.txt_report.tag_configure("rtl", justify="right")
        self._var_rep_status = tk.StringVar(value="—")
        ttk.Label(f, textvariable=self._var_rep_status).pack(
            padx=10, pady=4, anchor="e")

    def _report_info_text(self):
        tg = "فعال ✓" if (self.settings.get("tg_bot_token") and
                          self.settings.get("tg_chat_id")) else "تنظیم نشده"
        return (f"زمان‌بند: هر شب {self.settings.get('report_hour', 23):02d}:"
                f"{self.settings.get('report_min', 50):02d} تهران | تلگرام: {tg}")

    def _report_now(self):
        if not self._has_auth():
            messagebox.showwarning(
                "کلید لازم",
                "گزارش واقعی به کیف‌های شما نیاز دارد — کلید API را در تنظیمات وارد کنید.\n"
                "(گزارش نمایشی بدون کلید هم کار می‌کند)")
            return
        self._var_rep_status.set("در حال تهیهٔ گزارش واقعی…")

        def run():
            if self.reporter is None:
                self._post(lambda: self._var_rep_status.set(
                    "گزارشگر آماده نیست — دوباره کلیدها را ذخیره و وصل کنید"))
                return
            text = self.reporter.run_now(demo=False)
            err = self.reporter.last_error
            self._post(lambda: self._show_report(text, err))
        self._bg(run)

    def _report_demo(self):
        self._var_rep_status.set("در حال تهیهٔ گزارش نمایشی (قیمت‌ها واقعی)…")

        def run():
            rep = self.reporter or DailyReporter(self.client, STATE_DIR,
                                                 engine=self.engine)
            text = rep.run_now(demo=True)
            self._post(lambda: self._show_report(
                text, "نمایشی — بدون کلید API؛ کیف‌ها/معاملات شبیه‌سازی شده"))
        self._bg(run)

    def _report_load_last(self):
        daily = os.path.join(STATE_DIR, "daily")
        if not os.path.isdir(daily):
            self._var_rep_status.set("هنوز گزارشی ذخیره نشده است")
            return
        files = sorted(f for f in os.listdir(daily) if f.endswith(".md"))
        if not files:
            self._var_rep_status.set("هنوز گزارشی ذخیره نشده است")
            return
        p = os.path.join(daily, files[-1])
        try:
            txt = open(p, encoding="utf-8").read()
        except OSError as e:
            self._var_rep_status.set(f"خطای خواندن: {e}")
            return
        self._show_report(txt, f"فایل: {files[-1]}")
        self._var_rep_status.set(f"آخرین گزارش: {files[-1]}")

    def _show_report(self, text, note=""):
        self.txt_report.delete("1.0", "end")
        self.txt_report.insert("1.0", text, "rtl")
        if note:
            self._var_rep_status.set(note)

    # برگهٔ ۷: ربات بله
    def _build_bale(self):
        f = self.tab_bale
        bf = ttk.LabelFrame(f, text="ربات بله — نیمهٔ دوم دوطرفه (منو با رمز)")
        bf.pack(fill="x", pady=6, padx=8)
        rows = [("bale_token", "توکن ربات بله (از @BotFather بله)", 44),
                ("bale_chat_id", "شناسهٔ گفتگوی مجاز (chat_id)", 20)]
        self._bale_vars = {}
        for key, label, w in rows:
            r = ttk.Frame(bf)
            r.pack(fill="x", pady=3, padx=8)
            ttk.Label(r, text=label, width=40).pack(side="right")
            v = tk.StringVar(value=str(self.settings.get(key, "")))
            self._bale_vars[key] = v
            ttk.Entry(r, textvariable=v, width=w, show="*").pack(side="right", padx=6)
        r = ttk.Frame(bf)
        r.pack(fill="x", pady=3, padx=8)
        ttk.Label(r, text="رمز منوی ربات (برای ورود از بله — هش scrypt ذخیره می‌شود)",
                  width=40).pack(side="right")
        self._var_bale_pw = tk.StringVar()
        ttk.Entry(r, textvariable=self._var_bale_pw, width=24, show="●").pack(
            side="right", padx=6)
        self._var_bale_pw_state = tk.StringVar(
            value=("رمز ست شده ✓" if self.settings.get("bale_menu_hash")
                   else "رمز هنوز ست نشده"))
        ttk.Label(bf, textvariable=self._var_bale_pw_state).pack(padx=8, anchor="e")
        btns = ttk.Frame(bf)
        btns.pack(fill="x", pady=4, padx=8)
        ttk.Button(btns, text="ذخیره و شروع ربات",
                   command=self._bale_save_start).pack(side="right", padx=4)
        ttk.Button(btns, text="آزمایش ارسال بله",
                   command=self._bale_test).pack(side="right", padx=4)
        self._var_bale_status = tk.StringVar(value="ربات خاموش است")
        ttk.Label(f, textvariable=self._var_bale_status).pack(padx=10, pady=4, anchor="e")
        info = ("دستورهای داخل بله (بعد از ورود با رمز): وضعیت | پیشنهادها | "
                "دستی اسپات | دستی تعهدی | خودکار | خروج\n"
                "تأیید دو-مرحله‌ای؛ ۵ رمز غلط = قفل ۱۰ دقیقه؛ فقط chat_id مجاز پذیرفته می‌شود؛ "
                "حالت «زنده» فقط از GUI (ایمنی).")
        ttk.Label(f, text=info, justify="right").pack(padx=10, pady=6, anchor="e")

    def _bale_save_start(self):
        self.settings["bale_token"] = self._bale_vars["bale_token"].get().strip()
        self.settings["bale_chat_id"] = self._bale_vars["bale_chat_id"].get().strip()
        pw = self._var_bale_pw.get()
        if pw:
            self._init_bale(pw)
            self._var_bale_pw.set("")
        else:
            self._init_bale()
        self._save_settings()
        self._var_bale_pw_state.set(
            "رمز ست شده ✓" if self.settings.get("bale_menu_hash") else "رمز هنوز ست نشده")
        self._status("تنظیمات بله ذخیره شد ✓")

    def _init_bale(self, new_pw=None):
        """ساخت/ری‌استارت ربات بله (پولینگ) با تنظیمات فعلی."""
        if self.bale:
            try:
                self.bale.stop()
            except Exception:
                pass
        if not self.engine:
            return
        self.bale = BaleBot(self.client, self.engine, self.hub, SETTINGS,
                            on_setting_change=self._bale_setting_changed)
        if new_pw:
            self.bale.set_menu_password(new_pw)
        s = self.settings
        ready = bool(s.get("bale_token") and s.get("bale_chat_id"))
        if ready:
            self.bale.start()
            self._var_bale_status.set("ربات روشن است (پولینگ بله فعال)")
        else:
            self._var_bale_status.set(
                "توکن/chat_id کامل نیست — فقط ارسال‌کننده" if s.get("bale_token")
                else "ربات خاموش است")

    def _bale_setting_changed(self, **patch):
        """Callback از BaleBot.save_settings_patch (مثلاً روشن/خاموش خودکار از بله)."""
        for k, v in patch.items():
            self.settings[k] = v
        # state نمایشی GUI تازه شود
        if self.winfo_exists():
            self._render_switch()

    def _bale_test(self):
        token = self._bale_vars["bale_token"].get().strip()
        chat = self._bale_vars["bale_chat_id"].get().strip()
        if not (token and chat):
            messagebox.showwarning("بله", "توکن ربات و chat_id را وارد کنید")
            return
        self._status("در حال آزمایش ارسال بله…")

        def run():
            from bale_bot import BaleBot as BB
            tmp = BB(None, self.engine or None, None, SETTINGS, mock=False)
            tmp.token, tmp.allowed_chat = token, chat
            okk = tmp.send(chat, "✅ APEX v8 — تست اتصال ربات بله موفق بود.")
            msg = ("بله: ارسال موفق ✓" if okk else f"بله ناموفق: {tmp.last_error}")
            self._post(lambda: self._status(msg))
        self._bg(run)

    # برگهٔ ۸: کارت مشاوره (ادغام اپ دسکتاپ v4 — طلا/دلار آزاد/کریپتو/شاخص بورس)
    def _build_advisor(self):
        f = self.tab_advisor
        top = ttk.Frame(f)
        top.pack(fill="x", pady=4)
        ttk.Label(top, text="دارایی:").pack(side="right")
        self._var_adv_sym = tk.StringVar(value="BTCUSDT")
        self.cb_adv = ttk.Combobox(top, textvariable=self._var_adv_sym,
                                   state="readonly", width=16,
                                   values=sorted(ASSET_META.keys()))
        self.cb_adv.pack(side="right", padx=6)
        self.cb_adv.bind("<<ComboboxSelected>>", lambda e: self._advisor_render())
        ttk.Label(top, text="ریسک هر معامله (%):").pack(side="right")
        self._var_adv_risk = tk.DoubleVar(
            value=float(self.settings.get("risk_pct", 2.0)))
        ttk.Spinbox(top, from_=0.25, to=10, increment=0.25, width=5,
                    textvariable=self._var_adv_risk).pack(side="right", padx=6)
        ttk.Label(top, text="سرمایه:").pack(side="right")
        self._var_adv_equity = tk.StringVar(value="10000")
        ttk.Entry(top, width=10, textvariable=self._var_adv_equity).pack(
            side="right", padx=6)
        ttk.Button(top, text="↻ تحلیل آفلاین",
                   command=self._advisor_render).pack(side="left", padx=4)
        ttk.Button(top, text="⟳ به‌روزرسانی داده (اینترنت)",
                   command=self._advisor_update).pack(side="left", padx=4)
        ttk.Button(top, text="📂 واردکردن CSV شاخص بورس",
                   command=self._advisor_csv).pack(side="left", padx=4)
        self._var_adv_gate = tk.StringVar(value="")
        ttk.Label(f, textvariable=self._var_adv_gate, foreground="#555")\
            .pack(fill="x", padx=10)
        tf = ttk.LabelFrame(f, text="کارت مشاورهٔ کامل APEX (عین موتور v4)")
        tf.pack(fill="both", expand=True, pady=4)
        self.txt_advisor = tk.Text(tf, wrap="word", bg="#fcfcfa", relief="flat")
        self.txt_advisor.pack(fill="both", expand=True, padx=6, pady=4)
        for tag, kw in (("h", {"font": ("Tahoma", 12, "bold"),
                               "foreground": "#1a3a6b"}),
                        ("b", {"font": ("Tahoma", 10, "bold")}),
                        ("g", {"foreground": "#0a6b2f"}),
                        ("r", {"foreground": "#a11"}),
                        ("m", {"foreground": "#666"})):
            self.txt_advisor.tag_configure(tag, **kw)
        self._advisor_render()

    def _adv_add(self, s, tag=None):
        self.txt_advisor.insert("end", s + "\n", tag if tag else None)

    def _advisor_render(self):
        """کارت کامل مشاوره — همان رندر اپ دسکتاپ v4."""
        self.txt_advisor.delete("1.0", "end")
        sym = self._var_adv_sym.get()
        try:
            risk = float(self._var_adv_risk.get())
            equity = float(self._var_adv_equity.get())
        except (TypeError, ValueError):
            risk, equity = 2.0, 10000.0
        self._adv_add("APEX v9 — کارت مشاورهٔ چنددارایی", "h")
        self._adv_add("")
        if ASSET_META.get(sym, ("", "tehran"))[1] == "tehran":
            g = advisor_gate()
            state = ("باز ✅" if g["open"] else
                     ("روز تعطیل تهران (پنجشنبه/جمعه)" if g["closed_day"]
                      else "خارج از پنجرهٔ ۱۰–۱۹"))
            self._adv_add(f"بازار تهران — ساعت: {g['tehran_now']} — وضعیت: {state}",
                          "m")
            self._adv_add("تعطیلات رسمی: پنجشنبه/جمعه بسته؛ اسکن فقط پنجرهٔ ۱۰–۱۹.",
                          "m")
            self._adv_add("")
        card, fresh = load_card(sym, DATA_DIR, risk_pct=risk, equity=equity)
        if card is None:
            self._adv_add(str(fresh), "r")
            self._adv_add("دکمهٔ «به‌روزرسانی داده» را بزنید یا CSV وارد کنید.", "m")
            return
        u = card["unit"]
        self._adv_add(f"{card['name_fa']} ({sym}) — تایم‌فریم {card['tf']}", "b")
        self._adv_add(f"قیمت فعلی: {card['price']:,.2f} {u}")
        self._adv_add(f"حکم چرخه: {card['bucket_fa']}"
                      + (" | رژیم روزانه: خرسی (EMA200)" if card["bear_regime"]
                         else " | رژیم روزانه: گاوی"))
        self._adv_add(f"ATR٪: {card['atr_pct']}٪")
        self._adv_add("")
        self._adv_add("── سیگنال‌ها (شروط ورود/خروج) ──", "b")
        tl, ts_ = card["trigger_long"], card["trigger_short"]
        self._adv_add(f"تریگر خرید (شکست سقف دونچیان): {tl:,.2f} {u}"
                      f" — فاصله: {card['dist_trigger_pct']:+.2f}٪", "g")
        if not card["bear_regime"]:
            self._adv_add("تریگر فروش استقراضی: فعال نیست (رژیم روزانه گاوی —"
                          " شورت فقط در حکم خرسی)", "m")
        else:
            self._adv_add(f"تریگر فروش (شکست کف دونچیان): {ts_:,.2f} {u}"
                          f" — فاصله: {card['dist_trigger_short_pct']:+.2f}٪", "r")
        self._adv_add(f"حد ضرر خرید: {card['stop_long']:,.2f} | "
                      f"حد ضرر فروش: {card['stop_short']:,.2f}")
        self._adv_add("")
        self._adv_add("── پوزیشن در جریان (بازپخش علّی موتور) ──", "b")
        pos = card["position"]
        if pos:
            side_fa = "خرید (لانگ)" if pos["side"] == "LONG" else "فروش (شورت)"
            self._adv_add(f"جهت: {side_fa} | ورود: {pos['px_in']:,.2f} | "
                          f"استاپ فعلی (تریل): {pos['stop']:,.2f}", "b")
            in_p = ((pos["stop"] > pos["px_in"]) if pos["side"] == "LONG"
                    else (pos["stop"] < pos["px_in"]))
            self._adv_add("استاپ در سود قفل شده ✅ (تریل)" if in_p
                          else "استاپ هنوز در ضرر نسبی است",
                          "g" if in_p else "m")
        else:
            self._adv_add("پوزیشنی در جریان نیست — منتظر تریگر.", "m")
        self._adv_add("")
        self._adv_add("── مدیریت ریسک ──", "b")
        self._adv_add(f"سرمایه: {card['equity']:,.0f} | "
                      f"ریسک هر معامله: {card['risk_pct']}٪ | "
                      f"سایز پیشنهادی: {card['qty_at_risk']:.6g}")
        self._adv_add(f"تازگی داده: {fresh} ساعت از آخرین کندل"
                      + (" (به‌روزرسانی لازم است)" if fresh and fresh > 72 else ""),
                      "m")
        self._adv_add("")
        self._adv_add("این کارت مشاورهٔ تکنیکالِ مدل است؛ نه توصیهٔ قطعی. "
                      "مسئولیت هر معامله با شماست.", "m")

    def _advisor_update(self):
        sym = self._var_adv_sym.get()
        self._status(f"به‌روزرسانی دادهٔ {sym} از منبع عمومی…")

        def run():
            try:
                ok = fetch_update(sym, DATA_DIR)
                if ok:
                    self._post(self._advisor_render)
                    self._post(lambda: self._status(f"به‌روزرسانی شد: {sym}"))
                else:
                    self._post(lambda: messagebox.showinfo(
                        "به‌روزرسانی", "این دارایی منبع آنلاین ندارد؛ CSV وارد کنید."))
            except Exception as e:
                self._post(lambda: messagebox.showerror(
                    "به‌روزرسانی",
                    f"ناموفق: {e}\n(بدون اینترنت یا منبع در دسترس نیست —"
                    " کارت همچنان آفلاین کار می‌کند)"))
        self._bg(run)

    def _advisor_csv(self):
        p = filedialog.askopenfilename(filetypes=[("CSV", "*.csv"), ("همه", "*.*")])
        if not p:
            return
        try:
            n = import_csv_index(p, DATA_DIR)
            if not n:
                messagebox.showerror("CSV", "فایل قابل خواندن نیست یا کندل کم دارد.")
                return
            self.cb_adv["values"] = sorted(ASSET_META.keys())
            self._var_adv_sym.set("EW_INDEX")
            self._advisor_render()
            self._status(f"شاخص هم‌وزن ثبت شد ({n} کندل)")
        except Exception as e:
            messagebox.showerror("CSV", str(e))

    # برگهٔ ۵: تنظیمات
    def _build_settings(self):
        f = self.tab_settings
        keyf = ttk.LabelFrame(f, text="احراز هویت نوبیتکس (کلید API با امضای Ed25519)")
        keyf.pack(fill="x", pady=6, padx=8)
        rows = [
            ("public_key", "کلید عمومی (Nobitex-Key)"),
            ("private_key", "کلید خصوصی (امضا — فقط یک‌بار هنگام ساخت نمایش داده می‌شود)"),
            ("token", "یا توکن پنل (Authorization: Token)"),
        ]
        self._key_vars = {}
        for key, label in rows:
            r = ttk.Frame(keyf)
            r.pack(fill="x", pady=3, padx=8)
            ttk.Label(r, text=label, width=48).pack(side="right")
            v = tk.StringVar(value=self.settings.get(key, ""))
            self._key_vars[key] = v
            ttk.Entry(r, textvariable=v, show="*" if key != "public_key" else "",
                      width=52).pack(side="right", padx=6)
        ttk.Button(keyf, text="ذخیره کلیدها و اتصال",
                   command=self._save_keys).pack(pady=6)

        cfgf = ttk.LabelFrame(f, text="تنظیمات معامله خودکار")
        cfgf.pack(fill="x", pady=6, padx=8)
        self._cfg_vars = {}
        cfg_rows = [
            ("risk_pct", "ریسک هر معامله (٪)", 8),
            ("max_open_positions", "سقف پوزیشن باز هم‌زمان", 6),
            ("max_exposure_pct", "سقف exposure (٪ پرتفوی)", 8),
            ("scan_interval_min", "بازهٔ اسکن (دقیقه)", 8),
            ("leverage", "اهرم تعهدی (۱ تا ۵)", 6),
        ]
        for key, label, w in cfg_rows:
            r = ttk.Frame(cfgf)
            r.pack(fill="x", pady=3, padx=8)
            ttk.Label(r, text=label, width=32).pack(side="right")
            v = tk.StringVar(value=str(self.settings.get(key, "")))
            self._cfg_vars[key] = v
            ttk.Entry(r, textvariable=v, width=10).pack(side="right", padx=6)
        r = ttk.Frame(cfgf)
        r.pack(fill="x", pady=3, padx=8)
        ttk.Label(r, text="بازار پایه", width=32).pack(side="right")
        self._var_pref = tk.StringVar(value=self.settings.get("market_pref", "IRT"))
        cb = ttk.Combobox(r, textvariable=self._var_pref,
                          values=["IRT", "USDT"], width=10, state="readonly")
        cb.pack(side="right", padx=6)
        r2 = ttk.Frame(cfgf)
        r2.pack(fill="x", pady=3, padx=8)
        ttk.Label(r2, text="نوع معامله", width=32).pack(side="right")
        self._var_mode = tk.StringVar(value=self.settings.get("mode", "spot"))
        cb2 = ttk.Combobox(r2, textvariable=self._var_mode,
                           values=["spot", "margin"], width=10, state="readonly")
        cb2.pack(side="right", padx=6)
        r3 = ttk.Frame(cfgf)
        r3.pack(fill="x", pady=3, padx=8)
        ttk.Label(r3, text="دارایی‌ها (با کاما)", width=32).pack(side="right")
        self._var_assets = tk.StringVar(
            value=",".join(self.settings.get("assets", [])))
        ttk.Entry(r3, textvariable=self._var_assets, width=42).pack(side="right", padx=6)
        ttk.Button(cfgf, text="ذخیره تنظیمات", command=self._save_cfg).pack(pady=6)

        rgf = ttk.LabelFrame(f, text="گزارش پایان روز و ارسال به ربات تلگرام")
        rgf.pack(fill="x", pady=6, padx=8)
        self._rep_vars = {}
        rep_rows = [
            ("tg_bot_token", "توکن ربات تلگرام (از @BotFather)", 44, ""),
            ("tg_chat_id", "شناسهٔ گفتگو (chat_id — از @userinfobot)", 20, ""),
        ]
        for key, label, w, show in rep_rows:
            r = ttk.Frame(rgf)
            r.pack(fill="x", pady=3, padx=8)
            ttk.Label(r, text=label, width=40).pack(side="right")
            v = tk.StringVar(value=str(self.settings.get(key, "")))
            self._rep_vars[key] = v
            ttk.Entry(r, textvariable=v, width=w, show=show or "").pack(
                side="right", padx=6)
        r = ttk.Frame(rgf)
        r.pack(fill="x", pady=3, padx=8)
        ttk.Label(r, text="ساعت گزارش (۰–۲۳) / دقیقه (۰–۵۹)", width=40).pack(side="right")
        v_h = tk.StringVar(value=str(self.settings.get("report_hour", 23)))
        v_m = tk.StringVar(value=str(self.settings.get("report_min", 50)))
        self._rep_vars["report_hour"] = v_h
        self._rep_vars["report_min"] = v_m
        ttk.Entry(r, textvariable=v_h, width=6).pack(side="right", padx=2)
        ttk.Entry(r, textvariable=v_m, width=6).pack(side="right", padx=2)
        ttk.Button(rgf, text="آزمایش ارسال تلگرام",
                   command=self._test_telegram).pack(pady=4)

        wf = ttk.LabelFrame(f, text="بک‌آپ/بازیابی تنظیمات")
        wf.pack(fill="x", pady=6, padx=8)
        ttk.Button(wf, text="بک‌آپ تنظیمات (بدون کلید خصوصی)",
                   command=self._backup_settings).pack(side="right", padx=4, pady=4)
        ttk.Button(wf, text="بازیابی تنظیمات",
                   command=lambda: self._import_settings()).pack(side="right", padx=4)

    # ─────────────────......... اکشن‌های UI
    def _status(self, s):
        self._var_status.set(s)

    def _about(self):
        messagebox.showinfo("درباره", ABOUT)

    def _toggle_auto(self):
        if not self._require_key("برای معامله خودکار، کلید API لازم است"):
            return
        on = not self.settings["auto_trade"]
        if on and not self.settings["dry_run"]:
            if not messagebox.askyesno(
                    "تأیید حالت زنده",
                    "معامله خودکارِ «زنده» سفارش واقعی ثبت می‌کند.\n"
                    "با مسئولیت خودتان ادامه می‌دهید؟"):
                return
        self.settings["auto_trade"] = on
        self._save_settings()
        if self.engine:
            self.engine.set_auto_trade(on)
        self._render_switch()
        self._status("معامله خودکار: " + ("روشن ✓" if on else "خاموش"))

    def _toggle_dry(self):
        on = not self.settings["dry_run"]
        if not on:
            # v9.6 فاز ۶ (§7 ممیزی) — گیت Live یکسان با CLI: خاموش‌کردن
            # dry_run در GUI هم فقط با APEX_LIVE_ENABLED=1 (گیت مرکزی
            # TradeEngine هم آن را اجرا می‌کند؛ این پنجره صرفاً چون
            # کاربر را با پیام صادقانه مواجه می‌کند). بدون env، درخواست
            # زنده به paper برمی‌گردد — دورزدن ممکن نیست.
            import os as _os
            if _os.environ.get("APEX_LIVE_ENABLED") != "1":
                messagebox.showwarning(
                    "گیت Live",
                    "اجرای زنده فقط با متغیر محیطی APEX_LIVE_ENABLED=1"
                    " مجاز است.\nبدون آن، حالت آزمایشی (dry-run) اجباری"
                    " می‌ماند.")
                return
            if not messagebox.askyesno(
                    "تأیید حالت زنده",
                    "خاموش‌کردن dry-run یعنی سفارش‌های واقعی روی حساب شما.\n"
                    "قطعاً ادامه می‌دهید؟"):
                return
        self.settings["dry_run"] = on
        self._save_settings()
        if self.engine:
            self.engine.set_dry_run(on)
        self._render_switch()

    def _render_switch(self):
        auto = self.settings.get("auto_trade", False)
        dry = self.settings.get("dry_run", True)
        halt = (getattr(self.engine, "state", {}) or {}).get("halt")
        txt = "معامله خودکار: " + ("روشن ✓" if auto else "خاموش")
        if halt:
            txt += " — ⛔ توقف ضرر"
            if auto:
                self.settings["auto_trade"] = False
                auto = False
        self._var_auto.set(txt)
        self._var_dry.set("حالت: " + ("آزمایشی (dry-run)" if dry else "LIVE زنده ⚠"))
        # نمایش ویزارد فعال در بالای برگهٔ سیگنال‌ها
        if hasattr(self, "_var_wz_info") and self._var_wz_info is not None:
            w = self.settings.get("wizard")
            if w:
                import wizard as WZ
                self._var_wz_info.set(
                    f"ویزارد فعال: {len(w.get('assets', []))} دارایی | "
                    f"بودجه: {w.get('budget_amount', '—'):,} "
                    f"{w.get('budget_currency', '')}"
                    if w.get("budget_mode") == "fixed" else
                    f"ویزارد فعال: {len(w.get('assets', []))} دارایی | بودجه: کل موجودی"
                    + f" | افق: {WZ.HORIZONS.get(w.get('horizon'), {}).get('fa', '—')}"
                    + f" | ضرر کل: {w.get('max_total_loss_pct', '—')}٪")
            else:
                self._var_wz_info.set("ویزارد تنظیم نشده — دکمهٔ «🧙 ویزارد خودکار» را بزن.")

    def _has_auth(self):
        return bool((self.settings.get("private_key") and
                     self.settings.get("public_key")) or self.settings.get("token"))

    def _require_key(self, msg):
        if self._has_auth():
            return True
        messagebox.showwarning("کلید لازم", msg)
        return False

    def _save_keys(self):
        for key, var in self._key_vars.items():
            self.settings[key] = var.get().strip()
        self._save_settings()
        self._auto_connect()

    def _save_cfg(self):
        for key, var in self._cfg_vars.items():
            try:
                self.settings[key] = float(var.get())
            except ValueError:
                pass
        self.settings["market_pref"] = self._var_pref.get()
        self.settings["mode"] = self._var_mode.get()
        assets = [a.strip().upper() for a in self._var_assets.get().split(",")
                  if a.strip()]
        self.settings["assets"] = assets or ["BTCUSDT"]
        # فیلدهای گزارش روزانه/تلگرام
        for key, var in self._rep_vars.items():
            val = var.get().strip()
            if key in ("report_hour", "report_min"):
                try:
                    self.settings[key] = int(val)
                except ValueError:
                    pass
            else:
                self.settings[key] = val
        self._save_settings()
        if self.engine:
            self.engine.update_cfg(**{k: self.settings[k] for k in
                                      ("risk_pct", "max_open_positions",
                                       "max_exposure_pct", "scan_interval_min",
                                       "market_pref", "mode", "assets", "leverage")})
        if self.reporter:
            self.reporter.tg_token = self.settings.get("tg_bot_token", "")
            self.reporter.tg_chat = self.settings.get("tg_chat_id", "")
            try:
                self.reporter.report_h = int(self.settings.get("report_hour", 23))
                self.reporter.report_m = int(self.settings.get("report_min", 50))
            except (TypeError, ValueError):
                pass
            if hasattr(self, "_var_rep_info"):
                self._var_rep_info.set(self._report_info_text())
        self._status("تنظیمات ذخیره شد ✓")

    def _test_telegram(self):
        """آزمایش ارسال تلگرام با مقادیر فعلی فیلدها (بدون ذخیره)."""
        token = self._rep_vars.get("tg_bot_token", tk.StringVar()).get().strip()
        chat = self._rep_vars.get("tg_chat_id", tk.StringVar()).get().strip()
        if not (token and chat):
            messagebox.showwarning(
                "تلگرام", "توکن ربات و chat_id را وارد کنید (از @BotFather و @userinfobot)")
            return
        self._status("در حال آزمایش ارسال تلگرام…")

        def run():
            rep = self.reporter or DailyReporter(self.client, STATE_DIR)
            rep.tg_token, rep.tg_chat = token, chat
            okk = rep.telegram_send("✅ APEX v7 — تست اتصال ربات تلگرام موفق بود.")
            msg = ("تلگرام: ارسال موفق ✓" if okk
                   else f"تلگرام ناموفق: {rep.last_error}")
            self._post(lambda: self._status(msg))
        self._bg(run)

    def _backup_settings(self):
        # v9.3 — fix B3: همهٔ رازها حذف می‌شوند (نه فقط کلید صرافی):
        # کلید خصوصی/عمومی، توکن تلگرام و بله هرگز در فایل بکاپ نمی‌نشینند.
        from persistence.store import redact
        s = redact(dict(self.settings))
        # رازها حتی به شکل «***» هم نمی‌مانند — کلید حذف کامل:
        for k in ("private_key", "public_key", "token",
                  "tg_bot_token", "tg_chat_id",
                  "bale_token", "bale_chat_id"):
            s.pop(k, None)
        p = filedialog.asksaveasfilename(defaultextension=".json",
                                         initialfile="apex_v7_settings_backup.json")
        if p:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(s, f, ensure_ascii=False, indent=1)

    def _import_settings(self):
        p = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not p:
            return
        try:
            s = json.load(open(p, encoding="utf-8"))
        except Exception as e:
            messagebox.showerror("خطا", str(e))
            return
        for k in ("risk_pct", "max_open_positions", "max_exposure_pct",
                  "scan_interval_min", "assets", "market_pref", "mode", "leverage"):
            if k in s:
                self.settings[k] = s[k]
        self._save_settings()

    # ─────────────────......... بازخوانی‌های شبکه (در thread)
    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _post(self, fn):
        """کارهای UI فقط از thread اصلی — از صف در _bg_loop اجرا می‌شوند."""
        self._q.put(fn)

    def _refresh_portfolio(self):
        def run():
            if not self.client:
                self._status("کلید API لازم است برای کیف‌ها")
                return
            try:
                r = self.client.wallets_list()
                stats = self.client.market_stats()
                px = {}
                for k, v in (stats.get("stats") or {}).items():
                    px[k] = float(v.get("latest", 0) or 0)
                rows = []
                total_rial = 0.0
                for w in r.get("wallets", []):
                    cur = w.get("currency", "")
                    bal = float(w.get("balance", 0) or 0)
                    act = float(w.get("activeBalance", 0) or 0)
                    blk = float(w.get("blockedBalance", 0) or 0)
                    rial = float(w.get("rialBalance", 0) or 0)
                    if cur not in ("rls",) and f"{cur}-rls" in px and bal:
                        rial = bal * px[f"{cur}-rls"]
                    total_rial += rial
                    rows.append((cur, "اسپات", fmt_rial(bal), fmt_rial(act),
                                 fmt_rial(blk), fmt_rial(rial)))
                try:
                    rm = self.client.wallets_list(wtype="margin")
                    for w in rm.get("wallets", []):
                        cur = w.get("currency", "")
                        bal = float(w.get("balance", 0) or 0)
                        rows.append((cur, "تعهدی", fmt_rial(bal),
                                     fmt_rial(w.get("activeBalance", 0) or 0),
                                     fmt_rial(w.get("blockedBalance", 0) or 0),
                                     fmt_rial(w.get("rialBalance", 0) or 0)))
                except NobitexAPIError:
                    pass
                try:
                    pn = self.client.portfolio_monthly_total()
                    d = pn.get("data") or {}
                    self._var_pnl.set(
                        "سود/زیان ماه گذشته: " + fmt_rial(d.get("total_profit", 0)) +
                        " ریال (" + str(d.get("total_profit_percentage", 0)) + "٪)")
                except NobitexAPIError as e:
                    self._var_pnl.set("پرتفوی نوبیتکس: " + str(e.message))
                self._post(lambda: self._fill_tree(self.tree_wallets, rows))
                self._var_pf_total.set("ارزش کل (تقریبی): " +
                                       fmt_rial(total_rial) + " ریال")
                self._status("کیف‌ها به‌روز شد ✓")
            except NobitexAPIError as e:
                self._status(f"خطا: [{e.code}] {e.message}")
        self._bg(run)

    def _refresh_market(self):
        def run():
            try:
                r = self.client.market_stats() if self.client else \
                    NobitexClient().market_stats()
                rows = []
                for k, v in (r.get("stats") or {}).items():
                    if k == "global":
                        continue
                    rows.append((k.upper(), fmt_rial(v.get("latest")),
                                 fmt_rial(v.get("bestBuy")),
                                 fmt_rial(v.get("bestSell")),
                                 v.get("dayChange", "—"),
                                 fmt_rial(v.get("dayHigh")),
                                 fmt_rial(v.get("dayLow")),
                                 str(v.get("volumeSrc", "")),
                                 "بسته" if v.get("isClosed") else "باز"))
                rows.sort()
                self._post(lambda: self._fill_tree(self.tree_market, rows))
                try:
                    ob = NobitexClient().orderbook("BTCIRT")
                    asks = "\n".join(f"فروش {a[0]} — {a[1]}" for a in ob.get("asks", [])[:10])
                    bids = "\n".join(f"خرید  {b[0]} — {b[1]}" for b in ob.get("bids", [])[:10])
                    self._var_book.set("ASKS (فروش):\n" + asks + "\n\nBIDS (خرید):\n" + bids)
                except NobitexAPIError:
                    pass
                self._status("بازار به‌روز شد ✓")
            except NobitexAPIError as e:
                self._status(f"خطا: [{e.code}] {e.message}")
        self._bg(run)

    def _scan_now(self):
        if not self.engine:
            self._status("اول کلید API را وصل کنید")
            return
        self._status("در حال اسکن سیگنال‌ها…")

        def run():
            rows = self.engine.scan_once()
            disp = []
            for r in rows:
                disp.append((r.get("symbol", ""), r.get("market", ""),
                             fmt_rial(r.get("price")), r.get("signal", "—"),
                             r.get("dist_trigger") if r.get("dist_trigger") is not None else "—",
                             r.get("bucket", "—"),
                             "باز" if r.get("position_open") else "—",
                             r.get("fresh_h", "—"),
                             self._exec_text(r)))
            self._post(lambda: self._fill_tree(self.tree_signals, disp))
            self._refresh_journal()
            self._status("اسکن کامل شد ✓")
        self._bg(run)

    def _exec_text(self, r):
        if r.get("error"):
            return f"خطا: {r['error']}"
        if r.get("executed") is None:
            return "—"
        if r.get("executed"):
            return ("سفارش آزمایشی ثبت شد ✓" if r.get("dry_run")
                    else "سفارش زنده ثبت شد ⚠")
        return "اجرا نشد: " + str(r.get("reason", "—"))

    def _refresh_journal(self):
        if not self.engine:
            return
        try:
            lines = open(self.engine.journal_path, encoding="utf-8").readlines()[-50:]
        except OSError:
            lines = []
        # v9.3 — چرخهٔ موتور: وضعیت ESM هر رکورد + halt + ریسک
        head = self._engine_status_text()
        txt = head + "\n".join(lines)
        self.txt_journal.delete("1.0", "end")
        self.txt_journal.insert("1.0", txt)
        self.txt_journal.see("end")

    def _engine_status_text(self):
        """v9.3 — سرصفحهٔ وضعیت زندهٔ موتور روی ژورنال.

        سطر اول: حالت ریسک/توقف؛ سپس هر پوزیشن باز با وضعیت ESM
        (SIGNAL/ENTRY/POSITION_OPEN/EXIT_PENDING…) و گارد؛ کاربر
        نتیجهٔ واقعی چرخهٔ اجرا را می‌بیند (B6).
        """
        if not self.engine:
            return ""
        st = getattr(self.engine, "state", {}) or {}
        L = ["──── وضعیت موتور ────"]
        halt = st.get("halt")
        mode = getattr(getattr(self.engine, "risk", None), "mode", "")
        L.append(f"ریسک: {mode or '—'}" + (f" | توقف: {halt}" if halt else ""))
        for oid, p in (st.get("open") or {}).items():
            esm = p.get("esm", "—")
            tag = {"ENTRY_SUBMITTED": "سفارش ارسال‌شده",
                   "ENTRY_PENDING": "در انتظار پرشدن",
                   "POSITION_OPEN": "پوزیشن باز",
                   "EXIT_PENDING": "خروج در تأیید",
                   "POSITION_CLOSED": "بسته (نهایی)"}.get(esm, esm)
            guard = "گارد✓" if p.get("stop_guard_id") else (
                "بدون گارد" if not p.get("dry_run") and esm == "POSITION_OPEN"
                else "")
            L.append(f"• {p.get('symbol', '?')} {tag} {guard}"
                     + (" (paper)" if p.get("dry_run") else ""))
        if not (st.get("open") or {}):
            L.append("پوزیشن بازی نیست.")
        return "\n".join(L) + "\n"

    def _refresh_orders(self):
        if not self._require_key("برای سفارش‌ها کلید API لازم است"):
            return

        def run():
            try:
                r = self.client.orders_list(status="open", details=2)
                rows = []
                for o in r.get("orders", []):
                    rows.append((str(o.get("id", "")),
                                f"{o.get('srcCurrency', '')}-{o.get('dstCurrency', '')}".upper(),
                                o.get("type", ""), o.get("execution", ""),
                                o.get("tradeType", ""), str(o.get("price", "")),
                                str(o.get("amount", "")),
                                str(o.get("matchedAmount", "")),
                                o.get("status", ""),
                                str(o.get("created_at", ""))[:19]))
                self._post(lambda: self._fill_tree(self.tree_orders, rows))
                rp = self.client.positions_list(status="active")
                prow = []
                for p in rp.get("positions", []):
                    prow.append((str(p.get("id")),
                                 f"{p.get('srcCurrency', '')}-{p.get('dstCurrency', '')}".upper(),
                                 p.get("side", ""), str(p.get("leverage", "")),
                                 str(p.get("entryPrice", "")),
                                 str(p.get("markPrice", "")),
                                 str(p.get("liquidationPrice", "")),
                                 str(p.get("unrealizedPNL", "")),
                                 p.get("status", "")))
                self._post(lambda: self._fill_tree(self.tree_positions, prow))
                self._status("سفارش‌ها/موقعیت‌ها به‌روز شد ✓")
            except NobitexAPIError as e:
                self._status(f"خطا: [{e.code}] {e.message}")
        self._bg(run)

    def _cancel_order(self):
        sel = self.tree_orders.selection()
        if not sel:
            messagebox.showinfo("لغو", "یک سفارش انتخاب کنید")
            return
        oid = self.tree_orders.item(sel[0])["values"][0]

        def run():
            try:
                self.client.update_order_status(order_id=int(oid), status="canceled")
                self._post(lambda: (self._status("سفارش لغو شد ✓"),
                             self._refresh_orders()))
            except NobitexAPIError as e:
                self._status(f"خطا: [{e.code}] {e.message}")
        self._bg(run)

    def _fill_tree(self, tree, rows):
        tree.delete(*tree.get_children())
        for r in rows:
            tree.insert("", "end", values=tuple(str(x) for x in r))

    # ─────────────────......... حلقهٔ رابط: تخلیهٔ صف رویداد + بازخوانی دوره‌ای
    def _bg_loop(self):
        try:
            while True:
                try:
                    fn = self._q.get_nowait()
                    fn()
                except queue.Empty:
                    break
                except Exception:
                    pass
        except Exception:
            pass
        self.after(200, self._bg_loop)

    def _tick(self):
        """بازخوانی دوره‌ای بازار/پرتفوی/سفارش‌ها هر ۶۰ ثانیه (از thread اصلی)."""
        try:
            self._refresh_market()
            if self.client and (self.settings.get("private_key") or
                                self.settings.get("token")):
                self._refresh_portfolio()
                self._refresh_orders()
        except Exception:
            pass
        self.after(60_000, self._tick)


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
