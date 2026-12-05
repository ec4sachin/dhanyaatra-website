"""Daily charts for the MR list (Monthly Removed) – 4 Dec 2026.

The robot keeps no price history for MR stocks, so this downloads 1 year of daily candles from Yahoo Finance
(NSE code + ".NS", or BSE code + ".BO") and saves them in the same format as the robot's charts
(charts/<code>.json with t, o, h, l, c, v). It also refreshes each MR stock's last price in data.json and adds
the charts to data.json's chart list, so MR stocks open in the stock view just like SP and DT stocks.

Run after build_data.py:  python scripts/build_mr_charts.py [site folder]
If Yahoo is down, yesterday's MR charts stay as they are.
"""
import json
import os
import sys
import time

OUT = sys.argv[1] if len(sys.argv) > 1 else "."


def log(*a):
    print(*a, flush=True)


def tickers_for(r):
    """Yahoo tickers to try for a list row, best first."""
    nse, bse, sym = (r.get("nse") or "").strip(), (r.get("bse") or "").strip(), (r.get("symbol") or "").strip()
    out = []
    if nse:
        out.append(nse + ".NS")
    if bse.isdigit():
        out.append(bse + ".BO")
    if sym.isdigit() and sym + ".BO" not in out:
        out.append(sym + ".BO")
    elif sym and not sym.isdigit() and sym + ".NS" not in out:
        out.append(sym + ".NS")
    return out


def frame_to_chart(df):
    """pandas OHLCV frame -> the robot's chart format, or None when too short."""
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    if len(df) < 30:
        return None
    r2 = lambda x: round(float(x), 2)
    return {"t": [d.strftime("%Y-%m-%d") for d in df.index],
            "c": [r2(x) for x in df["Close"]], "v": [int(x) if x == x else 0 for x in df["Volume"]],
            "o": [r2(x) for x in df["Open"]], "h": [r2(x) for x in df["High"]], "l": [r2(x) for x in df["Low"]]}


def download(tickers):
    """{ticker: DataFrame} with 1 year of daily candles; chunks and retries so one bad name does not stop all."""
    import pandas as pd
    import yfinance as yf
    out = {}
    for k in range(0, len(tickers), 40):
        part = tickers[k:k + 40]
        df = None
        for attempt in range(3):
            try:
                df = yf.download(part, period="1y", interval="1d", auto_adjust=False, group_by="ticker",
                                 progress=False, threads=True)
                break
            except Exception as e:  # Yahoo busy: wait and retry
                log("Yahoo download failed:", e)
                time.sleep(10 * (attempt + 1))
        if df is None or df.empty:
            continue
        for t in part:
            try:
                d = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                d = d.copy()
                d.index = pd.DatetimeIndex(d.index).tz_localize(None).normalize()
                d = d[~d.index.duplicated(keep="last")]
                if d["Close"].notna().sum() >= 30:
                    out[t] = d
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        time.sleep(2)
    return out


def main():
    path = os.path.join(OUT, "data.json")
    data = json.load(open(path))
    mr = (data.get("wl") or {}).get("MR") or []
    if not mr:
        log("No MR stocks – nothing to do")
        return
    cdir = os.path.join(OUT, "charts")
    os.makedirs(cdir, exist_ok=True)
    robot = set(data.get("mr_robot") or [])   # charts the robot now publishes itself (5 Dec 2026)
    want = {r["symbol"]: tickers_for(r) for r in mr if r["symbol"] not in robot}
    got = {}
    try:
        first = download(sorted({t[0] for t in want.values() if t}))
        missing = sorted({t[1] for s, t in want.items() if len(t) > 1 and t[0] not in first})
        second = download(missing) if missing else {}
        for s, ts in want.items():
            for t in ts:
                d = first.get(t) if t in first else second.get(t)
                ch = frame_to_chart(d) if d is not None else None
                if ch:
                    got[s] = ch
                    break
    except Exception as e:  # keep yesterday's charts
        log("MR charts not refreshed:", e)
    for s, ch in got.items():
        json.dump(ch, open(os.path.join(cdir, s + ".json"), "w"), separators=(",", ":"))
    have = set(data.get("charts") or [])
    if not want:
        log("All MR charts come from the robot – no Yahoo download needed")
    for r in mr:
        f = os.path.join(cdir, r["symbol"] + ".json")
        if os.path.exists(f):
            have.add(r["symbol"])
            if r["symbol"] in got:  # today's price for the list row
                r["last_close"] = str(got[r["symbol"]]["c"][-1])
    data["charts"] = sorted(have)
    json.dump(data, open(path, "w"), separators=(",", ":"))
    log(f"MR charts: {len(got)} of {len(mr)} downloaded, {sum(1 for r in mr if r['symbol'] in have)} available")


if __name__ == "__main__":
    main()
