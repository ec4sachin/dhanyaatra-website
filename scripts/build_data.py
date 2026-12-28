"""Build the website's data files from a checkout of the technofunda-watchlist robot.

Usage:  python scripts/build_data.py <path-to-technofunda-watchlist> <path-to-this-website>
Writes: data.json, sectors.json and charts/*.json in the website folder.
"""
import csv, json, os, shutil, sys

SRC, OUT = sys.argv[1], sys.argv[2]
R = os.path.join(SRC, "data") + "/"


def num(x):
    try:
        return round(float(x), 2)
    except (TypeError, ValueError):
        return None


def load(name, default=None):
    try:
        return json.load(open(R + name))
    except FileNotFoundError:
        return default


def rules():
    """Full marks and pass mark from the robot's config/rules.yaml (13 and 5.9 since 1 Dec 2026)."""
    import re
    out = {"full": 13, "pass": 5.9}
    try:
        txt = open(os.path.join(SRC, "config", "rules.yaml"), encoding="utf-8").read()
        for key, name in (("full", "full_marks"), ("pass", "new_stock_pass")):
            m = re.search(rf"^{name}:\s*([\d.]+)", txt, re.M)
            if m:
                out[key] = float(m.group(1))
    except OSError:
        pass
    return out


sub, fund = load("subsectors.json", {}), load("fundamentals.json", {})
# 1-2 years of daily OHLC used by the backtester and sector math
dates, oh = set(), {}
for f in os.listdir(R + "ohlc"):
    rows = {r["date"]: r for r in csv.DictReader(open(R + "ohlc/" + f))}
    oh[f[:-4]] = rows
    dates |= set(rows)
dates = sorted(dates)
ix = {r["date"]: float(r["close"]) for r in csv.DictReader(open(R + "index_smallcap100.csv"))}
stocks, wl = [], {}
keep = ["symbol", "name", "added_on", "source", "last_close", "ema200", "last_fund_check", "fund_result",
        "marks_detail", "nse", "bse", "ema_basis", "consolidated"]
for L in ("SP", "DT"):
    rows = list(csv.DictReader(open(R + L + ".csv")))
    wl[L] = [{k: r.get(k, "") for k in keep} for r in rows]
    for r in rows:
        c, fd = r["symbol"], fund.get(r["symbol"], {})
        try:
            md = json.loads(r["marks_detail"]) if r["marks_detail"] else []
        except ValueError:
            md = []
        s = {"s": c, "n": r["name"], "l": L, "a": r["added_on"], "src": r["source"], "c": num(r["last_close"]),
             "e": num(r["ema200"]), "m": r["fund_result"], "md": [x[:4] for x in md], "sec": sub.get(c, ["", ""])[0],
             "sub": sub.get(c, ["", ""])[1], "nse": r.get("nse", ""),
             "f": {k: fd.get(k) for k in ("market_cap", "pe", "roce", "roe", "sales_growth_ttm", "profit_growth_ttm",
                                          "debt_to_equity", "promoter_holding", "high_52w", "low_52w")}}
        if c in oh:
            d = oh[c]
            first = next(i for i, x in enumerate(dates) if x in d)
            O, H, Lo, C, last = [], [], [], [], None
            for x in dates[first:]:
                last = d.get(x, last)
                O.append(num(last["open"])); H.append(num(last["high"])); Lo.append(num(last["low"])); C.append(num(last["close"]))
            s.update(o=first, op=O, h=H, lo=Lo, cl=C)
        stocks.append(s)
syms = {r["symbol"] for L in wl for r in wl[L]}
# MR list (Monthly Removed, robot 4 Dec 2026): stocks that failed a monthly review, kept with the reason and checked
# again every month. Shown as a list only (no charts); its stocks are not used by strategies, sectors or backtests.
try:
    wl["MR"] = [{k: r.get(k, "") for k in keep + ["mr_reason", "mr_date", "mr_checked"]}
                for r in csv.DictReader(open(R + "MR.csv"))]
except FileNotFoundError:
    wl["MR"] = []
mrs = {r["symbol"] for r in wl["MR"]}
t, st = load("strategy_trades.json", {}), load("strategies.json", {"strategies": []})
tk = ("strategy", "strategy_name", "symbol", "name", "entry_date", "entry", "qty", "remaining", "stop", "target", "pnl",
      "status", "ltp", "exits", "money", "booked", "signal_low", "days")
sk = ("symbol", "name", "buy_above", "max_open", "stop", "qty", "amount", "range_pct", "risk_pct", "as_of", "add")
ann = load("announcements.json", {}).get("items", {})
cat = load("catalysts.json", {})
data = {
    "dates": dates, "idx": [ix.get(d) for d in dates], "asof": dates[-1],
    "idxhist": [[d, c] for d, c in ix.items() if d >= "2023-11-01"],
    "idxfull": [[d, round(c, 1)] for d, c in ix.items()],
    "stocks": stocks, "wl": wl, "cfg": rules(),
    "open": [{k: x.get(k) for k in tk} for x in t.get("open", [])],
    "closed": [{k: x.get(k) for k in tk} for x in t.get("closed", [])],
    "auto": {"settings": st["strategies"],
             "setups": {k: [{kk: x.get(kk) for kk in sk} for x in v] for k, v in t.get("setups", {}).items()},
             "capital": t.get("capital", {}), "guard": t.get("guard", {}), "mood": t.get("mood", {}),
             "realized": t.get("realized", {})},
    "fund": {k: {kk: vv for kk, vv in v.items() if kk != "sector_path"} for k, v in fund.items() if k in syms or k in mrs},
    "cat": {k: v for k, v in cat.items() if k in syms or k in mrs},
    "ann": {k: v for k, v in ann.items() if k in syms or k in mrs},
}
# stock charts (one file per stock) and sector rotation, as published by the robot's dashboard
cdir = os.path.join(OUT, "charts")
os.makedirs(cdir, exist_ok=True)
src_charts = os.path.join(SRC, "docs", "charts")
have, mr_robot = set(), []
for f in os.listdir(src_charts):
    if f[:-5] in syms:
        shutil.copyfile(os.path.join(src_charts, f), os.path.join(cdir, f))
        have.add(f[:-5])
    elif f[:-5] in mrs:          # robot 5 Dec 2026: MR charts are updated every daily run like SP / DT
        try:
            shutil.copyfile(os.path.join(src_charts, f), os.path.join(cdir, f))
            have.add(f[:-5]); mr_robot.append(f[:-5])
        except OSError:
            pass
for f in os.listdir(cdir):
    if f[:-5] in mrs:            # MR charts the robot does not publish come from scripts/build_mr_charts.py (Yahoo); keep yesterday's
        have.add(f[:-5])
    elif f[:-5] not in syms:
        os.remove(os.path.join(cdir, f))
data["charts"] = sorted(have)
try:   # robot 5 Dec 2026: same-day chart update (3:50 PM) – shown as "charts updated" next to the data date
    data["charts_at"] = (load("last_run.json", {}) or {}).get("charts_at", "")
except Exception:
    data["charts_at"] = ""
data["mr_robot"] = sorted(mr_robot)   # build_mr_charts.py leaves these (the robot's own chart and price)
# Business Overview: sub-sector + sunrise-sector score of each stock (the robot's src/sunrise.py)
try:
    sys.path.insert(0, os.path.join(SRC, "src"))
    import sunrise
    data["biz"] = sunrise.view([r["symbol"] for r in wl["SP"]], [r["symbol"] for r in wl["DT"]], fund)
    if mrs:   # business score for MR stocks too (shown in their Business / Catalyst box)
        mb = sunrise.view([], sorted(mrs), fund).get("stocks", {})
        data["biz"].setdefault("stocks", {}).update({k: v for k, v in mb.items() if k not in data["biz"]["stocks"]})
except Exception as e:  # keep the site working if the robot changes
    print("Business overview not built:", e)
    data["biz"] = {}
# Overall Rank Score of each SP / DT stock (the robot's data/overall_rank.json, 2 Dec 2026)
try:
    rk = load("overall_rank.json", {}) or {}
    data["rank"] = {"as_of": rk.get("as_of"), "weights": rk.get("weights"),
                    "stocks": {k: v for k, v in (rk.get("stocks") or {}).items() if k in syms}}
except Exception as e:
    print("Overall rank not built:", e)
    data["rank"] = {}
# Paper-trading scorecard: the robot's report card (src/report_card.py, 3 Dec 2026) with its daily equity history
try:
    rc = load("report_card.json", {}) or {}
    data["score"] = {"as_of": rc.get("as_of"), "cards": rc.get("cards") or [], "equity": rc.get("equity") or {}}
except Exception as e:
    print("Scorecard not built:", e)
    data["score"] = {}
# Management notes (robot 14 Dec 2026, data/management.json written by Claude): score, promoters, track record, ...
try:
    mg = load("management.json", {}) or {}
    data["mgmt"] = {k: v for k, v in mg.items() if (k in syms or k in mrs) and isinstance(v, dict)}
except Exception as e:
    print("Management notes not built:", e)
    data["mgmt"] = {}
# Fixed-checklist scores (robot 18 Dec 2026): management score v2 (data/mgmt_scores.json), business notes
# (data/business.json) + business quality score (data/biz_scores.json), catalyst score (data/cat_scores.json)
def _scores(name, fields=None):
    try:
        sc = (load(name, {}) or {}).get("scores") or {}
        return {k: ({kk: v.get(kk) for kk in fields} if fields else v) for k, v in sc.items()
                if (k in syms or k in mrs) and isinstance(v, dict)}
    except Exception as e:
        print(name, "not built:", e)
        return {}
data["mgsc"] = _scores("mgmt_scores.json", ("total", "parts", "why", "provisional", "stale"))
data["bzsc"] = _scores("biz_scores.json")
data["ctsc"] = _scores("cat_scores.json")
try:
    bn = load("business.json", {}) or {}
    data["bnote"] = {k: v for k, v in bn.items() if (k in syms or k in mrs) and isinstance(v, dict)}
except Exception as e:
    print("Business notes not built:", e)
    data["bnote"] = {}
# RS scanner (robot 24-28 Dec 2026, data/rs_scan.json): smallcap leaders by 12/52-week percentile rank (rules in rsx['rules'])
try:
    rsx = load("rs_scan.json", {}) or {}
    rk = ("code", "nse", "bse_sym", "name", "mcap", "value_cr", "since", "close", "above_ema_pct", "from_high_pct", "r12", "r52", "rs12", "rs52", "p12", "p52", "score")
    data["rs"] = {**{k: v for k, v in rsx.items() if k not in ("stocks", "dropped", "new_today")},
                  "stocks": [{k: x.get(k) for k in rk} for x in rsx.get("stocks", []) if isinstance(x, dict)]} if rsx.get("as_of") else {}
except Exception as e:
    print("RS scanner skipped:", e)
shutil.copyfile(os.path.join(SRC, "docs", "sectors.json"), os.path.join(OUT, "sectors.json"))
json.dump(data, open(os.path.join(OUT, "data.json"), "w"), separators=(",", ":"))
print(f"data.json: {len(wl['SP'])} SP, {len(wl['DT'])} DT, {len(wl['MR'])} MR, {len(have)} charts, as of {data['asof']}")
