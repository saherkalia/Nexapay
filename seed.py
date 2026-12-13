"""Demo data: a realistic merchant with ~75 days of traffic, plus a live-traffic simulator."""
import json
import random
import secrets
from datetime import timedelta

from werkzeug.security import generate_password_hash

import analytics
import db as D
import payments
from engine import fraud, gateways, routing

DEMO_EMAIL = "demo@nexapay.dev"
DEMO_PASSWORD = "demo1234"

LINKS = [  # title, description, rupees, weight
    ("Pro Plan - Annual", "12 months of Lumen Pro, all features", 14999, 12),
    ("Starter Kit", "Everything you need to get going", 2499, 28),
    ("Studio Hardware Bundle", "Controller + sensors + 2yr warranty", 54999, 1.5),
    ("Strategy Consultation", "60-minute 1:1 session", 1500, 20),
    ("Monthly Pass", "Flexible monthly access", 799, 25),
    ("Add-on Credits", "Top up 500 render credits", 399, 12),
]
METHOD_KEYS = ["upi", "credit_card", "debit_card", "netbanking", "wallet", "bnpl"]
METHOD_W = [52, 17, 11, 8, 8, 4]
FIRST = ["Aarav", "Vivaan", "Aditya", "Ishaan", "Rohan", "Kabir", "Arjun", "Riya", "Ananya", "Diya", "Saanvi", "Meera",
         "Kavya", "Priya", "Neha", "Rahul", "Karan", "Sneha", "Pooja", "Nikhil", "Tanvi", "Yash", "Isha", "Manav", "Zoya"]
LAST = ["Sharma", "Verma", "Gupta", "Mehta", "Singh", "Kapoor", "Reddy", "Nair", "Iyer", "Joshi", "Malhotra", "Bansal",
        "Khanna", "Chopra", "Bhatia", "Saxena", "Agarwal", "Menon", "Das", "Rao"]
CITIES = ["Delhi", "Mumbai", "Bengaluru", "Hyderabad", "Pune", "Chennai", "Kolkata", "Jaipur", "Ahmedabad", "Chandigarh",
          "Lucknow", "Gurugram", "Noida", "Indore", "Kochi"]
DOW_F = [0.95, 1.0, 1.0, 1.03, 1.1, 1.18, 1.05]
HOUR_W = [1, 1, 1, 1, 1, 2, 3, 5, 7, 9, 10, 11, 12, 11, 10, 9, 9, 10, 11, 13, 13, 11, 7, 3]


def ensure_demo(app):
    if D.query("SELECT 1 FROM merchants WHERE email=?", (DEMO_EMAIL,), one=True):
        return
    seed_demo(days=75)


def seed_demo(days=75, rng_seed=42):
    rng = random.Random(rng_seed)
    now = D.utcnow()
    cur = D.execute(
        "INSERT INTO merchants (name, business_name, email, password_hash, api_key, webhook_url, webhook_secret, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("Aarav Mehta", "Lumen Labs Pvt Ltd", DEMO_EMAIL, generate_password_hash(DEMO_PASSWORD),
         "nx_live_" + secrets.token_hex(16), "", "whsec_" + secrets.token_hex(16), D.fmt(now - timedelta(days=days + 5))))
    mid = cur.lastrowid
    links = []
    for title, desc, rupees, w in LINKS:
        lid = "pl_" + secrets.token_hex(5)
        D.execute("INSERT INTO payment_links (id, merchant_id, title, description, amount, active, created_at) VALUES (?,?,?,?,?,1,?)",
                  (lid, mid, title, desc, rupees * 100, D.fmt(now - timedelta(days=days))))
        links.append({"id": lid, "amount": rupees * 100, "w": w})

    # timestamps: trend x weekday seasonality x noise, with a flash-sale spike and an outage dip
    stamps = []
    today = analytics.local_today()
    for i in range(days + 1):
        ldate = today - timedelta(days=days - i)          # local (IST) calendar day
        n = (34 + 0.55 * i) * DOW_F[ldate.weekday()] * rng.uniform(0.88, 1.12)
        if i == days - 18:
            n *= 2.4   # flash sale
        if i == days - 27:
            n *= 0.35  # payment outage
        midnight = D.utcnow().replace(year=ldate.year, month=ldate.month, day=ldate.day, hour=0, minute=0, second=0)
        for _ in range(int(n)):
            hr = rng.choices(range(24), HOUR_W)[0]
            ts = midnight + timedelta(hours=hr, minutes=rng.randrange(60), seconds=rng.randrange(60))
            ts -= timedelta(minutes=analytics.TZ)  # hr was local (IST) time -> store UTC
            if ts <= now - timedelta(minutes=1):
                stamps.append(ts)
    stamps.sort()

    amounts_probe = [rng.choices(links, [l["w"] for l in links])[0]["amount"] for _ in range(800)]
    mean = sum(amounts_probe) / len(amounts_probe)
    std = (sum((a - mean) ** 2 for a in amounts_probe) / len(amounts_probe)) ** 0.5

    def chooser(method, ts):
        plist = gateways.PROVIDERS[method]
        if (now - ts).days > 20:   # before the AI router learned: roughly even split
            return rng.choice(plist)["id"]
        if rng.random() < 0.06:    # a little exploration, like the live router
            return rng.choice(plist)["id"]
        weights = [gateways.true_rate(method, p["id"]) ** 60 for p in plist]
        return rng.choices([p["id"] for p in plist], weights)[0]

    rows = synth(rng, mid, links, stamps, mean, std, chooser)
    con = D.get_db()
    con.executemany(payments.INSERT_SQL, rows)

    # refunds on ~2% of successful payments
    for r in rows:
        if r["status"] == "success" and rng.random() < 0.02:
            amt = r["amount"] if rng.random() < 0.6 else r["amount"] // 2
            r["refunded"] = amt
            con.execute("INSERT INTO refunds (id, txn_id, merchant_id, amount, reason, created_at) VALUES (?,?,?,?,?,?)",
                        ("rf_" + secrets.token_hex(6), r["id"], mid, amt,
                         rng.choice(["Customer request", "Duplicate payment", "Product returned"]), r["created_at"]))
            con.execute("UPDATE transactions SET refunded=? WHERE id=?", (amt, r["id"]))
    for r in rows[-12:]:
        con.execute("INSERT INTO webhook_events (merchant_id, event, txn_id, status, created_at) VALUES (?,?,?,?,?)",
                    (mid, "payment." + r["status"], r["id"], "skipped", r["created_at"]))
    con.commit()
    return mid


def synth(rng, mid, links, stamps, mean, std, chooser):
    pool = []
    for _ in range(650):
        fn, ln = rng.choice(FIRST), rng.choice(LAST)
        email = f"{fn}.{ln}{rng.randrange(10, 99)}@{rng.choice(['gmail.com', 'outlook.com', 'yahoo.in', 'proton.me', 'icloud.com'])}".lower()
        pool.append((f"{fn} {ln}", email, rng.choice(CITIES), f"{rng.randrange(20, 220)}.{rng.randrange(256)}.{rng.randrange(256)}.{rng.randrange(1, 255)}"))
    rows = []
    for ts in stamps:
        link = rng.choices(links, [l["w"] for l in links])[0]
        amount = link["amount"] * rng.choices([1, 2, 3], [82, 13, 5])[0]
        method = rng.choices(METHOD_KEYS, METHOD_W)[0]
        suspicious = rng.random() < 0.022
        name, email, city, ip = rng.choice(pool)
        local_hour = (ts + timedelta(minutes=analytics.TZ)).hour
        if suspicious:
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            email = rng.choice([f"{rng.choice(FIRST).lower()}{rng.randrange(1000, 9999)}@{d}" for d in
                                ("mailinator.com", "yopmail.com", "gmail.com", "tempmail.com")])
            ip = f"{rng.randrange(20, 220)}.{rng.randrange(256)}.{rng.randrange(256)}.{rng.randrange(1, 255)}"
            if rng.random() < 0.5 and method in ("credit_card", "debit_card"):
                amount = rng.choice([1000, 1500, 4900, 9900])   # card-testing
            else:
                amount *= rng.choice([2, 3, 4])
            ctx = {"email_10m": rng.randrange(2, 9), "ip_10m": rng.randrange(3, 10), "ip_emails_1h": rng.randrange(2, 7),
                   "fails_1h": rng.randrange(1, 7), "prior_success": 0}
        else:
            returning = rng.random() < 0.35
            ctx = {"email_10m": 1 if rng.random() < 0.05 else 0, "ip_10m": 0, "ip_emails_1h": 1,
                   "fails_1h": 1 if rng.random() < 0.04 else 0, "prior_success": rng.randrange(2, 6) if returning else 0}
        ctx.update(amount=amount, method=method, mean=mean, std=std, hour=local_hour,
                   disposable=fraud.is_disposable(email))
        risk = fraud.score(ctx)
        provider = chooser(method, ts) if risk["action"] != "block" else None
        scenario = ""
        out = payments.resolve(rng, method, provider, risk, amount, scenario)
        note = ""
        if provider:
            note = f"{gateways.provider_name(method, provider)} selected by smart routing."
        rows.append({
            "id": "txn_" + secrets.token_hex(8), "merchant_id": mid, "link_id": link["id"], "amount": amount,
            "currency": "INR", "method": method, "provider": out.get("provider", provider), "status": out["status"],
            "fail_reason": out["fail_reason"], "customer_name": name, "customer_email": email, "customer_city": city,
            "ip": ip, "instrument": _mask(rng, method), "risk_score": risk["score"], "risk_level": risk["level"],
            "risk_reasons": json.dumps(risk["reasons"]), "route_note": note, "scenario": scenario, "fee": out["fee"],
            "latency_ms": out["latency_ms"], "refunded": 0, "created_at": D.fmt(ts)})
    return rows


def _mask(rng, method):
    last4 = f"{rng.randrange(10000):04d}"
    if method in ("credit_card", "debit_card"):
        return f"{rng.choice(['VISA', 'MASTERCARD', 'RUPAY'])} •••• {last4}"
    if method == "upi":
        return f"{rng.choice(['ar', 'pr', 'sn', 'ri', 'ka'])}•••@{rng.choice(['okbank', 'ybl', 'paytm', 'axl', 'icici'])}"
    if method == "netbanking":
        return rng.choice(payments.NETBANKS)
    if method == "wallet":
        return f"{rng.choice(payments.WALLETS)} ••{last4}"
    return f"{rng.choice(payments.BNPL_PROVIDERS)} ••{last4}"


def live(mid, n=8, rng=None):
    """Generate n fresh transactions 'just now' routed by the live AI router (for demos)."""
    rng = rng or random.Random()
    links = [{"id": r["id"], "amount": r["amount"], "w": 1} for r in
             D.query("SELECT id, amount FROM payment_links WHERE merchant_id=? AND active=1", (mid,))]
    if not links:
        return 0
    mean, std = analytics.merchant_ticket_stats(mid)
    now = D.utcnow()
    stamps = sorted(now - timedelta(seconds=rng.randrange(0, 90)) for _ in range(n))
    stats = routing.load_stats()

    def chooser(method, _ts):
        return routing.choose(method, stats, rng)["provider"]

    rows = synth(rng, mid, links, stamps, mean or 500000, std or 400000, chooser)
    con = D.get_db()
    con.executemany(payments.INSERT_SQL, rows)
    con.commit()
    return len(rows)
