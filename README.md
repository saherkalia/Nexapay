# NEXAPAY — one platform, every payment

A sci-fi styled, Flask-based **unified payment orchestration platform** for product businesses.
Accept **UPI, credit cards, debit cards, net banking, wallets and Pay Later** from one dashboard
and one integration, instead of signing up with a separate gateway for each.

> **Important:** the payment rails in this build are **simulated sandbox providers** so the whole
> project runs offline with no real money. The connector layer (`engine/gateways.py`) is an adapter
> interface, so going live means replacing `simulate()` with real calls to a licensed payment
> aggregator / acquirer. Real card and UPI processing requires RBI authorisation (or a licensed
> partner) and PCI-DSS compliance. Never store raw card numbers.

## Screenshots

![Dashboard](docs/dashboard.png)
![Transactions](docs/transactions.png)
![AI Lab](docs/ai-lab.png)

*All data shown is simulated demo data.*

## Quick start (VS Code)

```bash
# 1. open this folder in VS Code, then open a terminal (Ctrl + `)
python -m venv .venv

# 2. activate it
#    Windows (PowerShell):  .venv\Scripts\Activate.ps1
#    Windows (cmd):         .venv\Scripts\activate.bat
#    macOS / Linux:         source .venv/bin/activate

# 3. install + run
pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5000** and press **Launch live demo**
(or sign in with `demo@nexapay.dev` / `demo1234`). The first start seeds ~75 days of realistic
demo data; delete `instance/nexapay.db` to reset.

Run the tests: `python -m unittest discover -s tests -v`

## What's inside

| Area | What you get |
|------|--------------|
| **Landing page** | Animated starfield + perspective grid, glitch headline, scroll reveals |
| **Command Deck** | KPIs with deltas, revenue chart with AI forecast band, payment-mix donut, live transaction stream, rail-health matrix, failure radar, weekday x hour demand heatmap, "Simulate traffic" and auto-pilot buttons |
| **Unified checkout** | Hosted page at `/pay/<link>` with all six methods, live card formatting, Luhn / expiry / VPA validation, animated processing, step-up OTP, result + receipt |
| **Transactions** | Search, status / method / date filters, pagination, detail drawer with risk breakdown, partial & full refunds, CSV export |
| **Pay Links** | Create, copy, pause/resume payment links; per-link sales and revenue |
| **Developers** | API key (reveal / rotate), signed webhooks (HMAC-SHA256) with delivery log, REST API quick-start |
| **AI Lab** | Copilot chat, interactive Risk Lab, forecast & anomaly chart |

## The four AI engines

1. **Smart routing** (`engine/routing.py`): Thompson sampling over each provider's live success rate
   (Beta posterior seeded with nominal rates), optimising *expected net revenue* = P(success) x (1 - fee) - latency penalty.
   A degraded rail (Vega Switch on UPI is pre-degraded in the demo) is abandoned quickly and re-tested automatically.
2. **Fraud / risk scoring** (`engine/fraud.py`): explainable logistic model over velocity, amount-vs-merchant-norm,
   IP/identity rotation, failure streaks, odd hours, disposable emails, card-testing patterns and customer trust.
   `< 40` approve, `40-74` step-up OTP, `>= 75` block. Every factor's contribution is shown.
3. **Forecast & anomalies** (`engine/forecast.py`): robust weekday seasonality x winsorised damped linear trend,
   prediction bands from MAD, anomaly flags at 2.5 sigma. Pure Python, no numpy.
4. **Copilot** (`engine/copilot.py`): plain-English questions answered from your own data by a local intent engine.
   Set `ANTHROPIC_API_KEY` (optionally `ANTHROPIC_MODEL`) and it uses Claude, sent only aggregated metrics
   (never raw customer data), with automatic fallback to the local engine.

## Sandbox test data (checkout page → "Sandbox test data")

| Input | Result |
|-------|--------|
| Card `4242 4242 4242 4242` | Normal flow (success most of the time) |
| Card `4000 0000 0000 3220` | Step-up OTP → code **123456** |
| Card `4000 0000 0000 0002` | Issuer declined |
| Card `4000 0000 0000 9995` | Insufficient funds |
| Card `4000 0000 0000 0069` | Expired card |
| UPI ID starting with `fail` | UPI failure |
| Any expiry in the future, any 3-digit CVV | Valid |

Try the **Card-testing bot** preset in AI Lab → Risk Lab to see a payment get blocked.

## REST API

Amounts are integers in **paise**. Authenticate with `Authorization: Bearer <api key>` (Developers page).

```bash
curl -X POST http://127.0.0.1:5000/api/v1/payment_links \
  -H "Authorization: Bearer YOUR_KEY" -H "Content-Type: application/json" \
  -d '{"title":"Pro Plan","amount":149900}'

curl "http://127.0.0.1:5000/api/v1/transactions?limit=5&status=success" -H "Authorization: Bearer YOUR_KEY"
```

Webhook events: `payment.success`, `payment.failed`, `payment.blocked`, `refund.created`.
Verify with `HMAC_SHA256(secret, f"{timestamp}.{raw_body}")` against the `X-NexaPay-Signature: t=...,v1=...` header.
Webhook URLs pointing at private/loopback addresses are blocked (SSRF protection); to test against localhost set
`NEXAPAY_ALLOW_PRIVATE_WEBHOOKS=1`.

## Configuration (environment variables)

| Variable | Purpose |
|----------|---------|
| `PORT`, `HOST` | Server bind (default `127.0.0.1:5000`) |
| `SECRET_KEY` | Session signing key (auto-generated into `instance/secret.key` if unset) |
| `NEXAPAY_SEED=0` | Don't create the demo merchant |
| `NEXAPAY_HTTPS=1` | Mark session cookie `Secure` (set behind HTTPS) |
| `NEXAPAY_ALLOW_PRIVATE_WEBHOOKS=1` | Allow webhooks to localhost (dev only) |
| `ANTHROPIC_API_KEY` | Enable Claude-powered Copilot |
| `FLASK_DEBUG=1` | Auto-reload while developing |

## Project layout

```
app.py            Flask app factory, routes, security (CSRF, CSP, rate limits)
payments.py       validation → risk → route → OTP → authorise → webhook pipeline
analytics.py      KPIs, series, mix, heatmap, rail health, insights
seed.py           demo merchant + live traffic simulator
db.py             SQLite schema + helpers
engine/           routing, fraud, forecast, copilot, simulated gateways
templates/        Jinja pages        static/css, static/js   design system + page scripts
tests/            44 unit + integration tests
```

## Security notes

CSRF tokens on all state-changing browser requests, strict Content-Security-Policy (no inline scripts), hashed passwords,
per-merchant data isolation, rate limiting on login / sign-up / checkout / API, CSV formula-injection guard,
parameterised SQL everywhere, raw card numbers are validated and discarded (only a masked form is stored).
For production: use HTTPS, a real DB (PostgreSQL), a shared rate-limit store (Redis), a production WSGI server
(`pip install waitress && waitress-serve --port=5000 app:app`), and a licensed payment partner.

## Ideas to extend

Real gateway adapters, subscriptions / recurring billing, multi-currency, settlement & payout reports,
team roles, dispute management, a hosted JS checkout widget.
