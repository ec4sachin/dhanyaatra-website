"""Real Trends data for the public Trends page -> trends.json (run every morning by .github/workflows/update-data.yml).

India breadth: for Nifty 50, Nifty Midcap 150 and Nifty Smallcap 250, the share of the index's stocks whose daily
close is above their own 200-day EMA, for every trading day (history chart) and today (gauge).
  - Stock lists: NSE / niftyindices index constituent files (a saved copy in trends/lists/ is used if NSE is down).
  - Prices: Yahoo Finance daily closes (NSE symbols, .NS).
  - Today's members are used for past dates too (survivorship), so old readings are approximate.
  - A stock counts only once it has 200 days of prices.
  - Daily runs download 3 years of prices and refresh the last 400 days; "--full" rebuilds the whole history.

Liquidity (10 Dec 2026): for each index, the MEDIAN daily traded value (close x volume, Rs crore) of its stocks, with
20-day and 100-day averages: 20-day more than 10% above the 100-day = Rising, more than 10% below = Falling, else Flat.
Read together with price (equal-weight index of the same stocks vs its 50-day EMA) into one signal, plus the share of
traded value in rising stocks over the last 20 days ("money into rising stocks").

Global: 8 signals that move Indian markets, each Positive / Neutral / Negative, from Yahoo daily prices,
plus FII net buying/selling in Indian cash market from NSE (one value a day, summed over the last 20 sessions).
"""
import csv
import io
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = os.path.join(os.path.dirname(__file__), "..")
OUT = os.path.join(ROOT, "trends.json")
LIQ_OUT = os.path.join(ROOT, "liquidity.json")   # full liquidity history for the big chart (loaded only when opened)
LISTS = os.path.join(ROOT, "trends", "lists")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
      "Accept-Language": "en-IN,en;q=0.9"}
INDEXES = [  # key, name, NSE file
    ("small", "Nifty Smallcap 250", "ind_niftysmallcap250list.csv"),
    ("mid", "Nifty Midcap 150", "ind_niftymidcap150list.csv"),
    ("large", "Nifty 50", "ind_nifty50list.csv"),
]
URLS = ("https://niftyindices.com/IndexConstituent/{f}", "https://nsearchives.nseindia.com/content/indices/{f}",
        "https://archives.nseindia.com/content/indices/{f}")
EXTRA_LIST_DIRS = sys.argv[sys.argv.index("--lists") + 1:sys.argv.index("--lists") + 2] if "--lists" in sys.argv else []


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- index members
def parse_list(text):
    out = []
    for row in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items()}
        s = row.get("Symbol")
        if s and row.get("Series", "EQ") in ("EQ", "BE", ""):
            out.append(s)
    return out


def members(fname):
    s = requests.Session()
    s.headers.update(UA)
    s.headers["Referer"] = "https://www.niftyindices.com/indices/equity/broad-based-indices"
    for u in URLS:
        try:
            r = s.get(u.format(f=fname), timeout=30)
            if r.ok and "Symbol" in r.text[:500]:
                syms = parse_list(r.text)
                if len(syms) >= 40:
                    os.makedirs(LISTS, exist_ok=True)
                    with open(os.path.join(LISTS, fname), "w", encoding="utf-8") as f:
                        f.write(r.text)
                    return syms, "NSE"
            log("List", u.format(f=fname), "->", r.status_code)
        except requests.RequestException as e:
            log("List", u.format(f=fname), "failed:", e)
    for d in [LISTS] + EXTRA_LIST_DIRS:
        p = os.path.join(d, fname)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                syms = parse_list(f.read())
            if syms:
                return syms, "saved copy"
    return [], "none"


# ---------------------------------------------------------------- prices
LIQ_FULL = {}   # filled by liquidity() for the index just computed
SB_URL = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SB_KEY = os.getenv("SUPABASE_SERVICE_KEY") or ""


def feed(method, key, value=None):
    """Members-only data in Supabase (table member_feed): liquidity is no longer in the public files."""
    import requests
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
                      data=json.dumps({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":")))
    if r.status_code >= 300:
        raise RuntimeError(f"Supabase save {key}: {r.status_code} {r.text[:200]}")
VOLS = {}   # ticker -> daily volume series, filled by download() (used for liquidity)


def download(tickers, period):
    """{ticker: pd.Series of daily closes}. Downloads in chunks so one bad name or a busy Yahoo does not stop all.
    Daily volumes go to VOLS."""
    import yfinance as yf
    out, chunk = {}, 80
    for k in range(0, len(tickers), chunk):
        part = tickers[k:k + chunk]
        for attempt in range(3):
            try:
                df = yf.download(part, period=period, interval="1d", auto_adjust=False, group_by="ticker",
                                 progress=False, threads=True)
                break
            except Exception as e:  # Yahoo busy: wait and retry
                log("Yahoo download failed:", e)
                df = None
                time.sleep(10 * (attempt + 1))
        if df is None or df.empty:
            continue
        for t in part:
            try:
                c = (df[t] if isinstance(df.columns, pd.MultiIndex) else df)["Close"].dropna()
                c.index = pd.DatetimeIndex(c.index).tz_localize(None).normalize()
                if len(c) > 20:
                    out[t] = c[~c.index.duplicated(keep="last")]
                    try:
                        v = (df[t] if isinstance(df.columns, pd.MultiIndex) else df)["Volume"].dropna()
                        v.index = pd.DatetimeIndex(v.index).tz_localize(None).normalize()
                        VOLS[t] = v[~v.index.duplicated(keep="last")]
                    except (KeyError, TypeError, ValueError, AttributeError):
                        pass
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        time.sleep(2)
    return out


def breadth(closes):
    """{date: % of stocks above their 200-day EMA} for the dates where at least half the stocks have 200 days."""
    if not closes:
        return {}
    df = pd.DataFrame(closes).sort_index()
    df = df[df.index.day_of_week < 5]
    now = datetime.now(IST)
    if now.hour * 60 + now.minute < 15 * 60 + 45:  # during market hours today's candle is not final yet
        df = df[df.index < pd.Timestamp(now.date())]
    df = df.ffill(limit=5)  # a stock with no trade on a day keeps its last close for up to a week
    ema = df.ewm(span=200, adjust=False, min_periods=200).mean()
    ok = ema.notna() & df.notna()
    above = (df > ema) & ok
    n_ok, n_up = ok.sum(axis=1), above.sum(axis=1)
    need = max(10, int(0.5 * df.shape[1]))
    res = (n_up / n_ok * 100).where(n_ok >= need).dropna()
    return {d.strftime("%Y-%m-%d"): round(float(v), 1) for d, v in res.items()}


def liquidity(closes, vols, keep=300):
    """Median daily traded value of the index's stocks (Rs crore), its 20/100-day averages, status and signal."""
    tick = [t for t in closes if t in vols]
    if len(tick) < 10:
        return None
    px = pd.DataFrame({t: closes[t] for t in tick}).sort_index()
    vo = pd.DataFrame({t: vols[t] for t in tick}).reindex(px.index)
    keep_rows = px.index.day_of_week < 5
    now = datetime.now(IST)
    if now.hour * 60 + now.minute < 15 * 60 + 45:  # today's candle is not final during market hours
        keep_rows &= px.index < pd.Timestamp(now.date())
    px, vo = px[keep_rows], vo[keep_rows]
    tv = (px * vo) / 1e7                                    # Rs crore traded per stock per day
    tv = tv.where(tv > 0)
    need = max(10, int(0.5 * len(tick)))
    med = tv.median(axis=1).where(tv.notna().sum(axis=1) >= need).dropna()
    if len(med) < 220:
        return None
    # 50-day vs 200-day (changed 10 Dec 2026: ~60% fewer flips than 20/100, better hit rate in backtest).
    # JSON keys stay a20/a100 so old files and the website keep working.
    a20, a100 = med.rolling(50).mean(), med.rolling(200).mean()
    chg = px.pct_change(fill_method=None)
    upv = tv.where(chg > 0).sum(axis=1)
    dnv = tv.where(chg < 0).sum(axis=1)
    u20, d20 = upv.tail(20).sum(), dnv.tail(20).sum()
    up_share = round(float(u20 / (u20 + d20) * 100), 1) if (u20 + d20) > 0 else None
    # price direction: equal-weight index of the same stocks vs its 50-day EMA
    ew = (1 + chg.clip(-0.2, 0.2).mean(axis=1).fillna(0)).cumprod()
    e50 = ew.ewm(span=50, adjust=False).mean()
    gap = float(ew.iloc[-1] / e50.iloc[-1] - 1) * 100
    price = "up" if gap > 1 else "down" if gap < -1 else "flat"
    r = float(a20.iloc[-1] / a100.iloc[-1] - 1) * 100
    liq = "up" if r > 10 else "down" if r < -10 else "flat"
    sig = {("up", "up"): ("b", "Healthy bull: new money is buying"),
           ("up", "down"): ("a", "Weak rally: prices rise but fewer buyers"),
           ("up", "flat"): ("b", "Uptrend with steady money"),
           ("down", "up"): ("o", "Panic selling: often near a bottom (wait for price to turn up)"),
           ("down", "down"): ("o", "Selling is drying up: often a base forms"),
           ("down", "flat"): ("r", "Downtrend with steady selling")}.get((price, liq), ("n", "Sideways"))
    t = med.tail(keep)
    rd = lambda x: None if x != x else round(float(x), 2)
    ewr = chg.clip(-0.2, 0.2).mean(axis=1)
    LIQ_FULL.clear()   # whole history for liquidity.json: date -> [50-day, 200-day, equal-weight index daily return]
    for d in med.index:
        x20, x100, xr, xm = a20.get(d), a100.get(d), ewr.get(d), med.get(d)
        if x20 == x20 and x100 == x100:
            LIQ_FULL[d.strftime("%Y-%m-%d")] = [rd(x20), rd(x100), None if xr != xr else round(float(xr), 5), rd(xm)]
    return {"d": [d.strftime("%Y-%m-%d") for d in t.index], "m": [rd(x) for x in t],
            "a20": [rd(x) for x in a20.reindex(t.index)], "a100": [rd(x) for x in a100.reindex(t.index)],
            "ratio": round(r, 1), "liq": liq, "price": price, "gap": round(gap, 1), "up20": up_share,
            "sig": sig[0], "say": sig[1], "stocks": int(tv.iloc[-1].notna().sum())}


# ---------------------------------------------------------------- global signals
def sma(s, n):
    return s.rolling(n).mean()


def pct(a, b):
    return (a / b - 1) * 100


def global_signals(px, old):
    """8 signals, each [name, measure, reading, rule, 'b'|'n'|'r'] ('b' Positive, 'n' Neutral, 'r' Negative)."""
    G = []

    def vs200(t, name, rule, invert=False, what="Index vs its 200-DMA"):
        s = px.get(t)
        if s is None or len(s) < 200:
            return [name, what, "—", rule, "n"]
        d = pct(s.iloc[-1], sma(s, 200).iloc[-1])
        st = "n" if abs(d) < 1 else ("b" if (d > 0) != invert else "r")
        return [name, what, f"{'+' if d >= 0 else '−'}{abs(d):.1f}% {'above' if d >= 0 else 'below'}", rule, st]

    G.append(vs200("^GSPC", "S&P 500 trend", "Above = Positive, below = Negative (within 1% = Neutral)"))
    G.append(vs200("^NDX", "Nasdaq-100 trend", "Above = Positive, below = Negative (within 1% = Neutral)"))
    s = px.get("DX-Y.NYB")
    if s is not None and len(s) > 70:
        m = sma(s, 50)
        ch = pct(m.iloc[-1], m.iloc[-11])
        st = "b" if ch < -0.2 else "r" if ch > 0.2 else "n"
        G.append(["US Dollar Index", "50-DMA direction (2 weeks)", f"{'Rising' if ch > 0.2 else 'Falling' if ch < -0.2 else 'Flat'} ({s.iloc[-1]:.1f})",
                  "Falling dollar helps FII flows into India", st])
    else:
        G.append(["US Dollar Index", "50-DMA direction (2 weeks)", "—", "Falling dollar helps FII flows into India", "n"])
    s = px.get("^TNX")
    if s is not None and len(s) > 70:
        now, then = float(s.iloc[-1]), float(s.iloc[-64])
        if now > 20:  # very old Yahoo data was ×10
            now, then = now / 10, then / 10
        ch = now - then
        st = "b" if ch < -0.1 else "r" if ch > 0.1 else "n"
        G.append(["US 10-year yield", "Change over 3 months", f"{'+' if ch >= 0 else '−'}{abs(ch):.2f} pts ({now:.2f}%)",
                  "Falling yields support equities", st])
    else:
        G.append(["US 10-year yield", "Change over 3 months", "—", "Falling yields support equities", "n"])
    G.append(vs200("BZ=F", "Brent crude", "Below helps India, an oil importer", invert=True, what="Price vs 200-DMA"))
    s = px.get("^VIX")
    if s is not None and len(s):
        v = float(s.iloc[-1])
        G.append(["VIX fear gauge", "Level", f"{v:.1f}", "<15 calm, 15–25 normal, >25 fear", "b" if v < 15 else "r" if v > 25 else "n"])
    else:
        G.append(["VIX fear gauge", "Level", "—", "<15 calm, 15–25 normal, >25 fear", "n"])
    G.append(vs200("EEM", "MSCI Emerging Markets", "Above = money flowing to EM", what="EM fund (EEM) vs its 200-DMA"))
    G.append(fii_signal(old))
    return G


def fii_today():
    """(date 'YYYY-MM-DD', FII net ₹ crore) of the latest session from NSE, or None."""
    s = requests.Session()
    s.headers.update(UA)
    s.headers.update({"Accept": "application/json,text/html,*/*", "Referer": "https://www.nseindia.com/reports/fii-dii"})
    try:
        s.get("https://www.nseindia.com/", timeout=30)
        r = s.get("https://www.nseindia.com/api/fiidiiTradeReact", timeout=30)
        rows = r.json() if r.ok else []
        for x in rows:
            if "FII" in str(x.get("category", "")).upper():
                d = datetime.strptime(x["date"], "%d-%b-%Y").strftime("%Y-%m-%d")
                return d, round(float(str(x["netValue"]).replace(",", "")), 2)
        log("NSE FII data: no FII row", str(rows)[:200])
    except (requests.RequestException, ValueError, KeyError) as e:
        log("NSE FII data failed:", e)
    return None


FII_HIST = {}


def fii_signal(old):
    hist = dict((old or {}).get("fii") or {})
    t = fii_today()
    if t:
        hist[t[0]] = t[1]
    keep = sorted(hist)[-60:]
    FII_HIST.clear()
    FII_HIST.update({d: hist[d] for d in keep})
    last = keep[-20:]
    rule = "Net buying supports Indian stocks"
    if not last:
        return ["FII flows to India", "Net buy/sell, last 20 sessions", "—", rule, "n"]
    tot = sum(FII_HIST[d] for d in last)
    reading = f"{'+' if tot >= 0 else '−'}₹{abs(tot):,.0f} Cr" + ("" if len(last) >= 20 else f" ({len(last)} session{'s' if len(last) > 1 else ''} so far{', status from 5' if len(last) < 5 else ''})")
    st = ("b" if tot > 2000 else "r" if tot < -2000 else "n") if len(last) >= 5 else "n"  # status after 5 sessions
    return ["FII flows to India", "Net buy/sell, last 20 sessions", reading, rule + " (±₹2,000 Cr = Neutral)", st]


# ---------------------------------------------------------------- main
def main():
    full = "--full" in sys.argv
    old = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                old = json.load(f)
        except ValueError:
            old = {}
    have_hist = all(((old.get("india") or {}).get(k) or {}).get("d") for k, _, _ in INDEXES)
    period = "max" if (full or not have_hist) else "3y"
    lists, src = {}, {}
    for k, name, fname in INDEXES:
        lists[k], src[k] = members(fname)
        log(f"{name}: {len(lists[k])} stocks ({src[k]})")
    tick = sorted({s + ".NS" for v in lists.values() for s in v})
    log(f"Downloading {len(tick)} stocks, period {period}")
    px = download(tick, period)
    log(f"Got prices for {len(px)} stocks")
    india = {}
    liq_old, liq_cards_old, feed_ok = {}, {}, True
    try:
        liq_old = feed("GET", "liq_hist") or {}
        liq_cards_old = feed("GET", "liq_cards") or {}
    except Exception as e:
        feed_ok = False
        log("Members liquidity: cannot read Supabase:", e)
    if not liq_old and os.path.exists(LIQ_OUT):   # one-time move of the old public file
        try:
            with open(LIQ_OUT, encoding="utf-8") as f:
                liq_old = json.load(f)
        except ValueError:
            liq_old = {}
    liq_cards = {}
    liq_hist = {}
    for k, name, fname in INDEXES:
        cl = {s: px[s + ".NS"] for s in lists[k] if s + ".NS" in px}
        b = breadth(cl)
        prev = ((old.get("india") or {}).get(k) or {})
        series = dict(zip(prev.get("d") or [], prev.get("v") or [])) if period != "max" else {}
        if period != "max" and b:  # refresh only the recent part; older days keep the full-history values
            cut = sorted(b)[-400] if len(b) > 400 else sorted(b)[0]
            series = {d: v for d, v in series.items() if d < cut}
            series.update({d: v for d, v in b.items() if d >= cut})
        else:
            series.update(b)
        if not series:
            log(f"{name}: no breadth computed, keeping old data")
            if prev:
                india[k] = prev
            continue
        ds = sorted(series)
        india[k] = {"name": name, "stocks": len(lists[k]), "priced": len(cl), "list": src[k],
                    "d": ds, "v": [series[d] for d in ds]}
        try:
            lq = liquidity(cl, {s: VOLS[s + ".NS"] for s in lists[k] if s + ".NS" in VOLS})
        except Exception as e:  # liquidity must never stop the breadth data
            log(f"{name}: liquidity failed:", e)
            lq = None
        if lq:
            liq_cards[k] = lq
            po = liq_old.get(k) or {}
            pm = po.get("m") or [None] * len(po.get("d") or [])
            hist = {d: [a, b, r, x] for d, a, b, r, x in zip(po.get("d") or [], po.get("a20") or [], po.get("a100") or [], po.get("r") or [], pm)} if period != "max" else {}
            new = dict(LIQ_FULL)
            if hist and new:   # keep older history, refresh the last 400 days
                cut = sorted(new)[-400] if len(new) > 400 else sorted(new)[0]
                hist = {d: v for d, v in hist.items() if d < cut}
                hist.update({d: v for d, v in new.items() if d >= cut})
            else:
                hist.update(new)
            ds = sorted(hist)
            liq_hist[k] = {"name": name, "d": ds, "a20": [hist[d][0] for d in ds], "a100": [hist[d][1] for d in ds],
                           "r": [hist[d][2] for d in ds], "m": [hist[d][3] if len(hist[d]) > 3 else None for d in ds]}
            log(f"{name}: liquidity {lq['liq']} ({lq['ratio']:+}%), price {lq['price']}, {lq['say']}")
        elif liq_cards_old.get(k):
            liq_cards[k] = liq_cards_old[k]
        if k not in liq_hist and liq_old.get(k):
            liq_hist[k] = liq_old[k]
        log(f"{name}: {len(cl)} priced, {len(ds)} days, latest {ds[-1]} = {series[ds[-1]]}%")
    gp = download(["^GSPC", "^NDX", "DX-Y.NYB", "^TNX", "BZ=F", "^VIX", "EEM"], "2y")
    glob = global_signals(gp, old)
    asof = max([v["d"][-1] for v in india.values() if v.get("d")] or [""])
    out = {"asof": asof, "updated": datetime.now(IST).strftime("%Y-%m-%d %H:%M"), "india": india or old.get("india") or {},
           "global": glob, "global_asof": max([s.index[-1].strftime("%Y-%m-%d") for s in gp.values()] or [""]),
           "fii": FII_HIST}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    log("Wrote trends.json, as of", asof)
    if os.path.exists(LIQ_OUT):
        os.remove(LIQ_OUT)   # liquidity is members-only now: never in the public files
    try:
        if not feed_ok:
            raise RuntimeError("Supabase was not readable at the start")
        if liq_cards:
            feed("POST", "liq_cards", liq_cards)
        if liq_hist:
            feed("POST", "liq_hist", liq_hist)
        log("Saved members liquidity to Supabase:", {k: f"{v['d'][0]}..{v['d'][-1]}" for k, v in liq_hist.items() if v.get("d")})
    except Exception as e:
        log("Members liquidity NOT saved:", e)
        sys.exit(1)   # breadth and global data are saved; this tells the owner on Telegram


if __name__ == "__main__":
    main()
