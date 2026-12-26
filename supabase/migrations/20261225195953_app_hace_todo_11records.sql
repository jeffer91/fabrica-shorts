-- Copia de la migración aplicada en 11records Publisher (sincronizada al repo).
alter table private.daily_editorial drop constraint daily_editorial_slot_check;
alter table private.daily_editorial add constraint daily_editorial_slot_check check (slot in ('morning','clubs','night','efemeride'));
CREATE OR REPLACE FUNCTION private.daily_candidates(p_now timestamp with time zone)
 RETURNS TABLE(cluster_id uuid, title text, score numeric, club text, evidence jsonb)
 LANGUAGE sql
 STABLE
 SET search_path TO ''
AS $function$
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
     and c.title !~* '(boxeo|boxeador|\mbox\M|\mufc\M|\mmma\M|\mnba\M|\mnfl\M|tenis|wimbledon|f[oó]rmula ?1|\mf1\M|motogp|baloncesto|b[aá]squet|b[eé]isbol|\mmlb\M|golf|ciclismo|nascar|\mwwe\M|jake paul|f[uú]tbol americano|super ?bowl|rugby|cricket|hockey|voleibol|atletismo|\mnhl\M)' and i.title !~* '(boxeo|boxeador|\mbox\M|\mufc\M|\mmma\M|\mnba\M|\mnfl\M|tenis|wimbledon|f[oó]rmula ?1|\mf1\M|motogp|baloncesto|b[aá]squet|b[eé]isbol|\mmlb\M|golf|ciclismo|nascar|\mwwe\M|jake paul|f[uú]tbol americano|super ?bowl|rugby|cricket|hockey|voleibol|atletismo|\mnhl\M)'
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
$function$;
CREATE OR REPLACE FUNCTION private.daily_pick(p_now timestamp with time zone DEFAULT now())
 RETURNS jsonb
 LANGUAGE plpgsql
 SET search_path TO ''
AS $function$
 declare cfg jsonb; d date; s record; c record; rq uuid; result jsonb:='[]'::jsonb;
 begin
   perform pg_advisory_xact_lock(11012026);
   select data into cfg from private.settings where id=1;
   if coalesce(cfg->>'auto_news_mode','off') not in ('draft','publish') then return jsonb_build_object('skipped','disabled'); end if;
   if cfg->>'writer_mode' <> 'api' or not exists(select 1 from private.api_keys where name='anthropic' and length(value)>0) then return jsonb_build_object('skipped','writer_not_ready'); end if;
   d := (p_now at time zone 'America/Guayaquil')::date;
   for s in select * from private.daily_slots(d) where publish_at between p_now+interval '1 hour' and p_now+interval '4 hours' order by publish_at loop
     if private.slot_covered(s.publish_at) then continue; end if;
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
   -- Efeméride diaria: largo de ~3 min para hoy a las 13:00 (Ecuador), elegido entre las 05:00 y las 09:00.
   if (p_now at time zone 'America/Guayaquil')::time between time '05:00' and time '09:00'
      and not exists(select 1 from private.daily_editorial e where e.day=d and e.slot='efemeride')
      and not exists(select 1 from public.posts po where po.source->>'via'='fabrica-largo'
            and (po.publish_at at time zone 'America/Guayaquil')::date=d) then
     select nc.id, nc.title, nc.score into c from public.news_clusters nc
      where nc.kind='efemeride' and to_char(nc.event_date,'MM-DD')=to_char(d,'MM-DD')
      order by nc.score desc, nc.event_date desc limit 1;
     if found then
       insert into public.script_requests(cluster_id, format, note) values (c.id, 'efemeride',
         'Efeméride diaria automática. Elige TÚ la mejor efeméride de fútbol mundial de este día (no tiene que ser la de esta ficha): prioriza hechos de 2010 en adelante que conoce el público joven (Mundiales, Champions, Copa América, Euro, Messi, Cristiano, Mbappé, Haaland, Vinícius, Yamal, récords, Balones de Oro). Verifica cada dato en dos fuentes; si difieren, no lo uses. Añade siempre un "y hoy…" con el estado actual.')
       returning id into rq;
       insert into private.daily_editorial(day,slot,publish_at,cluster_id,request_id,score,evidence)
         values(d,'efemeride',(d + time '13:00') at time zone 'America/Guayaquil',c.id,rq,least(100,greatest(0,coalesce(c.score,0))),jsonb_build_object('tipo','efemeride','retries',0));
       result:=result||jsonb_build_array(jsonb_build_object('slot','efemeride','request_id',rq));
     end if;
   end if;
   return result;
 end $function$;
create or replace function public.factory_ready()
returns jsonb language sql security definer set search_path='' as $$
 select coalesce(jsonb_agg(jsonb_build_object('request_id',r.id,'format',r.format,'guion_id',r.guion_id,'files',r.files)), '[]'::jsonb)
 from public.script_requests r left join private.daily_editorial e on e.request_id=r.id
 where r.status='listo' and r.files is not null and r.done_at>now()-interval '3 days'
 and (e.request_id is null or e.slot='efemeride' or not private.slot_covered(e.publish_at));
$$;
create or replace function public.svc_writer_take(p_limit integer)
returns jsonb language plpgsql security definer set search_path='' as $$
begin
 update public.script_requests r set status='cancelado',error='Franja cubierta por publicación existente'
 from private.daily_editorial e where e.request_id=r.id and r.status='pendiente' and e.slot<>'efemeride'
 and private.slot_covered(e.publish_at);
 return private.writer_take('api',p_limit);
end $$;
create or replace function public.svc_import_config()
returns jsonb language sql security definer set search_path='' as $$
 select (s.data - 'panel_key_hash') || jsonb_build_object(
 'accounts', coalesce((select jsonb_agg(jsonb_build_object('id',a.id,'platform',a.platform)) from public.social_accounts a where a.status='active' and a.platform::text in ('youtube','instagram','tiktok','facebook')),'[]'::jsonb),
 'known',coalesce((select jsonb_agg(p.source->>'id') from public.posts p where p.source?'id' and p.created_at>now()-interval '5 days'),'[]'::jsonb)
   || coalesce((select jsonb_agg(to_char(dd,'YYYY-MM-DD')||'-0'||n) from generate_series(((now() at time zone 'America/Guayaquil')::date-2)::timestamp,((now() at time zone 'America/Guayaquil')::date+1)::timestamp,interval '1 day') dd, generate_series(1,9) n),'[]'::jsonb),
 'requests',coalesce((select jsonb_agg(jsonb_build_object('id',r.id,'format',r.format,'guion_id',r.guion_id,'status',r.status,'daily_slot',e.slot,'daily_publish_at',e.publish_at,'daily_score',e.score))
 from public.script_requests r left join private.daily_editorial e on e.request_id=r.id where r.status in ('listo','en_fabrica') and r.created_at>now()-interval '4 days' and coalesce(r.writer,'')<>'tarea'),'[]'::jsonb))
 from private.settings s where s.id=1;
$$;
create or replace function private.slot_covered(t timestamptz,p_post uuid default null) returns boolean
language sql stable set search_path='' as $$
 select exists (
  select 1 from private.remote_publications r join public.social_accounts a on a.id=r.account_id
  where a.status='active' and a.platform::text in ('youtube','instagram','tiktok')
  and (r.published_at at time zone 'America/Guayaquil')::date=(t at time zone 'America/Guayaquil')::date
  and private.short_slot(r.published_at)=private.short_slot(t)
  and not exists(select 1 from public.publications p join public.posts po on po.id=p.post_id where p.post_id=p_post and p.account_id=r.account_id and (p.external_id=r.external_id or (length(trim(po.text))>=30 and lower(regexp_replace(trim(r.caption),'[[:space:]]+',' ','g'))=lower(regexp_replace(trim(po.text),'[[:space:]]+',' ','g')))))
  and not exists(select 1 from public.publications p join public.posts po on po.id=p.post_id where coalesce(po.source->>'via','')='fabrica-largo' and p.account_id=r.account_id and (p.external_id=r.external_id or (length(trim(po.text))>=30 and lower(regexp_replace(trim(r.caption),'[[:space:]]+',' ','g'))=lower(regexp_replace(trim(po.text),'[[:space:]]+',' ','g')))))
 ) or exists (
  select 1 from public.publications p join public.posts po on po.id=p.post_id
  where p.status='published' and p.published_at is not null and coalesce(p.external_id,'') not like 'inbox:%'
  and p.post_id is distinct from p_post and coalesce(po.source->>'via','')<>'fabrica-largo'
  and (p.published_at at time zone 'America/Guayaquil')::date=(t at time zone 'America/Guayaquil')::date
  and private.short_slot(p.published_at)=private.short_slot(t)
 )
$$;
revoke execute on function private.slot_covered(timestamptz,uuid) from public,anon,authenticated;
create or replace function public.svc_daily_retry(p_request uuid, p_reason text, p_previous jsonb)
returns uuid language plpgsql security definer set search_path='' as $$
declare e record; r record; n int; v uuid;
begin
 select * into e from private.daily_editorial where request_id=p_request for update;
 if not found then return null; end if;
 n := coalesce((e.evidence->>'retries')::int,0);
 if n >= 2 then return null; end if;
 select * into r from public.script_requests where id=p_request;
 update public.script_requests set status='error', error=left('Revisión visual: '||p_reason,500) where id=p_request;
 insert into public.script_requests(cluster_id, format, note) values (r.cluster_id, r.format,
   left(coalesce(r.note,'')||E'\n\nCORRECCIÓN DE IMÁGENES (intento '||(n+1)||' de 2). La revisión visual rechazó el video anterior: '||p_reason||
   E'\nReescribe el MISMO guion con el mismo texto y cambia SOLO los pedidos de imágenes que fallaron: usa "wiki" con el título exacto del artículo, "debe" con nombre y apellido (y club si el apellido es ambiguo), y evita trofeos o escudos genéricos.\nGuion anterior:\n'||coalesce(p_previous::text,''), 30000))
 returning id into v;
 update private.daily_editorial set request_id=v, evidence=evidence||jsonb_build_object('retries',n+1,'last_reject',left(p_reason,300)) where day=e.day and slot=e.slot;
 return v;
end $$;
create or replace function public.svc_writer_research(p_request uuid, p_guion_id text, p_research text)
returns void language sql security definer set search_path='' as $$
 update public.script_requests set status='pendiente', writer=null, taken_at=null,
   guion_id=coalesce(nullif(p_guion_id,''),guion_id),
   note=left(coalesce(note,'')||E'\n\nINVESTIGACIÓN VERIFICADA (usa solo esto como fuente):\n'||p_research, 60000)
 where id=p_request;
$$;
revoke execute on function public.svc_daily_retry(uuid,text,jsonb), public.svc_writer_research(uuid,text,text), public.svc_import_config(), public.svc_writer_take(integer) from public,anon,authenticated;
grant execute on function public.svc_daily_retry(uuid,text,jsonb), public.svc_writer_research(uuid,text,text), public.svc_import_config(), public.svc_writer_take(integer) to service_role;
