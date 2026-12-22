-- Dhanyaatra visitor analytics (22 Dec 2026).
-- Run once in Supabase -> SQL Editor -> New query -> paste all -> Run.
--
-- Privacy: no cookies, no IP address, no name or email. Each browser gets a random id
-- (stored only in that browser) so we can count unique visitors. Old rows are removed after 400 days.
-- The website can only ADD rows; nobody can read them through the website.
-- Only emails in the "admins" table (see admin.sql) can see the totals on the Admin page.

-- 1. The table
create table if not exists public.site_events (
  id    bigserial primary key,
  at    timestamptz not null default now(),
  vid   text not null check (length(vid) between 6 and 40),          -- random browser id
  sid   text not null check (length(sid) between 6 and 40),          -- random visit (session) id
  kind  text not null check (kind in ('visit','section','action')),
  name  text check (name is null or length(name) <= 40),             -- section or action name
  src   text check (src is null or length(src) <= 60),               -- where the visitor came from (site name only)
  dev   text check (dev is null or dev in ('phone','tablet','desktop')),
  mem   boolean not null default false,                              -- logged-in member?
  ret   boolean not null default false                               -- browser seen before?
);
create index if not exists site_events_at on public.site_events (at);
alter table public.site_events enable row level security;

-- the time is always set by the server, never by the browser
create or replace function public.site_events_now() returns trigger language plpgsql as $$
begin new.at := now(); return new; end $$;
drop trigger if exists site_events_now on public.site_events;
create trigger site_events_now before insert on public.site_events for each row execute function public.site_events_now();

-- website may add rows (no select/update/delete policies = nobody can read or change them through the API)
drop policy if exists "site can add events" on public.site_events;
create policy "site can add events" on public.site_events for insert to anon, authenticated with check (true);
revoke all on public.site_events from anon, authenticated;
grant insert on public.site_events to anon, authenticated;
grant usage on sequence public.site_events_id_seq to anon, authenticated;

-- 2. Totals for the Admin page (admins only)
create or replace function public.site_stats(days int default 30) returns jsonb
language plpgsql security definer set search_path = public, auth as $$
declare me text := lower(coalesce(auth.jwt() ->> 'email', ''));
        d int := greatest(1, least(coalesce(days, 30), 365));
        since timestamptz;
begin
  if not exists (select 1 from public.admins a where lower(a.email) = me)
     or not exists (select 1 from auth.users u where u.id = auth.uid() and u.email_confirmed_at is not null) then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  delete from public.site_events where at < now() - interval '400 days';
  since := date_trunc('day', now() at time zone 'Asia/Kolkata') at time zone 'Asia/Kolkata' - make_interval(days => d - 1);
  return jsonb_build_object(
    'now', now(), 'days', d,
    'visitors', (select count(distinct vid) from site_events where at >= since),
    'visits',   (select count(distinct sid) from site_events where at >= since),
    'returning',(select count(distinct vid) from site_events where at >= since and kind = 'visit' and ret),
    'members',  (select count(distinct vid) from site_events where at >= since and mem),
    'today',    (select count(distinct vid) from site_events where at >= date_trunc('day', now() at time zone 'Asia/Kolkata') at time zone 'Asia/Kolkata'),
    'signups',  (select count(*) from auth.users where created_at >= since),
    'daily', coalesce((select jsonb_agg(x order by x.day) from (
        select to_char(g.day, 'YYYY-MM-DD') as day,
          (select count(distinct vid) from site_events e where (e.at at time zone 'Asia/Kolkata')::date = g.day) as v,
          (select count(distinct sid) from site_events e where (e.at at time zone 'Asia/Kolkata')::date = g.day) as s,
          (select count(*) from auth.users u where (u.created_at at time zone 'Asia/Kolkata')::date = g.day) as j
        from generate_series((since at time zone 'Asia/Kolkata')::date, (now() at time zone 'Asia/Kolkata')::date, interval '1 day') as g(day)) x), '[]'::jsonb),
    'sections', coalesce((select jsonb_agg(x order by x.n desc) from (
        select name, count(distinct sid) as n from site_events where at >= since and kind = 'section' and name is not null
        group by name order by 2 desc limit 25) x), '[]'::jsonb),
    'actions', coalesce((select jsonb_object_agg(name, n) from (
        select name, count(distinct sid) as n from site_events where at >= since and kind = 'action' and name is not null group by name) x), '{}'::jsonb),
    'sources', coalesce((select jsonb_agg(x order by x.n desc) from (
        select coalesce(nullif(src, ''), 'Direct / typed / app') as name, count(distinct sid) as n from site_events
        where at >= since and kind = 'visit' group by 1 order by 2 desc limit 12) x), '[]'::jsonb),
    'devices', coalesce((select jsonb_object_agg(coalesce(dev, 'unknown'), n) from (
        select dev, count(distinct vid) as n from site_events where at >= since group by dev) x), '{}'::jsonb));
end $$;
revoke all on function public.site_stats(int) from public, anon;
grant execute on function public.site_stats(int) to authenticated;
