-- Dhanyaatra admin page (2 Dec 2026).
-- Run once in Supabase -> SQL Editor -> New query -> Run.
-- Only emails in the "admins" table can open the Admin page. Members' wealth amounts are never shown, only counts.

-- 1. Who is an admin (not readable through the website API: no policies)
create table if not exists public.admins (email text primary key);
alter table public.admins enable row level security;
insert into public.admins (email) values ('dhanyaatra.official@gmail.com') on conflict do nothing;
-- If you log in to Dhanyaatra with another email, add it too (remove the two dashes and put your email):
-- insert into public.admins (email) values ('your.login@gmail.com') on conflict do nothing;

-- 2. Numbers for the Admin page (works only for an admin)
create or replace function public.admin_stats() returns jsonb
language plpgsql security definer set search_path = public, auth as $$
declare me text := lower(coalesce(auth.jwt() ->> 'email', ''));
begin
  if not exists (select 1 from public.admins a where lower(a.email) = me)
     or not exists (select 1 from auth.users u where u.id = auth.uid() and u.email_confirmed_at is not null) then
    raise exception 'not allowed' using errcode = '42501';
  end if;
  return jsonb_build_object(
    'now', now(),
    'members', coalesce((select jsonb_agg(m order by m.joined desc) from (
      select u.id, u.email, u.created_at as joined, u.last_sign_in_at as last_login,
        coalesce(u.raw_app_meta_data ->> 'provider', 'email') as provider,
        (u.email_confirmed_at is not null) as confirmed,
        p.name, p.mobile,
        exists (select 1 from public.tg_links t where t.user_id = u.id) as telegram,
        (select count(*) from public.user_data d,
           jsonb_each(case when jsonb_typeof(d.value) = 'object' then d.value else '{}'::jsonb end) e
          where d.user_id = u.id and d.key = 'dy_auto' and (e.value ->> 'on') = 'true') as strategies_on,
        (select coalesce(jsonb_array_length(case when jsonb_typeof(d.value -> 'alerts') = 'array' then d.value -> 'alerts' else '[]'::jsonb end), 0)
          from public.user_data d where d.user_id = u.id and d.key = 'dy_profile') as alerts_set,
        (select count(*) from public.alert_log a where a.user_id = u.id and a.alert_id !~ '^(daily|weekly|wremind|fail):') as alerts_sent,
        (select count(*) from public.alert_log a where a.user_id = u.id and a.alert_id like 'daily:%') as daily_sent,
        (select count(*) from public.alert_log a where a.user_id = u.id and a.alert_id like 'weekly:%') as weekly_sent,
        (select coalesce(jsonb_array_length(case when jsonb_typeof(d.value -> 'items') = 'array' then d.value -> 'items' else '[]'::jsonb end), 0)
          from public.user_data d where d.user_id = u.id and d.key = 'dy_wealth') as wealth_items,
        (select coalesce(jsonb_array_length(case when jsonb_typeof(d.value -> 'snaps') = 'array' then d.value -> 'snaps' else '[]'::jsonb end), 0)
          from public.user_data d where d.user_id = u.id and d.key = 'dy_wealth') as wealth_records,
        (select max(d.updated_at) from public.user_data d where d.user_id = u.id) as last_saved
      from auth.users u left join public.profiles p on p.id = u.id) m), '[]'::jsonb));
end $$;
revoke all on function public.admin_stats() from public, anon;
grant execute on function public.admin_stats() to authenticated;
