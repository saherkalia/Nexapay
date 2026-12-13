"""NexaPay - one platform for every payment method. Flask application."""
import csv
import io
import json
import os
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from functools import wraps

from flask import (Flask, Response, current_app, g, jsonify, redirect, render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import analytics
import db as D
import payments
import seed as seeder
from engine import copilot, fraud, gateways

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


# ----------------------------------------------------------------- formatting
def inr(paise, decimals=2):
    paise = int(paise or 0)
    neg, paise = paise < 0, abs(paise)
    rupees, ps = divmod(paise, 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail, parts = s[:-3], s[-3:], []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    out = "₹" + s + (f".{ps:02d}" if decimals else "")
    return "-" + out if neg else out


def ist(ts):
    from datetime import datetime
    try:
        dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") + timedelta(minutes=analytics.TZ)
        return dt.strftime("%d %b %Y, %I:%M %p")
    except (TypeError, ValueError):
        return ts or ""


def rate_limit(key, limit, window):
    """Tiny in-memory sliding-window limiter, scoped to the app instance (swap for Redis when scaling out)."""
    now = time.time()
    hits = current_app.extensions.setdefault("nx_hits", defaultdict(deque))
    q = hits[key]
    while q and q[0] < now - window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def safe_next(url):
    return url if url and url.startswith("/") and not url.startswith("//") else url_for("dashboard")


def create_app(config=None):
    app = Flask(__name__, instance_path=os.path.join(BASE_DIR, "instance"))
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        DATABASE=os.path.join(app.instance_path, "nexapay.db"),
        SECRET_KEY=_secret_key(app.instance_path),
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("NEXAPAY_HTTPS") == "1",
        MAX_CONTENT_LENGTH=64 * 1024,
        ALLOW_PRIVATE_WEBHOOKS=os.environ.get("NEXAPAY_ALLOW_PRIVATE_WEBHOOKS") == "1",
        SEED_DEMO=os.environ.get("NEXAPAY_SEED", "1") == "1",
        TESTING=False,
    )
    if config:
        app.config.update(config)
    app.teardown_appcontext(D.close_db)
    app.jinja_env.filters.update(inr=inr, ist=ist, inr0=lambda p: inr(p, 0))

    with app.app_context():
        D.init_db()
        if app.config["SEED_DEMO"]:
            seeder.ensure_demo(app)

    # ------------------------------------------------------------- security
    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    @app.context_processor
    def inject():
        return {"csrf_token": csrf_token, "METHODS": gateways.METHODS, "demo_email": seeder.DEMO_EMAIL,
                "demo_password": seeder.DEMO_PASSWORD}

    @app.before_request
    def csrf_protect():
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and not request.path.startswith("/api/v1/"):
            sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
            if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
                if request.path.startswith("/api/"):
                    return jsonify(error="Invalid or missing CSRF token"), 400
                return render_template("error.html", code=400, msg="Your session expired. Go back and try again."), 400

    @app.after_request
    def headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; frame-ancestors 'self'")
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def login_required(f):
        @wraps(f)
        def wrapper(*a, **kw):
            mid = session.get("mid")
            m = D.query("SELECT * FROM merchants WHERE id=?", (mid,), one=True) if mid else None
            if not m:
                session.pop("mid", None)
                if request.path.startswith("/api/"):
                    return jsonify(error="Authentication required"), 401
                return redirect(url_for("login", next=request.path))
            g.merchant = m
            return f(*a, **kw)
        return wrapper

    def client_ip():
        return request.remote_addr or "0.0.0.0"

    # ------------------------------------------------------------- public pages
    @app.get("/")
    def landing():
        return render_template("landing.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        err = None
        if request.method == "POST":
            if not rate_limit(("login", client_ip()), 10, 60):
                err = "Too many attempts. Wait a minute."
            else:
                email = request.form.get("email", "").strip().lower()
                m = D.query("SELECT * FROM merchants WHERE email=?", (email,), one=True)
                if m and check_password_hash(m["password_hash"], request.form.get("password", "")):
                    session.clear()
                    session["mid"] = m["id"]
                    return redirect(safe_next(request.args.get("next")))
                err = "Invalid email or password"
        return render_template("auth.html", mode="login", error=err)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        err = None
        if request.method == "POST":
            f = request.form
            name, biz, email, pw = (f.get("name", "").strip(), f.get("business", "").strip(),
                                    f.get("email", "").strip().lower(), f.get("password", ""))
            if not rate_limit(("register", client_ip()), 5, 300):
                err = "Too many sign-ups from this address. Try later."
            elif len(name) < 2 or len(biz) < 2:
                err = "Enter your name and business name"
            elif not payments.EMAIL_RE.match(email):
                err = "Enter a valid email"
            elif len(pw) < 8:
                err = "Password must be at least 8 characters"
            elif D.query("SELECT 1 FROM merchants WHERE email=?", (email,), one=True):
                err = "An account with this email already exists"
            else:
                cur = D.execute(
                    "INSERT INTO merchants (name, business_name, email, password_hash, api_key, webhook_secret, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (name[:80], biz[:100], email, generate_password_hash(pw), "nx_live_" + secrets.token_hex(16),
                     "whsec_" + secrets.token_hex(16), D.fmt(D.utcnow())))
                session.clear()
                session["mid"] = cur.lastrowid
                return redirect(url_for("dashboard"))
        return render_template("auth.html", mode="register", error=err)

    @app.post("/demo")
    def demo_login():
        m = D.query("SELECT id FROM merchants WHERE email=?", (seeder.DEMO_EMAIL,), one=True)
        if not m:
            return redirect(url_for("login"))
        session.clear()
        session["mid"] = m["id"]
        return redirect(url_for("dashboard"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("landing"))

    # ------------------------------------------------------------- merchant pages
    @app.get("/dashboard")
    @login_required
    def dashboard():
        return render_template("dashboard.html", page="dashboard")

    @app.get("/transactions")
    @login_required
    def transactions_page():
        return render_template("transactions.html", page="transactions")

    @app.get("/links")
    @login_required
    def links_page():
        rows = D.query("""SELECT l.*, (SELECT COUNT(*) FROM transactions t WHERE t.link_id=l.id AND t.status='success') sales,
                          (SELECT COALESCE(SUM(amount),0) FROM transactions t WHERE t.link_id=l.id AND t.status='success') revenue
                          FROM payment_links l WHERE merchant_id=? ORDER BY created_at DESC""", (g.merchant["id"],))
        return render_template("links.html", page="links", links=rows)

    @app.get("/ai")
    @login_required
    def ai_page():
        return render_template("ai.html", page="ai", suggestions=copilot.SUGGESTIONS,
                               llm=bool(os.environ.get("ANTHROPIC_API_KEY")))

    @app.get("/settings")
    @login_required
    def settings_page():
        events = D.query("SELECT * FROM webhook_events WHERE merchant_id=? ORDER BY id DESC LIMIT 12", (g.merchant["id"],))
        return render_template("settings.html", page="settings", events=events, base_url=request.url_root.rstrip("/"))

    # ------------------------------------------------------------- checkout (public)
    @app.get("/pay/<link_id>")
    def checkout(link_id):
        link = D.query("""SELECT l.*, m.business_name FROM payment_links l JOIN merchants m ON m.id=l.merchant_id
                          WHERE l.id=?""", (link_id,), one=True)
        if not link or not link["active"]:
            return render_template("error.html", code=404, msg="This payment link is unavailable."), 404
        return render_template("checkout.html", link=link, netbanks=payments.NETBANKS, wallets=payments.WALLETS,
                               bnpl=payments.BNPL_PROVIDERS)

    @app.post("/api/checkout/<link_id>")
    def api_checkout(link_id):
        if not rate_limit(("checkout", client_ip()), 25, 60):
            return jsonify(error="Too many attempts. Please wait a moment."), 429
        link = D.query("SELECT * FROM payment_links WHERE id=? AND active=1", (link_id,), one=True)
        if not link:
            return jsonify(error="Payment link not found"), 404
        body, code = payments.start_payment(link["merchant_id"], dict(link), request.get_json(silent=True) or {}, client_ip())
        return jsonify(body), code

    @app.post("/api/checkout/verify")
    def api_verify():
        if not rate_limit(("otp", client_ip()), 15, 60):
            return jsonify(error="Too many attempts. Please wait a moment."), 429
        data = request.get_json(silent=True) or {}
        body, code = payments.verify_otp(str(data.get("txn_id", "")), data.get("otp", ""))
        return jsonify(body), code

    @app.get("/receipt/<txn_id>")
    def receipt(txn_id):
        t = D.query("""SELECT t.*, m.business_name FROM transactions t JOIN merchants m ON m.id=t.merchant_id
                       WHERE t.id=?""", (txn_id,), one=True)
        if not t:
            return render_template("error.html", code=404, msg="Receipt not found."), 404
        return render_template("receipt.html", t=t)

    # ------------------------------------------------------------- dashboard API
    @app.get("/api/stats")
    @login_required
    def api_stats():
        mid = g.merchant["id"]
        days = min(max(int(request.args.get("days", 30) or 30), 7), 90)
        o = analytics.overview(mid, days)
        o["uplift"] = analytics.routing_uplift(days)
        return jsonify(overview=o, series=analytics.daily_series(mid, days), methods=analytics.method_mix(mid, days),
                       failures=analytics.failure_reasons(mid, days), heat=analytics.heatmap(mid, days))

    @app.get("/api/live")
    @login_required
    def api_live():
        mid = g.merchant["id"]
        today = analytics.daily_series(mid, 1)[0]
        return jsonify(recent=analytics.recent(mid, 14), today=today)

    @app.get("/api/forecast")
    @login_required
    def api_forecast():
        h = min(max(int(request.args.get("h", 14) or 14), 7), 30)
        return jsonify(forecast=analytics.forecast_for(g.merchant["id"], h))

    @app.get("/api/routing")
    @login_required
    def api_routing():
        return jsonify(rails=analytics.provider_health(7), uplift=analytics.routing_uplift(30))

    @app.get("/api/insights")
    @login_required
    def api_insights():
        return jsonify(insights=analytics.insights(g.merchant["id"]))

    @app.post("/api/copilot")
    @login_required
    def api_copilot():
        if not rate_limit(("copilot", g.merchant["id"]), 30, 60):
            return jsonify(error="Slow down a little"), 429
        msg = str((request.get_json(silent=True) or {}).get("message", "")).strip()[:500]
        if not msg:
            return jsonify(error="Ask me something"), 400
        return jsonify(copilot.answer(msg, g.merchant["id"]))

    @app.post("/api/risk-lab")
    @login_required
    def api_risk_lab():
        d = request.get_json(silent=True) or {}
        mid = g.merchant["id"]
        mean, std = analytics.merchant_ticket_stats(mid)

        def num(k, lo, hi, default=0):
            try:
                return max(lo, min(hi, float(d.get(k, default))))
            except (TypeError, ValueError):
                return default
        method = d.get("method") if d.get("method") in gateways.METHODS else "upi"
        ctx = {"amount": int(num("amount", 1, 10_000_000) * 100), "method": method, "mean": mean, "std": std,
               "hour": int(num("hour", 0, 23, 12)), "email_10m": int(num("email_10m", 0, 50)),
               "ip_10m": int(num("ip_10m", 0, 50)), "ip_emails_1h": int(num("ip_emails_1h", 0, 50), ),
               "fails_1h": int(num("fails_1h", 0, 50)), "prior_success": int(num("prior_success", 0, 50)),
               "disposable": bool(d.get("disposable"))}
        return jsonify(fraud.score(ctx))

    @app.post("/api/simulate")
    @login_required
    def api_simulate():
        n = min(max(int((request.get_json(silent=True) or {}).get("count", 6) or 6), 1), 40)
        return jsonify(created=seeder.live(g.merchant["id"], n))

    # ------------------------------------------------------------- transactions API
    def _filters():
        where, args = ["merchant_id=?"], [g.merchant["id"]]
        status = request.args.get("status", "")
        if status == "refunded":
            where.append("refunded>0")
        elif status in ("success", "failed", "blocked", "pending"):
            where.append("status=?")
            args.append(status)
        method = request.args.get("method", "")
        if method in gateways.METHODS:
            where.append("method=?")
            args.append(method)
        q = request.args.get("q", "").strip()[:60]
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(id LIKE ? ESCAPE '\\' OR customer_email LIKE ? ESCAPE '\\' OR customer_name LIKE ? ESCAPE '\\' "
                         "OR instrument LIKE ? ESCAPE '\\')")
            args += [like] * 4
        days = request.args.get("days", "")
        if days.isdigit():
            where.append("created_at>=?")
            args.append(D.fmt(D.utcnow() - timedelta(days=int(days))))
        return " AND ".join(where), args

    def _txn_dict(r):
        d = dict(r)
        d["risk_reasons"] = json.loads(d.get("risk_reasons") or "[]")
        d["provider_name"] = gateways.provider_name(d["method"], d["provider"]) if d.get("provider") else ""
        d["method_label"] = gateways.METHODS.get(d["method"], d["method"])
        return d

    @app.get("/api/transactions")
    @login_required
    def api_transactions():
        where, args = _filters()
        page = max(1, int(request.args.get("page", 1) or 1))
        per = 20
        total = D.query(f"SELECT COUNT(*) FROM transactions WHERE {where}", args, one=True)[0]
        rows = D.query(f"SELECT * FROM transactions WHERE {where} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                       args + [per, (page - 1) * per])
        return jsonify(items=[_txn_dict(r) for r in rows], total=total, page=page, pages=max(1, -(-total // per)))

    @app.get("/api/transactions/<txn_id>")
    @login_required
    def api_transaction(txn_id):
        r = D.query("SELECT * FROM transactions WHERE id=? AND merchant_id=?", (txn_id, g.merchant["id"]), one=True)
        if not r:
            return jsonify(error="Not found"), 404
        d = _txn_dict(r)
        d["refund_list"] = [dict(x) for x in D.query("SELECT * FROM refunds WHERE txn_id=? ORDER BY created_at", (txn_id,))]
        return jsonify(d)

    @app.post("/api/transactions/<txn_id>/refund")
    @login_required
    def api_refund(txn_id):
        r = D.query("SELECT * FROM transactions WHERE id=? AND merchant_id=?", (txn_id, g.merchant["id"]), one=True)
        if not r:
            return jsonify(error="Not found"), 404
        if r["status"] != "success":
            return jsonify(error="Only successful payments can be refunded"), 400
        d = request.get_json(silent=True) or {}
        remaining = r["amount"] - r["refunded"]
        try:
            amount = int(round(float(d.get("amount", remaining / 100.0)) * 100))
        except (TypeError, ValueError):
            return jsonify(error="Invalid amount"), 400
        if amount <= 0 or amount > remaining:
            return jsonify(error=f"Refund must be between 1 paisa and {inr(remaining)}"), 400
        D.execute("INSERT INTO refunds (id, txn_id, merchant_id, amount, reason, created_at) VALUES (?,?,?,?,?,?)",
                  ("rf_" + secrets.token_hex(6), txn_id, g.merchant["id"], amount, str(d.get("reason", ""))[:120],
                   D.fmt(D.utcnow())))
        D.execute("UPDATE transactions SET refunded=refunded+? WHERE id=?", (amount, txn_id))
        payments.emit(g.merchant["id"], "refund.created", dict(r, refunded=r["refunded"] + amount))
        return jsonify(ok=True, refunded=r["refunded"] + amount)

    @app.get("/transactions/export.csv")
    @login_required
    def export_csv():
        where, args = _filters()
        rows = D.query(f"SELECT * FROM transactions WHERE {where} ORDER BY created_at DESC LIMIT 5000", args)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "created_at_utc", "amount_inr", "method", "provider", "status", "failure_reason", "customer",
                    "email", "instrument", "risk_score", "fee_inr", "refunded_inr"])

        def safe(v):  # neutralise spreadsheet formula injection
            v = str(v)
            return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
        for r in rows:
            w.writerow([r["id"], r["created_at"], f"{r['amount'] / 100:.2f}", r["method"],
                        gateways.provider_name(r["method"], r["provider"]) if r["provider"] else "", r["status"],
                        safe(r["fail_reason"]), safe(r["customer_name"]), safe(r["customer_email"]), safe(r["instrument"]),
                        r["risk_score"], f"{r['fee'] / 100:.2f}", f"{r['refunded'] / 100:.2f}"])
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=nexapay-transactions.csv"})

    # ------------------------------------------------------------- links & settings API
    @app.post("/api/links")
    @login_required
    def api_create_link():
        d = request.get_json(silent=True) or {}
        title = str(d.get("title", "")).strip()[:80]
        try:
            amount = int(round(float(d.get("amount", 0)) * 100))
        except (TypeError, ValueError):
            amount = 0
        if len(title) < 2 or not 100 <= amount <= 100_000_000:
            return jsonify(error="Enter a title and an amount between ₹1 and ₹10,00,000"), 400
        lid = "pl_" + secrets.token_hex(5)
        D.execute("INSERT INTO payment_links (id, merchant_id, title, description, amount, active, created_at) VALUES (?,?,?,?,?,1,?)",
                  (lid, g.merchant["id"], title, str(d.get("description", ""))[:200], amount, D.fmt(D.utcnow())))
        return jsonify(id=lid, url=request.url_root + "pay/" + lid)

    @app.post("/api/links/<lid>/toggle")
    @login_required
    def api_toggle_link(lid):
        r = D.query("SELECT active FROM payment_links WHERE id=? AND merchant_id=?", (lid, g.merchant["id"]), one=True)
        if not r:
            return jsonify(error="Not found"), 404
        D.execute("UPDATE payment_links SET active=? WHERE id=?", (0 if r["active"] else 1, lid))
        return jsonify(active=not r["active"])

    @app.post("/api/settings/webhook")
    @login_required
    def api_webhook():
        url = str((request.get_json(silent=True) or {}).get("url", "")).strip()[:300]
        if url and not payments.safe_webhook_url(url):
            return jsonify(error="URL must be a public http(s) endpoint (private addresses are blocked)"), 400
        D.execute("UPDATE merchants SET webhook_url=? WHERE id=?", (url, g.merchant["id"]))
        return jsonify(ok=True)

    @app.post("/api/settings/rotate-key")
    @login_required
    def api_rotate():
        key = "nx_live_" + secrets.token_hex(16)
        D.execute("UPDATE merchants SET api_key=? WHERE id=?", (key, g.merchant["id"]))
        return jsonify(api_key=key)

    # ------------------------------------------------------------- public REST API v1
    def api_auth(f):
        @wraps(f)
        def wrapper(*a, **kw):
            auth = request.headers.get("Authorization", "")
            key = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            m = D.query("SELECT * FROM merchants WHERE api_key=?", (key,), one=True) if key else None
            if not m:
                return jsonify(error={"code": "unauthorized", "message": "Invalid API key"}), 401
            if not rate_limit(("api", m["id"]), 120, 60):
                return jsonify(error={"code": "rate_limited", "message": "Too many requests"}), 429
            g.merchant = m
            return f(*a, **kw)
        return wrapper

    @app.post("/api/v1/payment_links")
    @api_auth
    def v1_create_link():
        d = request.get_json(silent=True) or {}
        title, amount = str(d.get("title", "")).strip()[:80], d.get("amount")
        if len(title) < 2 or not isinstance(amount, int) or not 100 <= amount <= 100_000_000:
            return jsonify(error={"code": "invalid_request", "message": "title and integer amount (paise, 100-100000000) required"}), 400
        lid = "pl_" + secrets.token_hex(5)
        D.execute("INSERT INTO payment_links (id, merchant_id, title, description, amount, active, created_at) VALUES (?,?,?,?,?,1,?)",
                  (lid, g.merchant["id"], title, str(d.get("description", ""))[:200], amount, D.fmt(D.utcnow())))
        return jsonify(id=lid, amount=amount, currency="INR", url=request.url_root + "pay/" + lid), 201

    @app.get("/api/v1/transactions")
    @api_auth
    def v1_list():
        limit = min(max(int(request.args.get("limit", 20) or 20), 1), 100)
        status = request.args.get("status")
        sql, args = "SELECT * FROM transactions WHERE merchant_id=?", [g.merchant["id"]]
        if status in ("success", "failed", "blocked", "pending"):
            sql += " AND status=?"
            args.append(status)
        rows = D.query(sql + " ORDER BY created_at DESC, rowid DESC LIMIT ?", args + [limit])
        return jsonify(data=[payments.public_txn(dict(r)) for r in rows])

    @app.get("/api/v1/transactions/<txn_id>")
    @api_auth
    def v1_get(txn_id):
        r = D.query("SELECT * FROM transactions WHERE id=? AND merchant_id=?", (txn_id, g.merchant["id"]), one=True)
        if not r:
            return jsonify(error={"code": "not_found", "message": "No such transaction"}), 404
        return jsonify(payments.public_txn(dict(r)))

    # ------------------------------------------------------------- errors
    @app.errorhandler(404)
    def nf(_e):
        if request.path.startswith("/api/"):
            return jsonify(error="Not found"), 404
        return render_template("error.html", code=404, msg="That page drifted out of orbit."), 404

    @app.errorhandler(413)
    def too_big(_e):
        return jsonify(error="Request too large"), 413

    @app.errorhandler(500)
    def boom(_e):
        if request.path.startswith("/api/"):
            return jsonify(error="Internal error"), 500
        return render_template("error.html", code=500, msg="Something glitched in the matrix."), 500

    return app


def _secret_key(instance_path):
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = os.path.join(instance_path, "secret.key")
    if os.path.exists(path):
        with open(path) as fh:
            return fh.read().strip()
    key = secrets.token_hex(32)
    with open(path, "w") as fh:
        fh.write(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"\n  NEXAPAY online -> http://127.0.0.1:{port}\n  demo login: {seeder.DEMO_EMAIL} / {seeder.DEMO_PASSWORD}\n")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
