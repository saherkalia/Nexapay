"""Read-side analytics used by the dashboard, the AI copilot and the insights feed."""
from datetime import timedelta

import db as D
from engine import forecast as fc
from engine import gateways

TZ = 330  # IST offset in minutes
LOCAL_DATE = f"date(created_at, '+{TZ} minutes')"
LOCAL_DT = f"datetime(created_at, '+{TZ} minutes')"


def local_today():
    return (D.utcnow() + timedelta(minutes=TZ)).date()


def _agg(mid, a, b):
    r = D.query(
        """SELECT COALESCE(SUM(CASE WHEN status='success' THEN amount END),0) gross,
                  COALESCE(SUM(status='success'),0) ok,
                  COUNT(*) attempts,
                  COALESCE(SUM(status='failed'),0) failed,
                  COALESCE(SUM(status='blocked'),0) blocked,
                  COALESCE(SUM(CASE WHEN status='blocked' THEN amount END),0) blocked_amt,
                  COALESCE(SUM(CASE WHEN status='success' THEN fee END),0) fees,
                  COALESCE(SUM(refunded),0) refunded
           FROM transactions WHERE merchant_id=? AND created_at>=? AND created_at<?""", (mid, a, b), one=True)
    d = {k: (r[k] or 0) for k in r.keys()}
    processed = d["ok"] + d["failed"]
    d["success_rate"] = d["ok"] / processed if processed else 0.0
    d["avg_ticket"] = d["gross"] / d["ok"] if d["ok"] else 0
    return d


def overview(mid, days=30):
    now = D.utcnow()
    start = now - timedelta(days=days)
    prev = start - timedelta(days=days)
    cur = _agg(mid, D.fmt(start), D.fmt(now + timedelta(seconds=1)))
    old = _agg(mid, D.fmt(prev), D.fmt(start))

    def rel(k):
        return (cur[k] - old[k]) / old[k] if old[k] else None

    cur["delta"] = {"gross": rel("gross"), "ok": rel("ok"), "avg_ticket": rel("avg_ticket"), "blocked": rel("blocked"),
                    "success_rate": (cur["success_rate"] - old["success_rate"]) if old["ok"] else None}
    return cur


def daily_series(mid, days=90, include_today=True):
    today = local_today()
    first = today - timedelta(days=days - 1)
    since = D.fmt(D.utcnow() - timedelta(days=days + 1))
    rows = D.query(
        f"""SELECT {LOCAL_DATE} d,
                   COALESCE(SUM(CASE WHEN status='success' THEN amount END),0) rev,
                   COALESCE(SUM(status='success'),0) n, COUNT(*) att
            FROM transactions WHERE merchant_id=? AND created_at>=? GROUP BY d""", (mid, since))
    by = {r["d"]: r for r in rows}
    out = []
    for i in range(days):
        dt = first + timedelta(days=i)
        if dt == today and not include_today:
            continue
        r = by.get(dt.isoformat())
        out.append({"date": dt.isoformat(), "revenue": r["rev"] if r else 0, "count": r["n"] if r else 0,
                    "attempts": r["att"] if r else 0})
    return out


def method_mix(mid, days=30):
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query(
        """SELECT method, COALESCE(SUM(CASE WHEN status='success' THEN amount END),0) rev,
                  COALESCE(SUM(status='success'),0) ok, COALESCE(SUM(status='failed'),0) failed, COUNT(*) att
           FROM transactions WHERE merchant_id=? AND created_at>=? GROUP BY method ORDER BY rev DESC""", (mid, since))
    out = []
    for r in rows:
        proc = r["ok"] + r["failed"]
        out.append({"method": r["method"], "label": gateways.METHODS.get(r["method"], r["method"]),
                    "revenue": r["rev"], "count": r["ok"], "attempts": r["att"],
                    "success_rate": (r["ok"] / proc) if proc else 0})
    return out


def failure_reasons(mid, days=30, limit=6):
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query(
        """SELECT fail_reason reason, COUNT(*) n, COALESCE(SUM(amount),0) lost
           FROM transactions WHERE merchant_id=? AND status='failed' AND created_at>=? AND fail_reason!=''
           GROUP BY fail_reason ORDER BY n DESC LIMIT ?""", (mid, since, limit))
    return [{"reason": r["reason"], "count": r["n"], "lost": r["lost"]} for r in rows]


def heatmap(mid, days=30):
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query(
        f"""SELECT CAST(strftime('%w', {LOCAL_DT}) AS INTEGER) dow, CAST(strftime('%H', {LOCAL_DT}) AS INTEGER) hr,
                   COUNT(*) n FROM transactions WHERE merchant_id=? AND created_at>=? AND status='success'
            GROUP BY dow, hr""", (mid, since))
    grid = [[0] * 24 for _ in range(7)]  # rows Mon..Sun
    for r in rows:
        grid[(r["dow"] - 1) % 7][r["hr"]] = r["n"]
    return grid


def provider_health(days=7):
    since = D.fmt(D.utcnow() - timedelta(days=days))
    rows = D.query(
        """SELECT method, provider, COUNT(*) n, SUM(status='success') ok, AVG(latency_ms) lat
           FROM transactions WHERE provider IS NOT NULL AND status IN ('success','failed') AND created_at>=?
           GROUP BY method, provider""", (since,))
    stat = {(r["method"], r["provider"]): r for r in rows}
    out = []
    for method, plist in gateways.PROVIDERS.items():
        total = sum(stat[(method, p["id"])]["n"] for p in plist if (method, p["id"]) in stat) or 0
        rates = {}
        for p in plist:
            s = stat.get((method, p["id"]))
            if s and s["n"] >= 15:
                rates[p["id"]] = s["ok"] / s["n"]
        for p in plist:
            s = stat.get((method, p["id"]))
            n = s["n"] if s else 0
            ok = (s["ok"] or 0) if s else 0
            rate = ok / n if n else None
            if rate is None or n < 6:
                status = "learning"
            elif rate < p["prior"] - 0.05 and (rate - p["prior"]) / ((p["prior"] * (1 - p["prior"]) / n) ** 0.5) < -2:
                status = "degraded"             # significantly worse than this rail's normal performance (z < -2)
            else:
                status = "healthy"
            out.append({"method": method, "method_label": gateways.METHODS[method], "provider": p["id"],
                        "name": p["name"], "fee_pct": p["fee_pct"], "attempts": n,
                        "success_rate": rate, "share": (n / total) if total else 0,
                        "latency": int(s["lat"]) if s and s["lat"] else p["latency"], "status": status})
    return out


def routing_uplift(days=30):
    """Estimated revenue recovered by AI routing vs. an even split across providers."""
    since = D.fmt(D.utcnow() - timedelta(days=days))
    uplift = 0
    for method, plist in gateways.PROVIDERS.items():
        rows = D.query(
            """SELECT provider, COUNT(*) n, SUM(status='success') ok, SUM(amount) amt
               FROM transactions WHERE method=? AND provider IS NOT NULL AND status IN ('success','failed')
               AND created_at>=? GROUP BY provider""", (method, since))
        if not rows:
            continue
        rates = [(r["ok"] or 0) / r["n"] for r in rows if r["n"]]
        n_total = sum(r["n"] for r in rows)
        ok_total = sum((r["ok"] or 0) for r in rows)
        amt_total = sum(r["amt"] or 0 for r in rows)
        if not rates or not n_total:
            continue
        baseline = sum(rates) / len(rates)
        uplift += max(0.0, ok_total / n_total - baseline) * amt_total
    return int(uplift)


def recent(mid, limit=14):
    rows = D.query(
        """SELECT id, amount, method, provider, status, fail_reason, customer_name, risk_score, risk_level, created_at
           FROM transactions WHERE merchant_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?""", (mid, limit))
    return [dict(r) for r in rows]


def merchant_ticket_stats(mid, days=30):
    since = D.fmt(D.utcnow() - timedelta(days=days))
    r = D.query("""SELECT AVG(amount) m, AVG(amount*1.0*amount) e2, COUNT(*) n FROM transactions
                   WHERE merchant_id=? AND status='success' AND created_at>=?""", (mid, since), one=True)
    if not r or not r["n"]:
        return 0, 0
    mean = r["m"] or 0
    var = max(0.0, (r["e2"] or 0) - mean * mean)
    return mean, var ** 0.5


def forecast_for(mid, horizon=14, days=84):
    series = daily_series(mid, days=days, include_today=False)
    # trim leading zero days (before the merchant had any volume)
    while series and series[0]["revenue"] == 0:
        series.pop(0)
    from datetime import date
    hist = [(date.fromisoformat(s["date"]), s["revenue"]) for s in series]
    return fc.forecast(hist, horizon)


_ADVICE = [
    ("insufficient", "Offer UPI or Pay Later as fallback options so customers can switch method instead of abandoning."),
    ("declined", "Enable automatic card retry on a second acquirer and show a clear 'try another card' prompt."),
    ("3-d secure", "Tune step-up rules so only genuinely risky payments get challenged."),
    ("timeout", "Add an automatic reroute to a faster rail when the bank gateway is slow."),
    ("pin", "Show UPI PIN guidance on the checkout and allow one-tap retry."),
    ("server", "Bank outages are transient - AI routing already retries on a healthier rail."),
    ("cancel", "Send an abandoned-payment reminder with the payment link within 15 minutes."),
    ("expired", "Allow the customer to re-send a fresh collect request in one tap."),
    ("limit", "Suggest a split payment or an alternate method for high-value baskets."),
]


def advice_for(reason):
    low = reason.lower()
    for key, text in _ADVICE:
        if key in low:
            return text
    return "Review the failure pattern with your acquirer and offer an alternate method."


def insights(mid):
    out = []
    ov = overview(mid, 7)
    d = ov["delta"].get("success_rate")
    if d is not None and abs(d) >= 0.015:
        if d < 0:
            out.append({"type": "warning", "title": "Success rate dipped",
                        "body": f"7-day success rate is {ov['success_rate'] * 100:.1f}%, down {abs(d) * 100:.1f} pts vs the prior week."})
        else:
            out.append({"type": "success", "title": "Success rate climbing",
                        "body": f"7-day success rate is {ov['success_rate'] * 100:.1f}%, up {d * 100:.1f} pts vs the prior week."})

    for p in provider_health(7):
        if p["status"] == "degraded":
            nominal = gateways.get_provider(p["method"], p["provider"])["prior"]
            out.append({"type": "warning", "title": f"{p['name']} degraded on {p['method_label']}",
                        "body": f"Only {p['success_rate'] * 100:.1f}% success (normally {nominal * 100:.1f}%) over "
                                f"{p['attempts']} attempts. AI routing now sends just {p['share'] * 100:.0f}% of "
                                f"{p['method_label']} traffic there."})
            break

    f = forecast_for(mid, 14)
    if f:
        ch = f["next7_change_pct"]
        out.append({"type": "info" if ch >= 0 else "warning", "title": "Revenue outlook",
                    "body": f"Next 7 days forecast: {_short(f['next7_total'])} ({'+' if ch >= 0 else ''}{ch:.1f}% vs last 7 days), "
                            f"model confidence {f['confidence']:.0f}%."})
        recent_an = [a for a in f["anomalies"] if (local_today() - __import__('datetime').date.fromisoformat(a["date"])).days <= 21]
        if recent_an:
            a = recent_an[-1]
            out.append({"type": "info", "title": f"Anomaly detected on {a['date']}",
                        "body": f"Revenue {'spiked' if a['direction'] == 'spike' else 'dipped'} to {_short(a['value'])} "
                                f"vs an expected {_short(a['expected'])} ({a['z']:+.1f} sigma)."})

    fr = failure_reasons(mid, 14, 1)
    if fr:
        out.append({"type": "info", "title": f"Top failure: {fr[0]['reason']}",
                    "body": f"{fr[0]['count']} payments ({_short(fr[0]['lost'])} at risk). {advice_for(fr[0]['reason'])}"})

    o30 = overview(mid, 30)
    if o30["blocked"]:
        out.append({"type": "success", "title": "Fraud shield active",
                    "body": f"{o30['blocked']} suspicious payments worth {_short(o30['blocked_amt'])} were blocked in the last 30 days."})

    heat = heatmap(mid, 30)
    best = max(((heat[r][c], r, c) for r in range(7) for c in range(24)), default=(0, 0, 0))
    if best[0] > 0:
        day = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][best[1]]
        out.append({"type": "info", "title": "Peak buying window",
                    "body": f"{day}s around {best[2]:02d}:00 IST are your busiest. Schedule campaigns and keep support online then."})
    return out[:7]


def _short(paise):
    r = abs(paise) / 100.0
    if r >= 1e7:
        return f"Rs {r / 1e7:.2f}Cr"
    if r >= 1e5:
        return f"Rs {r / 1e5:.2f}L"
    if r >= 1e3:
        return f"Rs {r / 1e3:.1f}K"
    return f"Rs {r:.0f}"
