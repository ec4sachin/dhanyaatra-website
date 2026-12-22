"""Dhanyaatra member alerts robot (runs every 5 minutes from .github/workflows/member-alerts.yml).

1. Telegram linking: a member presses "Connect Telegram" on the website, which opens the bot with a one-time code
   (t.me/<bot>?start=<code>). Here we read the bot's new messages, find the member whose profile has that code,
   and save their chat in the tg_links table.
2. Price alerts (market hours only): read every member's alerts from Supabase, get live prices (Yahoo 1-minute
   bars, including the high/low since the alert was made, so a quick touch is not missed), and send each alert
   that is reached by Telegram and/or email. Sent alerts are written to alert_log so they are never sent twice.

Secrets (GitHub → Settings → Secrets and variables → Actions):
  SUPABASE_URL, SUPABASE_SERVICE_KEY      required (service_role key: never put it in the website)
  TELEGRAM_BOT_TOKEN                      for Telegram (from @BotFather)
  SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM   for email (for Gmail: smtp.gmail.com, 465, an App Password)
"""
import html
import json
import os
import re
import smtplib
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from email.utils import formataddr

import requests

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = os.path.join(os.path.dirname(__file__), "..")
SITE = os.getenv("SITE_URL", "https://ec4sachin.github.io/dhanyaatra-website/")

SB_URL = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SB_KEY = os.getenv("SUPABASE_SERVICE_KEY") or ""
TG = os.getenv("TELEGRAM_BOT_TOKEN") or ""
SMTP = {k: os.getenv("SMTP_" + k.upper()) or "" for k in ("host", "port", "user", "pass", "from")}


def log(*a):
    msg = " ".join(str(x) for x in a)
    for secret in (SB_KEY, TG, SMTP["pass"]):
        if secret:
            msg = msg.replace(secret, "***")
    print(msg, flush=True)


# ---------------------------------------------------------------- Supabase (service key, server side only)
def sb(method, path, **kw):
    h = {"apikey": SB_KEY, "Content-Type": "application/json"}
    if not SB_KEY.startswith("sb_"):  # legacy service_role JWT also goes in Authorization; new sb_secret_ keys only in apikey
        h["Authorization"] = f"Bearer {SB_KEY}"
    h.update(kw.pop("headers", {}))
    r = requests.request(method, f"{SB_URL}/rest/v1/{path}", headers=h, timeout=30, **kw)
    if r.status_code >= 300:
        raise RuntimeError(f"Supabase {method} {path.split('?')[0]}: {r.status_code} {r.text[:200]}")
    return r.json() if r.text else None


def auth_emails():
    """{user id: email} for members with a CONFIRMED email, from Supabase Auth (members cannot change it there).
    Security fix 9 Dec 2026: emails are no longer read from the profiles table, which members can edit."""
    out, page = {}, 1
    h = {"apikey": SB_KEY}
    if not SB_KEY.startswith("sb_"):
        h["Authorization"] = f"Bearer {SB_KEY}"
    try:
        while page < 200:
            r = requests.get(f"{SB_URL}/auth/v1/admin/users", params={"page": page, "per_page": 1000}, headers=h, timeout=30)
            if r.status_code >= 300:
                raise RuntimeError(f"{r.status_code} {r.text[:150]}")
            users = (r.json() or {}).get("users") or []
            for u in users:
                if u.get("email") and u.get("email_confirmed_at"):
                    out[u["id"]] = u["email"].strip()
            if len(users) < 1000:
                return out
            page += 1
    except (requests.RequestException, ValueError, RuntimeError) as e:
        log("Could not read member emails from Supabase Auth, using profiles instead:", e)
        # safe once supabase/security-2026-12.sql is run (members can no longer change profiles.email)
        return {r["id"]: r["email"].strip() for r in sb_all("profiles?select=id,email") if r.get("email")}
    return out


SYM_OK = re.compile(r"[A-Za-z0-9&\-]{1,20}")


def obj(v):
    """Member data must be a JSON object; anything else (a list, a number) is treated as empty."""
    return v if isinstance(v, dict) else {}


def sb_all(path):
    out, start = [], 0
    while True:
        rows = sb("GET", path, headers={"Range-Unit": "items", "Range": f"{start}-{start + 999}"})
        out += rows or []
        if not rows or len(rows) < 1000:
            return out
        start += 1000


# ---------------------------------------------------------------- Telegram
def tg_call(method, **data):
    try:
        r = requests.post(f"https://api.telegram.org/bot{TG}/{method}", json=data, timeout=30).json()
        if not r.get("ok"):
            log(f"Telegram {method} error:", str(r)[:200])
        return r
    except (requests.RequestException, ValueError) as e:
        log(f"Telegram {method} failed:", e)
        return {"ok": False}


def tg_send(chat_id, text):
    return bool(tg_call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
                        disable_web_page_preview=True).get("ok"))


def tg_photo(chat_id, path, caption):
    """Alert with a small green / red triangle picture; plain message if the picture cannot be sent."""
    try:
        with open(path, "rb") as f:
            r = requests.post(f"https://api.telegram.org/bot{TG}/sendPhoto", timeout=30, files={"photo": f},
                              data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}).json()
        if r.get("ok"):
            return True
        log("Telegram sendPhoto error:", str(r)[:200])
    except (OSError, requests.RequestException, ValueError) as e:
        log("Telegram sendPhoto failed:", e)
    return tg_send(chat_id, caption)


def link_telegram(profiles):
    """Read /start <code> messages and connect each member's Telegram chat."""
    if not TG:
        return
    upd = tg_call("getUpdates", timeout=0, allowed_updates=["message"])
    items = upd.get("result") or []
    if not items:
        return
    by_code, now_ms = {}, datetime.now(timezone.utc).timestamp() * 1000
    for p in profiles:
        v = obj(p.get("value"))
        code = str(v.get("tg_code") or "")
        try:   # security fix 9 Dec 2026: a code works only for 30 minutes after "Connect Telegram" was opened
            fresh = 0 <= now_ms - float(v.get("tg_ts") or 0) <= 30 * 60 * 1000
        except (TypeError, ValueError):
            fresh = False
        if len(code) >= 8 and fresh:
            by_code[code] = p["user_id"]
    try:
        _link_items(items, by_code)
    finally:   # always mark these messages as read, so nothing is answered twice
        tg_call("getUpdates", offset=items[-1]["update_id"] + 1, timeout=0)


def _link_items(items, by_code):
    for u in items:
        m = u.get("message") or {}
        chat, text = m.get("chat") or {}, (m.get("text") or "").strip()
        if chat.get("type") != "private":
            continue
        if text.startswith("/start"):
            code = text[6:].strip()
            uid = by_code.pop(code, None) if code else None
            if uid:
                sb("POST", "tg_links?on_conflict=user_id", json={"user_id": uid, "chat_id": chat["id"],
                   "username": (m.get("from") or {}).get("username"), "linked_at": datetime.now(timezone.utc).isoformat()},
                   headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
                tg_send(chat["id"], "✅ <b>Dhanyaatra connected.</b>\nYour price alerts will come here. "
                                    "To stop, use Profile → Alerts and notifications → Disconnect on the website.")
                log("Linked a Telegram chat")
            else:
                tg_send(chat["id"], ("This link has expired. Open " if code else "Namaste 🙏 To get your Dhanyaatra alerts here, log in at ")
                        + f"<a href=\"{SITE}\">Dhanyaatra</a> → Profile → <b>Connect Telegram</b>"
                        + (" again for a new link (links work for 30 minutes)." if code else "."))
        elif text:
            tg_send(chat["id"], "This bot only sends your Dhanyaatra price alerts. Set alerts on the website: "
                                f"<a href=\"{SITE}\">Dhanyaatra</a>.")


# ---------------------------------------------------------------- email
def send_mail(to, subject, body_html):
    if not (SMTP["host"] and SMTP["user"] and SMTP["pass"] and to):
        return False
    to = str(to).strip()
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", to):
        return False
    msg = MIMEText(body_html, "html", "utf-8")
    msg["Subject"], msg["To"] = re.sub(r"[\r\n]+", " ", str(subject))[:150], to
    msg["From"] = formataddr(("Dhanyaatra Alerts", SMTP["from"] or SMTP["user"]))
    try:
        port = int(SMTP["port"] or 465)
        if port == 465:
            with smtplib.SMTP_SSL(SMTP["host"], port, context=ssl.create_default_context(), timeout=30) as s:
                s.login(SMTP["user"], SMTP["pass"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(SMTP["host"], port, timeout=30) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(SMTP["user"], SMTP["pass"])
                s.send_message(msg)
        return True
    except Exception as e:  # never let one bad email stop the robot
        log("Email failed:", type(e).__name__, e)
        return False


# ---------------------------------------------------------------- prices
# NSE trading holidays that are already announced (NSE circular NSE/FAOP/71777, 12 Dec 2025, plus later additions).
# Add next year's list when NSE publishes its circular. Unlisted holidays are still caught by nse_traded_today().
NSE_HOLIDAYS = {"2026-12-25"}


def nse_traded_today(now):
    """True if the Nifty 50 has traded today (India time). Catches holidays and special closures that are not in the
    list above. If Yahoo cannot be reached, assume the market is open, so alerts are never wrongly stopped."""
    try:
        import pandas as pd
        import yfinance as yf
        d = yf.download("^NSEI", period="1d", interval="1m", auto_adjust=False, progress=False, threads=False)
        if d is None or d.empty:
            return now.hour * 60 + now.minute < 9 * 60 + 30   # no bars yet just after the open
        last = pd.DatetimeIndex(d.index)[-1]
        last = last.tz_convert(IST) if last.tzinfo else last.tz_localize("UTC").tz_convert(IST)
        return last.date() == now.date()
    except Exception as e:
        log("Holiday check skipped:", type(e).__name__)
        return True


def market_open(now):
    t = now.hour * 60 + now.minute
    if not (now.weekday() < 5 and 9 * 60 + 15 <= t <= 15 * 60 + 35) or now.strftime("%Y-%m-%d") in NSE_HOLIDAYS:
        return False
    if t >= 9 * 60 + 25 and not nse_traded_today(now):
        log("NSE holiday or closure today (no Nifty trades): prices not checked.")
        return False
    return True


def tickers():
    """symbol -> Yahoo ticker, from the website's watchlist data."""
    out = {}
    try:
        with open(os.path.join(ROOT, "data.json"), encoding="utf-8") as f:
            d = json.load(f)
        for lst in (d.get("wl") or {}).values():
            for r in lst:
                s, nse = str(r.get("symbol") or ""), str(r.get("nse") or "").strip()
                out[s] = r.get("yahoo_override") or (f"{nse}.NS" if nse else f"{s}.BO" if s.isdigit() else f"{s}.NS")
    except (OSError, ValueError) as e:
        log("data.json not readable:", e)
    return out


def live_prices(symbols, now, test=False):
    """{symbol: {"price": last, "bars": [(time, high, low), ...]}} from today's Yahoo 1-minute bars.
    Only fresh prices count (newest bar under 20 minutes old), so yesterday's close never sends an alert."""
    import pandas as pd
    import yfinance as yf
    tick = tickers()
    tk = {s: tick.get(s) or (f"{s}.BO" if s.isdigit() else f"{s}.NS") for s in symbols}
    out = {}
    if not tk:
        return out
    data = yf.download(sorted(set(tk.values())), period="5d" if test else "1d", interval="1m", auto_adjust=False,
                       group_by="ticker", progress=False, threads=True)
    for s, t in tk.items():
        try:
            df = data[t] if isinstance(data.columns, pd.MultiIndex) else data
            df = df.dropna(subset=["Close"])
            if df.empty:
                continue
            idx = pd.DatetimeIndex(df.index)
            idx = (idx.tz_localize("UTC") if idx.tz is None else idx).tz_convert(IST)
            if not test and (idx[-1].date() != now.date() or now - idx[-1].to_pydatetime() > timedelta(minutes=20)):
                continue
            if test:  # test run: the latest price only (market may be closed)
                out[s] = {"price": round(float(df["Close"].iloc[-1]), 2), "bars": []}
                continue
            out[s] = {"price": round(float(df["Close"].iloc[-1]), 2),
                      "bars": [(ts.to_pydatetime(), float(h), float(l)) for ts, h, l in zip(idx, df["High"], df["Low"])]}
        except (KeyError, TypeError, ValueError, AttributeError):
            pass
    # Stocks Yahoo has no 1-minute bars for (many BSE-only small caps): use the price on the Screener page
    # (from 9:20 AM, when Screener shows today's price; any time in a test run)
    if test or now.hour * 60 + now.minute >= 9 * 60 + 20:
        import time
        sess, start = requests.Session(), time.time()
        for s in symbols:
            if s in out:
                continue
            if time.time() - start > 150:
                log("Screener price lookups stopped (time limit); the rest are checked next run")
                break
            p = screener_price(sess, s)
            if p:
                out[s] = {"price": p, "bars": []}
            time.sleep(1)
    return out


def screener_price(sess, sym):
    import re
    try:
        r = sess.get(f"https://www.screener.in/company/{sym}/", timeout=30, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
            "Accept-Language": "en-IN,en;q=0.9"})
        if r.status_code != 200:
            return None
        m = re.search(r"Current Price\s*</span>.{0,400}?<span class=\"number\">([\d,.]+)</span>", r.text, re.S)
        return round(float(m.group(1).replace(",", "")), 2) if m else None
    except (requests.RequestException, ValueError):
        return None


def since(a):
    try:
        t = datetime.fromisoformat(str(a.get("created_ts")).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def chart_link(sym):
    return f"https://www.screener.in/company/{sym}/#chart" if sym.isdigit() else \
        f"https://www.tradingview.com/chart/?symbol=NSE%3A{sym}"


# ---------------------------------------------------------------- main
def main():
    if not SB_URL or not SB_KEY:
        log("Supabase is not set up (SUPABASE_URL / SUPABASE_SERVICE_KEY secrets). Nothing to do.")
        return
    now = datetime.now(IST)
    profiles = sb_all("user_data?key=eq.dy_profile&select=user_id,value")
    link_telegram(profiles)
    test_email = (os.getenv("TEST_EMAIL") or "").strip().lower()
    if not (market_open(now) or "--force" in sys.argv or test_email):
        log("Market closed: Telegram links checked, prices not checked.")
        return
    sent = {(r["user_id"], r["alert_id"]) for r in sb_all("alert_log?select=user_id,alert_id")}
    chats = {r["user_id"]: r["chat_id"] for r in sb_all("tg_links?select=user_id,chat_id")}
    emails = auth_emails()
    if test_email:  # test run for one member only, using the latest price even when the market is closed
        keep = {u for u, e in emails.items() if (e or "").lower() == test_email}
        profiles = [p for p in profiles if p["user_id"] in keep]
        log(f"TEST run for one member ({len(profiles)} found), latest price used.")
    todo = []
    for p in profiles:
        v = obj(p.get("value"))
        al = v.get("alerts") if isinstance(v.get("alerts"), list) else []
        for a in al[:50]:   # at most 50 alerts per member
            if not isinstance(a, dict) or a.get("status") != "active" or not a.get("id") or (p["user_id"], a["id"]) in sent:
                continue
            if not isinstance(a.get("sym"), str) or not SYM_OK.fullmatch(a["sym"]) or a.get("op") not in ("above", "below"):
                continue
            try:
                if float(a.get("price")) <= 0:
                    continue
            except (TypeError, ValueError):
                continue
            todo.append((p["user_id"], v, a))
    if not todo:
        log("No active alerts.")
        return
    px = live_prices(sorted({a["sym"] for _, _, a in todo}), now, test=bool(test_email))
    fired = 0
    for uid, v, a in todo:
        info = px.get(a["sym"])
        if not info:
            continue
        p, t0 = info["price"], since(a)
        bars = [b for b in info["bars"] if b[0] > t0] if t0 else info["bars"][-1:]
        hi, lo = max([b[1] for b in bars] + [p]), min([b[2] for b in bars] + [p])
        touched = hi if a.get("op") == "above" else lo
        target = float(a.get("price") or 0)
        if not ((a.get("op") == "above" and touched >= target) or (a.get("op") == "below" and touched <= target)):
            continue
        name, sym = str(a.get("name") or a["sym"])[:80], a["sym"]
        word = "at or above" if a.get("op") == "above" else "at or below"
        up = a.get("op") == "above"
        arrow = "🟢⬆️" if up else "🔴⬇️"   # green for an up move, red for a down move
        col = "#08814a" if up else "#c42b2b"
        extra = f" (touched ₹{touched:g})" if abs(touched - p) > 1e-9 else ""
        channels = []
        if v.get("alTg", True) and chats.get(uid) and TG:
            if tg_send(chats[uid], f"🔔 <b>PRICE ALERT</b> {arrow}\n<b>{html.escape(name)}</b> ({sym}) is {word} ₹{target:g}{extra}\n"
                                   f"Price now: <b>₹{p:g}</b>  ·  <a href=\"{chart_link(sym)}\">📈 Chart</a>  ·  <a href=\"{SITE}\">Dhanyaatra</a>"):
                channels.append("telegram")
        if v.get("alMail", True) and emails.get(uid):
            body = (f"<p>🔔 <b>Price alert</b> <span style=\"color:{col};font-weight:700;font-size:18px\">{'▲ UP' if up else '▼ DOWN'}</span></p>"
                    f"<p><b>{html.escape(name)}</b> ({sym}) is <span style=\"color:{col};font-weight:700\">{word} ₹{target:g}</span>{extra}.<br>"
                    f"Price now: <b>₹{p:g}</b> · {now.strftime('%d %b %Y, %I:%M %p')} IST</p>"
                    f"<p><a href=\"{chart_link(sym)}\">Open chart</a> · <a href=\"{SITE}\">Open Dhanyaatra</a></p>"
                    "<p style=\"color:#667;font-size:12px\">You set this alert on Dhanyaatra. Investments in the securities market "
                    "are subject to market risks. To stop email alerts: Profile → Alerts and notifications.</p>")
            if send_mail(emails[uid], f"🔔 {'🟢' if up else '🔴'} {name} {word} ₹{target:g} — now ₹{p:g}", body):
                channels.append("email")
        if not channels:
            continue  # nothing delivered: try again on the next run
        sent.add((uid, a["id"]))
        try:   # an error here must not stop the other alerts (and must not crash after sending)
            sb("POST", "alert_log", json={"user_id": uid, "alert_id": a["id"], "symbol": sym, "name": name, "op": a.get("op"),
                                           "price": target, "hit_price": p, "channels": ",".join(channels)},
               headers={"Prefer": "resolution=ignore-duplicates,return=minimal"})
        except RuntimeError as e:
            log("Alert sent but not logged:", e)
        fired += 1
    log(f"Checked {len(todo)} alert(s), sent {fired}.")


if __name__ == "__main__":
    main()
