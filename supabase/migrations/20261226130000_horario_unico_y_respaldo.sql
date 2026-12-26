-- Horario único y respaldo automático (26-12-2026).
-- 1) Las franjas automáticas usan el mismo horario que el importador: 09:00, 18:00 y 21:00 (Ecuador).
-- 2) El respaldo de la Fábrica solo entra si nadie (la tarea de Claude) dejó ya un short programado
--    o publicado en esa franja, y lo decide tarde (entre 1 h 30 y 45 min antes) para dar tiempo a Claude.

create or replace function private.daily_slots(p_day date)
returns table(slot text, publish_at timestamptz)
language sql stable set search_path='' as $$
  select v.slot, (p_day + v.hour) at time zone 'America/Guayaquil'
  from (values ('morning',time '09:00'),('clubs',time '18:00'),('night',time '21:00')) v(slot,hour);
$$;

-- ¿Ya hay un short (no video largo) programado, en proceso o publicado en esa franja del día?
create or replace function private.slot_taken(t timestamptz)
returns boolean language sql stable set search_path='' as $$
  select private.slot_covered(t) or exists (
    select 1 from public.posts po join public.publications pu on pu.post_id=po.id
    where pu.status in ('scheduled','processing','published')
      and coalesce(po.source->>'via','')<>'fabrica-largo'
      and po.publish_at is not null
      and (po.publish_at at time zone 'America/Guayaquil')::date=(t at time zone 'America/Guayaquil')::date
      and private.short_slot(po.publish_at)=private.short_slot(t)
  );
$$;
revoke execute on function private.slot_taken(timestamptz) from public,anon,authenticated;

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
   -- Respaldo: se decide entre 1 h 30 y 45 min antes de la franja (09:00 -> 07:30-08:15),
   -- después de que la tarea de Claude haya tenido tiempo de dejar su short programado.
   for s in select * from private.daily_slots(d) where publish_at between p_now+interval '45 minutes' and p_now+interval '90 minutes' order by publish_at loop
     if private.slot_taken(s.publish_at) then continue; end if;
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
