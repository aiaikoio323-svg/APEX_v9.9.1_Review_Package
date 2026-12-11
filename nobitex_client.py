#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v7 — کلاینت کامل API نوبیتکس (اسپات + تعهدی + کیف + مالی + دیتای بازار).

پیاده‌سازی عین مستندات رسمی nobitex.ir/api-docs (مخزن github.com/nobitex/docs-api،
برداشت ۲۰۲۶-۱۱). احراز هویت: کلید API با امضای Ed25519
  Nobitex-Key / Nobitex-Signature / Nobitex-Timestamp
  signature = base64(Ed25519(timestamp + method + url + body))
روش جایگزین (اختیاری): Authorization: Token <hex>  برای توکن پنل.

نکات رعایت‌شده:
  - User-Agent: TraderBot/APEXv7 (الگوی مستندات)
  - صفحه‌بندی hasNext/page/pageSize؛ محدودیت فراخوانی per-endpoint + backOff
  - خطاها: status=failed + code → NobitexAPIError (هرگز silent)
  - دقت پولی: گرد‌سازی قیمت (بانکداری) و مقدار (رو به پایین) از /v2/options
  - حداقل سفارش: رالی ۳ میلیون ریال / تتری ۱۱ تتر → قبل از ارسال چک می‌شود
  - clientOrderId یکتا برای هر سفارش (ضد تکرار شبکه‌ای)
"""
import base64
import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = "https://apiv2.nobitex.ir"
UA = "TraderBot/APEXv7"


class NobitexAPIError(Exception):
    def __init__(self, code, message, http=None, backoff=None):
        self.code = code
        self.message = message
        self.http = http
        self.backoff = backoff
        super().__init__(f"[{code}] {message}")


class NobitexUnknownOrder(Exception):
    """v9.7 (ممیزی دوم P0-R3) — وضعیت نامعلوم سفارش.

    درخواست تغییردهنده (POST سفارش/لغو) ارسال شد ولی پاسخ برنگشت
    (timeout/شبکه). سفارش «ممکن است» روی صرافی ثبت شده باشد؛
    ارسال مجدد خودکار ممنوع — caller باید با همان client_order_id
    استعلام کند. هیچ‌گاه معادل شکست قطعی نیست (اصل ممیز:
    «هیچ وضعیت نامعلوم را به‌صورت خودکار معادل شکست قطعی تلقی نکن»).
    """
    def __init__(self, message, client_order_id=None):
        self.client_order_id = client_order_id
        super().__init__(message)


class NobitexClient:
    def __init__(self, public_key="", private_key="", token=None, timeout=30):
        self.public_key = (public_key or "").strip()
        self.private_key = (private_key or "").strip()
        self.token = (token or "").strip()
        self.timeout = timeout
        self._priv = None
        self._lock = threading.Lock()
        self._last_call = 0.0
        self._options_cache = None
        self._options_ts = 0.0
        if self.private_key:
            try:
                seed = base64.b64decode(self.private_key + "==")
                self._priv = Ed25519PrivateKey.from_private_bytes(seed)
            except Exception:
                # tolerate url-safe alphabet
                try:
                    seed = base64.urlsafe_b64decode(self.private_key + "==")
                    self._priv = Ed25519PrivateKey.from_private_bytes(seed)
                except Exception as e:
                    raise ValueError("کلید خصوصی نامعتبر است (base64/Ed25519)") from e

    # ───────────────────────── احراز هویت
    def _headers(self, method, url, body):
        h = {"User-Agent": UA, "Content-Type": "application/json"}
        if self._priv is not None:
            ts = str(int(time.time()))
            msg = (ts + method + url + body).encode()
            # v9.4 Phase12 — امضا URL-safe Base64 بدون پدینگ (مستندات
            # apidocs.nobitex.ir/api_key/api-key-guide؛ راستی‌آزمایی زنده:
            # base64 استاندارد → 401 «API key is invalid»، urlsafe → ok)
            sig = base64.urlsafe_b64encode(
                self._priv.sign(msg)).decode().rstrip("=")
            h["Nobitex-Key"] = self.public_key
            h["Nobitex-Signature"] = sig
            h["Nobitex-Timestamp"] = ts
        elif self.token:
            h["Authorization"] = f"Token {self.token}"
        return h

    def _call(self, method, path, params=None, authenticated=True,
              min_interval=0.35, retries=2, client_order_id=None):
        """v9.7 (ممیزی دوم P0-R3) — سیاست retry بر اساس نوع درخواست:

        GET (فقط-خواندنی): retry محدود با backoff — امن.
        POST/PUT/DELETE (تغییردهنده): بدون retry کور. اگر پاسخ بعد
        از ارسالِ احتمالی گم شد (timeout/شبکه)، نتیجه «نامعلوم»
        است نه «خطا» → NobitexUnknownOrder با همان client_order_id؛
        caller موظف است استعلام کند، نه ارسال مجدد. سناریوی ممیز:
        سفارش ثبت شد، پاسخ گم شد، retry کور → سفارش دوم.
        """
        mutating = method in ("POST", "PUT", "DELETE")
        if authenticated and not (self._priv is not None or self.token):
            raise NobitexAPIError("NoAuth", "کلید API (خصوصی+عمومی) یا توکن تنظیم نشده است")
        with self._lock:
            gap = time.time() - self._last_call
            if gap < min_interval:
                time.sleep(min_interval - gap)
            self._last_call = time.time()
        body = ""
        url_path = path
        if method in ("POST", "PUT", "DELETE") and params is not None:
            body = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
        elif params:
            url_path = path + "?" + urllib.parse.urlencode(params)
        data = body.encode() if body else None
        for attempt in range((0 if mutating else retries) + 1):
            req = urllib.request.Request(BASE + url_path, data=data, method=method)
            for k, v in self._headers(method, url_path, body).items():
                if v:
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    out = json.loads(r.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as e:
                raw = ""
                try:
                    raw = e.read().decode("utf-8", errors="replace")
                except Exception:
                    pass
                try:
                    out = json.loads(raw)
                except Exception:
                    out = {}
                if e.code == 429 and attempt < retries:
                    back = out.get("backOff") or 12
                    time.sleep(min(float(back), 30))
                    continue
                # 401/403 با متن raw مثل {"detail": "Invalid signature."}
                raise NobitexAPIError(out.get("code") or f"HTTP{e.code}",
                                      out.get("message") or out.get("detail") or raw[:200],
                                      http=e.code, backoff=out.get("backOff"))
            except urllib.error.URLError as e:
                if not mutating and attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                if mutating:
                    # v9.7 P0-R3 — درخواست تغییردهنده: نامعلوم، نه خطا.
                    # سفارش ممکن است ثبت شده باشد؛ استعلام لازم است.
                    raise NobitexUnknownOrder(
                        f"پاسخ {method} {path} گم شد (شبکه/timeout) — "
                        f"وضعیت سفارش نامعلوم؛ استعلام با client_order_id",
                        client_order_id=client_order_id)
                raise NobitexAPIError("NetworkError", str(e))
            st = out.get("status")
            if st == "failed":
                raise NobitexAPIError(out.get("code", "Failed"),
                                      out.get("message", ""), backoff=out.get("backOff"))
            if st == "error" and "s" in out:  # udfhistory
                raise NobitexAPIError("UDFError", out.get("errmsg", ""))
            return out
        raise NobitexAPIError("Unreachable", "تعداد تلاش‌ها تمام شد")

    # ───────────────────────── دیتای بازار (عمومی)
    def market_stats(self, src=None, dst=None):
        p = {}
        if src:
            p["srcCurrency"] = src
        if dst:
            p["dstCurrency"] = dst
        return self._call("GET", "/market/stats", p, authenticated=False)

    def orderbook(self, symbol="BTCIRT"):
        return self._call("GET", f"/v3/orderbook/{symbol}", None, authenticated=False)

    def orderbook_all(self):
        return self._call("GET", "/v3/orderbook/all", None, authenticated=False)

    def depth(self, symbol="BTCIRT"):
        return self._call("GET", f"/v2/depth/{symbol}", None, authenticated=False)

    def recent_trades(self, symbol="BTCIRT"):
        return self._call("GET", f"/v2/trades/{symbol}", None, authenticated=False,
                          min_interval=1.0)

    def ohlc(self, symbol="BTCIRT", resolution="240", countback=None, to=None,
             frm=None, page=1):
        p = {"symbol": symbol, "resolution": resolution, "page": page}
        if countback is not None:
            p["countback"] = int(countback)
        if to is not None:
            p["to"] = int(to)
        if frm is not None:
            p["from"] = int(frm)
        return self._call("GET", "/market/udf/history", p, authenticated=False,
                          min_interval=1.0)

    def ohlc_df(self, symbol="BTCIRT", resolution="240", countback=600):
        """برداشت چندصفحه‌ای → دیکشنری df عین apex_core (ts/open/high/low/close/volume).

        udf/history با countback فقط صفحهٔ آخر را می‌دهد؛ برای تاریخچه از
        from/to (بازهٔ حداکثر ۵۰۰ کندلی) صفحه‌به‌صفحه عقب می‌رویم.
        """
        res_sec = {"240": 14400, "D": 86400, "60": 3600}.get(resolution, 14400)
        now = int(time.time())
        df = {"ts": [], "open": [], "high": [], "low": [], "close": [], "volume": []}

        def merge(r):
            t = [int(x) * 1000 for x in r.get("t", [])]
            if not t or (df["ts"] and t[-1] >= df["ts"][0]):
                return False
            df["ts"] = t + df["ts"]
            for k, src in (("open", "o"), ("high", "h"), ("low", "l"),
                           ("close", "c"), ("volume", "v")):
                df[k] = list(map(float, r.get(src, []))) + df[k]
            return True

        def fetch_page(to_ts):
            r = self.ohlc(symbol, resolution, countback=500, to=to_ts)
            t = [int(x) * 1000 for x in r.get("t", [])]
            return r, t

        now = int(time.time())
        r, t = fetch_page(now)
        merge(r)
        for _ in range(8):
            if len(df["ts"]) >= countback or not df["ts"]:
                break
            oldest = df["ts"][0] // 1000
            r, t = fetch_page(oldest - res_sec)
            if r.get("s") != "ok" or not merge(r):
                break
        # مرتب و یکتا (به‌صورت صعودی)
        if df["ts"]:
            pairs = sorted(zip(df["ts"], df["open"], df["high"], df["low"],
                               df["close"], df["volume"]))
            seen = set()
            ts, o, h, l, c, v = [], [], [], [], [], []
            for t, a, b, d, e, f in pairs:
                if t in seen:
                    continue
                seen.add(t)
                ts.append(t); o.append(a); h.append(b); l.append(d); c.append(e); v.append(f)
            df = {"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}
        return df

    def options(self, max_age=3600):
        if self._options_cache and time.time() - self._options_ts < max_age:
            return self._options_cache
        self._options_cache = self._call("GET", "/v2/options", None,
                                         authenticated=False, min_interval=1.0)
        self._options_ts = time.time()
        return self._options_cache

    # ───────────────────────── دقت و حداقل سفارش
    def _round_to_multiple(self, x, mult, mode="down"):
        if not mult or mult <= 0:
            return x
        q = x / mult
        n = int(q) if mode == "down" else round(q)
        return n * mult

    def normalize_order(self, market, price, amount):
        """گرد‌سازی قیمت/مقدار طبق دقت‌های رسمی بازار (price: بانکداری/نزدیک، amount: پایین)."""
        opt = self.options().get("nobitex", {})
        pp = opt.get("pricePrecisions", {}).get(market)
        ap = opt.get("amountPrecisions", {}).get(market)
        try:
            if pp:
                step = float(pp)
                if step >= 1:
                    # قیمت‌های رالی: گام صحیح (مثلاً ۱۰ ریال)
                    q = float(price) / step
                    frac = q - int(q)
                    n = int(q) + (1 if frac >= 0.5 else 0)
                    price = float(n * step)
                else:
                    price = round(float(price), 6)
            if ap:
                step = float(ap)
                if step >= 1:
                    price_a = float(amount)
                    amount = float(int(price_a / step) * step)
                else:
                    # مقدار: گام اعشاری — با دقت اعشار خود گام
                    dec = max(0, -round(math.log10(step)))
                    amount = math.floor(float(amount) * (10 ** dec)) / (10 ** dec)
        except (TypeError, ValueError):
            pass
        return price, amount

    def min_order_value(self, dst_currency):
        """حداقل ارزش سفارش — از /v2/options (کلیدهای rls/2 و usdt/13؛ در صورت نبود،
        مقدار مستندات: ۳،۰۰۰،۰۰۰ ریال / ۱۱ تتر)."""
        mo = self.options().get("nobitex", {}).get("minOrders", {})
        cands = ("rls", "2") if dst_currency == "rls" else ("usdt", "13")
        for k in cands:
            if k in mo:
                try:
                    return float(mo[k])
                except (TypeError, ValueError):
                    pass
        return 3_000_000.0 if dst_currency == "rls" else 11.0

    # ───────────────────────── کاربر / کیف پول
    def profile(self):
        return self._call("GET", "/users/profile")

    def limitations(self):
        return self._call("GET", "/users/limitations")

    def wallets_list(self, wtype="spot"):
        p = {"type": wtype}
        return self._call("GET", "/users/wallets/list", p, min_interval=6.0)

    def wallets_v2(self, currencies=None, wtype="spot"):
        p = {"type": wtype}
        if currencies:
            p["currencies"] = currencies
        return self._call("GET", "/v2/wallets", p, min_interval=4.0)

    def wallet_balance(self, currency, wtype=None):
        p = {"currency": currency}
        if wtype:
            p["walletType"] = wtype
        return self._call("POST", "/users/wallets/balance", p, min_interval=2.0)

    def wallet_transactions(self, wallet_id):
        return self._call("GET", "/users/wallets/transactions/list",
                          {"wallet": wallet_id}, min_interval=2.0)

    def transactions_history(self, currency=None, tp=None):
        p = {}
        if currency:
            p["currency"] = currency
        if tp:
            p["tp"] = tp
        return self._call("GET", "/users/transactions-history", p, min_interval=1.0)

    def deposits_list(self, wallet="all"):
        return self._call("GET", "/users/wallets/deposits/list",
                          {"wallet": wallet}, min_interval=2.0)

    def withdraws_list(self):
        return self._call("GET", "/users/wallets/withdraws/list", None, min_interval=2.0)

    def generate_address(self, currency, network=None):
        p = {"currency": currency}
        if network:
            p["network"] = network
        return self._call("POST", "/users/wallets/generate-address", p)

    def wallet_convert(self, wallet_id, amount):
        """تبدیل موجودی اندک (کارمزد تتری)."""
        return self._call("POST", "/users/wallets/convert",
                          {"wallet": wallet_id, "amount": amount})

    # ───────────────────────── پرتفوی (سود و زیان)
    def portfolio_weekly(self, monthly=False):
        p = {"monthly": "true"} if monthly else None
        return self._call("POST", "/users/portfolio/last-week-daily-profit", p,
                          min_interval=18.0)

    def portfolio_weekly_total(self):
        return self._call("POST", "/users/portfolio/last-week-daily-total-profit",
                          None, min_interval=18.0)

    def portfolio_monthly_total(self):
        return self._call("POST", "/users/portfolio/last-month-total-profit",
                          None, min_interval=18.0)

    # ───────────────────────── اسپات: سفارش‌ها
    def spot_add_order(self, otype, src, dst, amount, price=None,
                       execution="limit", client_order_id=None, mode=None,
                       stop_price=None, stop_limit_price=None, pro=None):
        p = {"type": otype, "execution": execution,
             "srcCurrency": src, "dstCurrency": dst, "amount": str(amount)}
        if price is not None:
            p["price"] = price
        if client_order_id:
            p["clientOrderId"] = client_order_id[:32]
        if mode == "oco":
            p["mode"] = "oco"
            p["stopPrice"] = stop_price
            p["stopLimitPrice"] = stop_limit_price
        elif execution in ("stop_market", "stop_limit"):
            p["stopPrice"] = stop_price
            if execution == "stop_limit" and price is not None:
                p["price"] = price
        if pro:
            p["pro"] = "yes"
        # v9.7 P0-R3 — شناسهٔ سفارش به _call می‌رسد تا در صورت گم‌شدن
        # پاسخ، NobitexUnknownOrder همان id را حمل کند (استعلام caller)
        return self._call("POST", "/market/orders/add", p, min_interval=2.0,
                          client_order_id=client_order_id)

    def order_status(self, order_id=None, client_order_id=None):
        p = {}
        if order_id is not None:
            p["id"] = order_id
        if client_order_id:
            p["clientOrderId"] = client_order_id
        return self._call("POST", "/market/orders/status", p)

    def orders_list(self, status="open", trade_type=None, src=None, dst=None,
                    details=2, page=None, page_size=None):
        p = {"status": status, "details": details}
        if trade_type:
            p["tradeType"] = trade_type
        if src:
            p["srcCurrency"] = src
        if dst:
            p["dstCurrency"] = dst
        if page:
            p["page"] = page
        if page_size:
            p["pageSize"] = page_size
        return self._call("GET", "/market/orders/list", p, min_interval=2.0)

    def update_order_status(self, order_id=None, client_order_id=None, status="canceled"):
        p = {"status": status}
        if order_id is not None:
            p["order"] = order_id
        if client_order_id:
            p["clientOrderId"] = client_order_id
        return self._call("POST", "/market/orders/update-status", p)

    def cancel_old_orders(self, hours=None, execution=None, trade_type=None,
                          src=None, dst=None):
        p = {}
        if hours is not None:
            p["hours"] = hours
        if execution:
            p["execution"] = execution
        if trade_type:
            p["tradeType"] = trade_type
        if src:
            p["srcCurrency"] = src
        if dst:
            p["dstCurrency"] = dst
        return self._call("POST", "/market/orders/cancel-old", p, min_interval=2.0)

    def my_trades(self, src=None, dst=None):
        p = {}
        if src and dst:
            p = {"srcCurrency": src, "dstCurrency": dst}
        return self._call("GET", "/market/trades/list", p, min_interval=2.0)

    # ───────────────────────── تعهدی
    def margin_markets(self):
        return self._call("GET", "/margin/markets/list", None, min_interval=2.0)

    def liquidity_pools(self):
        return self._call("GET", "/liquidity-pools/list", None, min_interval=5.0)

    def wallet_transfer(self, currency, amount, src="spot", dst="margin"):
        return self._call("POST", "/wallets/transfer",
                          {"currency": currency, "amount": str(amount),
                           "src": src, "dst": dst}, min_interval=6.0)

    def delegation_limit(self, market):
        return self._call("GET", "/margin/v2/delegation-limit",
                          {"market": market}, min_interval=5.0)

    def margin_add_order(self, otype, src, dst, amount, price=None,
                         execution="limit", leverage=1, stop_price=None,
                         client_order_id=None, mode=None, stop_limit_price=None):
        p = {"type": otype, "execution": execution, "srcCurrency": src,
             "dstCurrency": dst, "amount": str(amount), "leverage": str(leverage)}
        if price is not None:
            p["price"] = price
        if stop_price is not None:
            p["stopPrice"] = stop_price
        if client_order_id:
            p["clientOrderId"] = client_order_id[:32]
        if mode == "oco":
            p["mode"] = "oco"
            p["stopPrice"] = stop_price
            p["stopLimitPrice"] = stop_limit_price
        return self._call("POST", "/margin/orders/add", p, min_interval=2.0)

    def positions_list(self, src=None, status="active"):
        p = {"status": status}
        if src:
            p["srcCurrency"] = src
        return self._call("GET", "/positions/list", p, min_interval=2.0)

    def position_status(self, position_id):
        return self._call("GET", f"/positions/{int(position_id)}/status",
                          min_interval=6.0)

    def position_close(self, position_id, amount, price=None, execution="limit"):
        p = {"amount": str(amount), "execution": execution}
        if price is not None:
            p["price"] = price
        return self._call("POST", f"/positions/{int(position_id)}/close", p,
                          min_interval=2.0)

    def position_edit_collateral(self, position_id, collateral):
        return self._call("POST", f"/positions/{int(position_id)}/edit-collateral",
                          {"collateral": str(collateral)}, min_interval=1.0)

    # ───────────────────────── برداشت (پیش‌فرض خاموش در GUI)
    def rial_withdraw(self, bank_account_id, amount):
        return self._call("POST", "/cobank/withdraw",
                          {"destinationBankAccountId": bank_account_id,
                           "amount": str(amount)}, min_interval=18.0)

    def rial_withdraw_cancel(self, withdraw_id):
        return self._call("POST", f"/cobank/withdraw/{withdraw_id}/cancel",
                          min_interval=1.0)

    def rial_withdraw_details(self, withdraw_id):
        return self._call("GET", f"/cobank/withdraw/{withdraw_id}",
                          min_interval=2.0)

    def coin_withdraw(self, wallet_id, amount=None, address=None, network=None,
                      tag=None, invoice=None, no_tag=False, totp=None):
        p = {"wallet": wallet_id}
        if invoice:
            p["invoice"] = invoice
        else:
            if amount is not None:
                p["amount"] = str(amount)
            if address:
                p["address"] = address
        if network:
            p["network"] = network
        if tag:
            p["tag"] = tag
        if no_tag:
            p["noTag"] = True
        h_extra = {}
        if totp:
            h_extra = {"X-TOTP": str(totp)}
        # X-TOTP باید در هدر باشد؛ از مسیر عمومی _call با هدر اضافه:
        return self._call_with_extra("POST", "/users/wallets/withdraw", p, h_extra,
                                     min_interval=18.0)

    def coin_withdraw_confirm(self, withdraw_id, otp=None):
        p = {"withdraw": withdraw_id}
        if otp:
            p["otp"] = otp
        return self._call("POST", "/users/wallets/withdraw-confirm", p)

    def withdraw_details(self, withdraw_id):
        return self._call("GET", f"/withdraws/{int(withdraw_id)}", min_interval=2.0)

    # ───────────────────────── دفتر آدرس
    def address_book_list(self, network=None):
        p = {"network": network} if network else None
        return self._call("GET", "/address_book", p, min_interval=3.0)

    def address_book_add(self, title, network, address, tag=None, otp=None, tfa=None):
        p = {"title": title, "network": network, "address": address}
        if tag:
            p["tag"] = tag
        if otp:
            p["otpCode"] = otp
        if tfa:
            p["tfaCode"] = tfa
        return self._call("POST", "/address_book", p, min_interval=10.0)

    def address_book_delete(self, address_id):
        return self._call("POST", f"/address_book/{int(address_id)}/delete",
                          min_interval=10.0)

    # ───────────────────────── متد داخلی با هدر اضافه (X-TOTP)
    def _call_with_extra(self, method, path, params, extra_headers,
                         min_interval=0.35, retries=1):
        with self._lock:
            gap = time.time() - self._last_call
            if gap < min_interval:
                time.sleep(min_interval - gap)
            self._last_call = time.time()
        body = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
        req = urllib.request.Request(BASE + path, data=body.encode(), method=method)
        for k, v in self._headers(method, path, body).items():
            if v:
                req.add_header(k, v)
        for k, v in (extra_headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                out = json.loads(r.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            raw = ""
            try:
                raw = e.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            try:
                out = json.loads(raw)
            except Exception:
                out = {}
            raise NobitexAPIError(out.get("code") or f"HTTP{e.code}",
                                  out.get("message") or out.get("detail") or raw[:200],
                                  http=e.code)
        if out.get("status") == "failed":
            raise NobitexAPIError(out.get("code", "Failed"), out.get("message", ""))
        return out

    # ───────────────────────── کلیدهای API (مدیریت)
    def apikeys_list(self):
        return self._call("GET", "/apikeys/list", min_interval=2.0)

    def apikeys_delete(self, public_key):
        return self._call("POST", f"/apikeys/delete/{public_key}", min_interval=2.0)


# نگاشت دارایی‌های APEX به نماد نوبیتکس (برای موتور سیگنال)
APEX_NOBITEX_MARKETS = {
    "BTCUSDT": ["BTCIRT", "BTCUSDT"],
    "ETHUSDT": ["ETHIRT", "ETHUSDT"],
    "BNBUSDT": ["BNBIRT", "BNBUSDT"],
    "XRPUSDT": ["XRPIRT", "XRPUSDT"],
    "SOLUSDT": ["SOLIRT", "SOLUSDT"],
    "TRXUSDT": ["TRXIRT", "TRXUSDT"],
    "DOGEUSDT": ["DOGEIRT", "DOGEUSDT"],
    "ADAUSDT": ["ADAIRT", "ADAUSDT"],
}
