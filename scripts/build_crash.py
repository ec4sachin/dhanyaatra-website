"""Market Crash indicator for Dhanyaatra members (22 Dec 2026).

Two scores, each 0-100, built from free Yahoo Finance data:
  * Early warning  - 6 signs that showed up BEFORE past Indian crashes while the market was still near its high
                     (overheating, too-hot 1-year gain, credit cracks, smallcaps lagging, India VIX jump, US rate jump).
  * Market stress  - 11 signs of danger right now (India trend/fall/VIX, global trend/VIX/EM, dollar, oil, rupee,
                     US rate jump, yield curve).
  Crash risk = the higher of the two.

Backtest 2004-2026 on the Sensex is recomputed every run and saved with the data, so the page always shows
honest numbers. Members-only: saved to Supabase table member_feed (key "crash"), never to the public files.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

LAST = None
SB_URL = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SB_KEY = os.getenv("SUPABASE_SERVICE_KEY") or ""
TICK = {"sensex": "^BSESN", "nifty": "^NSEI", "ivix": "^INDIAVIX", "spx": "^GSPC", "vix": "^VIX", "dxy": "DX-Y.NYB",
        "tnx": "^TNX", "irx": "^IRX", "brent": "BZ=F", "wti": "CL=F", "hyg": "HYG", "lqd": "LQD", "inr": "INR=X",
        "eem": "EEM"}


def log(*a):
    print(*a, flush=True)


def feed(method, key, value=None):
    if not (SB_URL and SB_KEY):
        raise RuntimeError("SUPABASE_URL / SUPABASE_SERVICE_KEY not set")
    h = {"apikey": SB_KEY, "Content-Type": "application/json"}
    if not SB_KEY.startswith("sb_"):
        h["Authorization"] = f"Bearer {SB_KEY}"
    if method == "GET":
        r = requests.get(f"{SB_URL}/rest/v1/member_feed", params={"key": f"eq.{key}", "select": "value"}, headers=h, timeout=60)
        if r.status_code >= 300:
            raise RuntimeError(f"Supabase read {key}: {r.status_code} {r.text[:200]}")
        rows = r.json()
        return rows[0]["value"] if rows else None
    h["Prefer"] = "resolution=merge-duplicates,return=minimal"
    r = requests.post(f"{SB_URL}/rest/v1/member_feed", headers=h, timeout=120,
                      data=json.dumps({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()},
                                      separators=(",", ":"), allow_nan=False))
    if r.status_code >= 300:
        raise RuntimeError(f"Supabase save {key}: {r.status_code} {r.text[:200]}")


def closes(t):
    import yfinance as yf
    for k in range(3):
        try:
            d = yf.download(t, period="max", auto_adjust=False, progress=False, threads=False)
            if len(d):
                c = d["Close"]
                if isinstance(c, pd.DataFrame):
                    c = c.iloc[:, 0]
                c.index = pd.DatetimeIndex(c.index).tz_localize(None).normalize()
                c = c[~c.index.duplicated(keep="last")].astype(float)
                return c[c > 0].dropna()
        except Exception as e:
            log("Yahoo", t, e)
        time.sleep(5 * (k + 1))
    return pd.Series(dtype=float)


def lin(x, a, b):
    """0 at a, 1 at b (either direction), clipped."""
    return ((x - a) / (b - a)).clip(0, 1)


def ma(s, n):
    return s.rolling(n, min_periods=int(n * .8)).mean()


def smallcap_index():
    """Equal-weight Smallcap 250 index from the members-only liquidity history (r = daily return)."""
    try:
        h = feed("GET", "liq_hist") or {}
        sm = h.get("small") or {}
        r = pd.Series(sm.get("r") or [], dtype=float).fillna(0)
        if len(r) > 300:
            return pd.Series((1 + r).cumprod().values, index=pd.to_datetime(sm["d"]))
    except Exception as e:
        log("Smallcap history not available:", e)
    return None


def main():
    raw = {k: closes(t) for k, t in TICK.items()}
    S = raw["sensex"]
    if len(S) < 3000:
        raise SystemExit("Sensex history missing")
    idx = S.index
    X = {k: v.reindex(idx).ffill(limit=5) for k, v in raw.items() if k != "sensex"}
    oil = X["brent"].combine_first(X["wti"])
    sm = smallcap_index()
    small = sm.reindex(idx).ffill(limit=5) if sm is not None else pd.Series(np.nan, index=idx)

    F = {}
    # Early warning (before crashes)
    F["froth"] = lin(S / ma(S, 200) - 1, 0.10, 0.20)
    F["hot1y"] = lin(S / S.shift(252) - 1, 0.25, 0.45)
    cr = X["hyg"] / X["lqd"]
    F["credit"] = lin(cr / ma(cr, 200) - 1, 0.0, -0.03)
    rel = small / S
    F["smallweak"] = lin(rel / rel.shift(50) - 1, -0.02, -0.08)
    iv = X["ivix"]
    F["vixjump"] = lin(iv / iv.rolling(20).min() - 1, 0.20, 0.50)
    F["yield"] = lin(X["tnx"] - X["tnx"].shift(63), 0.3, 1.0)
    # Market stress (now)
    F["trend"] = (S < ma(S, 200)).astype(float)
    F["drawdown"] = lin(S / S.rolling(252, min_periods=200).max() - 1, -0.05, -0.15)
    F["ivix"] = lin(iv, 16, 28)
    F["spx"] = (X["spx"] < ma(X["spx"], 200)).astype(float)
    F["vix"] = lin(X["vix"], 18, 30)
    F["eem"] = (X["eem"] < ma(X["eem"], 200)).astype(float)
    F["dollar"] = lin(X["dxy"] / X["dxy"].shift(63) - 1, 0.02, 0.07)
    F["oil"] = lin(oil / oil.shift(126) - 1, 0.15, 0.50)
    F["rupee"] = lin(X["inr"] / X["inr"].shift(63) - 1, 0.015, 0.05)
    F["curve"] = lin(X["tnx"] - X["irx"], 0.5, 0.0)
    src = {"credit": X["hyg"], "smallweak": small, "vixjump": iv, "yield": X["tnx"], "ivix": iv, "spx": X["spx"],
           "vix": X["vix"], "eem": X["eem"], "dollar": X["dxy"], "oil": oil, "rupee": X["inr"], "curve": X["irx"]}
    for k, s in src.items():
        F[k] = F[k].where(s.notna())
    F = pd.DataFrame(F)

    WARN = ["froth", "hot1y", "credit", "smallweak", "vixjump", "yield"]
    G = {"India stress": (["trend", "drawdown", "ivix"], .40), "Global risk": (["spx", "vix", "eem"], .30),
         "Money pressure": (["dollar", "oil", "rupee", "yield", "curve"], .30)}
    warn = F[WARN].mean(axis=1, skipna=True) * 100
    parts = pd.DataFrame({g: F[c].mean(axis=1, skipna=True) for g, (c, w) in G.items()})
    wts = pd.Series({g: w for g, (c, w) in G.items()})
    stress = (parts * wts).sum(axis=1) / (parts.notna() * wts).sum(axis=1) * 100
    risk = pd.concat([warn, stress], axis=1).max(axis=1)

    # Backtest 2004+: chance of a 10% fall within 3 months / 20% within 6 months, by zone
    T = idx >= pd.Timestamp("2004-01-01")
    px, rk = S[T], risk[T]
    v = px.values
    n = len(v)
    d63 = np.full(n, np.nan)
    d126 = np.full(n, np.nan)
    for i in range(n - 1):
        d63[i] = v[i + 1:i + 64].min() / v[i] - 1
        if i + 126 < n:
            d126[i] = v[i + 1:i + 127].min() / v[i] - 1
    d63 = pd.Series(d63, index=px.index)
    d126 = pd.Series(d126, index=px.index)
    ok = d126.notna()
    ZONES = [(0, 25, "Low"), (25, 45, "Watch"), (45, 65, "Caution"), (65, 101, "High")]
    stats = {"from": str(px.index[0].date()), "days": int(ok.sum()),
             "base10": round(float((d63[ok] <= -.10).mean()) * 100), "base20": round(float((d126[ok] <= -.20).mean()) * 100),
             "zones": []}
    for a, b, name in ZONES:
        m = ok & (rk >= a) & (rk < b)
        stats["zones"].append({"z": name, "days": round(float(m.mean()) * 100),
                               "p10": round(float((d63[m] <= -.10).mean()) * 100) if m.any() else None,
                               "p20": round(float((d126[m] <= -.20).mean()) * 100) if m.any() else None})

    last = F.index[-1]
    f = F.iloc[-1]

    def val(s, fmt):
        x = s.iloc[-1] if len(s) else np.nan
        return None if pd.isna(x) else fmt(x)

    pc = lambda x: f"{x * 100:+.1f}%"
    info = {
        "froth": ("warn", "Overheated market", "Sensex vs its 200-day average", val(S / ma(S, 200) - 1, pc), "+10% warning, +20% danger"),
        "hot1y": ("warn", "Too-hot 1-year rally", "Sensex 1-year return", val(S / S.shift(252) - 1, pc), "+25% warning, +45% danger"),
        "credit": ("warn", "Credit cracks", "US junk bonds vs safe bonds, vs 200-day average", val(cr / ma(cr, 200) - 1, pc), "below 0% warning, −3% danger"),
        "smallweak": ("warn", "Smallcaps lagging", "Smallcap 250 vs Sensex, last 50 days", val(rel / rel.shift(50) - 1, pc), "−2% warning, −8% danger"),
        "vixjump": ("warn", "Fear waking up", "India VIX vs its 20-day low", val(iv / iv.rolling(20).min() - 1, pc), "+20% warning, +50% danger"),
        "yield": ("warn", "US interest-rate jump", "US 10-year yield, 3-month change", val(X["tnx"] - X["tnx"].shift(63), lambda x: f"{x:+.2f} pts"), "+0.3 warning, +1.0 danger"),
        "trend": ("India stress", "Sensex below 200-day average", "Sensex vs 200-day average", val(S / ma(S, 200) - 1, pc), "below = danger"),
        "drawdown": ("India stress", "Fall from 1-year high", "Sensex vs its 1-year high", val(S / S.rolling(252).max() - 1, pc), "−5% warning, −15% danger"),
        "ivix": ("India stress", "India VIX (fear gauge)", "India VIX level", val(iv, lambda x: f"{x:.1f}"), "16 warning, 28 danger"),
        "spx": ("Global risk", "US market below 200-day average", "S&P 500 vs 200-day average", val(X["spx"] / ma(X["spx"], 200) - 1, pc), "below = danger"),
        "vix": ("Global risk", "US VIX (world fear gauge)", "US VIX level", val(X["vix"], lambda x: f"{x:.1f}"), "18 warning, 30 danger"),
        "eem": ("Global risk", "Emerging markets below 200-day average", "MSCI EM ETF vs 200-day average", val(X["eem"] / ma(X["eem"], 200) - 1, pc), "below = danger"),
        "dollar": ("Money pressure", "Dollar rising fast", "US Dollar Index, 3-month change", val(X["dxy"] / X["dxy"].shift(63) - 1, pc), "+2% warning, +7% danger"),
        "oil": ("Money pressure", "Oil price shock", "Crude oil, 6-month change", val(oil / oil.shift(126) - 1, pc), "+15% warning, +50% danger"),
        "rupee": ("Money pressure", "Rupee falling", "USD/INR, 3-month change (up = weaker rupee)", val(X["inr"] / X["inr"].shift(63) - 1, pc), "+1.5% warning, +5% danger"),
        "curve": ("Money pressure", "US yield curve (recession sign)", "US 10-year minus 3-month yield", val(X["tnx"] - X["irx"], lambda x: f"{x:+.2f} pts"), "+0.5 warning, below 0 danger"),
    }
    factors = []
    for k, (grp, name, what, now, lvl) in info.items():
        s = f.get(k)
        factors.append({"id": k, "g": grp, "n": name, "w": what, "v": now, "l": lvl,
                        "s": None if s is None or pd.isna(s) else round(float(s), 2)})
    cat = lambda x: None if x is None or pd.isna(x) else ("Danger" if x >= 1 else "Warning" if x > 0 else "Normal")
    f5 = F.iloc[-6] if len(F) > 6 else f
    chg = []
    for k, (grp, name, *_r) in info.items():
        a, b = cat(f5.get(k)), cat(f.get(k))
        if a and b and a != b:
            rk = {"Normal": 0, "Warning": 1, "Danger": 2}
            chg.append({"n": name, "a": a, "b": b, "up": rk[b] > rk[a]})
    chg.sort(key=lambda c: (not c["up"], c["n"]))
    g = lambda k: None if pd.isna(f.get(k)) else float(f.get(k))
    mean = lambda ks: (lambda xs: round(sum(xs) / len(xs), 2) if xs else None)([g(k) for k in ks if g(k) is not None])
    tags = {"hot": round(max(g("froth") or 0, g("hot1y") or 0), 2), "credit": g("credit"), "global": mean(["spx", "vix", "eem"]),
            "rates": g("yield"), "dollar": g("dollar"), "oil": g("oil"), "rupee": g("rupee"), "small": g("smallweak"),
            "growth": g("curve")}
    tags = {k: (None if x is None else round(x, 2)) for k, x in tags.items()}

    # weekly history for the chart (Fridays), since 2004
    H = pd.DataFrame({"r": risk, "w": warn, "m": stress, "s": S})[T].resample("W-FRI").last().dropna(subset=["s"])
    hist = {"d": [d.strftime("%Y-%m-%d") for d in H.index], "r": [None if pd.isna(x) else round(float(x), 1) for x in H["r"]],
            "w": [None if pd.isna(x) else round(float(x), 1) for x in H["w"]], "m": [None if pd.isna(x) else round(float(x), 1) for x in H["m"]],
            "s": [round(float(x)) for x in H["s"]]}
    global LAST
    LAST = {"risk": risk, "warn": warn, "stress": stress}   # for research scripts (Crash shield backtest)
    zone = next(z for a, b, z in ZONES if a <= risk.iloc[-1] < b)
    out = {"asof": str(last.date()), "risk": round(float(risk.iloc[-1]), 1), "zone": zone,
           "warn": round(float(warn.iloc[-1]), 1), "stress": round(float(stress.iloc[-1]), 1),
           "groups": {k: (None if pd.isna(x) else round(float(x), 2)) for k, x in parts.iloc[-1].items()},
           "factors": factors, "tags": tags, "stats": stats, "hist": hist, "chg": chg,
           "prev": {"w1": round(float(risk.iloc[-6]), 1), "m1": round(float(risk.iloc[-22]), 1)}}
    alert_members(out)
    feed("POST", "crash", out)
    log("Saved crash indicator", out["asof"], "risk", out["risk"], out["zone"], "warn", out["warn"], "stress", out["stress"])
    log("Backtest", json.dumps(stats))


ZRANK = {"Low": 0, "Watch": 1, "Caution": 2, "High": 3}
DO = {"Low": "Normal conditions again. Follow your normal trading rules.",
      "Caution": "Several warning signs together. Use smaller position sizes (for example half), tighter stop losses, prefer strong SP leaders and keep more cash.",
      "High": "Crash-like conditions. Protect capital first: avoid new smallcap buys, raise cash, keep only the strongest stocks and wait for the market to stabilise."}


def alert_members(out):
    """Telegram + email to members when Crash Risk reaches Caution or High, and when it is back to Low.
    Only on the way up (Caution -> Watch -> Caution does not repeat) and at most once a day. Members can switch it off
    in Profile (dy_profile.cr = false). State is kept in the saved data as out["alert"]."""
    try:
        prev = feed("GET", "crash") or {}
    except Exception as e:
        log("Crash alerts: cannot read last state:", e)
        out["alert"] = out["zone"]
        return
    last = prev.get("alert") or prev.get("zone") or out["zone"]   # first run: no alert, just remember the zone
    z, today = out["zone"], datetime.now(timezone.utc).astimezone().date().isoformat()
    send = None
    if z in ("Caution", "High") and ZRANK[z] > ZRANK.get(last, 0):
        send = "up"
    elif z == "Low" and last in ("Caution", "High"):
        send = "down"
    out["alert"] = z if (send or z == "Low") else last
    out["alert_date"] = prev.get("alert_date")
    if not send or prev.get("alert_date") == out["asof"]:
        return
    out["alert_date"] = out["asof"]
    try:
        import member_alerts as ma
    except Exception as e:
        log("Crash alerts: helpers not available:", e)
        return
    drivers = sorted([f for f in out["factors"] if f.get("s")], key=lambda f: -f["s"])[:4]
    dl = "\n".join(f"• {f['n']}: {f['v']}" for f in drivers) or "• No single sign stands out"
    icon = {"Caution": "🟠", "High": "🔴", "Low": "🟢"}[z]
    head = f"{icon} Market Crash radar: {'Crash Risk is now' if send == 'up' else 'Back to'} {z.upper()} ({out['risk']:.0f}/100)"
    tg = (f"<b>{head}</b>\n\nWhat to do: {DO[z]}\n\n<b>Main signs</b>\n{dl}\n\n"
          f"Early warning {out['warn']:.0f} · Market stress {out['stress']:.0f} · Data of {out['asof']}\n"
          f"Open: {ma.SITE}#home\n<i>For information, not advice. Switch off in Profile → Alerts.</i>")
    rows = "".join(f"<li>{f['n']}: <b>{f['v']}</b></li>" for f in drivers)
    mail = (f"<div style='font-family:Arial,sans-serif;max-width:600px;color:#0f1b2d'><h2 style='margin:0 0 8px'>{head}</h2>"
            f"<p><b>What to do:</b> {DO[z]}</p><p><b>Main signs</b></p><ul>{rows}</ul>"
            f"<p>Early warning {out['warn']:.0f} · Market stress {out['stress']:.0f} · Data of {out['asof']}</p>"
            f"<p><a href='{ma.SITE}#home'>Open the Market Crash radar</a></p>"
            f"<p style='color:#667;font-size:12px'>For information, not advice. You can switch these alerts off in Profile → Alerts and notifications.</p></div>")
    try:
        users = {}
        for r in ma.sb_all("user_data?key=eq.dy_profile&select=user_id,value"):
            users[r["user_id"]] = ma.obj(r.get("value")) or {}
        chats = {r["user_id"]: r["chat_id"] for r in ma.sb_all("tg_links?select=user_id,chat_id")}
        emails = ma.auth_emails()
        aid = f"crash:{out['asof']}:{z}"
        done = {r["user_id"] for r in ma.sb_all(f"alert_log?select=user_id&alert_id=eq.{aid}")}
        n_tg = n_mail = 0
        for uid, pf in users.items():
            if pf.get("cr") is False or uid in done:
                continue
            ch = []
            if ma.TG and uid in chats and ma.tg_send(chats[uid], tg):
                ch.append("telegram"); n_tg += 1
            if emails.get(uid) and ma.send_mail(emails[uid], head, mail):
                ch.append("email"); n_mail += 1
            if ch:
                ma.sb("POST", "alert_log", json={"user_id": uid, "alert_id": aid, "name": "Market Crash radar alert", "channels": " and ".join(ch)},
                      headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})
        log(f"Crash alerts ({z}, {send}): {n_tg} Telegram, {n_mail} email")
    except Exception as e:
        log("Crash alerts failed:", e)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("Crash indicator NOT saved:", e)
        sys.exit(1)
