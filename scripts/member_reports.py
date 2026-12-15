"""Dhanyaatra member reports (run every morning by .github/workflows/update-data.yml, after the new data is built).

1. Telegram daily update (members who connected Telegram and ticked "Telegram: every buy and sell"):
   the paper buys and sells in their own account since the last update, and a short summary of their paper
   portfolio and the market. Sent once for each new trading day of data.
2. Weekly email report (members who ticked "Email: weekly performance report"), on Fridays from 4:00 PM (India time):
   buys, exits and profit/loss of the week, the whole paper portfolio, and the market's health.

Each member's trades are worked out exactly like the website does (scripts/../index.html, function book()):
the robot's trades of each strategy the member switched ON, entered while it was ON, sized from the member's
capital × % per trade, skipped when the member's free cash is not enough.
Sent reports are written to the alert_log table (ids "daily:<date>" / "weekly:<week>") so nothing is sent twice.

Secrets: the same as scripts/member_alerts.py (SUPABASE_URL, SUPABASE_SERVICE_KEY, TELEGRAM_BOT_TOKEN, SMTP_*).
"""
import html
import json
import math
import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
import member_alerts as ma  # noqa: E402  (Supabase, Telegram and email helpers)

ROOT = ma.ROOT
SITE = ma.SITE


def load(name):
    try:
        with open(os.path.join(ROOT, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- the member's paper trades (same as the website)
def ranges_of(s):
    r = s.get("ranges") or []
    if r:
        return r
    return [[s["on_since"], None]] if s.get("on") and s.get("on_since") else []


def in_range(rg, d):
    return any(d >= a and (not b or d < b) for a, b in rg)


def mirror(t, s, qmax=None):
    entry = float(t["entry"])
    q = math.floor(float(s["capital"]) * float(s["pct"]) / 100 / entry) if entry > 0 else 0
    if qmax is not None:
        q = min(q, qmax)
    if q < 1:
        return None
    f, left, xs, exits = q / float(t["qty"] or 1), q, t.get("exits") or [], []
    for k, x in enumerate(xs):
        xq = left if (k == len(xs) - 1 and not (t.get("remaining") or 0) > 0) else min(left, math.floor(float(x["qty"]) * f))
        left -= xq
        exits.append({**x, "qty": xq, "pnl": (float(x.get("pnl") or 0) * xq / float(x["qty"])) if x.get("qty") else 0.0})
    return {**t, "qty": q, "remaining": left, "exits": exits, "pnl": sum(x["pnl"] for x in exits)}


def cap_pct(dy_auto):
    """Member's max % of total capital in one stock across all strategies (website default 15, allowed 5–50)."""
    try:
        return min(50.0, max(5.0, float((dy_auto or {}).get("__cap") or 15)))
    except (TypeError, ValueError):
        return 15.0


def settings(D, dy_auto):
    """Strategy settings of one member: the robot's defaults, OFF unless the member switched them on."""
    out = []
    for base in (D.get("auto") or {}).get("settings") or []:
        s = {**base, "on": False, "on_since": "", "ranges": []}
        s.update((dy_auto or {}).get(base["id"]) or {})
        out.append(s)
    order = ["swing", "positional", "switch", "growth_switch"]   # same order as the website (AID)
    return sorted([s for s in out if s.get("id") in order], key=lambda s: order.index(s["id"]))


def book(D, sts, cap=15.0):
    """Same as the website's book(): all switched-on strategies together in date order; one stock never takes more
    than cap % of the member's total capital across strategies (smaller buy, or skipped when under a quarter fits)."""
    trades = (D.get("open") or []) + (D.get("closed") or [])
    st = [{"s": s, "k": k, "rg": ranges_of(s), "cash": float(s["capital"]), "taken": []}
          for k, s in enumerate(x for x in sts if ranges_of(x))]
    cand = [(t, x) for x in st for t in trades if t.get("strategy") == x["s"]["id"] and in_range(x["rg"], t["entry_date"])]
    cand.sort(key=lambda p: (p[0]["entry_date"], p[1]["k"]))
    done = set()

    def settle(d):
        for x in st:
            for m in x["taken"]:
                for k, e in enumerate(m["exits"]):
                    if (id(m), k) not in done and e["date"] <= d:
                        x["cash"] += e["qty"] * float(m["entry"]) + e["pnl"]
                        done.add((id(m), k))

    def held(sym, d):
        return sum(float(m["entry"]) * (m["qty"] - sum(e["qty"] for e in m["exits"] if e["date"] <= d))
                   for x in st for m in x["taken"] if m.get("symbol") == sym)

    for t, x in cand:
        settle(t["entry_date"])
        m = mirror(t, x["s"])
        if not m:
            continue
        entry = float(m["entry"])
        lim = cap / 100 * sum(float(y["s"]["capital"]) for y in st if in_range(y["rg"], t["entry_date"]))
        room = lim - held(t.get("symbol"), t["entry_date"])
        if m["qty"] * entry > room + 1e-6:
            q = math.floor(max(0.0, room) / entry)
            if q < 1 or q < m["qty"] / 4:
                continue
            m = mirror(t, x["s"], q)
        if m["qty"] * entry > x["cash"] + 1e-6:
            continue
        x["cash"] -= m["qty"] * entry
        m["_sname"] = x["s"].get("name") or x["s"]["id"]
        x["taken"].append(m)
    return [m for x in st for m in x["taken"]]


def totals(trades, sts):
    cap = sum(float(s["capital"]) for s in sts if ranges_of(s))
    real = sum(x["pnl"] for t in trades for x in t["exits"])
    op = [t for t in trades if t["remaining"] > 0]
    inv = sum(float(t["entry"]) * t["remaining"] for t in op)
    unr = sum((float(t.get("ltp") or t["entry"]) - float(t["entry"])) * t["remaining"] for t in op)
    return {"capital": cap, "realised": real, "open": len(op), "invested": inv, "unrealised": unr, "total": real + unr}


# ---------------------------------------------------------------- formatting
def inr(v, signed=False):
    s = "−" if v < 0 else ("+" if signed else "")
    v = abs(v)
    if v >= 1e7:
        return f"{s}₹{v / 1e7:.2f} Cr"
    if v >= 1e5:
        return f"{s}₹{v / 1e5:.2f} L"
    n = f"{v:,.0f}"
    if v >= 1000:  # Indian grouping: 12,34,567
        a, b = n.replace(",", "")[:-3], n.replace(",", "")[-3:]
        a = ",".join([a[max(0, i - 2):i] for i in range(len(a), 0, -2)][::-1])
        n = f"{a},{b}"
    return f"{s}₹{n}"


def px(v):
    return f"₹{float(v):,.2f}"


def nice(d):
    return datetime.strptime(d, "%Y-%m-%d").strftime("%d %b %Y")


def market_line(T):
    """'Smallcap 41% Sideways · Health Positive ▲' style lines from trends.json."""
    out = []
    zones = {"small": (55, 75), "mid": (55, 75), "large": (60, 80)}
    for k, lab in (("small", "Smallcap 250"), ("mid", "Midcap 150"), ("large", "Nifty 50")):
        s = ((T.get("india") or {}).get(k)) or {}
        d, v = s.get("d") or [], s.get("v") or []
        if not v:
            continue
        now = v[-1]
        b, c = zones[k]
        zone = "Cautious" if now > c else "Bullish" if now > b else "Sideways" if now >= 40 else "Bearish"
        cut = (datetime.strptime(d[-1], "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")
        j = max([i for i, x in enumerate(d) if x <= cut] or [0])
        ch = now - v[j]
        hl = "Positive ▲" if ch > 2 else "Negative ▼" if ch < -2 else "Flat ▶"
        out.append(f"{lab} {now:.0f}% {zone} · Health {hl}")
    g = T.get("global") or []
    sc = sum(1 if x[4] == "b" else -1 if x[4] == "r" else 0 for x in g)
    if g:
        out.append(f"Global mood {'Positive' if sc >= 3 else 'Negative' if sc <= -3 else 'Neutral'} ({sc:+d} of {len(g)})")
    return out


# ---------------------------------------------------------------- daily Telegram
def daily_message(trades, sts, frm, to, T):
    buys = [t for t in trades if frm < t["entry_date"] <= to]
    sells = [(t, x) for t in trades for x in t["exits"] if frm < x["date"] <= to and x["qty"] > 0]
    tt = totals(trades, sts)
    L = [f"📊 <b>Dhanyaatra daily update</b> · {nice(to)}"]
    if buys:
        L.append("\n🟢 <b>Bought</b>")
        L += [f"• {html.escape(t['name'])} — {t['qty']} @ {px(t['entry'])} <i>({html.escape(t['_sname'])})</i>" for t in buys]
    if sells:
        L.append("\n🔴 <b>Sold</b>")
        L += [f"• {html.escape(t['name'])} — {x['qty']} @ {px(x['price'])}, {html.escape(str(x.get('reason') or 'exit'))} · P&amp;L <b>{inr(x['pnl'], True)}</b>" for t, x in sells]
    if not buys and not sells:
        L.append("\nNo buys or sells in your paper account today.")
    pct = tt["total"] / tt["capital"] * 100 if tt["capital"] else 0
    L.append(f"\n💼 <b>Your paper portfolio</b>\n{tt['open']} open trade{'s' if tt['open'] != 1 else ''} · invested {inr(tt['invested'])}\n"
             f"Open P&amp;L {inr(tt['unrealised'], True)} · Booked {inr(tt['realised'], True)}\n"
             f"<b>Total P&amp;L {inr(tt['total'], True)} ({pct:+.1f}%)</b>")
    ml = market_line(T)
    if ml:
        L.append("\n🌡️ <b>Market</b>\n" + "\n".join(ml))
    L.append(f"\n<a href=\"{SITE}\">Open Dhanyaatra</a> · Paper trades, not advice.")
    return "\n".join(L)


# ---------------------------------------------------------------- weekly email
def weekly_email(name, trades, sts, frm, to, T):
    buys = [t for t in trades if frm < t["entry_date"] <= to]
    sells = [(t, x) for t in trades for x in t["exits"] if frm < x["date"] <= to and x["qty"] > 0]
    wk = sum(x["pnl"] for _, x in sells)
    tt = totals(trades, sts)
    pct = tt["total"] / tt["capital"] * 100 if tt["capital"] else 0
    col = lambda v: "#08814a" if v >= 0 else "#c42b2b"  # noqa: E731
    row = lambda a, b: f"<tr><td style='padding:6px 10px;border-bottom:1px solid #e2e6ee'>{a}</td><td style='padding:6px 10px;border-bottom:1px solid #e2e6ee;text-align:right'>{b}</td></tr>"  # noqa: E731
    bl = "".join(f"<li>{html.escape(t['name'])} — {t['qty']} @ {px(t['entry'])} <span style='color:#667'>({html.escape(t['_sname'])}, {nice(t['entry_date'])})</span></li>" for t in buys) or "<li>No buys this week</li>"
    sl = "".join(f"<li>{html.escape(t['name'])} — {x['qty']} @ {px(x['price'])}, {html.escape(str(x.get('reason') or 'exit'))}: <b style='color:{col(x['pnl'])};white-space:nowrap'>{inr(x['pnl'], True)}</b></li>" for t, x in sells) or "<li>No exits this week</li>"
    ml = "".join(f"<li>{html.escape(x)}</li>" for x in market_line(T))
    body = f"""<div style="font-family:Arial,sans-serif;max-width:600px;color:#0f1b2d">
<div style="background:#0b1f3a;color:#fff;padding:16px 20px;border-radius:10px 10px 0 0"><img src="{SITE.rstrip('/')}/img/icon-192.png" width="30" height="30" alt="" style="vertical-align:middle;border-radius:7px;margin-right:6px"><b style="font-size:20px;vertical-align:middle"><span style="color:#d4a537">Dhan</span>yaatra</b> <span style="color:#d4a537">· weekly report</span><br><span style="color:#c9d3e3;font-size:13px">{nice(frm)} – {nice(to)}</span></div>
<div style="border:1px solid #e2e6ee;border-top:0;padding:16px 20px;border-radius:0 0 10px 10px">
<p>Namaste {html.escape(name or '')},</p>
<p style="font-size:16px"><b>Your week:</b> {len(buys)} buy{'s' if len(buys) != 1 else ''}, {len(sells)} exit{'s' if len(sells) != 1 else ''}, booked P&amp;L <b style="color:{col(wk)}">{inr(wk, True)}</b>.</p>
<table style="border-collapse:collapse;width:100%;font-size:14px">{row('Open trades', tt['open'])}{row('Invested now', inr(tt['invested']))}{row('Open P&amp;L', f"<b style='color:{col(tt['unrealised'])}'>{inr(tt['unrealised'], True)}</b>")}{row('Booked P&amp;L (all time)', f"<b style='color:{col(tt['realised'])}'>{inr(tt['realised'], True)}</b>")}{row('<b>Total P&amp;L</b>', f"<b style='color:{col(tt['total'])}'>{inr(tt['total'], True)} ({pct:+.1f}%)</b>")}</table>
<h3 style="margin:18px 0 6px;font-size:15px">Buys this week</h3><ul style="margin:0;padding-left:20px">{bl}</ul>
<h3 style="margin:14px 0 6px;font-size:15px">Exits this week</h3><ul style="margin:0;padding-left:20px">{sl}</ul>
<h3 style="margin:14px 0 6px;font-size:15px">Market health</h3><ul style="margin:0;padding-left:20px">{ml}</ul>
<p style="margin-top:18px"><a href="{SITE}" style="background:#d4a537;color:#0b1f3a;padding:9px 16px;border-radius:8px;text-decoration:none;font-weight:bold">Open my terminal</a></p>
<p style="color:#667;font-size:12px">Paper (virtual) trades for education, not investment advice. Investments in the securities market are subject to market risks.
To stop these emails: Profile → Alerts and notifications → untick "Email: weekly performance report".</p></div></div>"""
    pl = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"  # noqa: E731
    return f"📈 Your Dhanyaatra week: {pl(len(buys), 'buy')}, {pl(len(sells), 'exit')}, P&L {inr(wk, True)}", body


# ---------------------------------------------------------------- My Wealth: 6-month record reminder
def wealth_reminder(uid, W, mine, chats, emails, today):
    """Remind once a month (Telegram, else email) when the family wealth record is 6+ months old."""
    items, snaps = W.get("items") or [], W.get("snaps") or []
    if not items:
        return
    last = max([s.get("d") or "" for s in snaps] or [""])
    days = (today - datetime.strptime(last, "%Y-%m-%d").date()).days if last else None
    if days is not None and days < 182:
        return
    key = "wremind:" + today.strftime("%Y-%m")
    if key in mine:
        return
    when = f"Your last family wealth record was {days} days ago ({nice(last)})." if last else "You have not saved a family wealth record yet."
    sent = []
    if uid in chats and ma.TG and ma.tg_send(chats[uid], f"💰 <b>My Wealth – time for your 6-month record</b>\n{when}\nUpdate the current values of your family's investments and loans, then click <b>Save 6-month record</b>.\n<a href=\"{SITE}#wealth\">Open My Wealth</a>"):
        sent.append("telegram")
    elif (emails.get(uid) or (None,))[0]:
        body = (f"<div style='font-family:Arial,sans-serif;max-width:560px'><p><b>💰 My Wealth – time for your 6-month record</b></p><p>{html.escape(when)}</p>"
                "<p>Update the current values of your family's investments and loans, then click <b>Save 6-month record</b>, so you can see how your wealth grows.</p>"
                f"<p><a href='{SITE}#wealth' style='background:#d4a537;color:#0b1f3a;padding:9px 16px;border-radius:8px;text-decoration:none;font-weight:bold'>Open My Wealth</a></p></div>")
        if ma.send_mail(emails[uid][0], "💰 Time to update your family wealth record", body):
            sent.append("email")
    if sent:
        ma.sb("POST", "alert_log", json={"user_id": uid, "alert_id": key, "name": "Wealth record reminder", "channels": ",".join(sent)},
              headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})


# ---------------------------------------------------------------- main
def main():
    if not ma.SB_URL or not ma.SB_KEY:
        ma.log("Supabase is not set up. Nothing to do.")
        return
    D, T = load("data.json"), load("trends.json")
    asof = D.get("asof") or ""
    if not asof:
        ma.log("No data.json. Nothing to do.")
        return
    force_weekly = "--weekly" in sys.argv
    now = datetime.now(ma.IST)
    today = now.date()
    weekly = force_weekly or (today.weekday() == 4 and now.hour * 60 + now.minute >= 15 * 60 + 55)  # Friday 4:00 PM run
    wk_to = asof
    wk_from = (datetime.strptime(asof, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
    wk_key = "weekly:" + "%d-W%02d" % datetime.strptime(asof, "%Y-%m-%d").isocalendar()[:2]

    rows = ma.sb_all("user_data?key=in.(dy_profile,dy_auto,dy_wealth)&select=user_id,key,value")
    users = {}
    for r in rows:
        users.setdefault(r["user_id"], {})[r["key"]] = ma.obj(r.get("value"))
    log = {}
    for r in ma.sb_all("alert_log?select=user_id,alert_id&or=(alert_id.like.daily:*,alert_id.like.weekly:*,alert_id.like.wremind:*)"):
        log.setdefault(r["user_id"], set()).add(r["alert_id"])
    chats = {r["user_id"]: r["chat_id"] for r in ma.sb_all("tg_links?select=user_id,chat_id")}
    names = {r["id"]: r.get("name") for r in ma.sb_all("profiles?select=id,name")}
    emails = {u: (e, names.get(u)) for u, e in ma.auth_emails().items()}   # confirmed emails from Supabase Auth only
    sent_d = sent_w = 0
    for uid, u in users.items():
        try:   # one member's broken data must never stop the reports for everyone
            pf, sts = u.get("dy_profile") or {}, settings(D, u.get("dy_auto"))
            wealth_reminder(uid, u.get("dy_wealth") or pf.get("wealth") or {}, log.get(uid, set()), chats, emails, today)
            if not any(ranges_of(s) for s in sts):
                continue  # no strategy ever switched on: nothing to report
            n = pf.get("n") if isinstance(pf.get("n"), list) else []
            tg_on = n[0] if len(n) > 0 else True
            mail_on = n[1] if len(n) > 1 else True
            trades = book(D, sts, cap_pct(u.get("dy_auto")))
            mine = log.get(uid, set())
            # 1. daily Telegram, once per new data date
            if tg_on and uid in chats and ma.TG and ("daily:" + asof) not in mine:
                last = max([k[6:] for k in mine if k.startswith("daily:")] or [""])
                frm = last or (datetime.strptime(asof, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
                if ma.tg_send(chats[uid], daily_message(trades, sts, frm, asof, T)):
                    ma.sb("POST", "alert_log", json={"user_id": uid, "alert_id": "daily:" + asof, "name": "Daily Telegram update",
                                                     "channels": "telegram"}, headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})
                    sent_d += 1
            # 2. weekly email
            if weekly and mail_on and wk_key not in mine:
                em, nm = emails.get(uid, (None, None))
                if em:
                    subj, body = weekly_email(pf.get("name") or nm, trades, sts, wk_from, wk_to, T)
                    if ma.send_mail(em, subj, body):
                        ma.sb("POST", "alert_log", json={"user_id": uid, "alert_id": wk_key, "name": "Weekly email report", "channels": "email"},
                              headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})
                        sent_w += 1
        except Exception as e:
            ma.log("Skipped one member (bad data):", type(e).__name__)
    ma.log(f"Reports: {sent_d} daily Telegram update(s), {sent_w} weekly email(s). Data as of {asof}.")


if __name__ == "__main__":
    main()
