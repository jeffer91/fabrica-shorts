-- Block 1: preserve both existing schedules; register actual external publications.
create table if not exists private.remote_publications (
 account_id uuid not null references public.social_accounts(id),
 external_id text not null,
 published_at timestamptz not null,
 caption text not null default '',
 primary key(account_id,external_id)
);
alter table private.remote_publications enable row level security;
revoke all on private.remote_publications from public,anon,authenticated;
create or replace function private.short_slot(t timestamptz) returns text
language sql stable set search_path='' as $$
 select case when (t at time zone 'America/Guayaquil')::time < time '12:00' then 'morning'
 when (t at time zone 'America/Guayaquil')::time < time '20:00' then 'clubs' else 'night' end
$$;
create or replace function public.svc_record_remote(p_account uuid,p_items jsonb) returns void
language sql security definer set search_path='' as $$
 insert into private.remote_publications(account_id,external_id,published_at,caption)
 select p_account,x->>'id',(x->>'at')::timestamptz,left(coalesce(x->>'caption',''),5000)
 from jsonb_array_elements(p_items) x
 where x->>'id' is not null and (x->>'at')::timestamptz <= now()+interval '2 minutes'
 on conflict(account_id,external_id) do update set caption=excluded.caption,published_at=excluded.published_at;
$$;
create or replace function private.slot_covered(t timestamptz,p_post uuid default null) returns boolean
language sql stable set search_path='' as $$
 select exists (
  select 1 from private.remote_publications r join public.social_accounts a on a.id=r.account_id
  where a.status='active' and a.platform::text in ('youtube','instagram','tiktok')
  and (r.published_at at time zone 'America/Guayaquil')::date=(t at time zone 'America/Guayaquil')::date
  and private.short_slot(r.published_at)=private.short_slot(t)
  and not exists(select 1 from public.publications p join public.posts po on po.id=p.post_id where p.post_id=p_post and p.account_id=r.account_id and (p.external_id=r.external_id or (length(trim(po.text))>=30 and lower(regexp_replace(trim(r.caption),'[[:space:]]+',' ','g'))=lower(regexp_replace(trim(po.text),'[[:space:]]+',' ','g')))))
 ) or exists (
  select 1 from public.publications p join public.posts po on po.id=p.post_id
  where p.status='published' and p.published_at is not null and coalesce(p.external_id,'') not like 'inbox:%'
  and p.post_id is distinct from p_post and coalesce(po.source->>'via','')<>'fabrica-largo'
  and (p.published_at at time zone 'America/Guayaquil')::date=(t at time zone 'America/Guayaquil')::date
  and private.short_slot(p.published_at)=private.short_slot(t)
 )
$$;
-- Before external side effects: reconcile an exact caption on this account, then prevent other videos in an occupied slot.
create or replace function public.svc_publication_guard(p_id uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare j record; r record; t timestamptz;
begin
 select p.*,po.text as caption,po.source,po.publish_at as post_at into j
 from public.publications p join public.posts po on po.id=p.post_id where p.id=p_id;
 if not found then return jsonb_build_object('action','missing'); end if;
 t:=coalesce(j.post_at,j.publish_at,now());
 select * into r from private.remote_publications x where x.account_id=j.account_id
 and x.published_at>=now()-interval '3 days' and length(trim(j.caption))>=30
 and lower(regexp_replace(trim(x.caption),'[[:space:]]+',' ','g'))=lower(regexp_replace(trim(j.caption),'[[:space:]]+',' ','g'))
 order by x.published_at desc limit 1;
 if found then return jsonb_build_object('action','published','external_id',r.external_id,'at',r.published_at); end if;
 if j.source->>'via'='fabrica-shorts' and j.source->>'slot_guard'='true' and private.slot_covered(t,j.post_id) then
  return jsonb_build_object('action','covered');
 end if;
 return jsonb_build_object('action','continue');
end $$;
create or replace function public.svc_import_post(p jsonb) returns uuid
language plpgsql security definer set search_path='' as $$
declare v uuid; k text:=p->'source'->>'id'; t timestamptz;
begin
 if k is null or k='' then raise exception 'Falta identificador de origen'; end if;
 perform pg_advisory_xact_lock(hashtextextended(k,0));
 select id into v from public.posts where source->>'id'=k limit 1;
 if found then return v; end if;
 t:=nullif(p->>'publish_at','')::timestamptz;
 if p->'source'->>'slot_guard'='true' and t is not null then
  perform pg_advisory_xact_lock(hashtextextended((t at time zone 'America/Guayaquil')::date::text||private.short_slot(t),1));
  if private.slot_covered(t) or exists(select 1 from public.posts po join public.publications pu on pu.post_id=po.id
    where po.source->>'slot_guard'='true' and pu.status in ('scheduled','processing','published')
    and (po.publish_at at time zone 'America/Guayaquil')::date=(t at time zone 'America/Guayaquil')::date
    and private.short_slot(po.publish_at)=private.short_slot(t)) then
   p:=p||jsonb_build_object('schedule',false,'source',p->'source'||jsonb_build_object('slot_conflict',true));
  end if;
 end if;
 return private.panel_create_post(p);
end $$;
-- User retry must retain remote handles and ambiguous submission markers.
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
   return result;
 end $$;

revoke execute on function public.svc_record_remote(uuid,jsonb),public.svc_publication_guard(uuid),public.svc_import_post(jsonb) from public,anon,authenticated;
grant execute on function public.svc_record_remote(uuid,jsonb),public.svc_publication_guard(uuid),public.svc_import_post(jsonb) to service_role;
revoke execute on function private.short_slot(timestamptz),private.slot_covered(timestamptz,uuid) from public,anon,authenticated;

create or replace function private.panel_set_post_status(p_post uuid,p_action text) returns void
language plpgsql set search_path='' as $$
begin
 if p_action='schedule' then
  update public.publications set status='scheduled',next_attempt_at=null,attempts=0,last_error=null where post_id=p_post and status in ('draft','cancelled');
 elsif p_action='cancel' then
  update public.publications set status='cancelled' where post_id=p_post and status in ('draft','scheduled') and locked_at is null;
 elsif p_action='retry' then
  update public.publications set status='scheduled',attempts=0,next_attempt_at=now(),last_error=null,locked_at=null
   where post_id=p_post and status='failed' and not coalesce((state->>'submission_uncertain')::boolean,false);
 elsif p_action='now' then
  update public.posts set publish_at=now() where id=p_post;
  update public.publications set status='scheduled',publish_at=now(),next_attempt_at=null where post_id=p_post and status in ('draft','scheduled','cancelled') and locked_at is null;
 elsif p_action='delete' then
  if exists(select 1 from public.publications where post_id=p_post and (status in ('processing','published') or locked_at is not null or coalesce((state->>'submission_uncertain')::boolean,false))) then
   raise exception 'Publicación enviada o en proceso: no se puede borrar';
  end if;
  delete from public.posts where id=p_post;
 else raise exception 'acción desconocida';
 end if;
end $$;

create or replace function private.daily_overview()
returns jsonb language sql stable set search_path='' as $$
 select jsonb_build_object(
  'mode',coalesce((select data->>'auto_news_mode' from private.settings where id=1),'off'),
  'writer_ready',exists(select 1 from private.api_keys where name='anthropic' and length(value)>0),
  'slots',coalesce((select jsonb_agg(jsonb_build_object('slot',s.slot,'publish_at',s.publish_at,
     'covered',private.slot_covered(s.publish_at),'title',c.title,'score',e.score,'request_status',r.status,'guion_id',r.guion_id,
     'preview',(select to_jsonb(a) from private.daily_available(now()) a where s.slot<>'clubs' or a.club is not null order by a.score desc,a.cluster_id limit 1)) order by s.publish_at)
    from private.daily_slots((now() at time zone 'America/Guayaquil')::date) s
    left join private.daily_editorial e on e.publish_at=s.publish_at and e.slot=s.slot
    left join public.news_clusters c on c.id=e.cluster_id
    left join public.script_requests r on r.id=e.request_id),'[]'::jsonb),
  'ranking',coalesce((select jsonb_object_agg(cluster_id::text,jsonb_build_object('score',score,'club',club,'evidence',evidence)) from private.daily_candidates(now())),'{}'::jsonb)
 );
$$;
