-- O backend usa a service_role apenas no servidor e filtra todos os dados por user_id.
-- O papel precisa de privilégios SQL explícitos mesmo com bypass de RLS.
grant select, insert, update, delete on public.arc_profiles,
  public.arc_hon_connections, public.arc_preferences, public.arc_schedules,
  public.arc_schedule_runs, public.arc_schedule_events to service_role;
grant usage, select on sequence public.arc_schedule_runs_id_seq to service_role;
