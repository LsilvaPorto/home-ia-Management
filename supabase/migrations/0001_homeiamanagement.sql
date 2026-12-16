-- Dados do app Ar de Casa. Não incluir access/refresh tokens hOn nesta tabela.
create extension if not exists pgcrypto;

create table if not exists public.arc_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.arc_hon_connections (
  user_id uuid primary key references auth.users(id) on delete cascade,
  provider text not null default 'google_hon',
  encrypted_credentials text not null,
  connected_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.arc_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  data jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.arc_schedules (
  user_id uuid not null references auth.users(id) on delete cascade,
  schedule_id text not null,
  data jsonb not null,
  updated_at timestamptz not null default now(),
  primary key (user_id, schedule_id)
);

create table if not exists public.arc_schedule_runs (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  schedule_id text,
  data jsonb not null,
  created_at timestamptz not null default now()
);
create index if not exists arc_schedule_runs_user_created_idx
  on public.arc_schedule_runs (user_id, created_at desc);

create table if not exists public.arc_schedule_events (
  user_id uuid not null references auth.users(id) on delete cascade,
  event_key text not null,
  created_at timestamptz not null default now(),
  primary key (user_id, event_key)
);

create or replace function public.arc_set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists arc_profiles_updated_at on public.arc_profiles;
drop trigger if exists arc_hon_connections_updated_at on public.arc_hon_connections;
drop trigger if exists arc_preferences_updated_at on public.arc_preferences;
drop trigger if exists arc_schedules_updated_at on public.arc_schedules;
drop policy if exists "arc: perfil próprio" on public.arc_profiles;
drop policy if exists "arc: credenciais próprias" on public.arc_hon_connections;
drop policy if exists "arc: preferências próprias" on public.arc_preferences;
drop policy if exists "arc: agendamentos próprios" on public.arc_schedules;
drop policy if exists "arc: histórico próprio" on public.arc_schedule_runs;
drop policy if exists "arc: eventos próprios" on public.arc_schedule_events;

create trigger arc_profiles_updated_at before update on public.arc_profiles
  for each row execute function public.arc_set_updated_at();
create trigger arc_hon_connections_updated_at before update on public.arc_hon_connections
  for each row execute function public.arc_set_updated_at();
create trigger arc_preferences_updated_at before update on public.arc_preferences
  for each row execute function public.arc_set_updated_at();
create trigger arc_schedules_updated_at before update on public.arc_schedules
  for each row execute function public.arc_set_updated_at();

alter table public.arc_profiles enable row level security;
alter table public.arc_hon_connections enable row level security;
alter table public.arc_preferences enable row level security;
alter table public.arc_schedules enable row level security;
alter table public.arc_schedule_runs enable row level security;
alter table public.arc_schedule_events enable row level security;

create policy "arc: perfil próprio" on public.arc_profiles
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy "arc: credenciais próprias" on public.arc_hon_connections
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy "arc: preferências próprias" on public.arc_preferences
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy "arc: agendamentos próprios" on public.arc_schedules
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy "arc: histórico próprio" on public.arc_schedule_runs
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
create policy "arc: eventos próprios" on public.arc_schedule_events
  for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

revoke all on public.arc_profiles, public.arc_hon_connections, public.arc_preferences,
  public.arc_schedules, public.arc_schedule_runs from anon;
revoke all on public.arc_schedule_events from anon;
grant select, insert, update, delete on public.arc_profiles, public.arc_hon_connections,
  public.arc_preferences, public.arc_schedules, public.arc_schedule_runs,
  public.arc_schedule_events to authenticated;
grant usage, select on sequence public.arc_schedule_runs_id_seq to authenticated;
