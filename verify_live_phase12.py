#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۲ — راستی‌آزمایی زندهٔ فرض‌های endpoint (فقط-خواندنی).

کلیدها از work_v94/secrets/nobitex.env (خارج از ZIP؛ مجوز ۶۰۰).
هیچ سفارش/لغو/بسته‌سازی/برداشت — فقط GETهای خواندنی:
  - /users/wallets/list (READ)
  - /market/orders/list (READ) — سفارش‌های موجود کاربر
  - /market/orders/status روی یک id موجود
  - /positions/list (READ) + /positions/{id}/status اگر pid موجود
خروجی: ساختار واقعی payloads (کلیدها، بدون مقادیر حساس) →
/tmp/phase12_live_shapes.json + مقایسه با ENDPOINT_ASSUMPTIONS.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from services import exchange_adaptor as AD

ENV = "/home/z/my-project/work_v94/secrets/nobitex.env"
BASE = "https://apiv2.nobitex.ir"


def load_env():
    d = {}
    for line in open(ENV):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            d[k] = v
    return d


from cryptography.hazmat.primitives.asymmetric.ed25519 import \
    Ed25519PrivateKey


class LiveReader:
    """GETهای فقط-خواندنی با امضای Ed25519 — بدون هیچ عملیات نوشتاری."""

    def __init__(self):
        env = load_env()
        self.public_key = env["NOBITEX_PUBLIC_KEY"]
        seed = base64.urlsafe_b64decode(
            env["NOBITEX_PRIVATE_KEY"] + "==")
        self._k = Ed25519PrivateKey.from_private_bytes(seed)
        self._last_known_position_id = None
        self._last_known_order_id = None

    def _get(self, path):
        ts = str(int(time.time()))
        msg = (ts + "GET" + path + "").encode()
        sig = base64.urlsafe_b64encode(
            self._k.sign(msg)).decode().rstrip("=")
        req = urllib.request.Request(BASE + path, method="GET")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "TraderBot/APEXv7")
        req.add_header("Nobitex-Key", self.public_key)
        req.add_header("Nobitex-Signature", sig)
        req.add_header("Nobitex-Timestamp", ts)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())

    # ── POST امضاشده (عین مستندات) برای endpointهای نوشتاری-نیاز
    def _post(self, path, params):
        body = json.dumps(params, separators=(",", ":"))
        ts = str(int(time.time()))
        sig = base64.urlsafe_b64encode(
            self._k.sign((ts + "POST" + path + body).encode())
        ).decode().rstrip("=")
        req = urllib.request.Request(BASE + path, data=body.encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "TraderBot/APEXv7")
        req.add_header("Nobitex-Key", self.public_key)
        req.add_header("Nobitex-Signature", sig)
        req.add_header("Nobitex-Timestamp", ts)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())

    # ── endpointهای لازم verify_live با همان نام‌ها
    def position_status(self, pid):
        return self._get(f"/positions/{int(pid)}/status")

    def order_status(self, order_id=None, client_order_id=None):
        p = f"/market/orders/status?id={int(order_id)}"
        return self._get(p)

    # ── پیمایش فقط-خواندنی برای یافتن idهای موجود
    def orders_list(self):
        return self._get("/market/orders/list")

    def positions_list(self, src=None, status="active"):
        return self._get("/positions/list")

    def wallets_list(self):
        return self._get("/users/wallets/list")


def shape(x, depth=0):
    """ساختار پاسخ بدون مقادیر حساس — فقط کلیدها/انواع."""
    if depth > 4:
        return "…"
    if isinstance(x, dict):
        return {k: shape(v, depth + 1) for k, v in list(x.items())[:24]}
    if isinstance(x, list):
        return [shape(x[0], depth + 1)] if x else []
    return type(x).__name__


def main():
    lr = LiveReader()
    out = {"ts": int(time.time()), "read_only": True}

    # ── wallets: ساختار کیف (برای _wallet_balance)
    try:
        w = lr.wallets_list()
        out["wallets_list"] = {"status": w.get("status"),
                               "shape": shape(w.get("wallets") or [])}
        print("wallets_list ok | نمونه‌کلیدها:",
              list((w.get("wallets") or [{}])[0])[:8])
    except urllib.error.HTTPError as e:
        out["wallets_list"] = {"http": e.code}
        print("wallets_list HTTP", e.code)

    # ── orders_list: پیدا کردن سفارش موجود برای A1/A2/O1
    # (فاز ۱۲: «all» شامل تاریخچه است؛ details=2 برای id لازم است)
    oid = None
    try:
        ol = lr._get("/market/orders/list?status=all&details=2")
        out["orders_list"] = {"status": ol.get("status"),
                              "shape": shape(ol)}
        orders = (ol.get("orders") or ol.get("data") or [])
        if isinstance(orders, dict):
            orders = list(orders.values())
        if orders and isinstance(orders[0], dict):
            oid = orders[0].get("id") or orders[0].get("orderId")
        print("orders_list ok | count:", len(orders),
              "| first-id:", oid)
    except urllib.error.HTTPError as e:
        out["orders_list"] = {"http": e.code}
        print("orders_list HTTP", e.code)

    # ── order_status روی id موجود (اگر بود) → A1/A2
    # فاز ۱۲: POST عین مستندات (GET هم tolerant کار می‌کند)
    if oid:
        try:
            r = lr._post("/market/orders/status", {"id": int(oid)})
            out["order_status"] = {"status": r.get("status"),
                                   "shape": shape(r)}
            v = AD.parse_order_status(r)
            out["order_status_parsed"] = v
            print("order_status ok | parsed:", v)
        except urllib.error.HTTPError as e:
            out["order_status"] = {"http": e.code}
            print("order_status HTTP", e.code)

    # ── positions_list + position_status → P1/P2
    pid = None
    try:
        pl = lr.positions_list()
        out["positions_list"] = {"status": pl.get("status"),
                                 "shape": shape(pl)}
        poss = (pl.get("positions") or pl.get("data") or [])
        if isinstance(poss, dict):
            poss = list(poss.values())
        if poss and isinstance(poss[0], dict):
            pid = poss[0].get("id") or poss[0].get("positionId")
        print("positions_list ok | count:", len(poss),
              "| first-pid:", pid)
    except urllib.error.HTTPError as e:
        out["positions_list"] = {"http": e.code}
        print("positions_list HTTP", e.code)

    if pid:
        try:
            r = lr.position_status(pid)
            out["position_status"] = {"status": r.get("status"),
                                      "shape": shape(r)}
            v = AD.parse_position_status(r)
            out["position_status_parsed"] = v
            print("position_status ok | parsed:", v)
        except urllib.error.HTTPError as e:
            out["position_status"] = {"http": e.code}
            print("position_status HTTP", e.code)

    # ── verify_live آداپتور روی همان reader
    lr._last_known_order_id = oid
    lr._last_known_position_id = pid
    try:
        res = AD.verify_live(lr)
        out["verify_live"] = res
        print("verify_live:", json.dumps(res, ensure_ascii=False))
    except Exception as e:
        out["verify_live"] = {"error": str(e)[:120]}
        print("verify_live error:", str(e)[:120])

    with open("/tmp/phase12_live_shapes.json", "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("saved → /tmp/phase12_live_shapes.json")


if __name__ == "__main__":
    main()
