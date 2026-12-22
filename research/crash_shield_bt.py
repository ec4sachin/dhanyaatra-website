"""One-off research (22 Dec 2026): would a Crash shield have helped the robot's strategies?
Runs in GitHub Actions from the technofunda-watchlist folder (tw/). Uses the robot's own backtest engine
(strategy.backtest + strategy.portfolio with cash limits) on the Growth list since 2017, and the website's
Crash Risk (scripts/build_crash.py) known on the evening before each buy."""
import json, os, sys
import pandas as pd
sys.path.insert(0, os.path.abspath("src"))
sys.path.insert(0, os.environ["SITE_SCRIPTS"])
import strategy, market, universe   # noqa: E402
import build_crash as bc             # noqa: E402

orig = bc.feed
bc.feed = lambda m, k, v=None: (orig(m, k) if (m == "GET" and k == "liq_hist") else None)
bc.alert_members = lambda o: None
bc.main()
risk = bc.LAST["risk"].dropna()
zones_days = {z: round(float(((risk >= a) & (risk < b))[risk.index >= "2017-01-01"].mean()) * 100, 1)
              for a, b, z in [(0, 25, "Low"), (25, 45, "Watch"), (45, 65, "Caution"), (65, 101, "High")]}


def rk(d):   # Crash Risk known on the evening before the buy day
    s = risk[risk.index < pd.Timestamp(d)]
    return float(s.iloc[-1]) if len(s) else 0.0


RULES = {"now": None,
         "shield": lambda r: 0.5 if 45 <= r < 65 else (0.0 if r >= 65 else 1.0),      # Caution half, High no new buys
         "high_only": lambda r: 0.0 if r >= 65 else 1.0,                                # only High: no new buys
         "soft": lambda r: 0.75 if 45 <= r < 65 else (0.5 if r >= 65 else 1.0)}         # gentler: 3/4 and 1/2
WIN = {"2018-19 smallcap crash": ("2018-01-15", "2019-08-23"), "2020 COVID": ("2020-01-14", "2020-03-24"),
       "2021-22 rate hikes": ("2021-10-18", "2022-06-18"), "2024-25 FII exodus": ("2024-09-26", "2025-03-05"),
       "2026 oil shock": ("2026-01-02", "2026-10-09")}
today = pd.Timestamp.today().strftime("%Y-%m-%d")
cfg = strategy.load_settings()
mood = market.Mood(market.history())
stocks = universe.load_list()
charts, missing = universe.get_charts(stocks)
names = {s: n for s, n, _, _ in stocks}
syms = sorted(charts)
start = min((h["t"][0] for h in charts.values() if h.get("t")), default=today)
first_year = max(int(start[:4]) + 1, int(today[:4]) - 9)
since = f"{first_year}-01-01"
out = {"as_of": today, "since": since, "stocks": len(syms), "zone_days_pct": zones_days, "strategies": {}}
for st in cfg.get("strategies", []):
    if st.get("type") not in strategy.TRADING_TYPES:
        continue
    cap, pct, rank = float(st.get("capital", strategy.DEF_CAPITAL)), float(st.get("pct", strategy.DEF_PCT)), st.get("rank") or strategy.RANK
    base = strategy.size_fn_of(st, mood)
    strategy.SIZE_FN = None
    strategy.set_tf(st)
    keep = strategy.apply_tune(st)
    try:
        trades = strategy.backtest(st, strategy.charts_for(st, charts, today), names, syms, mood=mood)
    finally:
        strategy.set_tf(None)
        strategy.restore_tune(keep)
    res = {}
    for name, rule in RULES.items():
        fn = (lambda d, b=base: b(d) if b else 1.0) if rule is None else (lambda d, b=base, r=rule: (b(d) if b else 1.0) * r(rk(d)))
        p = strategy.portfolio(trades, since, capital=cap, pct=pct, rank=rank, size_fn=fn)
        yrs = {str(y): strategy.portfolio(trades, f"{y}-01-01", f"{y + 1}-01-01", capital=cap, pct=pct, rank=rank, size_fn=fn)["return_pct"]
               for y in range(first_year, int(today[:4]) + 1)}
        wins = {k: strategy.portfolio(trades, a, b, capital=cap, pct=pct, rank=rank, size_fn=fn)["return_pct"] for k, (a, b) in WIN.items()}
        res[name] = {"return_pct": p["return_pct"], "max_drawdown_pct": p["max_drawdown_pct"], "trades": p["trades"],
                     "skipped": p["skipped"], "win_rate": p["win_rate"], "years": yrs, "worst_year": min(yrs.values()),
                     "loss_years": sum(1 for v in yrs.values() if v < 0), "crash_windows": wins}
    # trade quality by zone (all backtest trades, before cash limits)
    byz = {}
    for t in trades:
        if t["entry_date"] < since or t["status"] != "closed":
            continue
        r = rk(t["entry_date"])
        z = "Low" if r < 25 else "Watch" if r < 45 else "Caution" if r < 65 else "High"
        b = byz.setdefault(z, [0, 0, 0.0])
        b[0] += 1
        b[1] += t["pnl"] > 0
        b[2] += (t.get("pnl_pct") or 0)
    res["by_zone"] = {z: {"trades": v[0], "win_rate": round(v[1] / v[0] * 100, 1), "avg_pct": round(v[2] / v[0], 2)} for z, v in byz.items() if v[0]}
    out["strategies"][st["id"]] = {"name": st.get("name"), "results": res}
    print(st["id"], json.dumps({k: (v["return_pct"], v["max_drawdown_pct"]) for k, v in res.items() if k != "by_zone"}), flush=True)
os.makedirs("../out", exist_ok=True)
json.dump(out, open("../out/crash_shield.json", "w"), indent=1)
