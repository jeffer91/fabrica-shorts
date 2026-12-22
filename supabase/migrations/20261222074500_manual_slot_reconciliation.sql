-- Preserve slots already covered before writer or factory dispatch.
create or replace function public.svc_writer_take(p_limit integer) returns jsonb
language plpgsql security definer set search_path='' as $$
begin
 update public.script_requests r set status='cancelado',error='Franja cubierta por publicación existente'
 from private.daily_editorial e where e.request_id=r.id and r.status='pendiente'
 and private.slot_covered(e.publish_at);
 return private.writer_take('api',p_limit);
end $$;
create or replace function public.factory_ready() returns jsonb
language sql security definer set search_path='' as $$
 select coalesce(jsonb_agg(jsonb_build_object('request_id',r.id,'format',r.format,'guion_id',r.guion_id,'files',r.files)), '[]'::jsonb)
 from public.script_requests r left join private.daily_editorial e on e.request_id=r.id
 where r.status='listo' and r.files is not null and r.done_at>now()-interval '3 days'
 and (e.request_id is null or not private.slot_covered(e.publish_at));
$$;
-- Owner-confirmed receipt for platforms lacking a read permission; this never uploads a video.
create or replace function public.web_record_manual(p_key text,p_account uuid,p_external_id text,p_at timestamptz,p_caption text default '') returns void
language plpgsql security definer set search_path='' as $$
begin
 if private.check_panel_key(p_key) is not true then raise exception 'Enlace no válido'; end if;
 if not exists(select 1 from public.social_accounts where id=p_account and status='active') then raise exception 'Cuenta no activa'; end if;
 if p_at is null or p_at>now()+interval '2 minutes' or p_at<now()-interval '7 days' then raise exception 'Fecha de publicación no válida'; end if;
 if p_external_id is null or length(trim(p_external_id)) not between 3 and 200 then raise exception 'Indica el identificador del vídeo'; end if;
 perform public.svc_record_remote(p_account,jsonb_build_array(jsonb_build_object('id',trim(p_external_id),'at',p_at,'caption',coalesce(p_caption,''))));
end $$;
revoke execute on function public.web_record_manual(text,uuid,text,timestamptz,text) from public;
grant execute on function public.web_record_manual(text,uuid,text,timestamptz,text) to anon,authenticated;
