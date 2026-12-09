-- Dhanyaatra security update (9 Dec 2026). Run once in Supabase -> SQL Editor -> New query -> Run.
-- Safe to run more than once.

-- 1. Members can change only their own name and mobile number in "profiles" (not their email).
--    Before this, a member could put someone else's email there and the alert robot would mail that person.
revoke update on public.profiles from authenticated;
grant update (name, mobile) on public.profiles to authenticated;

-- 2. Member data must be a JSON object and not huge (stops broken or giant data that could stop the robots).
--    "not valid" = old rows are not re-checked; every new save is.
alter table public.user_data drop constraint if exists user_data_value_ok;
alter table public.user_data add constraint user_data_value_ok
  check (value is null or (jsonb_typeof(value) = 'object' and octet_length(value::text) < 300000)) not valid;

-- 3. Admin page: the admin's email must be confirmed; robot failure notices are not counted as price alerts.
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
