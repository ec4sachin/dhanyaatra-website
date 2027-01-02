"""One-off research (2 Jan 2027): what happened next in each liquidity state (price trend x money flow)?
Reads liq_hist from Supabase (same data the Liquidity cards use), writes research/liq_rules.json + .md.
Same rules as the cards: money flow = 50-day / 200-day median traded value - 1 (>+10% more, <-10% less),
price = equal-weight index vs its 50-day EMA (>+1% up, <-1% down)."""
import json, os, sys, math
import pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
from build_trends import feed

H = feed("GET", "liq_hist")
out, md = {}, ["# What happened next in each liquidity state", ""]
NAME = {"up|up": "Best: new money", "up|flat": "Steady uptrend", "up|down": "Tired rally", "flat": "Wait (sideways)",
        "down|flat": "Falling", "down|down": "Selling drying up", "down|up": "Panic selling"}
# exposure rules being tested (share of capital in the market)
RULES = {"A: full/half/quarter": {"up|up": 1, "up|flat": 1, "up|down": .5, "flat": .5, "down|down": .25, "down|flat": 0, "down|up": 0},
         "B: only green": {"up|up": 1, "up|flat": 1, "up|down": 0, "flat": 0, "down|down": 0, "down|flat": 0, "down|up": 0}}
for k, v in H.items():
    df = pd.DataFrame({"d": pd.to_datetime(v["d"]), "a20": v["a20"], "a100": v["a100"], "r": v["r"]}).dropna(subset=["r"])
    df = df.set_index("d").sort_index()
    ew = (1 + df["r"].clip(-.2, .2)).cumprod()
    gap = (ew / ew.ewm(span=50, adjust=False).mean() - 1) * 100
    ratio = (df["a20"] / df["a100"] - 1) * 100
    price = gap.apply(lambda g: "up" if g > 1 else "down" if g < -1 else "flat")
    liq = ratio.apply(lambda x: "up" if x > 10 else "down" if x < -10 else "flat" if x == x else None)
    st = pd.Series([("flat" if p == "flat" else f"{p}|{l}") if l else None for p, l in zip(price, liq)], index=df.index)
    f21, f63 = ew.shift(-21) / ew - 1, ew.shift(-63) / ew - 1
    # worst fall within the next 63 days
    fut_min = ew[::-1].rolling(63, min_periods=10).min()[::-1].shift(-1)
    dd63 = fut_min / ew - 1
    rows = []
    base63 = f63.dropna()
    for s in NAME:
        m = (st == s)
        n = int(m.sum())
        if n < 20:
            rows.append({"state": s, "days": n}); continue
        a, b, c = f21[m].dropna(), f63[m].dropna(), dd63[m].dropna()
        rows.append({"state": s, "days": n, "share_of_time": round(n / st.notna().sum() * 100, 1),
                     "up_after_3m_pct": round((b > 0).mean() * 100, 1), "avg_1m": round(a.mean() * 100, 2),
                     "avg_3m": round(b.mean() * 100, 2), "avg_worst_fall_3m": round(c.mean() * 100, 2),
                     "fall_10pct_within_3m": round((c < -.10).mean() * 100, 1)})
    # exposure test: hold ew index with rule exposure decided on yesterday's state
    res = {}
    r = df["r"].clip(-.2, .2)
    for rn, rule in {"Always 100%": None, **RULES}.items():
        ex = pd.Series(1.0, index=df.index) if rule is None else st.map(rule).shift(1).fillna(1.0)
        eq = (1 + r * ex).cumprod()
        yrs = (eq.index[-1] - eq.index[0]).days / 365.25
        res[rn] = {"cagr": round((eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1), "max_dd": round((eq / eq.cummax() - 1).min() * 100, 1),
                   "time_in_market": round(ex.mean() * 100)}
    out[k] = {"name": v.get("name", k), "from": str(df.index[0].date()), "to": str(df.index[-1].date()),
              "base_up_after_3m_pct": round((base63 > 0).mean() * 100, 1), "base_avg_3m": round(base63.mean() * 100, 2),
              "states": rows, "rules": res}
    md += [f"## {v.get('name', k)} ({out[k]['from']} to {out[k]['to']})",
           f"All days: index higher 3 months later {out[k]['base_up_after_3m_pct']}% of the time, average {out[k]['base_avg_3m']}%", "",
           "| State | % of time | Higher after 3m | Avg 1m | Avg 3m | Avg worst fall in 3m | 10%+ fall in 3m |", "|---|---|---|---|---|---|---|"]
    for x in rows:
        if "avg_3m" in x:
            md.append(f"| {NAME[x['state']]} | {x['share_of_time']}% | {x['up_after_3m_pct']}% | {x['avg_1m']}% | {x['avg_3m']}% | {x['avg_worst_fall_3m']}% | {x['fall_10pct_within_3m']}% |")
        else:
            md.append(f"| {NAME[x['state']]} | too few days ({x['days']}) | | | | | |")
    md += ["", "| Exposure rule | CAGR | Max drawdown | Time in market |", "|---|---|---|---|"]
    md += [f"| {n} | {q['cagr']}% | {q['max_dd']}% | {q['time_in_market']}% |" for n, q in res.items()] + [""]
os.makedirs("research", exist_ok=True)
json.dump(out, open("research/liq_rules.json", "w"), indent=1)
open("research/liq_rules.md", "w").write("\n".join(md))
print("\n".join(md))
