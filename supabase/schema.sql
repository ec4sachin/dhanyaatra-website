-- Dhanyaatra database: run this once in Supabase → SQL Editor → New query → Run.
-- Every user can read and change ONLY their own rows (Row Level Security).

-- 1. Member profile (filled automatically when someone signs up)
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  name text,
  email text,
  mobile text,
  created_at timestamptz default now()
);

-- 2. Each member's own settings: profile & alerts, auto-trading settings, saved strategies, positions
create table if not exists public.user_data (
  user_id uuid not null references auth.users(id) on delete cascade,
  key text not null check (key in ('dy_profile','dy_auto','dy_strategies','dy_pos','dy_wealth')),
  value jsonb,
  updated_at timestamptz default now(),
  primary key (user_id, key)
);

-- Let logged-in members use these tables through the website (Row Level Security below still limits each member to their own rows)
grant usage on schema public to anon, authenticated;
grant select on public.profiles to authenticated;
grant update (name, mobile) on public.profiles to authenticated;   -- members cannot change their email here
grant select, insert, update, delete on public.user_data to authenticated;

alter table public.profiles enable row level security;
alter table public.user_data enable row level security;

drop policy if exists "own profile read" on public.profiles;
drop policy if exists "own profile update" on public.profiles;
create policy "own profile read" on public.profiles for select using (auth.uid() = id);
create policy "own profile update" on public.profiles for update using (auth.uid() = id);

drop policy if exists "own data read" on public.user_data;
drop policy if exists "own data insert" on public.user_data;
drop policy if exists "own data update" on public.user_data;
drop policy if exists "own data delete" on public.user_data;
create policy "own data read" on public.user_data for select using (auth.uid() = user_id);
create policy "own data insert" on public.user_data for insert with check (auth.uid() = user_id);
create policy "own data update" on public.user_data for update using (auth.uid() = user_id);
create policy "own data delete" on public.user_data for delete using (auth.uid() = user_id);

-- 3. Create the profile row when a user signs up (name and mobile come from the sign-up form)
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, name, email, mobile)
  values (new.id, coalesce(new.raw_user_meta_data->>'name', new.raw_user_meta_data->>'full_name'), new.email, new.raw_user_meta_data->>'mobile')
  on conflict (id) do nothing;
  return new;
end $$;
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users for each row execute function public.handle_new_user();

-- 4. "Delete my account" button: a user can delete only themselves
create or replace function public.delete_my_account() returns void
language plpgsql security definer set search_path = public as $$
begin
  delete from auth.users where id = auth.uid();
end $$;
revoke all on function public.delete_my_account() from public, anon;
grant execute on function public.delete_my_account() to authenticated;
