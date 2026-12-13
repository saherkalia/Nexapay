"""Explainable fraud / risk scoring.

A hand-tuned logistic model: every signal adds (or removes) log-odds, the sum goes
through a sigmoid to produce a 0-100 risk score, and each signal is returned with its
contribution so merchants can see *why* a payment was flagged.

    score < 40   -> approve
    40 - 74      -> challenge (step-up OTP / 3-D Secure)
    >= 75        -> block
"""
import math

DISPOSABLE_DOMAINS = {"mailinator.com", "tempmail.com", "10minutemail.com", "guerrillamail.com", "yopmail.com",
                      "trashmail.com", "sharklasers.com", "getnada.com", "dispostable.com"}
METHOD_PRIOR = {"upi": -0.35, "credit_card": 0.25, "debit_card": 0.0, "netbanking": -0.4, "wallet": -0.2, "bnpl": 0.35}
BIAS = -3.1
APPROVE_BELOW = 40
BLOCK_AT = 75


def _sigmoid(x):
    return 1.0 / (1.0 + math.exp(-x))


def is_disposable(email):
    return email.split("@")[-1].lower() in DISPOSABLE_DOMAINS if "@" in email else False


def score(ctx):
    """ctx: amount (paise), method, hour (0-23 local), mean, std (merchant ticket stats, paise),
    email_10m, ip_10m, ip_emails_1h, fails_1h, prior_success, disposable."""
    factors = []

    def add(label, detail, weight):
        factors.append({"factor": label, "detail": detail, "impact": round(weight, 2)})

    amt = ctx["amount"]
    rupees = amt / 100.0
    mean = ctx.get("mean") or amt
    std = max(ctx.get("std") or 0, mean * 0.25, 100)
    z = (amt - mean) / std
    if z > 1.5:
        add("Unusual amount", f"{z:.1f} sigma above this merchant's typical ticket", min(0.45 * z, 2.4))
    if rupees >= 200000:
        add("Very high value", "Amount above Rs 2,00,000", 1.4)
    elif rupees >= 50000:
        add("High value", "Amount above Rs 50,000", 0.7)

    v = ctx.get("email_10m", 0)
    if v >= 6:
        add("Rapid retries", f"{v} attempts from this customer in 10 minutes", 2.4)
    elif v >= 3:
        add("Repeated attempts", f"{v} attempts from this customer in 10 minutes", 1.2)

    ipn = ctx.get("ip_10m", 0)
    if ipn >= 5:
        add("IP velocity", f"{ipn} attempts from this IP in 10 minutes", 1.3)
    emails = ctx.get("ip_emails_1h", 0)
    if emails >= 3:
        add("Identity rotation", f"{emails} different emails used from one IP in the last hour", 1.1)

    fails = ctx.get("fails_1h", 0)
    if fails >= 4:
        add("Failure streak", f"{fails} failed attempts in the last hour", 1.8)
    elif fails >= 2:
        add("Recent failures", f"{fails} failed attempts in the last hour", 0.9)

    if ctx.get("hour", 12) in (1, 2, 3, 4, 5):
        add("Odd hour", "Transaction at an unusual time of night", 0.5)
    if ctx.get("disposable"):
        add("Disposable email", "Customer used a throwaway email domain", 1.3)
    if ctx["method"] in ("credit_card", "debit_card") and amt < 2500 and (v >= 3 or ipn >= 4):
        add("Card-testing pattern", "Many small card payments in quick succession", 1.5)
    if ctx.get("prior_success", 0) == 0 and z > 2:
        add("New customer, large basket", "First purchase is far above the typical ticket", 0.6)

    trusted = ctx.get("prior_success", 0) >= 2 and fails <= 0
    if trusted:
        add("Trusted returning customer", "Multiple prior successful payments, clean history", -1.0)

    logit = BIAS + METHOD_PRIOR.get(ctx["method"], 0.0) + sum(f["impact"] for f in factors)
    s = max(1, min(99, int(round(_sigmoid(logit) * 100))))
    action = "approve" if s < APPROVE_BELOW else ("challenge" if s < BLOCK_AT else "block")
    level = "low" if s < APPROVE_BELOW else ("medium" if s < BLOCK_AT else "high")
    factors.sort(key=lambda f: f["impact"], reverse=True)
    return {"score": s, "level": level, "action": action, "reasons": factors}
