-- Habilita o backend Edge e impede que dois ticks executem a mesma conta juntos.
grant select on public.arc_schedule_dispatch_config to service_role;

create table if not exists public.arc_schedule_tick_leases (
  user_id uuid primary key references auth.users(id) on delete cascade,
  token uuid not null,
  expires_at timestamptz not null
);
alter table public.arc_schedule_tick_leases enable row level security;
revoke all on public.arc_schedule_tick_leases from public, anon, authenticated, service_role;

grant usage on schema public to service_role;

create or replace function public.arc_claim_schedule_tick(p_user_id uuid, p_token uuid)
returns boolean
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  claimed integer;
begin
  insert into public.arc_schedule_tick_leases (user_id, token, expires_at)
  values (p_user_id, p_token, now() + interval '3 minutes')
  on conflict (user_id) do update
    set token = excluded.token, expires_at = excluded.expires_at
    where public.arc_schedule_tick_leases.expires_at <= now();
  get diagnostics claimed = row_count;
  return claimed = 1;
end;
$$;

create or replace function public.arc_release_schedule_tick(p_user_id uuid, p_token uuid)
returns void
language sql
security definer
set search_path = public, pg_temp
as $$
  delete from public.arc_schedule_tick_leases
  where user_id = p_user_id and token = p_token;
$$;

revoke all on function public.arc_claim_schedule_tick(uuid, uuid) from public, anon, authenticated;
revoke all on function public.arc_release_schedule_tick(uuid, uuid) from public, anon, authenticated;
grant execute on function public.arc_claim_schedule_tick(uuid, uuid) to service_role;
grant execute on function public.arc_release_schedule_tick(uuid, uuid) to service_role;
