-- Three daily editorial slots, local Ecuador time; draft until explicitly enabled for publishing.
create table if not exists private.daily_editorial (
  day date not null,
  slot text not null check (slot in ('morning','clubs','night')),
  publish_at timestamptz not null,
  cluster_id uuid not null references public.news_clusters(id),
  request_id uuid not null unique references public.script_requests(id),
  score numeric not null check(score between 0 and 100),
  evidence jsonb not null,
  created_at timestamptz not null default now(),
  primary key(day,slot)
);
alter table private.daily_editorial enable row level security;
revoke all on private.daily_editorial from public, anon, authenticated;

create or replace function private.daily_slots(p_day date)
returns table(slot text, publish_at timestamptz)
language sql stable set search_path='' as $$
  select v.slot, (p_day + v.hour) at time zone 'America/Guayaquil'
  from (values ('morning',time '08:00'),('clubs',time '12:00'),('night',time '20:00')) v(slot,hour);
$$;
create or replace function private.daily_candidates(p_now timestamptz)
returns table(cluster_id uuid, title text, score numeric, club text, evidence jsonb)
language sql stable set search_path='' as $$
 with items as (
   select c.id,c.title,c.reddit_score,
     count(distinct i.source_id) filter(where s.kind='rss') as n,
     count(distinct i.source_id) filter(where s.kind='rss' and i.source_id in ('as','bbc','espn','gazzetta','guardian','kicker','lequipe','md','sky')) as football_sources,
     max(i.published_at) as newest,
     avg(s.weight) filter(where s.kind='rss') as reliability,
     bool_or(i.title ~* '(real madrid|madridistas?)') as real,
     bool_or(i.title ~* '(fc[ .]*barcelona|barça|barca|blaugrana|azulgrana|culés?|culers?)' and i.title !~* '(barcelona[[:space:]]*(sc|sporting club)|guayaquil|ecuador)') as barca
   from public.news_clusters c join public.news_items i on i.cluster_id=c.id
   join public.news_sources s on s.id=i.source_id and s.enabled
   where c.kind='noticia' and c.status<>'descartado'
     and i.published_at between p_now-interval '24 hours' and p_now+interval '5 minutes'
     and c.last_seen >= p_now-interval '24 hours'
   group by c.id
 ), factors as (
   select *, least(35::numeric,n*7.0) as coverage,
     25*exp(-greatest(0,extract(epoch from p_now-newest))/43200.0) as freshness,
     least(15::numeric,15*coalesce(reliability,0)/1.3) as relevance,
     case when reddit_score>0 then least(25::numeric,25*ln(1+reddit_score::numeric)/ln(5001::numeric)) end as engagement,
     case when title ~* '(real madrid|madridista)' and title !~* '(real madrid castilla)' then 'Real Madrid'
          when title ~* '(fc[ .]*barcelona|barça|barca|blaugrana|azulgrana|culés?|culers?)' and title !~* '(barcelona[[:space:]]*(sc|sporting club)|guayaquil|ecuador)' then 'FC Barcelona'
          when real and title ~* '(madrid|bernabéu|bernabeu)' then 'Real Madrid'
          when barca and title ~* '(barcelona|barça|barca|blaugrana|azulgrana)' and title !~* '(barcelona[[:space:]]*(sc|sporting club)|guayaquil|ecuador)' then 'FC Barcelona' end as team
   from items where n>=2 and football_sources>=1
 )
 select id,title,round(least(100,(coverage+freshness+relevance+coalesce(engagement,0))*case when engagement is null then 100.0/75 else 1 end)::numeric,1),team,
   jsonb_build_object('sources',n,'published_at',newest,'coverage',round(coverage,1),'freshness',round(freshness::numeric,1),'source_quality',round(relevance,1),'engagement',round(engagement,1),'reddit_votes',reddit_score)
 from factors;
$$;

create or replace function private.daily_available(p_now timestamptz)
returns table(cluster_id uuid,title text,score numeric,club text,evidence jsonb)
language sql stable set search_path='' as $$
 select a.* from private.daily_candidates(p_now) a
 join public.news_clusters c on c.id=a.cluster_id
 where not exists (
   select 1 from public.script_requests r join public.news_clusters prior on prior.id=r.cluster_id
   where r.cluster_id=a.cluster_id or (
     r.created_at >= p_now-interval '48 hours' and
     (select count(distinct k) from unnest(c.keywords) k where k=any(prior.keywords)) >= 3
     and (select count(distinct k) from unnest(c.keywords) k where k=any(prior.keywords))::numeric
       / greatest(cardinality(c.keywords),cardinality(prior.keywords),1) >= 0.6
   )
 )
 and a.score>=45;
$$;
create or replace function private.daily_pick(p_now timestamptz default now())
returns jsonb language plpgsql set search_path='' as $$
 declare cfg jsonb; d date; s record; c record; rq uuid; result jsonb:='[]'::jsonb;
 begin
   perform pg_advisory_xact_lock(11012026);
   select data into cfg from private.settings where id=1;
   if coalesce(cfg->>'auto_news_mode','off') not in ('draft','publish') then return jsonb_build_object('skipped','disabled'); end if;
   if cfg->>'writer_mode' <> 'api' or not exists(select 1 from private.api_keys where name='anthropic' and length(value)>0) then return jsonb_build_object('skipped','writer_not_ready'); end if;
   d := (p_now at time zone 'America/Guayaquil')::date;
   for s in select * from private.daily_slots(d) where publish_at between p_now+interval '45 minutes' and p_now+interval '3 hours' order by publish_at loop
     if exists(select 1 from private.daily_editorial e where e.day=d and e.slot=s.slot) then continue; end if;
     select * into c from private.daily_available(p_now) a
      where s.slot <> 'clubs' or a.club is not null
      order by a.score desc, a.cluster_id limit 1;
     if not found then continue; end if;
     rq := private.panel_request(c.cluster_id,'corto',
       'Selección editorial automática. Noticia real, verifica al menos dos medios independientes. No inventes datos ni presentes rumores como hechos. Cita fuentes y redacta un short de 75 a 110 palabras. Evita imágenes que no correspondan a los hechos.');
     insert into private.daily_editorial(day,slot,publish_at,cluster_id,request_id,score,evidence)
       values(d,s.slot,s.publish_at,c.cluster_id,rq,c.score,c.evidence);
     result:=result||jsonb_build_array(jsonb_build_object('slot',s.slot,'request_id',rq,'score',c.score));
   end loop;
   return result;
 end $$;

create or replace function private.daily_overview()
returns jsonb language sql stable set search_path='' as $$
 select jsonb_build_object(
  'mode',coalesce((select data->>'auto_news_mode' from private.settings where id=1),'off'),
  'writer_ready',exists(select 1 from private.api_keys where name='anthropic' and length(value)>0),
  'slots',coalesce((select jsonb_agg(jsonb_build_object('slot',s.slot,'publish_at',s.publish_at,
     'title',c.title,'score',e.score,'request_status',r.status,'guion_id',r.guion_id,
     'preview',(select to_jsonb(a) from private.daily_available(now()) a where s.slot<>'clubs' or a.club is not null order by a.score desc,a.cluster_id limit 1)) order by s.publish_at)
    from private.daily_slots((now() at time zone 'America/Guayaquil')::date) s
    left join private.daily_editorial e on e.publish_at=s.publish_at and e.slot=s.slot
    left join public.news_clusters c on c.id=e.cluster_id
    left join public.script_requests r on r.id=e.request_id),'[]'::jsonb),
  'ranking',coalesce((select jsonb_object_agg(cluster_id::text,jsonb_build_object('score',score,'club',club,'evidence',evidence)) from private.daily_candidates(now())),'{}'::jsonb)
 );
$$;
revoke execute on function private.daily_slots(date),private.daily_candidates(timestamptz),private.daily_available(timestamptz),private.daily_pick(timestamptz),private.daily_overview() from public,anon,authenticated;

-- Reuse the existing authenticated panel RPC, without exposing new public endpoints.
create or replace function public.web_news(p_key text)
returns jsonb language plpgsql security definer set search_path='' as $$
begin
 if not private.check_panel_key(p_key) then raise exception 'Enlace no válido'; end if;
 return private.panel_news() || jsonb_build_object('daily',private.daily_overview());
end $$;

create or replace function public.svc_import_config()
returns jsonb language sql security definer set search_path='' as $$
 select (s.data - 'panel_key_hash') || jsonb_build_object(
 'accounts', coalesce((select jsonb_agg(jsonb_build_object('id',a.id,'platform',a.platform)) from public.social_accounts a where a.status='active' and a.platform::text in ('youtube','instagram','tiktok')),'[]'::jsonb),
 'known',coalesce((select jsonb_agg(p.source->>'id') from public.posts p where p.source?'id' and p.created_at>now()-interval '5 days'),'[]'::jsonb),
 'requests',coalesce((select jsonb_agg(jsonb_build_object('id',r.id,'format',r.format,'guion_id',r.guion_id,'status',r.status,'daily_slot',e.slot,'daily_publish_at',e.publish_at,'daily_score',e.score))
 from public.script_requests r left join private.daily_editorial e on e.request_id=r.id where r.status in ('listo','en_fabrica') and r.created_at>now()-interval '4 days'),'[]'::jsonb))
 from private.settings s where s.id=1;
$$;
-- Disable human-first mode. The cron will do nothing until the API key is saved.
update private.settings set data=data||jsonb_build_object('writer_mode','api','auto_news_mode','draft') where id=1;
select cron.schedule('editorial-daily-every-10-min','*/10 * * * *','select private.daily_pick(now())');
