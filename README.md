# Dhanyaatra website

**Dhan** (wealth) + **Yaatra** (journey): the TechnoFunda learning site and member trading terminal.

- Public pages: About, Learning, Trends, Pricing.
- Members (after login): Home, Portfolio terminal (Trades, SP & DT watchlists with stock cards, Strategy with auto trading and backtests, Sector rotation) and Profile (details, alerts, security, subscription and fee history).
- Data comes from the [technofunda-watchlist](https://github.com/ec4sachin/technofunda-watchlist) robot and is refreshed every weekday by `.github/workflows/update-data.yml`.

## Two ways to run it

| Mode | When | Login |
|---|---|---|
| **Demo** | `config.js` is empty (as committed) | Any email and password opens a demo account. Nothing is saved online. |
| **Real accounts** | `config.js` has your Supabase URL and key | Real sign-up, log-in, Google sign-in, password change and account delete. Each member's profile, alerts, strategy settings, saved strategies and positions are stored separately and privately. |

## Set up real accounts for testing (about 20 minutes, free)

1. **Create a Supabase project:** go to [supabase.com](https://supabase.com) → sign in with GitHub → **New project** → name `dhanyaatra`, region **Mumbai (ap-south-1)**, choose a database password → Create.
2. **Create the tables:** in the project open **SQL Editor** → **New query** → paste everything from `supabase/schema.sql` → **Run**. It should say "Success".
3. **Copy the keys:** **Project Settings → API**. Copy the **Project URL** and the **anon public** key into `config.js`, then commit.
   The anon key is meant to be public; the rules in `schema.sql` make sure every member can see only their own data. Never put the **service_role** key in this repository.
4. **Set the site address:** **Authentication → URL Configuration** → Site URL = your GitHub Pages address (for example `https://ec4sachin.github.io/dhanyaatra-website/`), and add the same address under **Redirect URLs**.
5. **Email confirmation:** by default each new member must click a confirmation email. For quick testing with many accounts you can switch it off: **Authentication → Providers → Email → Confirm email** (turn it back on before going live).
6. **Google sign-in (optional):** create an OAuth client in Google Cloud Console (type "Web application"; authorised redirect URI = the callback URL Supabase shows under **Authentication → Providers → Google**), then paste the client ID and secret into Supabase and enable Google.

## Put it online with GitHub Pages

**Settings → Pages → Build and deployment → Deploy from a branch → `main` / `(root)` → Save.**
After a minute the site is live at `https://ec4sachin.github.io/dhanyaatra-website/`.
Later you can point `dhanyaatra.com` at it (GoDaddy DNS CNAME → `ec4sachin.github.io`, then **Settings → Pages → Custom domain**).

## Test with different accounts

Sign up as two or three members (different emails), then check that:
- each sees their own name, email and mobile in **Profile**;
- strategy ON/OFF, capital and % per trade, saved strategies and **My position** entries made by one member do not appear for another;
- the settings come back after logging out and in again, and on another device.

## What is still shared (to build next)

Trades, buy orders and the fee history currently show the robot's own paper trades to every member. Per-member trading needs the trading backend (broker connection per member, a job that sizes and places orders for each member, and a trades table) described in the project plan.

## Files

| File | What it is |
|---|---|
| `index.html` | The whole website |
| `config.js` | Supabase settings (empty = demo mode) |
| `supabase/schema.sql` | Database tables and privacy rules |
| `data.json`, `sectors.json`, `charts/` | Data from the robot (updated automatically) |
| `scripts/build_data.py` | Builds the data files from technofunda-watchlist |
| `supabase-2.45.4.js`, `lightweight-charts-4.1.3.js` | Libraries, kept in the repository so no outside server is needed |

Investments in the securities market are subject to market risks. Content is for education and is not investment advice.
