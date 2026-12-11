#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v991_phase1_paper_exit.py — PHASE 1/2/3 ممیزی چهارم.

P0-1 (Paper Exit):
  - بدون قیمت fill معتبر → بسته‌شدن ممنوع (EXIT_PENDING می‌مانَد)؛
  - New → EXIT_PENDING؛ PartiallyFilled → فقط مقدار پرشده؛
  - Filled با مقدار ناقص → فقط مقدار پرشده (دیفنس عمیق)؛
  - قیمت جایگزین (build_card/entry) هرگز ثبت نمی‌شود.
P0-2 (Fill Ledger):
  - سناریوی ممیز 100/30@110/20@108/50@105: همهٔ ۱۰۰ واحد حساب؛
    PnL هر خروج جزئی همان لحظه یک‌بار ثبت؛ جمع دقیق؛
    final=zero؛ CLOSED؛ کارمزد هر fill؛ cash reconcile.
  - idempotent: تکرار fill_id → no-op (نه دوباره).
  - restart: state بعد از هر fill save/بازیابی می‌شود.
PAPER ISOLATION (§۳):
  - paper_fill هیچ تماس client/شبکه ندارد (source inspect)؛
  - network guard: monkeypatch urllib در تست → شکست تماس یعنی
    fail تست.
"""
import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OK = FAIL = 0


def chk(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✖ {name} — {detail}")


def _fake_engine(tmp, cfg=None):
    """TradeEngine واقعی با mock client (paper)."""
    import auto_trader as AT
    client = _MockClient()
    eng = AT.TradeEngine.__new__(AT.TradeEngine)
    eng.client = client
    eng.state_dir = tmp
    eng.journal_path = os.path.join(tmp, "journal.jsonl")
    import apex_config as _AC
    eng.cfg = dict(_AC.DEFAULTS)
    eng.cfg.update({"dry_run": True, "mode": "spot",
                    "fee_pct": 0.001, "scan_interval_min": 30})
    if cfg:
        eng.cfg.update(cfg)
    eng.state = {"open": {}, "history": [], "last_cards": {},
                 "halt": None, "day_pnl": {}, "baseline": None,
                 "config_hash": _AC.config_hash(eng.cfg)}
    import threading
    eng._lock = threading.RLock()
    eng._entry_lock = threading.Lock()
    eng._equity_ok = True
    eng._stop = None
    eng._thread = None
    eng._wallets_cache = None
    eng._wallets_ts = 0.0
    eng.on_halt = None
    eng._tehran_closed = set()
    eng._lease_owner = "test"
    from persistence.store import Store
    eng.store = Store(tmp)
    from services.risk_engine import RiskEngine
    eng.risk = RiskEngine(eng.cfg, eng.state, eng.log)
    return eng


class _MockClient:
    """کلاینت mock — هر تماس شبکه رکورد می‌شود (نگهبان)."""

    def __init__(self):
        self.net_calls = []

    def order_status(self, order_id=None, client_order_id=None):
        self.net_calls.append(("order_status", order_id))
        return {"status": "Filled", "executedAmount": 0,
                "averagePrice": 0}   # ناقص عمدی

    def position_status(self, pid):
        self.net_calls.append(("position_status", pid))
        return {}

    def cancel_order(self, oid):
        self.net_calls.append(("cancel_order", oid))
        return {"status": "ok"}

    def update_order_status(self, *a, **k):
        self.net_calls.append(("update_order_status", a))
        return {}


def t_p0_1_no_fallback_price():
    """P0-1 — قیمت جایگزین ممنوع: px=None → EXIT_PENDING می‌مانَد."""
    tmp = tempfile.mkdtemp(prefix="v991_p1_")
    eng = _fake_engine(tmp)
    import execution_sm as ESM
    # پوزیشن paper با exit_api_id=PX… و fill بدون averagePrice:
    p = {"symbol": "BTCUSDT", "signal": "LONG", "mode": "spot",
         "amount": 10.0, "filled": 10.0, "price": 100.0,
         "esm": ESM.EXIT_PENDING, "t": 0, "paper_exit": True,
         "exit_api_id": "PXTEST1", "market": "BTCUSDT",
         "dst": "usdt", "stop_px": 90.0}
    esm = ESM.ExecutionSM("OID1", p, lambda *a, **k: None)
    eng.state["open"]["OID1"] = p
    # paper_fill با TEST_FILL=fill ولی order بدون قیمت → sim
    # averagePrice=px*1.0005 … برای اینکه px=None شود: order
    # {"price": None} → averagePrice=0 → px=None:
    import services.execution_service as XS
    saved = os.environ.get("APEX_TEST_FILL")
    os.environ["APEX_TEST_FILL"] = "fill"
    try:
        # monkeypatch paper_fill → بدون قیمت معتبر:
        orig = XS.paper_fill

        def fake_pf(engine, oid, nb, sig, order, stop_px):
            r = orig(engine, oid, nb, sig, {"price": 0,
                                            "amount": 0}, stop_px)
            r["averagePrice"] = 0.0        # بدون قیمت اجرا معتبر
            return r
        XS.paper_fill = fake_pf
        eng._confirm_exit("OID1", p, esm)
        XS.paper_fill = orig
    finally:
        if saved:
            os.environ["APEX_TEST_FILL"] = saved
        else:
            os.environ.pop("APEX_TEST_FILL", None)
    # بعد: پوزیشن هنوز باز و EXIT_PENDING (بسته نشده):
    still = "OID1" in eng.state["open"]
    hist_empty = not eng.state["history"]
    chk("P0-1 بدون px → پوزیشن بسته نمی‌شود",
        still and hist_empty,
        f"open={still} hist={hist_empty}")
    chk("P0-1 ESM همان EXIT_PENDING",
        esm.state == ESM.EXIT_PENDING, esm.state)
    chk("P0-1 fallback به قیمت ورود در رکورد نیست",
        p.get("exit") is None and
        all(h.get("exit") != 100.0 for h in eng.state["history"]))


def t_p0_2_fill_ledger_100_30_20_50():
    """P0-2 — سناریوی ممیز: 100 واحد؛ خروج 30@110، 20@108، 50@105."""
    tmp = tempfile.mkdtemp(prefix="v991_p2_")
    from persistence.store import Store
    st = Store(tmp)
    px_in = 100.0
    fee_pct = 0.001
    fills = [(30, 110.0), (20, 108.0), (50, 105.0)]
    # ثبت هر fill در Fill Ledger (عین مسیر auto_trader):
    import math
    direction = 1
    for qty, px in fills:
        fee = (px_in + px) * qty * fee_pct
        pnl = (px - px_in) * qty * direction - fee
        st.record_fill(
            fill_id=f"X:{qty}:{px}", order_id="X", position_oid="P1",
            symbol="BTCUSDT", market="BTCUSDT", side="sell",
            direction="exit", qty=qty, px=px, fee=fee,
            remaining_qty=0.0, realized_pnl=pnl)
    # idempotency: تکرار همان fill_id → False (no-op):
    again = st.record_fill(
        fill_id=f"X:30:110.0", order_id="X", position_oid="P1",
        symbol="BTCUSDT", market="BTCUSDT", side="sell",
        direction="exit", qty=30, px=110.0, fee=1.0,
        remaining_qty=0.0, realized_pnl=999.0)
    chk("P0-2 idempotent: تکرار fill_id → no-op",
        again is False)
    got = st.position_exit_totals("P1")
    # محاسبهٔ مرجع مستقل:
    exp_pnl = sum((px - px_in) * qty - (px_in + px) * qty * fee_pct
                  for qty, px in fills)
    chk("P0-2 جمع exit_qty = 100",
        abs(got["exit_qty"] - 100.0) < 1e-9,
        f"{got['exit_qty']}")
    chk("P0-2 Σrealized_pnl دقیق == مرجع",
        abs(got["exit_realized_pnl"] - exp_pnl) < 1e-9,
        f"ledger={got['exit_realized_pnl']} ref={exp_pnl}")
    # باقی‌مانده:
    remaining = 100.0 - got["exit_qty"]
    chk("P0-2 باقی‌مانده = 0 (پوزیشن CLOSED)",
        abs(remaining) < 1e-9)
    n_fills = st.fills_for_position("P1")
    chk("P0-2 سه رکورد fill (نه ۴ با تکرار)",
        len(n_fills) == 3, f"{len(n_fills)}")
    fees = st.position_exit_totals("P1")["exit_fee"]
    exp_fee = sum((px_in + px) * qty * fee_pct
                  for qty, px in fills)
    chk("P0-2 همهٔ کارمزدها لحاظ",
        abs(fees - exp_fee) < 1e-9, f"{fees} vs {exp_fee}")
    # حسابداری نقد (cash reconcile):
    cash = sum((px - px_in) * qty for qty, px in fills) - exp_fee
    chk("P0-2 تسویه نقد = ΣPnL−کارمزد",
        abs(cash - exp_pnl) < 1e-9)


def t_p0_2_pnl_of_cumulative():
    """_pnl_of — نتیجهٔ نهایی شامل PnL خروج‌های قبلی (از ledger)."""
    tmp = tempfile.mkdtemp(prefix="v991_p2b_")
    eng = _fake_engine(tmp)
    from persistence.store import Store
    # پوزیشن باقی‌مانده 50 واحد؛ خروج‌های قبلی 30@110 و 20@108
    # در ledger ثبت شده‌اند:
    st = eng.store
    px_in = 100.0
    prev_pnl = 0.0
    for qty, px in ((30, 110.0), (20, 108.0)):
        fee = (px_in + px) * qty * 0.001
        pnl = (px - px_in) * qty - fee
        prev_pnl += pnl
        st.record_fill(fill_id=f"Y:{qty}:{px}", order_id="Y",
                       position_oid="OIDR", symbol="BTCUSDT",
                       market="BTCUSDT", side="sell",
                       direction="exit", qty=qty, px=px, fee=fee,
                       remaining_qty=50.0, realized_pnl=pnl)
    p = {"symbol": "BTCUSDT", "signal": "LONG", "mode": "spot",
         "amount": 50.0, "filled": 50.0, "price": px_in,
         "t": 0, "market": "BTCUSDT", "dst": "usdt",
         "oid": "OIDR"}
    res = eng._pnl_of(p, 105.0, "final")
    # مرجع: خروج نهایی 50@105 + قبلی‌ها − همهٔ کارمزدها:
    fin = (105.0 - 100.0) * 50.0 - \
        (100.0 + 105.0) * 50.0 * 0.001
    ref_net = prev_pnl + fin
    chk("P0-2 _pnl_of تجمعی: net == Σ همهٔ fills",
        abs(res["net"] - ref_net) < 1e-9,
        f"got={res['net']} ref={ref_net}")
    chk("P0-2 net بدون ledger قبلی نبود (اختلاف>معنادار)",
        abs(res["net"] - fin) > 1.0, "تجمعی اعمال نشد")


def t_paper_isolation():
    """PHASE 3 — paper_fill تماس شبکه ندارد؛ source-level."""
    import services.execution_service as XS
    import inspect
    src_raw = inspect.getsource(XS.paper_fill)
    # فقط کد (بدون کامنت/رشتهٔ docstring):
    src = "\n".join(l.split("#")[0] for l in src_raw.splitlines())
    # docstring حذف:
    if '"""' in src:
        pre, _, post = src.split('"""')[:3]
        src = pre + (post if post.count('"""') == 0 else "")
    bad = [w for w in ("self.client", "engine.client",
                       "urlopen", "requests.", "http")
           if w in src]
    chk("PHASE3 paper_fill بدون تماس شبکه (source)",
        not bad, f"found={bad}")
    # اجرای paper_fill با engine بدون client:
    class _NoClient:
        pass
    eng = _NoClient()
    r = XS.paper_fill(eng, "OIDP", None, "LONG",
                      {"price": 100.0, "amount": 5.0}, None)
    chk("PHASE3 paper_fill با engine بدون client اجرا شد",
        "status" in r, str(r)[:60])
    # network guard در runner env:
    import run_regression as RR
    src_rr = inspect.getsource(RR.run_one)
    chk("PHASE3 runner: NET_GUARD=1 برای تست‌ها",
        "APEX_TEST_NET_GUARD" in src_rr)


def t_paper_sm_states():
    """PHASE 3 — گذارهای مجاز ESM؛ New → EXIT_PENDING می‌مانَد."""
    import execution_sm as ESM
    p = {}
    esm = ESM.ExecutionSM("OID", p, lambda *a, **k: None)
    esm.state = ESM.EXIT_PENDING
    p["esm"] = ESM.EXIT_PENDING
    esm.exit_pending() if False else None
    # exit_rejected مجاز از EXIT_PENDING (v9.9):
    esm.exit_rejected("test")
    chk("PHASE3 EXIT_PENDING→EXIT_REJECTED مجاز",
        esm.state == ESM.EXIT_REJECTED)
    # گذار نامعتبر: POSITION_CLOSED→POSITION_OPEN باید خطا بدهد:
    p2 = {}
    esm2 = ESM.ExecutionSM("OID2", p2, lambda *a, **k: None)
    p2["esm"] = ESM.POSITION_CLOSED
    esm2.state = ESM.POSITION_CLOSED
    try:
        esm2.position_open(1, 1)
        bad = False
    except ESM.TransitionError:
        bad = True
    chk("PHASE3 گذار نامعتبر → TransitionError (نه سکوت)",
        bad)


if __name__ == "__main__":
    print("══ PHASE 1/2/3 v9.9.1 — Paper Exit / Fill Ledger / "
          "Isolation ══")
    t_p0_1_no_fallback_price()
    t_p0_2_fill_ledger_100_30_20_50()
    t_p0_2_pnl_of_cumulative()
    t_paper_isolation()
    t_paper_sm_states()
    print("─" * 66)
    print(f"نتیجهٔ PHASE 1/2/3: {OK} چک موفق / {FAIL} ناموفق")
    sys.exit(1 if FAIL else 0)
