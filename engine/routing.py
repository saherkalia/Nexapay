"""AI smart routing: Thompson sampling over live provider success rates.

For every payment we pick the provider that maximises *expected net revenue*:

    utility = P(success) * (1 - fee) - latency_penalty

P(success) is drawn from a Beta posterior built from the last few days of real
outcomes (seeded with each provider's nominal rate), so the router both exploits the
best rail and keeps exploring - when a provider degrades it is abandoned within
minutes, and re-tested automatically when it recovers.
"""
import random

import db as D
from datetime import timedelta
from engine import gateways

PRIOR_STRENGTH = 20
WINDOW_CAP = 300          # cap evidence so the router stays adaptive
LATENCY_PENALTY = 0.00002  # utility lost per millisecond


def load_stats(days=7):
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query(
        """SELECT method, provider, COUNT(*) n, SUM(status='success') ok
           FROM transactions
           WHERE provider IS NOT NULL AND status IN ('success','failed') AND created_at >= ?
           GROUP BY method, provider""", (since,))
    return {(r["method"], r["provider"]): (r["ok"] or 0, r["n"]) for r in rows}


def choose(method, stats, rng=random):
    cands = []
    for p in gateways.PROVIDERS[method]:
        ok, n = stats.get((method, p["id"]), (0, 0))
        if n > WINDOW_CAP:
            ok, n = ok * WINDOW_CAP / n, WINDOW_CAP
        a = 1 + p["prior"] * PRIOR_STRENGTH + ok
        b = 1 + (1 - p["prior"]) * PRIOR_STRENGTH + (n - ok)
        sample = rng.betavariate(a, b)
        mean = a / (a + b)
        utility = sample * (1 - p["fee_pct"] / 100.0) - p["latency"] * LATENCY_PENALTY
        cands.append({"id": p["id"], "name": p["name"], "mean": round(mean, 4), "sample": round(sample, 4),
                      "fee_pct": p["fee_pct"], "latency": p["latency"], "utility": round(utility, 4)})
    cands.sort(key=lambda c: c["utility"], reverse=True)
    best = cands[0]
    note = (f"{best['name']} selected: {best['mean'] * 100:.1f}% live success, {best['fee_pct']:.2f}% fee, "
            f"~{best['latency']}ms.")
    if len(cands) > 1:
        alt = cands[1]
        note += f" Runner-up {alt['name']} ({alt['mean'] * 100:.1f}%)."
    return {"provider": best["id"], "candidates": cands, "reason": note}
