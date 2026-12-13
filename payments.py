"""Payment pipeline: validate -> risk -> route -> (step-up) -> authorise -> settle -> webhook."""
import hashlib
import hmac
import ipaddress
import json
import random
import re
import secrets
import socket
import threading
import urllib.request
from datetime import timedelta
from urllib.parse import urlparse

from flask import current_app

import analytics
import db as D
from engine import fraud, gateways, routing

DEMO_OTP = "123456"
NETBANKS = ["HDFC Bank", "ICICI Bank", "State Bank of India", "Axis Bank", "Kotak Mahindra Bank", "Yes Bank",
            "Punjab National Bank", "Bank of Baroda"]
WALLETS = ["Nova Wallet", "Pulse Wallet", "Zen Wallet", "Orbit Cash"]
BNPL_PROVIDERS = ["LaterPay", "FlexiCredit"]

# Sandbox test cards (never store or log real card numbers!)
CARD_SCENARIOS = {"4000000000000002": "decline", "4000000000009995": "insufficient",
                  "4000000000000069": "expired", "4000000000003220": "challenge"}

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[A-Za-z]{2,}$")
VPA_RE = re.compile(r"^[a-zA-Z0-9.\-_]{2,64}@[a-zA-Z]{2,32}$")


# ---------------------------------------------------------------- validation
def luhn(num):
    total, alt = 0, False
    for ch in reversed(num):
        d = int(ch)
        if alt:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
        alt = not alt
    return total % 10 == 0


def card_brand(num):
    if num.startswith("4"):
        return "VISA"
    if re.match(r"^(5[1-5]|2(2[2-9]|[3-6]|7[01]|720))", num):
        return "MASTERCARD"
    if re.match(r"^3[47]", num):
        return "AMEX"
    if re.match(r"^(60|65|81|82|508)", num):
        return "RUPAY"
    return "CARD"


def validate_instrument(method, d):
    """Returns (error, masked_instrument, scenario). Raw card data is validated then discarded."""
    d = d or {}
    if method in ("credit_card", "debit_card"):
        num = re.sub(r"\D", "", str(d.get("number", "")))
        if not (13 <= len(num) <= 19 and luhn(num)):
            return "Invalid card number", "", ""
        m = re.fullmatch(r"(\d{2})\s*/\s*(\d{2})", str(d.get("expiry", "")).strip())
        if not m or not 1 <= int(m.group(1)) <= 12:
            return "Enter expiry as MM/YY", "", ""
        now = D.utcnow()
        if (2000 + int(m.group(2)), int(m.group(1))) < (now.year, now.month):
            return "This card has expired", "", ""
        if len(re.sub(r"\D", "", str(d.get("cvv", "")))) not in (3, 4):
            return "Invalid CVV", "", ""
        if len(str(d.get("holder", "")).strip()) < 2:
            return "Enter the name on the card", "", ""
        return None, f"{card_brand(num)} •••• {num[-4:]}", CARD_SCENARIOS.get(num, "")
    if method == "upi":
        vpa = str(d.get("vpa", "")).strip()
        if not VPA_RE.match(vpa):
            return "Enter a valid UPI ID (e.g. name@bank)", "", ""
        local, handle = vpa.split("@")
        return None, f"{local[:2]}•••@{handle}", ("upi_fail" if local.lower().startswith("fail") else "")
    if method == "netbanking":
        if d.get("bank") not in NETBANKS:
            return "Choose your bank", "", ""
        return None, str(d["bank"]), ""
    if method == "wallet":
        if d.get("wallet") not in WALLETS or not re.fullmatch(r"\d{10}", str(d.get("mobile", ""))):
            return "Choose a wallet and enter a 10-digit mobile number", "", ""
        return None, f"{d['wallet']} ••{str(d['mobile'])[-4:]}", ""
    if method == "bnpl":
        if d.get("provider") not in BNPL_PROVIDERS or not re.fullmatch(r"\d{10}", str(d.get("mobile", ""))):
            return "Choose a provider and enter a 10-digit mobile number", "", ""
        return None, f"{d['provider']} ••{str(d['mobile'])[-4:]}", ""
    return "Unsupported payment method", "", ""


# ---------------------------------------------------------------- pipeline
def build_ctx(mid, amount, method, email, ip, now):
    mean, std = analytics.merchant_ticket_stats(mid)
    t10, t60 = D.fmt(now - timedelta(minutes=10)), D.fmt(now - timedelta(hours=1))
    one = lambda sql, a: D.query(sql, a, one=True)[0] or 0
    return {
        "amount": amount, "method": method, "mean": mean, "std": std,
        "hour": (now + timedelta(minutes=analytics.TZ)).hour,
        "email_10m": one("SELECT COUNT(*) FROM transactions WHERE merchant_id=? AND customer_email=? AND created_at>=?",
                         (mid, email, t10)),
        "ip_10m": one("SELECT COUNT(*) FROM transactions WHERE merchant_id=? AND ip=? AND created_at>=?", (mid, ip, t10)),
        "ip_emails_1h": one("SELECT COUNT(DISTINCT customer_email) FROM transactions WHERE merchant_id=? AND ip=? AND created_at>=?",
                            (mid, ip, t60)),
        "fails_1h": one("SELECT COUNT(*) FROM transactions WHERE merchant_id=? AND customer_email=? AND status='failed' AND created_at>=?",
                        (mid, email, t60)),
        "prior_success": one("SELECT COUNT(*) FROM transactions WHERE merchant_id=? AND customer_email=? AND status='success'",
                             (mid, email)),
        "disposable": fraud.is_disposable(email),
    }


def resolve(rng, method, provider, risk, amount, scenario="", otp_passed=False):
    """Decide the outcome of a payment that has already been routed. Pure function (no DB)."""
    if risk["action"] == "block":
        return {"status": "blocked", "fail_reason": "Blocked by AI risk engine", "latency_ms": 12, "fee": 0}
    needs_otp = risk["action"] == "challenge" or scenario == "challenge"
    if needs_otp and not otp_passed and rng.random() < 0.09:
        # never reached the acquirer, so it must not count against the provider's success stats
        return {"status": "failed", "fail_reason": "Step-up authentication not completed", "latency_ms": 2400, "fee": 0,
                "provider": None}
    ok, reason, latency = gateways.simulate(method, provider, rng, scenario, risk["score"])
    if not ok:
        return {"status": "failed", "fail_reason": reason, "latency_ms": latency, "fee": 0}
    p = gateways.get_provider(method, provider)
    return {"status": "success", "fail_reason": "", "latency_ms": latency, "fee": int(round(amount * p["fee_pct"] / 100.0))}


INSERT_SQL = """INSERT INTO transactions (id, merchant_id, link_id, amount, currency, method, provider, status, fail_reason,
    customer_name, customer_email, customer_city, ip, instrument, risk_score, risk_level, risk_reasons, route_note, scenario,
    fee, latency_ms, refunded, created_at)
    VALUES (:id,:merchant_id,:link_id,:amount,:currency,:method,:provider,:status,:fail_reason,:customer_name,:customer_email,
    :customer_city,:ip,:instrument,:risk_score,:risk_level,:risk_reasons,:route_note,:scenario,:fee,:latency_ms,:refunded,:created_at)"""


def start_payment(mid, link, payload, ip, rng=random):
    method = payload.get("method")
    if method not in gateways.METHODS:
        return {"error": "Unsupported payment method"}, 400
    name = str(payload.get("name", "")).strip()[:80]
    email = str(payload.get("email", "")).strip().lower()[:120]
    if len(name) < 2:
        return {"error": "Please enter your name"}, 400
    if not EMAIL_RE.match(email):
        return {"error": "Please enter a valid email address"}, 400
    err, masked, scenario = validate_instrument(method, payload.get("instrument"))
    if err:
        return {"error": err}, 400

    now = D.utcnow()
    risk = fraud.score(build_ctx(mid, link["amount"], method, email, ip, now))
    txn = {"id": "txn_" + secrets.token_hex(8), "merchant_id": mid, "link_id": link["id"], "amount": link["amount"],
           "currency": "INR", "method": method, "provider": None, "status": "pending", "fail_reason": "",
           "customer_name": name, "customer_email": email, "customer_city": "", "ip": ip, "instrument": masked,
           "risk_score": risk["score"], "risk_level": risk["level"], "risk_reasons": json.dumps(risk["reasons"]),
           "route_note": "", "scenario": scenario, "fee": 0, "latency_ms": 0, "refunded": 0, "created_at": D.fmt(now)}

    if risk["action"] == "block":
        txn.update(resolve(rng, method, None, risk, txn["amount"]))
        _save(txn)
        emit(mid, "payment.blocked", txn)
        return _result(txn), 200

    route = routing.choose(method, routing.load_stats(), rng)
    txn["provider"], txn["route_note"] = route["provider"], route["reason"]

    if risk["action"] == "challenge" or scenario == "challenge":
        _save(txn)
        return {"status": "requires_otp", "txn_id": txn["id"], "amount": txn["amount"],
                "message": "Extra verification required. Enter the 6-digit code sent to your bank/app."}, 200

    txn.update(resolve(rng, method, route["provider"], risk, txn["amount"], scenario))
    _save(txn)
    emit(mid, "payment." + txn["status"], txn)
    return _result(txn), 200


def verify_otp(txn_id, otp, rng=random):
    row = D.query("SELECT * FROM transactions WHERE id=?", (txn_id,), one=True)
    if not row or row["status"] != "pending":
        return {"error": "This payment is no longer awaiting verification"}, 404
    txn = dict(row)
    if str(otp).strip() != DEMO_OTP:
        txn.update(status="failed", fail_reason="Step-up authentication failed (wrong code)", latency_ms=2100, fee=0,
                   provider=None)
    else:
        risk = {"action": "approve", "score": txn["risk_score"]}
        txn.update(resolve(rng, txn["method"], txn["provider"], risk, txn["amount"],
                           "" if txn["scenario"] == "challenge" else txn["scenario"], otp_passed=True))
    D.execute("UPDATE transactions SET status=?, fail_reason=?, latency_ms=?, fee=?, provider=? WHERE id=?",
              (txn["status"], txn["fail_reason"], txn["latency_ms"], txn["fee"], txn["provider"], txn_id))
    emit(txn["merchant_id"], "payment." + txn["status"], txn)
    return _result(txn), 200


def _save(txn):
    D.execute(INSERT_SQL, txn)


def _result(txn):
    return {"status": txn["status"], "txn_id": txn["id"], "amount": txn["amount"], "method": txn["method"],
            "message": txn["fail_reason"] if txn["status"] != "success" else "Payment successful",
            "receipt_url": "/receipt/" + txn["id"]}


def public_txn(txn):
    keys = ("id", "amount", "currency", "method", "status", "fail_reason", "customer_email", "instrument", "created_at")
    return {k: txn.get(k) for k in keys}


# ---------------------------------------------------------------- webhooks
def safe_webhook_url(url):
    p = urlparse(url or "")
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    if current_app.config.get("ALLOW_PRIVATE_WEBHOOKS"):
        return True
    try:
        for info in socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80)):
            addr = ipaddress.ip_address(info[4][0])
            if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
                return False
    except (socket.gaierror, ValueError):
        return False
    return True


def emit(mid, event, txn):
    m = D.query("SELECT webhook_url, webhook_secret FROM merchants WHERE id=?", (mid,), one=True)
    if not m:
        return
    cur = D.execute("INSERT INTO webhook_events (merchant_id, event, txn_id, status, created_at) VALUES (?,?,?,?,?)",
                    (mid, event, txn["id"], "queued", D.fmt(D.utcnow())))
    ev_id = cur.lastrowid
    if m["webhook_url"] and safe_webhook_url(m["webhook_url"]):
        body = json.dumps({"id": "evt_%d" % ev_id, "type": event, "data": public_txn(txn)})
        threading.Thread(target=_deliver, args=(current_app.config["DATABASE"], ev_id, m["webhook_url"],
                                                m["webhook_secret"], body), daemon=True).start()
    else:
        D.execute("UPDATE webhook_events SET status='skipped' WHERE id=?", (ev_id,))


def _deliver(db_path, ev_id, url, secret, body):
    ts = str(int(D.utcnow().timestamp()))
    sig = hmac.new(secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256).hexdigest()
    status, code = "failed", None
    try:
        req = urllib.request.Request(url, data=body.encode(), method="POST", headers={
            "Content-Type": "application/json", "X-NexaPay-Signature": f"t={ts},v1={sig}"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            code = resp.status
            status = "delivered" if 200 <= code < 300 else "failed"
    except Exception as exc:  # network errors are expected for dead endpoints
        code = getattr(exc, "code", None)
    con = D.connect(db_path)
    con.execute("UPDATE webhook_events SET status=?, response_code=? WHERE id=?", (status, code, ev_id))
    con.commit()
    con.close()
