"""Revenue forecasting and anomaly detection (pure Python, no numpy needed).

Model: shrunken multiplicative weekday seasonality x robust linear trend.
  * weekday factors use medians (robust to one-off spikes) and are shrunk toward 1
  * the trend is fitted by least squares, then re-fitted after clipping outliers (winsorising)
  * prediction bands come from a robust residual spread (MAD) blended with the plain std
Days whose residual exceeds 2.5 sigma are reported as anomalies.
"""
import math
import statistics
from datetime import timedelta


def _linfit(ys):
    n = len(ys)
    mx, my = (n - 1) / 2.0, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in range(n))
    sxy = sum((x - mx) * (y - my) for x, y in enumerate(ys))
    b = sxy / sxx if sxx else 0.0
    return my - b * mx, b


def forecast(history, horizon=14):
    """history: list of (date, value) for *complete* days, ascending, no gaps."""
    if len(history) < 14:
        return None
    hist = history[-84:]
    n = len(hist)
    vals = [v for _, v in hist]
    if sum(vals) <= 0:
        return None

    overall = statistics.median(vals) or (sum(vals) / n)
    by_dow = {d: [] for d in range(7)}
    for dt, v in hist:
        by_dow[dt.weekday()].append(v)
    raw = {d: ((statistics.median(x) / overall) if x else 1.0) for d, x in by_dow.items()}
    raw = {d: 1 + 0.7 * (f - 1) for d, f in raw.items()}          # shrink toward 1
    norm = sum(raw.values()) / 7.0
    factor = {d: min(1.8, max(0.5, f / norm)) for d, f in raw.items()}

    deseason = [v / factor[dt.weekday()] for dt, v in hist]
    window = deseason[-45:]
    offset = n - len(window)
    a, b = _linfit(window)
    for _ in range(2):                                              # winsorise outliers, refit
        res = [y - (a + b * x) for x, y in enumerate(window)]
        s = math.sqrt(sum(r * r for r in res) / max(1, len(res) - 2))
        clipped = [min(max(y, (a + b * x) - 2 * s), (a + b * x) + 2 * s) for x, y in enumerate(window)]
        a, b = _linfit(clipped)

    def level(i):
        return a + b * (i - offset)

    fitted = [max(0.0, level(i) * factor[dt.weekday()]) for i, (dt, _) in enumerate(hist)]
    resid = [v - f for (_, v), f in zip(hist, fitted)]
    std = math.sqrt(sum(r * r for r in resid) / max(1, n - 2))
    med = statistics.median(resid)
    mad_sigma = 1.4826 * statistics.median([abs(r - med) for r in resid])
    sigma = max(mad_sigma, 0.6 * std)
    wape = sum(abs(r) for r in resid) / max(sum(vals), 1)

    anomalies = []
    if sigma > 0:
        for (dt, v), f, r in zip(hist, fitted, resid):
            z = r / sigma
            if abs(z) >= 2.5:
                anomalies.append({"date": dt.isoformat(), "value": round(v), "expected": round(f),
                                  "z": round(z, 1), "direction": "spike" if z > 0 else "dip"})

    # Damped-trend projection: anchor on a blend of the fitted end-level and the recent average,
    # and let the slope fade out (phi < 1) so we don't extrapolate noise indefinitely.
    base = 0.5 * level(n - 1) + 0.5 * (sum(deseason[-10:]) / 10.0)
    phi, cum = 0.96, 0.0
    last = hist[-1][0]
    out = []
    for h in range(1, horizon + 1):
        dt = last + timedelta(days=h)
        cum += phi ** h
        val = max(0.0, (base + b * cum) * factor[dt.weekday()])
        w = 1.28 * sigma * (1 + 0.04 * h)
        out.append({"date": dt.isoformat(), "value": round(val), "lo": round(max(0.0, val - w)), "hi": round(val + w)})

    last7 = sum(vals[-7:])
    next7 = sum(p["value"] for p in out[:7])
    mean_level = (a + b * (n - 1 - offset)) or 1.0
    return {
        "history": [{"date": dt.isoformat(), "value": round(v)} for dt, v in hist],
        "fitted": [round(f) for f in fitted],
        "forecast": out,
        "anomalies": anomalies[-8:],
        "weekly_growth_pct": round(b * 7 / mean_level * 100, 1),
        "next7_total": next7,
        "last7_total": round(last7),
        "next7_change_pct": round((next7 - last7) / last7 * 100, 1) if last7 else 0.0,
        "confidence": round(max(0.0, min(99.0, 100 - wape * 100)), 1),
        "dow_factors": [round(factor[d], 2) for d in range(7)],
    }
