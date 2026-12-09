"""Tell the website owner when an automatic job fails – 7 Dec 2026.

Called by the GitHub workflows as their last step when something went wrong:
    python scripts/notify_owner.py "<job name>" "<what failed>"
Sends one short Telegram message to every admin (Supabase table "admins") who has connected Telegram, or an email
when they have not. Sent at most once per job per day (kept in alert_log as "fail:<job>:<date>"), so the
5-minute price-alert job cannot flood you. Never stops the workflow itself.
"""
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
import member_alerts as ma  # noqa: E402  (Supabase, Telegram and email helpers)


def main():
    job = (sys.argv[1] if len(sys.argv) > 1 else "A Dhanyaatra job").strip()
    what = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
    run = ""
    if os.getenv("GITHUB_RUN_ID"):
        run = f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/{os.getenv('GITHUB_REPOSITORY')}/actions/runs/{os.getenv('GITHUB_RUN_ID')}"
    today = datetime.now(ma.IST).strftime("%Y-%m-%d")
    key = "fail:" + re.sub(r"[^a-z0-9]+", "-", job.lower()).strip("-") + ":" + today
    if not (ma.SB_URL and ma.SB_KEY):
        ma.log("Supabase not set – cannot find the admin to tell")
        return
    admins = {r["email"].lower() for r in ma.sb_all("admins?select=email") if r.get("email")}
    users = {u: e.lower() for u, e in ma.auth_emails().items()}   # confirmed emails from Supabase Auth only
    ids = [u for u, e in users.items() if e in admins]
    chats = {r["user_id"]: r["chat_id"] for r in ma.sb_all("tg_links?select=user_id,chat_id")}
    done = {r["user_id"] for r in ma.sb_all(f"alert_log?select=user_id&alert_id=eq.{key}")}
    text = (f"⚠️ <b>Dhanyaatra: {ma.html.escape(job)} failed</b>\n"
            f"{ma.html.escape(what) + chr(10) if what else ''}"
            f"{datetime.now(ma.IST):%d %b %Y, %I:%M %p}\n"
            + (f'<a href="{run}">Open the run on GitHub</a>\n' if run else "")
            + "Tell Claude if it fails again. (Only one message per job per day.)")
    html_mail = (f"<p><b>{ma.html.escape(job)} failed</b> on {datetime.now(ma.IST):%d %b %Y, %I:%M %p} (India time).</p>"
                 + (f"<p>{ma.html.escape(what)}</p>" if what else "")
                 + (f'<p><a href="{run}">Open the run on GitHub</a></p>' if run else "")
                 + "<p>Tell Claude if it fails again. You get at most one message per job per day.</p>")
    sent_any = False
    for uid in ids:
        if uid in done:
            continue
        ok = ma.tg_send(chats[uid], text) if uid in chats and ma.TG else False
        via = "telegram"
        if not ok:
            ok, via = ma.send_mail(users[uid], f"⚠️ Dhanyaatra: {job} failed", html_mail), "email"
        if ok:
            sent_any = True
            ma.sb("POST", "alert_log", json={"user_id": uid, "alert_id": key, "symbol": "", "name": job,
                                             "op": "fail", "channels": via})
    if not ids:   # no admin account yet: email the site address instead
        sent_any = ma.send_mail(ma.SMTP["from"] or ma.SMTP["user"], f"⚠️ Dhanyaatra: {job} failed", html_mail)
    ma.log("Owner told" if sent_any else "Owner already told today (or nothing could be sent)")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # a failing notice must never hide the real failure
        ma.log("Could not send the failure notice:", e)
