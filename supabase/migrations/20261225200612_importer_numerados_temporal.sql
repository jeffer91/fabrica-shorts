-- Copia de la migración aplicada en 11records Publisher (sincronizada al repo).
-- Temporal: mientras las tareas de Claude no estén en modo respaldo, el importador vuelve a publicar
-- los shorts numerados -01..-04 como antes. Se mantienen Facebook y la exclusión de pedidos writer='tarea'.
create or replace function public.svc_import_config()
returns jsonb language sql security definer set search_path='' as $$
 select (s.data - 'panel_key_hash') || jsonb_build_object(
 'accounts', coalesce((select jsonb_agg(jsonb_build_object('id',a.id,'platform',a.platform)) from public.social_accounts a where a.status='active' and a.platform::text in ('youtube','instagram','tiktok','facebook')),'[]'::jsonb),
 'known',coalesce((select jsonb_agg(p.source->>'id') from public.posts p where p.source?'id' and p.created_at>now()-interval '5 days'),'[]'::jsonb),
 'requests',coalesce((select jsonb_agg(jsonb_build_object('id',r.id,'format',r.format,'guion_id',r.guion_id,'status',r.status,'daily_slot',e.slot,'daily_publish_at',e.publish_at,'daily_score',e.score))
 from public.script_requests r left join private.daily_editorial e on e.request_id=r.id where r.status in ('listo','en_fabrica') and r.created_at>now()-interval '4 days' and coalesce(r.writer,'')<>'tarea'),'[]'::jsonb))
 from private.settings s where s.id=1;
$$;
revoke execute on function public.svc_import_config() from public,anon,authenticated;
grant execute on function public.svc_import_config() to service_role;
