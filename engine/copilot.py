"""NexaPay Copilot: ask questions about your business in plain English.

Default mode is a local, offline intent engine that queries your real data. If the
environment variable ANTHROPIC_API_KEY is set, the question is sent (together with a
compact snapshot of your metrics - never raw customer data) to Claude for a richer answer,
with automatic fallback to the local engine on any error.
"""
import json
import os
import re
import urllib.request
from datetime import timedelta

import analytics as A
import db as D

SUGGESTIONS = ["How much revenue did I make this week?", "Why are payments failing?",
               "Which payment method performs best?", "Forecast next week's revenue",
               "Any fraud or suspicious activity?", "Are all payment rails healthy?"]


def inr(paise):
    r = paise / 100.0
    if r >= 1e7:
        return f"₹{r / 1e7:.2f} Cr"
    if r >= 1e5:
        return f"₹{r / 1e5:.2f} L"
    return f"₹{r:,.0f}"


def pct(x):
    return f"{x * 100:.1f}%"


def _period(q):
    q = q.lower()
    if "today" in q:
        return 1, "today"
    m = re.search(r"(\d{1,3})\s*(day|week|month)", q)
    if m:
        n = int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        return max(1, min(n, 365)), f"the last {n // (7 if m.group(2) == 'week' else 30 if m.group(2) == 'month' else 1)} {m.group(2)}s"
    if "quarter" in q:
        return 90, "the last 90 days"
    if "year" in q:
        return 365, "the last 12 months"
    if "week" in q:
        return 7, "the last 7 days"
    return 30, "the last 30 days"


def _has(q, *words):
    return any(w in q for w in words)


def answer(question, mid):
    q = question.lower().strip()
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        try:
            return {"text": _llm(question, mid, key), "source": "claude", "suggestions": []}
        except Exception:
            pass  # fall back to the local engine
    text = _local(q, mid)
    return {"text": text, "source": "local", "suggestions": []}


# ------------------------------------------------------------------ local engine
def _local(q, mid):
    if _has(q, "hello", "hi ", "hey", "help", "what can you") or q in ("hi", "hey", "hello"):
        return ("I'm your NexaPay Copilot. I can analyse your live payments data. Try asking:\n"
                + "\n".join(f"- {s}" for s in SUGGESTIONS))
    if _has(q, "forecast", "predict", "next week", "next month", "projection", "outlook", "expect"):
        return _forecast(mid)
    if _has(q, "fraud", "risk", "suspicious", "blocked", "threat", "chargeback"):
        return _fraud(q, mid)
    if _has(q, "fail", "declin", "reject", "unsuccessful", "why are payments"):
        return _failures(q, mid)
    if _has(q, "refund"):
        return _refunds(q, mid)
    if _has(q, "gateway", "provider", "routing", "route", "rail", "healthy", "degrad", "uptime", "latency"):
        return _routing()
    if _has(q, "customer", "buyer", "who paid", "who bought"):
        return _customers(q, mid)
    if _has(q, "largest", "biggest", "highest", "top transaction", "big payment"):
        return _largest(q, mid)
    if _has(q, "method", "upi", "card", "netbanking", "net banking", "wallet", "bnpl", "pay later", "mix", "channel"):
        return _methods(q, mid)
    if _has(q, "peak", "busiest", "best time", "hour", "when do"):
        return _peak(mid)
    if _has(q, "success rate", "conversion", "approval"):
        return _success(q, mid)
    if _has(q, "average", "avg", "ticket", "aov", "basket"):
        return _avg(q, mid)
    if _has(q, "yesterday"):
        return _day(mid, 1)
    if _has(q, "revenue", "sales", "volume", "earn", "collect", "made", "income", "money", "gmv", "turnover", "growth", "compare"):
        return _revenue(q, mid)
    return _overview(mid)


def _revenue(q, mid):
    days, label = _period(q)
    if days == 1:
        s = A.daily_series(mid, 1)[0]
        return f"**Today so far:** {inr(s['revenue'])} from {s['count']} successful payments."
    o = A.overview(mid, days)
    d = o["delta"]["gross"]
    trend = "" if d is None else f" That's **{'up' if d >= 0 else 'down'} {abs(d) * 100:.1f}%** vs the previous {days} days."
    return (f"In {label} you collected **{inr(o['gross'])}** across **{o['ok']:,}** successful payments "
            f"(avg ticket {inr(o['avg_ticket'])}, success rate {pct(o['success_rate'])}).{trend}")


def _day(mid, back):
    s = A.daily_series(mid, 3)
    row = s[-1 - back]
    return f"On **{row['date']}** you collected **{inr(row['revenue'])}** from **{row['count']}** successful payments."


def _methods(q, mid):
    days, label = _period(q)
    mix = A.method_mix(mid, days)
    if not mix:
        return "No payment data in that period yet."
    total = sum(m["revenue"] for m in mix) or 1
    lines = [f"- **{m['label']}**: {inr(m['revenue'])} ({m['revenue'] / total * 100:.0f}% of revenue), "
             f"{pct(m['success_rate'])} success" for m in mix]
    best = max(mix, key=lambda m: m["success_rate"] if m["attempts"] > 30 else 0)
    worst = min((m for m in mix if m["attempts"] > 30), key=lambda m: m["success_rate"], default=None)
    tip = f"\n\n**{best['label']}** converts best at {pct(best['success_rate'])}."
    if worst and worst is not best:
        tip += f" **{worst['label']}** is weakest at {pct(worst['success_rate'])} - consider promoting {best['label']} first at checkout."
    return f"Payment mix for {label}:\n" + "\n".join(lines) + tip


def _failures(q, mid):
    days, label = _period(q)
    fr = A.failure_reasons(mid, days, 5)
    if not fr:
        return f"No failed payments in {label}. Nice."
    lost = sum(f["lost"] for f in fr)
    lines = [f"- **{f['reason']}** - {f['count']} payments ({inr(f['lost'])})" for f in fr]
    return (f"Top failure reasons in {label} (about {inr(lost)} of attempted revenue):\n" + "\n".join(lines)
            + f"\n\n**Recommendation:** {A.advice_for(fr[0]['reason'])}")


def _fraud(q, mid):
    days, label = _period(q)
    o = A.overview(mid, days)
    since = D.fmt(D.utcnow() - timedelta(days=days))
    ch = D.query("SELECT COUNT(*) FROM transactions WHERE merchant_id=? AND risk_level='medium' AND created_at>=?", (mid, since), one=True)[0]
    top = D.query("""SELECT id, amount, customer_email, risk_score FROM transactions WHERE merchant_id=? AND status='blocked'
                     AND created_at>=? ORDER BY risk_score DESC, amount DESC LIMIT 3""", (mid, since))
    text = (f"In {label} the risk engine **blocked {o['blocked']}** payments worth **{inr(o['blocked_amt'])}** "
            f"and challenged **{ch}** medium-risk payments with step-up verification.")
    if top:
        text += "\n\nHighest-risk blocked payments:\n" + "\n".join(
            f"- `{t['id']}` {inr(t['amount'])} - {t['customer_email']} (risk {t['risk_score']})" for t in top)
    return text


def _refunds(q, mid):
    days, label = _period(q)
    since = D.fmt(D.utcnow() - timedelta(days=days))
    r = D.query("SELECT COUNT(*) n, COALESCE(SUM(amount),0) a FROM refunds WHERE merchant_id=? AND created_at>=?", (mid, since), one=True)
    o = A.overview(mid, days)
    rate = (r["a"] / o["gross"]) if o["gross"] else 0
    return f"In {label} you issued **{r['n']}** refunds totalling **{inr(r['a'])}** ({pct(rate)} of gross volume)."


def _routing():
    health = A.provider_health(7)
    bad = [h for h in health if h["status"] == "degraded"]
    lines = []
    for h in health:
        if h["success_rate"] is None:
            continue
        flag = {"healthy": "OK", "degraded": "DEGRADED", "learning": "learning"}[h["status"]]
        lines.append(f"- {h['method_label']} / **{h['name']}**: {pct(h['success_rate'])} success, "
                     f"{h['share'] * 100:.0f}% of traffic, {h['latency']}ms [{flag}]")
    head = ("**Heads up:** " + ", ".join(f"{b['name']} ({b['method_label']})" for b in bad)
            + " is degraded; the AI router is shifting traffic to healthier rails.\n\n") if bad else "All rails look healthy.\n\n"
    uplift = A.routing_uplift(30)
    tail = f"\n\nSmart routing recovered an estimated **{inr(uplift)}** in the last 30 days vs an even split." if uplift else ""
    return head + "Live rail performance (7 days):\n" + "\n".join(lines) + tail


def _customers(q, mid):
    days, label = _period(q)
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query("""SELECT customer_name n, customer_email e, SUM(amount) a, COUNT(*) c FROM transactions
                      WHERE merchant_id=? AND status='success' AND created_at>=? GROUP BY customer_email
                      ORDER BY a DESC LIMIT 5""", (mid, since))
    if not rows:
        return "No customers in that period yet."
    return f"Top customers in {label}:\n" + "\n".join(f"- **{r['n']}** ({r['e']}): {inr(r['a'])} over {r['c']} orders" for r in rows)


def _largest(q, mid):
    days, label = _period(q)
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query("""SELECT id, amount, customer_name, method FROM transactions WHERE merchant_id=? AND status='success'
                      AND created_at>=? ORDER BY amount DESC LIMIT 5""", (mid, since))
    return f"Largest payments in {label}:\n" + "\n".join(
        f"- {inr(r['amount'])} from {r['customer_name']} via {r['method']} (`{r['id']}`)" for r in rows)


def _peak(mid):
    heat = A.heatmap(mid, 30)
    hours = [sum(heat[d][h] for d in range(7)) for h in range(24)]
    days = [sum(heat[d]) for d in range(7)]
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    top_h = sorted(range(24), key=lambda h: -hours[h])[:3]
    return (f"Your busiest day is **{names[days.index(max(days))]}**, and the hottest hours (IST) are "
            + ", ".join(f"**{h:02d}:00**" for h in sorted(top_h)) + ". Schedule promotions and keep support staffed in those windows.")


def _success(q, mid):
    days, label = _period(q)
    o = A.overview(mid, days)
    d = o["delta"]["success_rate"]
    extra = "" if d is None else f" ({'+' if d >= 0 else ''}{d * 100:.1f} pts vs the previous period)"
    return f"Success rate for {label}: **{pct(o['success_rate'])}**{extra} across {o['ok'] + o['failed']:,} processed payments."


def _avg(q, mid):
    days, label = _period(q)
    o = A.overview(mid, days)
    return f"Average ticket for {label}: **{inr(o['avg_ticket'])}** over {o['ok']:,} payments."


def _forecast(mid):
    f = A.forecast_for(mid, 14)
    if not f:
        return "I need at least two weeks of payment history to forecast reliably."
    ch = f["next7_change_pct"]
    best = max(f["forecast"][:7], key=lambda p: p["value"])
    text = (f"Next 7 days: **{inr(f['next7_total'])}** expected ({'+' if ch >= 0 else ''}{ch:.1f}% vs the last 7 days). "
            f"Underlying weekly trend is **{f['weekly_growth_pct']:+.1f}%** and model confidence is {f['confidence']:.0f}%. "
            f"Strongest day ahead: **{best['date']}** (~{inr(best['value'])}).")
    if f["anomalies"]:
        a = f["anomalies"][-1]
        text += f"\n\nMost recent anomaly: a {a['direction']} on {a['date']} ({inr(a['value'])} vs {inr(a['expected'])} expected)."
    return text


def _overview(mid):
    o = A.overview(mid, 30)
    return (f"Here's your 30-day snapshot: **{inr(o['gross'])}** collected from **{o['ok']:,}** payments, "
            f"success rate **{pct(o['success_rate'])}**, **{o['blocked']}** threats blocked.\n\n"
            "Ask me about revenue, failures, fraud, rails, customers, refunds or forecasts.")


# ------------------------------------------------------------------ optional LLM mode
def _snapshot(mid):
    o = A.overview(mid, 30)
    f = A.forecast_for(mid, 7)
    snap = {
        "currency": "INR (amounts in rupees)",
        "last_30_days": {"gross": round(o["gross"] / 100), "successful_payments": o["ok"],
                         "success_rate": round(o["success_rate"], 4), "avg_ticket": round(o["avg_ticket"] / 100),
                         "blocked_fraud_payments": o["blocked"], "refunded": round(o["refunded"] / 100),
                         "revenue_change_vs_prev": o["delta"]["gross"]},
        "methods": [{"method": m["label"], "revenue": round(m["revenue"] / 100), "success_rate": round(m["success_rate"], 3)}
                    for m in A.method_mix(mid, 30)],
        "failure_reasons": A.failure_reasons(mid, 30, 5),
        "rails": [{"method": h["method_label"], "provider": h["name"], "success_rate": h["success_rate"],
                   "share": round(h["share"], 3), "status": h["status"]} for h in A.provider_health(7) if h["attempts"]],
        "forecast_next7": f and {"total": round(f["next7_total"] / 100), "change_pct": f["next7_change_pct"],
                                 "confidence": f["confidence"]},
        "recent_daily_revenue": [{"date": s["date"], "revenue": round(s["revenue"] / 100)} for s in A.daily_series(mid, 14)],
    }
    return json.dumps(snap)[:6000]


def _llm(question, mid, key):
    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    body = json.dumps({
        "model": model, "max_tokens": 600,
        "system": ("You are NexaPay Copilot, an analyst for a payments platform. Answer ONLY from the JSON metrics "
                   "provided. Be concise, use short bullets or **bold** for key numbers, quote INR amounts, and give one "
                   "actionable recommendation when useful. If the data does not contain the answer, say so."),
        "messages": [{"role": "user", "content": f"Metrics:\n{_snapshot(mid)}\n\nQuestion: {question[:500]}"}],
    }).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
        "content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read())
    return "".join(b.get("text", "") for b in data.get("content", [])).strip() or _local(question.lower(), mid)
