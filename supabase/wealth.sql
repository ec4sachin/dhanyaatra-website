-- Your Wealth (2 Dec 2026): allow the 'dy_wealth' key in user_data.
-- Run once in Supabase -> SQL Editor -> New query -> Run.
alter table public.user_data drop constraint if exists user_data_key_check;
alter table public.user_data add constraint user_data_key_check
  check (key in ('dy_profile','dy_auto','dy_strategies','dy_pos','dy_wealth'));
