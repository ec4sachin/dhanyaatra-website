-- Dhanyaatra members-only data (11 Dec 2026). Run once in Supabase -> SQL Editor -> New query -> Run.
-- Safe to run more than once.
-- The robot (GitHub, secret key) writes the Liquidity indicator here; only logged-in members can read it.
-- Visitors who are not logged in cannot read it, not even with the public key in config.js.

create table if not exists public.member_feed (
  key        text primary key,
  value      jsonb not null,
  updated_at timestamptz not null default now()
);
alter table public.member_feed enable row level security;
revoke all on public.member_feed from anon, authenticated;
grant select on public.member_feed to authenticated;
drop policy if exists "members can read" on public.member_feed;
create policy "members can read" on public.member_feed for select to authenticated using (true);
