"""NexaPay test-suite. Run:  python -m unittest discover -s tests -v"""
import json
import os
import random
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
import db as D  # noqa: E402
import payments  # noqa: E402
import seed  # noqa: E402
from engine import forecast, fraud, gateways, routing  # noqa: E402

CARD_OK = {"number": "4242424242424242", "expiry": "12/34", "cvv": "123", "holder": "Test User"}


def make_app(seeded=False):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    app = appmod.create_app({"DATABASE": path, "TESTING": True, "SEED_DEMO": False, "SECRET_KEY": "test"})
    if seeded:
        with app.app_context():
            seed.seed_demo(days=40)
    return app, path


class Base(unittest.TestCase):
    seeded = False

    def setUp(self):
        self.app, self.path = make_app(self.seeded)
        self.c = self.app.test_client()

    def tearDown(self):
        for ext in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + ext)
            except OSError:
                pass

    def csrf(self, client=None):
        client = client or self.c
        client.get("/")
        with client.session_transaction() as s:
            return s["csrf"]

    def register(self, email="a@b.co", client=None):
        client = client or self.c
        t = self.csrf(client)
        return client.post("/register", data={"csrf_token": t, "name": "Ann Lee", "business": "Acme Co", "email": email,
                                              "password": "supersecret1"}, follow_redirects=False)

    def post_json(self, url, body, client=None, headers=None):
        client = client or self.c
        h = {"X-CSRF-Token": self.csrf(client)}
        h.update(headers or {})
        return client.post(url, json=body, headers=h)

    def make_link(self, amount=1500):
        r = self.post_json("/api/links", {"title": "Widget", "amount": amount})
        self.assertEqual(r.status_code, 200, r.data)
        return r.get_json()["id"]

    def pay(self, lid, method="credit_card", instrument=None, email="buyer@example.com", name="Buyer One"):
        return self.post_json(f"/api/checkout/{lid}", {"method": method, "name": name, "email": email,
                                                      "instrument": instrument or CARD_OK})


class TestValidation(unittest.TestCase):
    def test_luhn(self):
        self.assertTrue(payments.luhn("4242424242424242"))
        self.assertFalse(payments.luhn("4242424242424241"))

    def test_card_validation(self):
        err, masked, _ = payments.validate_instrument("credit_card", CARD_OK)
        self.assertIsNone(err)
        self.assertIn("4242", masked)
        self.assertNotIn("4242424242424242", masked)
        bad = dict(CARD_OK, number="1234567890123456")
        self.assertIsNotNone(payments.validate_instrument("credit_card", bad)[0])
        self.assertIsNotNone(payments.validate_instrument("credit_card", dict(CARD_OK, expiry="01/20"))[0])
        self.assertIsNotNone(payments.validate_instrument("credit_card", dict(CARD_OK, cvv="1"))[0])

    def test_upi_validation(self):
        self.assertIsNone(payments.validate_instrument("upi", {"vpa": "demo@okbank"})[0])
        self.assertIsNotNone(payments.validate_instrument("upi", {"vpa": "nope"})[0])
        self.assertEqual(payments.validate_instrument("upi", {"vpa": "fail.me@ybl"})[2], "upi_fail")

    def test_other_methods(self):
        self.assertIsNone(payments.validate_instrument("netbanking", {"bank": "HDFC Bank"})[0])
        self.assertIsNotNone(payments.validate_instrument("netbanking", {"bank": "Evil Bank"})[0])
        self.assertIsNone(payments.validate_instrument("wallet", {"wallet": "Zen Wallet", "mobile": "9876543210"})[0])
        self.assertIsNotNone(payments.validate_instrument("wallet", {"wallet": "Zen Wallet", "mobile": "98"})[0])
        self.assertIsNotNone(payments.validate_instrument("crypto", {})[0])


class TestFraud(unittest.TestCase):
    base = dict(amount=250000, method="upi", mean=300000, std=250000, hour=14, email_10m=0, ip_10m=0, ip_emails_1h=1,
                fails_1h=0, prior_success=0, disposable=False)

    def test_clean_payment_approved(self):
        r = fraud.score(self.base)
        self.assertLess(r["score"], fraud.APPROVE_BELOW)
        self.assertEqual(r["action"], "approve")

    def test_attack_blocked(self):
        ctx = dict(self.base, method="credit_card", amount=100, hour=3, email_10m=7, ip_10m=8, ip_emails_1h=5, fails_1h=5,
                   disposable=True)
        r = fraud.score(ctx)
        self.assertEqual(r["action"], "block")
        self.assertTrue(r["reasons"])

    def test_trusted_customer_lowers_score(self):
        risky = dict(self.base, amount=6_000_000, fails_1h=0)
        a = fraud.score(risky)["score"]
        b = fraud.score(dict(risky, prior_success=5))["score"]
        self.assertLess(b, a)

    def test_monotonic_in_velocity(self):
        scores = [fraud.score(dict(self.base, email_10m=n))["score"] for n in range(0, 9)]
        self.assertEqual(scores, sorted(scores))


class TestRouting(unittest.TestCase):
    def test_shifts_away_from_degraded_provider(self):
        rng = random.Random(1)
        stats = {("upi", "orion"): (90, 100), ("upi", "vega"): (40, 100), ("upi", "lyra"): (88, 100)}
        picks = [routing.choose("upi", stats, rng)["provider"] for _ in range(400)]
        self.assertLess(picks.count("vega"), 20)
        self.assertGreater(picks.count("orion") + picks.count("lyra"), 380)

    def test_cold_start_uses_priors(self):
        rng = random.Random(2)
        picks = [routing.choose("credit_card", {}, rng)["provider"] for _ in range(300)]
        self.assertGreater(picks.count("atlas"), picks.count("helix"))

    def test_explores_new_provider(self):
        rng = random.Random(3)
        stats = {("upi", "orion"): (97, 100)}
        picks = {routing.choose("upi", stats, rng)["provider"] for _ in range(200)}
        self.assertGreater(len(picks), 1)


class TestForecast(unittest.TestCase):
    def series(self, n=60, anomaly=None):
        from datetime import date, timedelta
        start = date(2026, 1, 1)
        out = []
        for i in range(n):
            d = start + timedelta(days=i)
            v = (1000 + 10 * i) * (1.3 if d.weekday() == 5 else 1.0)
            if anomaly is not None and i == anomaly:
                v *= 3
            out.append((d, v))
        return out

    def test_trend_and_seasonality(self):
        f = forecast.forecast(self.series(), 14)
        self.assertEqual(len(f["forecast"]), 14)
        self.assertGreater(f["weekly_growth_pct"], 0)
        sat = [p for p in f["forecast"] if __import__("datetime").date.fromisoformat(p["date"]).weekday() == 5]
        other = [p for p in f["forecast"] if __import__("datetime").date.fromisoformat(p["date"]).weekday() == 2]
        self.assertGreater(sat[0]["value"], other[0]["value"])

    def test_detects_spike(self):
        f = forecast.forecast(self.series(anomaly=45), 7)
        self.assertTrue(any(a["direction"] == "spike" for a in f["anomalies"]))

    def test_short_history(self):
        self.assertIsNone(forecast.forecast(self.series(10)))


class TestAuthAndSecurity(Base):
    def test_pages_require_login(self):
        for url in ("/dashboard", "/transactions", "/links", "/ai", "/settings"):
            r = self.c.get(url)
            self.assertEqual(r.status_code, 302, url)
        self.assertEqual(self.c.get("/api/stats").status_code, 401)

    def test_register_login_logout(self):
        r = self.register()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.c.get("/dashboard").status_code, 200)
        t = self.csrf()
        self.c.post("/logout", data={"csrf_token": t})
        self.assertEqual(self.c.get("/dashboard").status_code, 302)
        r = self.c.post("/login", data={"csrf_token": self.csrf(), "email": "a@b.co", "password": "supersecret1"})
        self.assertEqual(r.status_code, 302)

    def test_bad_login_and_duplicate(self):
        self.register()
        c2 = self.app.test_client()
        r = c2.post("/login", data={"csrf_token": self.csrf(c2), "email": "a@b.co", "password": "wrong"})
        self.assertIn(b"Invalid email or password", r.data)
        r = self.register(client=self.app.test_client())
        self.assertIn(b"already exists", r.data)

    def test_csrf_enforced(self):
        self.register()
        r = self.c.post("/api/links", json={"title": "x", "amount": 10})
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/api/links", json={"title": "x", "amount": 10}, headers={"X-CSRF-Token": "bogus"})
        self.assertEqual(r.status_code, 400)

    def test_open_redirect_blocked(self):
        self.register()
        t = self.csrf()
        self.c.post("/logout", data={"csrf_token": t})
        r = self.c.post("/login?next=//evil.com", data={"csrf_token": self.csrf(), "email": "a@b.co", "password": "supersecret1"})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("evil.com", r.headers["Location"])

    def test_security_headers(self):
        r = self.c.get("/")
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")

    def test_tenant_isolation(self):
        self.register("one@x.co")
        lid = self.make_link()
        self.pay(lid)
        txn = self.c.get("/api/transactions").get_json()["items"][0]["id"]
        other = self.app.test_client()
        self.register("two@x.co", client=other)
        self.assertEqual(other.get(f"/api/transactions/{txn}").status_code, 404)
        self.assertEqual(other.get("/api/transactions").get_json()["total"], 0)
        r = self.post_json(f"/api/transactions/{txn}/refund", {"amount": 1}, client=other)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.post_json(f"/api/links/{lid}/toggle", {}, client=other).status_code, 404)

    def test_webhook_ssrf_blocked(self):
        self.register()
        for bad in ("http://127.0.0.1:8080/x", "http://localhost/x", "http://169.254.169.254/latest", "ftp://x.com", "javascript:alert(1)"):
            r = self.post_json("/api/settings/webhook", {"url": bad})
            self.assertEqual(r.status_code, 400, bad)


class TestCheckoutFlow(Base):
    def setUp(self):
        super().setUp()
        self.register()
        self.lid = self.make_link(1500)
        self.public = self.app.test_client()

    def test_checkout_page_public(self):
        r = self.public.get(f"/pay/{self.lid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Pay securely", r.data)
        self.assertEqual(self.public.get("/pay/pl_nope").status_code, 404)

    def test_validation_errors(self):
        r = self.pay(self.lid, instrument=dict(CARD_OK, number="1111"))
        self.assertEqual(r.status_code, 400)
        r = self.pay(self.lid, email="not-an-email")
        self.assertEqual(r.status_code, 400)
        r = self.pay(self.lid, method="bitcoin")
        self.assertEqual(r.status_code, 400)

    def test_decline_scenarios(self):
        r = self.pay(self.lid, instrument=dict(CARD_OK, number="4000000000000002"))
        j = r.get_json()
        self.assertEqual(j["status"], "failed")
        self.assertIn("declined", j["message"].lower())
        r = self.pay(self.lid, "upi", {"vpa": "fail.me@okbank"}, email="u2@example.com")
        self.assertEqual(r.get_json()["status"], "failed")

    def test_otp_flow(self):
        r = self.pay(self.lid, instrument=dict(CARD_OK, number="4000000000003220"), email="otp@example.com")
        j = r.get_json()
        self.assertEqual(j["status"], "requires_otp")
        bad = self.post_json("/api/checkout/verify", {"txn_id": j["txn_id"], "otp": "000000"}, client=self.public)
        self.assertEqual(bad.get_json()["status"], "failed")
        # a verified txn can't be re-verified
        again = self.post_json("/api/checkout/verify", {"txn_id": j["txn_id"], "otp": "123456"}, client=self.public)
        self.assertEqual(again.status_code, 404)

    def test_otp_success_path(self):
        ok = 0
        for i in range(8):
            j = self.pay(self.lid, instrument=dict(CARD_OK, number="4000000000003220"), email=f"o{i}@example.com").get_json()
            v = self.post_json("/api/checkout/verify", {"txn_id": j["txn_id"], "otp": "123456"}, client=self.public).get_json()
            self.assertIn(v["status"], ("success", "failed"))
            ok += v["status"] == "success"
        self.assertGreater(ok, 0)

    def test_no_raw_card_data_stored(self):
        self.pay(self.lid)
        with self.app.app_context():
            dump = json.dumps([dict(r) for r in D.query("SELECT * FROM transactions")])
        self.assertNotIn("4242424242424242", dump)
        self.assertNotIn("4242 4242", dump)
        self.assertNotIn("\"123\"", dump)

    def test_fraud_blocks_card_testing_bot(self):
        statuses = []
        for _ in range(14):
            j = self.pay(self.lid, instrument=dict(CARD_OK, number="4000000000000002"), email="bot123@mailinator.com").get_json()
            statuses.append(j["status"])
        self.assertIn("blocked", statuses)

    def test_receipt(self):
        j = self.pay(self.lid).get_json()
        r = self.public.get(j["receipt_url"])
        self.assertEqual(r.status_code, 200)
        self.assertIn(j["txn_id"].encode(), r.data)
        self.assertEqual(self.public.get("/receipt/txn_missing").status_code, 404)

    def test_paused_link_rejected(self):
        self.post_json(f"/api/links/{self.lid}/toggle", {})
        self.assertEqual(self.public.get(f"/pay/{self.lid}").status_code, 404)
        self.assertEqual(self.pay(self.lid).status_code, 404)

    def test_every_method_works(self):
        inst = {"upi": {"vpa": "good@okbank"}, "credit_card": CARD_OK, "debit_card": CARD_OK,
                "netbanking": {"bank": "Axis Bank"}, "wallet": {"wallet": "Nova Wallet", "mobile": "9876543210"},
                "bnpl": {"provider": "LaterPay", "mobile": "9876543210"}}
        for i, (m, d) in enumerate(inst.items()):
            r = self.pay(self.lid, m, d, email=f"m{i}@example.com")
            self.assertEqual(r.status_code, 200, m)
            self.assertIn(r.get_json()["status"], ("success", "failed", "requires_otp"))


class TestRefundsAndApi(Base):
    def setUp(self):
        super().setUp()
        self.register()
        self.lid = self.make_link(2000)
        for i in range(12):   # keep trying until we have a success
            j = self.pay(self.lid, "wallet", {"wallet": "Nova Wallet", "mobile": "9876543210"}, email=f"w{i}@example.com").get_json()
            if j["status"] == "success":
                self.txn = j["txn_id"]
                return
        self.fail("no successful payment generated")

    def test_partial_and_full_refund(self):
        r = self.post_json(f"/api/transactions/{self.txn}/refund", {"amount": 5})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["refunded"], 500)
        r = self.post_json(f"/api/transactions/{self.txn}/refund", {"amount": 1996})
        self.assertEqual(r.status_code, 400)       # only Rs 1,995 remains of Rs 2,000
        r = self.post_json(f"/api/transactions/{self.txn}/refund", {"amount": 1995})
        self.assertEqual(r.get_json()["refunded"], 200000)
        r = self.post_json(f"/api/transactions/{self.txn}/refund", {"amount": 1})
        self.assertEqual(r.status_code, 400)

    def test_refund_validation(self):
        for bad in (0, -5, "abc"):
            self.assertEqual(self.post_json(f"/api/transactions/{self.txn}/refund", {"amount": bad}).status_code, 400)

    def test_filters_and_csv(self):
        j = self.c.get("/api/transactions?status=success&method=wallet").get_json()
        self.assertTrue(all(t["status"] == "success" and t["method"] == "wallet" for t in j["items"]))
        j = self.c.get("/api/transactions?q=%25").get_json()      # literal % must not match everything
        self.assertEqual(j["total"], 0)
        r = self.c.get("/transactions/export.csv")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.decode().startswith("id,created_at_utc"))

    def test_csv_formula_injection(self):
        lid = self.lid
        self.pay(lid, "wallet", {"wallet": "Nova Wallet", "mobile": "9876543210"}, email="evil@example.com", name="=HYPERLINK(1)")
        body = self.c.get("/transactions/export.csv").data.decode()
        self.assertNotIn(",=HYPERLINK", body)
        self.assertIn("'=HYPERLINK", body)

    def test_public_api_v1(self):
        key = D_key(self.app)
        h = {"Authorization": "Bearer " + key}
        c = self.app.test_client()
        self.assertEqual(c.get("/api/v1/transactions").status_code, 401)
        self.assertEqual(c.get("/api/v1/transactions", headers={"Authorization": "Bearer nope"}).status_code, 401)
        r = c.get("/api/v1/transactions?limit=5", headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertLessEqual(len(r.get_json()["data"]), 5)
        r = c.post("/api/v1/payment_links", json={"title": "API link", "amount": 99900}, headers=h)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(c.post("/api/v1/payment_links", json={"title": "x", "amount": "99"}, headers=h).status_code, 400)
        self.assertEqual(c.get(f"/api/v1/transactions/{self.txn}", headers=h).get_json()["id"], self.txn)

    def test_rotate_key(self):
        old = D_key(self.app)
        new = self.post_json("/api/settings/rotate-key", {}).get_json()["api_key"]
        self.assertNotEqual(old, new)
        c = self.app.test_client()
        self.assertEqual(c.get("/api/v1/transactions", headers={"Authorization": "Bearer " + old}).status_code, 401)
        self.assertEqual(c.get("/api/v1/transactions", headers={"Authorization": "Bearer " + new}).status_code, 200)


def D_key(app):
    with app.app_context():
        return D.query("SELECT api_key FROM merchants", one=True)["api_key"]


class TestDemoData(Base):
    seeded = True

    def login(self):
        r = self.c.post("/demo", data={"csrf_token": self.csrf()})
        self.assertEqual(r.status_code, 302)

    def test_dashboard_endpoints(self):
        self.login()
        for url in ("/dashboard", "/transactions", "/links", "/ai", "/settings"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        s = self.c.get("/api/stats?days=30").get_json()
        self.assertGreater(s["overview"]["gross"], 0)
        self.assertEqual(len(s["heat"]), 7)
        self.assertEqual(len(s["heat"][0]), 24)
        self.assertTrue(self.c.get("/api/routing").get_json()["rails"])
        self.assertTrue(self.c.get("/api/insights").get_json()["insights"])
        self.assertTrue(self.c.get("/api/live").get_json()["recent"])
        f = self.c.get("/api/forecast?h=14").get_json()["forecast"]
        self.assertEqual(len(f["forecast"]), 14)

    def test_copilot_intents(self):
        self.login()
        for q in ("revenue this week", "why are payments failing", "forecast next week", "any fraud?", "which rails are healthy",
                  "payment method mix", "top customers", "refunds", "peak hours", "average ticket", "hello"):
            r = self.post_json("/api/copilot", {"message": q})
            self.assertEqual(r.status_code, 200, q)
            self.assertTrue(r.get_json()["text"], q)
        self.assertEqual(self.post_json("/api/copilot", {"message": "  "}).status_code, 400)

    def test_risk_lab(self):
        self.login()
        r = self.post_json("/api/risk-lab", {"method": "credit_card", "amount": 100, "hour": 3, "email_10m": 8, "ip_10m": 8,
                                             "ip_emails_1h": 5, "fails_1h": 6, "disposable": True})
        self.assertEqual(r.get_json()["action"], "block")
        r = self.post_json("/api/risk-lab", {"method": "upi", "amount": 1500, "hour": 14})
        self.assertEqual(r.get_json()["action"], "approve")
        self.assertEqual(self.post_json("/api/risk-lab", {"method": "??", "amount": "junk"}).status_code, 200)

    def test_simulate_traffic(self):
        self.login()
        before = self.c.get("/api/transactions").get_json()["total"]
        self.assertEqual(self.post_json("/api/simulate", {"count": 5}).get_json()["created"], 5)
        self.assertEqual(self.c.get("/api/transactions").get_json()["total"], before + 5)

    def test_ai_routing_beats_even_split(self):
        self.login()
        with self.app.app_context():
            self.assertGreaterEqual(__import__("analytics").routing_uplift(30), 0)

    def test_money_formatting(self):
        self.assertEqual(appmod.inr(123456789), "₹12,34,567.89")
        self.assertEqual(appmod.inr(100, 0), "₹1")
        self.assertEqual(appmod.inr(99999900), "₹9,99,999.00")


if __name__ == "__main__":
    unittest.main()
