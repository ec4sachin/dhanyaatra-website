-- Dhanyaatra price alerts by Telegram and email.
-- Run this once in Supabase → SQL Editor → New query → Run (after schema.sql).
-- Only the alerts robot (GitHub Actions, using the secret service_role key) writes to these tables.
-- Each member can only read their own rows.

-- 1. Which alerts were sent, so the same alert is never sent twice
create table if not exists public.alert_log (
  user_id uuid not null references auth.users(id) on delete cascade,
  alert_id text not null,
  symbol text,
  name text,
  op text,
  price numeric,
  hit_price numeric,
  channels text,
  hit_at timestamptz default now(),
  primary key (user_id, alert_id)
);

-- 2. Each member's Telegram chat (filled when they press Start on the Dhanyaatra bot)
create table if not exists public.tg_links (
  user_id uuid primary key references auth.users(id) on delete cascade,
  chat_id bigint not null,
  username text,
  linked_at timestamptz default now()
);

alter table public.alert_log enable row level security;
alter table public.tg_links enable row level security;

grant select on public.alert_log to authenticated;
grant select, delete on public.tg_links to authenticated;
grant all on public.alert_log, public.tg_links to service_role;
grant select on public.user_data, public.profiles to service_role;

drop policy if exists "own alert log" on public.alert_log;
create policy "own alert log" on public.alert_log for select using (auth.uid() = user_id);
drop policy if exists "own telegram read" on public.tg_links;
drop policy if exists "own telegram unlink" on public.tg_links;
create policy "own telegram read" on public.tg_links for select using (auth.uid() = user_id);
create policy "own telegram unlink" on public.tg_links for delete using (auth.uid() = user_id);
