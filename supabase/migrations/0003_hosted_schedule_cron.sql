-- O Cron do Supabase acorda a API somente quando há um evento próximo.
-- O segredo e a URL ficam no Vault, configurados fora do repositório.
create extension if not exists pg_cron;
create extension if not exists pg_net with schema extensions;

create or replace function public.dispatch_arc_schedules()
returns void
language plpgsql
security definer
set search_path = public, extensions, vault
as $$
declare
  due_users jsonb;
  endpoint text;
  shared_secret text;
begin
  -- Encerra agendamentos de uma vez cujo último evento já passou da janela.
  update public.arc_schedules s
  set data = jsonb_set(s.data, '{ativo}', 'false'::jsonb, true), updated_at = now()
  where s.data->>'ativo' = 'true'
    and s.data->>'frequencia' = 'uma_vez'
    and greatest(
      (s.data->>'data')::date + (s.data->>'inicio')::time,
      (s.data->>'data')::date + coalesce(s.data->>'fim', s.data->>'inicio')::time
        + case when s.data->>'fim' is not null
                     and (s.data->>'fim')::time <= (s.data->>'inicio')::time
               then interval '1 day' else interval '0' end
    ) + interval '10 minutes' < timezone('Europe/Lisbon', now());

  with active as (
    select s.user_id, s.schedule_id, s.data,
           timezone('Europe/Lisbon', now()) as local_now
    from public.arc_schedules s
    where s.data->>'ativo' = 'true'
  ), start_days as (
    select a.*, d.event_date
    from active a
    cross join lateral (values (a.local_now::date), (a.local_now::date - 1)) d(event_date)
    where case a.data->>'frequencia'
      when 'diario' then true
      when 'semanal' then exists (
        select 1 from jsonb_array_elements_text(coalesce(a.data->'dias', '[]'::jsonb)) day
        where day.value::int = extract(isodow from d.event_date)::int - 1
      )
      when 'uma_vez' then d.event_date = (a.data->>'data')::date
      else false
    end
  ), events as (
    select user_id, schedule_id,
           case when data->>'programa' is null then 'desligar' else 'ligar' end as kind,
           event_date + (data->>'inicio')::time as event_at,
           local_now
    from start_days
    union all
    select user_id, schedule_id, 'desligar' as kind,
           event_date + (data->>'fim')::time
             + case when (data->>'fim')::time <= (data->>'inicio')::time
                    then interval '1 day' else interval '0' end as event_at,
           local_now
    from start_days
    where data->>'fim' is not null
  ), due as (
    select e.user_id,
           e.schedule_id || ':' || e.kind || ':' || to_char(e.event_at, 'YYYY-MM-DD"T"HH24:MI') as event_key
    from events e
    where e.event_at <= e.local_now
      and e.event_at > e.local_now - interval '10 minutes'
      and not exists (
        select 1 from public.arc_schedule_events done
        where done.user_id = e.user_id
          and done.event_key = e.schedule_id || ':' || e.kind || ':' || to_char(e.event_at, 'YYYY-MM-DD"T"HH24:MI')
      )
  )
  select jsonb_agg(distinct user_id::text) into due_users from due;

  if due_users is null then return; end if;
  select decrypted_secret into endpoint
    from vault.decrypted_secrets where name = 'arc_scheduler_url' limit 1;
  select decrypted_secret into shared_secret
    from vault.decrypted_secrets where name = 'arc_scheduler_secret' limit 1;
  if endpoint is null or shared_secret is null then return; end if;

  perform net.http_post(
    url := endpoint,
    body := jsonb_build_object('users', due_users),
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'x-arc-scheduler-secret', shared_secret
    ),
    timeout_milliseconds := 90000
  );
end;
$$;

revoke all on function public.dispatch_arc_schedules() from public, anon, authenticated;

select cron.unschedule(jobid) from cron.job where jobname = 'dispatch-ar-home-schedules';
select cron.schedule('dispatch-ar-home-schedules', '* * * * *', 'select public.dispatch_arc_schedules()');

-- As chaves de idempotência já não são necessárias depois de 14 dias.
select cron.unschedule(jobid) from cron.job where jobname = 'cleanup-ar-home-schedule-events';
select cron.schedule(
  'cleanup-ar-home-schedule-events', '17 4 * * *',
  $$delete from public.arc_schedule_events where created_at < now() - interval '14 days'$$
);
