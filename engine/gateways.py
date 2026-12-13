"""Simulated payment rails (acquirers / PSPs).

NexaPay's connector layer is an adapter pattern: every provider exposes the same
tiny interface. In this demo the providers are *simulated* so the whole project runs
offline. To go live, replace `simulate()` with real calls to a licensed gateway.
"""
import math

METHODS = {
    "upi": "UPI",
    "credit_card": "Credit Card",
    "debit_card": "Debit Card",
    "netbanking": "Net Banking",
    "wallet": "Wallet",
    "bnpl": "Pay Later",
}

# id, display name, nominal success rate, fee %, typical latency ms
_P = lambda i, n, s, f, l: {"id": i, "name": n, "prior": s, "fee_pct": f, "latency": l}

PROVIDERS = {
    "upi": [_P("orion", "Orion Rail", 0.965, 0.00, 95), _P("vega", "Vega Switch", 0.935, 0.00, 140),
            _P("lyra", "Lyra Pay", 0.905, 0.20, 210)],
    "credit_card": [_P("atlas", "Atlas Acquiring", 0.945, 1.85, 420), _P("nova", "Nova Gateway", 0.915, 1.60, 520),
                    _P("helix", "Helix Bank Acq", 0.885, 1.45, 610)],
    "debit_card": [_P("atlas", "Atlas Acquiring", 0.935, 0.90, 400), _P("nova", "Nova Gateway", 0.905, 0.75, 500),
                   _P("helix", "Helix Bank Acq", 0.88, 0.60, 590)],
    "netbanking": [_P("bankline", "BankLine", 0.915, 1.20, 900), _P("paybridge", "PayBridge", 0.885, 0.95, 1100)],
    "wallet": [_P("walletx", "WalletX", 0.96, 1.00, 180), _P("zenwallet", "Zen Wallet", 0.94, 0.80, 230)],
    "bnpl": [_P("laterpay", "LaterPay", 0.86, 2.50, 800), _P("flexicredit", "FlexiCredit", 0.83, 2.10, 950)],
}

# Simulated live incident: Vega Switch is degraded on UPI. The AI router should notice and shift traffic away.
INCIDENTS = {("upi", "vega"): 0.78}

FAIL_REASONS = {
    "upi": [("UPI PIN incorrect or timed out", 4), ("Remitter bank server unavailable", 3),
            ("Collect request expired", 2), ("Daily UPI limit exceeded", 2), ("Customer cancelled on app", 3)],
    "card": [("Insufficient funds", 4), ("Issuer declined (code 05)", 4), ("3-D Secure authentication failed", 3),
             ("Card expired or inactive", 1), ("Suspected fraud flagged by issuer", 1)],
    "netbanking": [("Bank gateway timeout", 4), ("Session expired at bank", 3), ("Customer cancelled at bank", 3)],
    "wallet": [("Insufficient wallet balance", 5), ("Wallet KYC limit reached", 2)],
    "bnpl": [("Credit limit exceeded", 4), ("Eligibility check failed", 3)],
}


def get_provider(method, pid):
    for p in PROVIDERS.get(method, []):
        if p["id"] == pid:
            return p
    return None


def provider_name(method, pid):
    p = get_provider(method, pid)
    return p["name"] if p else (pid or "-")


def true_rate(method, pid):
    if (method, pid) in INCIDENTS:
        return INCIDENTS[(method, pid)]
    p = get_provider(method, pid)
    return p["prior"] if p else 0.9


def _reasons_for(method):
    return FAIL_REASONS["card" if method in ("credit_card", "debit_card") else method]


SCENARIO_REASONS = {
    "decline": "Issuer declined (code 05)",
    "insufficient": "Insufficient funds",
    "expired": "Card expired or inactive",
    "upi_fail": "UPI PIN incorrect or timed out",
}


def simulate(method, pid, rng, scenario="", risk_score=0):
    """Pretend to authorise a payment. Returns (ok, reason, latency_ms)."""
    p = get_provider(method, pid) or {"latency": 400}
    latency = int(p["latency"] * math.exp(rng.gauss(0, 0.28)))
    if scenario in SCENARIO_REASONS:
        return False, SCENARIO_REASONS[scenario], latency
    rate = true_rate(method, pid) * (1 - 0.12 * (risk_score / 100.0))
    if rng.random() < rate:
        return True, "", latency
    reasons, weights = zip(*_reasons_for(method))
    return False, rng.choices(reasons, weights)[0], latency
