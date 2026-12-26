// Publishing worker. Called every minute by pg_cron (header x-cron-secret).
// Claims due publications, publishes them, and records the result with retries.
import { createClient } from "npm:@supabase/supabase-js@2";

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const db = createClient(SUPABASE_URL, SERVICE_KEY, { auth: { persistSession: false } });

const GRAPH = "https://graph.facebook.com/v25.0";
const IG_GRAPH_LEGACY = "https://graph.instagram.com/v25.0";

class PubError extends Error {
  constructor(msg: string, public retryable = true, public authExpired = false) { super(msg); }
}
type Result =
  | { kind: "done"; external_id: string; url?: string }
  | { kind: "pending"; state: Record<string, unknown>; waitSec: number };

// ---------------------------------------------------------------- helpers
async function call(res: Response, what: string) {
  const body = await res.text();
  let j: any;
  try { j = JSON.parse(body); } catch { j = { raw: body }; }
  const tiktokOk = j?.error && typeof j.error === "object" && j.error.code === "ok";
  if (!res.ok || (j?.error && !tiktokOk)) {
    const e = j?.error;
    const msg = (typeof e === "object" ? (e.message || e.code) : e) || j?.error_description || body.slice(0, 400);
    const code = typeof e === "object" ? e.code : undefined;
    const auth = res.status === 401 || code === 190 || code === "access_token_invalid" || code === "access_token_expired";
    const retryable = !auth && (res.status >= 500 || res.status === 429 || code === "rate_limit_exceeded" ||
      code === 4 || code === 17 || code === 32 || code === 613 || e?.is_transient === true);
    throw new PubError(`${what}: ${msg}${code && code !== msg ? ` [${code}]` : ""}`, retryable, auth);
  }
  return j;
}

async function log(pubId: string, level: string, message: string, data?: unknown) {
  await db.from("publication_logs").insert({ publication_id: pubId, level, message, data: data ?? null });
}

async function creds(provider: string) {
  const { data } = await db.rpc("svc_get_provider_credentials", { p_provider: provider });
  if (!data) throw new PubError(`Faltan credenciales de ${provider}`, false);
  return data as { client_id: string; client_secret: string };
}

async function signedUrl(path: string) {
  const { data, error } = await db.storage.from("media").createSignedUrl(path, 60 * 60 * 6);
  if (error || !data) throw new PubError(`No se pudo firmar el vídeo: ${error?.message}`);
  return data.signedUrl;
}

async function downloadMedia(path: string) {
  const { data, error } = await db.storage.from("media").download(path);
  if (error || !data) throw new PubError(`No se pudo leer el vídeo: ${error?.message}`);
  return new Uint8Array(await data.arrayBuffer());
}

// ------------------------------------------------------------- tokens
async function getToken(account: any): Promise<string> {
  const { data: t } = await db.rpc("svc_get_token", { p_account: account.id });
  if (!t) throw new PubError("La cuenta no tiene token. Vuelve a conectarla.", false, true);
  const exp = t.expires_at ? new Date(t.expires_at).getTime() : Infinity;
  if (exp - Date.now() > 5 * 60 * 1000) return t.access_token;
  return await refresh(account, t);
}

async function refresh(account: any, t: any): Promise<string> {
  const p = account.platform;
  if (p === "youtube") {
    if (!t.refresh_token) throw new PubError("YouTube sin refresh token. Reconecta la cuenta.", false, true);
    const c = await creds("google");
    const j = await call(await fetch("https://oauth2.googleapis.com/token", {
      method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ client_id: c.client_id, client_secret: c.client_secret, refresh_token: t.refresh_token, grant_type: "refresh_token" }),
    }), "Refresh YouTube");
    await db.rpc("svc_update_token", { p_account: account.id, p_access_token: j.access_token, p_refresh_token: null,
      p_expires_at: new Date(Date.now() + j.expires_in * 1000).toISOString() });
    return j.access_token;
  }
  if (p === "tiktok") {
    const c = await creds("tiktok");
    const j = await call(await fetch("https://open.tiktokapis.com/v2/oauth/token/", {
      method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ client_key: c.client_id, client_secret: c.client_secret, grant_type: "refresh_token", refresh_token: t.refresh_token }),
    }), "Refresh TikTok");
    await db.rpc("svc_update_token", { p_account: account.id, p_access_token: j.access_token, p_refresh_token: j.refresh_token,
      p_expires_at: new Date(Date.now() + j.expires_in * 1000).toISOString() });
    return j.access_token;
  }
  if (p === "instagram") {
    const j = await call(await fetch(`https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token=${encodeURIComponent(t.access_token)}`), "Refresh Instagram");
    await db.rpc("svc_update_token", { p_account: account.id, p_access_token: j.access_token, p_refresh_token: null,
      p_expires_at: new Date(Date.now() + j.expires_in * 1000).toISOString() });
    return j.access_token;
  }
  return t.access_token; // facebook page tokens do not expire
}

// ---------------------------------------------------------- platforms
async function checkpoint(job: any, state: Record<string, unknown>) {
  const {data,error} = await db.from("publications").update({state}).eq("id",job.pub.id).eq("locked_at",job.pub.locked_at).select("id");
  if (error || data?.length!==1) throw new PubError("No se pudo guardar el estado remoto", true);
  job.pub.state = state;
}
async function youtube(job: any, token: string): Promise<Result> {
  const { pub, post, media } = job;
  const s = pub.settings ?? {};
  const bytes = await downloadMedia(media.storage_path);
  const mime = media.mime_type || "video/mp4";
  const title = String(s.title || post.text.split("\n")[0] || "Video").replace(/[<>]/g, "").slice(0, 100);
  const tags: string[] = [];
  let total = 0;
  for (const tg of (s.tags ?? []) as string[]) {
    const clean = String(tg).replace(/[<>]/g, "").trim();
    if (!clean || total + clean.length + 1 > 480) continue;
    tags.push(clean); total += clean.length + 1;
  }
  const meta = {
    snippet: { title, description: String(s.description ?? post.text).slice(0, 4900), tags, categoryId: String(s.category_id ?? "17") },
    status: { privacyStatus: s.privacy ?? "public", selfDeclaredMadeForKids: false, containsSyntheticMedia: !!s.is_ai },
  };
  const init = await fetch("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json; charset=UTF-8",
      "X-Upload-Content-Type": mime, "X-Upload-Content-Length": String(bytes.length) },
    body: JSON.stringify(meta),
  });
  if (!init.ok) await call(init, "YouTube init");
  const loc = init.headers.get("location");
  if (!loc) throw new PubError("YouTube no devolvió URL de subida");
  await checkpoint(job, {submission_uncertain:true});
  const up = await call(await fetch(loc, { method: "PUT", headers: { "Content-Type": mime, "Content-Length": String(bytes.length) }, body: bytes }), "YouTube upload");
  const id = up.id as string;
  if (post.first_comment) {
    try {
      await call(await fetch("https://www.googleapis.com/youtube/v3/commentThreads?part=snippet", {
        method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ snippet: { videoId: id, topLevelComment: { snippet: { textOriginal: post.first_comment } } } }),
      }), "YouTube comment");
    } catch (e) { await log(pub.id, "warn", `Comentario no publicado: ${(e as Error).message}`); }
  }
  return { kind: "done", external_id: id, url: `https://www.youtube.com/shorts/${id}` };
}

async function instagram(job: any, token: string): Promise<Result> {
  const { pub, post, media, account } = job;
  const st = pub.state ?? {};
  const ig = account.external_id;
  const { data: tok } = await db.rpc("svc_get_token", { p_account: account.id });
  const IG_GRAPH = tok?.extra?.api === "fb" ? GRAPH : IG_GRAPH_LEGACY;   // unified login uses graph.facebook.com
  if (!st.container_id) {
    const params = new URLSearchParams({
      media_type: "REELS", video_url: await signedUrl(media.storage_path),
      caption: post.text.slice(0, 2200), share_to_feed: "true", access_token: token,
    });
    const j = await call(await fetch(`${IG_GRAPH}/${ig}/media`, { method: "POST", body: params }), "Instagram container");
    return { kind: "pending", state: { container_id: j.id, created: Date.now() }, waitSec: 45 };
  }
  const c = await call(await fetch(`${IG_GRAPH}/${st.container_id}?fields=status_code,status&access_token=${encodeURIComponent(token)}`), "Instagram status");
  if (c.status_code === "ERROR" || c.status_code === "EXPIRED") throw new PubError(`Instagram rechazó el vídeo: ${c.status ?? c.status_code}`, false);
  if (c.status_code !== "FINISHED") {
    if (Date.now() - (st.created ?? 0) > 60 * 60 * 1000) throw new PubError("Instagram tardó más de 1 hora en procesar el vídeo", false);
    return { kind: "pending", state: st, waitSec: 45 };
  }
  await checkpoint(job, {...st, submission_uncertain:true});
  const pubd = await call(await fetch(`${IG_GRAPH}/${ig}/media_publish`, {
    method: "POST", body: new URLSearchParams({ creation_id: st.container_id, access_token: token }),
  }), "Instagram publish");
  let url: string | undefined;
  try {
    const m = await call(await fetch(`${IG_GRAPH}/${pubd.id}?fields=permalink&access_token=${encodeURIComponent(token)}`), "permalink");
    url = m.permalink;
  } catch (_) { /* optional */ }
  if (post.first_comment) {
    try {
      await call(await fetch(`${IG_GRAPH}/${pubd.id}/comments`, {
        method: "POST", body: new URLSearchParams({ message: post.first_comment, access_token: token }),
      }), "Instagram comment");
    } catch (e) { await log(pub.id, "warn", `Comentario no publicado: ${(e as Error).message}`); }
  }
  return { kind: "done", external_id: pubd.id, url };
}

async function facebook(job: any, token: string): Promise<Result> {
  const { pub, post, media, account } = job;
  const st = pub.state ?? {};
  const page = account.external_id;
  if (!st.video_id) {
    const start = await call(await fetch(`${GRAPH}/${page}/video_reels`, {
      method: "POST", body: new URLSearchParams({ upload_phase: "start", access_token: token }),
    }), "Facebook start");
    await call(await fetch(`https://rupload.facebook.com/video-upload/v25.0/${start.video_id}`, {
      method: "POST", headers: { Authorization: `OAuth ${token}`, file_url: await signedUrl(media.storage_path) },
    }), "Facebook upload");
    const fin = new URLSearchParams({
      upload_phase: "finish", video_id: start.video_id, video_state: "PUBLISHED",
      description: post.text.slice(0, 5000), access_token: token,
    });
    if (pub.settings?.title) fin.set("title", String(pub.settings.title).slice(0, 255));
    await call(await fetch(`${GRAPH}/${page}/video_reels`, { method: "POST", body: fin }), "Facebook finish");
    return { kind: "pending", state: { video_id: start.video_id, created: Date.now() }, waitSec: 45 };
  }
  const s = await call(await fetch(`${GRAPH}/${st.video_id}?fields=status&access_token=${encodeURIComponent(token)}`), "Facebook status");
  const vs = s.status ?? {};
  if (vs.video_status === "error" || vs.processing_phase?.status === "error" || vs.publishing_phase?.status === "error") {
    throw new PubError(`Facebook rechazó el vídeo: ${JSON.stringify(vs.processing_phase?.errors ?? vs.publishing_phase?.errors ?? vs)}`.slice(0, 500), false);
  }
  if (vs.publishing_phase?.status === "complete" || vs.video_status === "ready" || vs.video_status === "published") {
    if (post.first_comment) {
      try {
        await call(await fetch(`${GRAPH}/${st.video_id}/comments`, {
          method: "POST", body: new URLSearchParams({ message: post.first_comment, access_token: token }),
        }), "Facebook comment");
      } catch (e) { await log(pub.id, "warn", `Comentario no publicado: ${(e as Error).message}`); }
    }
    return { kind: "done", external_id: st.video_id, url: `https://www.facebook.com/reel/${st.video_id}` };
  }
  if (Date.now() - (st.created ?? 0) > 90 * 60 * 1000) throw new PubError("Facebook tardó demasiado en procesar el Reel", false);
  return { kind: "pending", state: st, waitSec: 45 };
}

async function tiktok(job: any, token: string): Promise<Result> {
  const { pub, post, media } = job;
  const s = pub.settings ?? {};
  const st = pub.state ?? {};
  const H = { Authorization: `Bearer ${token}`, "Content-Type": "application/json; charset=UTF-8" };
  if (!st.publish_id) {
    const bytes = await downloadMedia(media.storage_path);
    if (bytes.length > 64 * 1024 * 1024) throw new PubError("Vídeo mayor de 64 MB: TikTok necesita subida por partes", false);
    const source_info = { source: "FILE_UPLOAD", video_size: bytes.length, chunk_size: bytes.length, total_chunk_count: 1 };
    // Until TikTok audits the app, direct posting is refused for public accounts:
    // fall back to sending the video to the creator's TikTok inbox (they finish the post in the app).
    const inbox = () => fetch("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/", {
      method: "POST", headers: H, body: JSON.stringify({ source_info }),
    }).then((r) => call(r, "TikTok bandeja"));
    let init: any; let mode = "direct";
    if (s.mode === "inbox") { init = await inbox(); mode = "inbox"; }
    else try { init = await call(await fetch("https://open.tiktokapis.com/v2/post/publish/video/init/", {
      method: "POST", headers: H,
      body: JSON.stringify({
        post_info: {
          title: String(s.caption ?? post.text).slice(0, 2200),
          privacy_level: s.privacy_level ?? "SELF_ONLY",
          disable_comment: !!s.disable_comment, disable_duet: false, disable_stitch: false,
          is_aigc: !!s.is_ai, brand_content_toggle: false, brand_organic_toggle: false,
        },
        source_info,
      }),
    }), "TikTok init"); } catch (e) {
      const m = String((e as Error).message);
      if (!/unaudited|integration guidelines|private_account/i.test(m)) throw e;
      init = await inbox(); mode = "inbox";
    }
    const d = init.data;
    await checkpoint(job, {publish_id:d.publish_id,created:Date.now(),mode});
    await call(await fetch(d.upload_url, {
      method: "PUT",
      headers: { "Content-Type": media.mime_type || "video/mp4", "Content-Length": String(bytes.length),
        "Content-Range": `bytes 0-${bytes.length - 1}/${bytes.length}` },
      body: bytes,
    }), "TikTok upload");
    return { kind: "pending", state: { publish_id: d.publish_id, created: Date.now(), mode }, waitSec: 40 };
  }
  const r = await call(await fetch("https://open.tiktokapis.com/v2/post/publish/status/fetch/", {
    method: "POST", headers: H, body: JSON.stringify({ publish_id: st.publish_id }),
  }), "TikTok status");
  const d = r.data ?? {};
  if (d.status === "FAILED") throw new PubError(`TikTok rechazó el vídeo: ${d.fail_reason}`, false);
  if (d.status === "PUBLISH_COMPLETE") {
    const vid = d.publicaly_available_post_id?.[0];
    return { kind: "done", external_id: String(vid ?? st.publish_id), url: vid ? `https://www.tiktok.com/video/${vid}` : undefined };
  }
  if (d.status === "SEND_TO_USER_INBOX") throw new PubError("TikTok: enviado a bandeja, falta publicación manual. No se volverá a enviar.", false);
  if (Date.now() - (st.created ?? 0) > 60 * 60 * 1000) throw new PubError("TikTok tardó más de 1 hora en procesar", false);
  return { kind: "pending", state: st, waitSec: 40 };
}

const HANDLERS: Record<string, (j: any, t: string) => Promise<Result>> = { youtube, instagram, facebook, tiktok };

// ---------------------------------------------------------------- worker
async function processJob(job: any) {
  const { pub, account, media } = job;
  try {
    if (!media) throw new PubError("La publicación no tiene vídeo", false);
    if (media.status === "error") throw new PubError(`No se pudo importar el vídeo: ${media.error ?? ""}`, false);
    if (!media.storage_path) throw new PubError("El vídeo aún no está listo");
    if (account.status !== "active") throw new PubError("La cuenta está desconectada. Reconéctala.", false, true);
    const token = await getToken(account);
    try { if(!Object.keys(pub.state??{}).length) await syncAccount(account); } catch(e) { console.warn("Sin lectura de "+account.platform); }
    const {data:guard,error:guardError}=await db.rpc("svc_publication_guard",{p_id:pub.id});
    if (guardError) throw new PubError("No se pudo verificar duplicados: "+guardError.message);
    if (guard?.action==="published") {
      const {error}=await db.from("publications").update({status:"published",external_id:guard.external_id,published_at:guard.at,locked_at:null,last_error:null,next_attempt_at:null}).eq("id",pub.id);
      if(error) throw new PubError(error.message);
      await log(pub.id,"info","Publicación externa detectada",guard); return;
    }
    if (guard?.action==="covered" && !Object.keys(pub.state??{}).length) {
      await db.from("publications").update({status:"cancelled",locked_at:null,last_error:"Franja cubierta por otro vídeo",next_attempt_at:null}).eq("id",pub.id);
      await log(pub.id,"info","Cancelada: franja cubierta"); return;
    }
    if(pub.state?.submission_uncertain) throw new PubError("Envío anterior sin confirmación: revisar en la red. No se repite automáticamente.",false);
    const r = await HANDLERS[pub.platform](job, token);
    if (r.kind === "done") {
      const {error:saveError}=await db.from("publications").update({
        status: "published", external_id: r.external_id, external_url: r.url ?? null,
        published_at: new Date().toISOString(), locked_at: null, last_error: null, next_attempt_at: null,
      }).eq("id", pub.id);
      if(saveError) throw new PubError("No se pudo guardar confirmación: "+saveError.message,false);
      await log(pub.id, "info", "Publicado", { url: r.url });
    } else {
      await db.from("publications").update({
        status: "processing", state: r.state, locked_at: null,
        next_attempt_at: new Date(Date.now() + r.waitSec * 1000).toISOString(),
      }).eq("id", pub.id);
      if (pub.status !== "processing") await log(pub.id, "info", "Enviado, la red lo está procesando");
    }
  } catch (e) {
    const err = e instanceof PubError ? e : new PubError(String((e as Error)?.message ?? e));
    const attempts = (pub.attempts ?? 0) + 1;
    const giveUp = !!pub.state?.submission_uncertain || !err.retryable || attempts >= (pub.max_attempts ?? 5);
    await db.from("publications").update({
      status: giveUp ? "failed" : "scheduled", attempts, last_error: err.message.slice(0, 1000), locked_at: null,
      next_attempt_at: giveUp ? null : new Date(Date.now() + Math.min(60, 2 ** attempts) * 60 * 1000).toISOString(),
      state: pub.state ?? {},
    }).eq("id", pub.id);
    if (err.authExpired) {
      await db.from("social_accounts").update({ status: "expired", last_error: err.message.slice(0, 500) }).eq("id", account.id);
    }
    await log(pub.id, giveUp ? "error" : "warn", err.message, { attempts });
  }
}

// Read-only reconciliation, isolated per platform. A missing scope never blocks other accounts.
async function syncAccount(a:any) {
  const t=await getToken(a), H={Authorization:`Bearer ${t}`};
  const get=async(u:string)=>call(await fetch(u,{headers:H,signal:AbortSignal.timeout(12000)}),"Sincronización "+a.platform);
  let items:any[]=[];
  if(a.platform==="youtube"){
    const base="https://www.googleapis.com/youtube/v3/";
    const ch=await get(base+"channels?part=contentDetails&mine=true");
    const playlist=ch.items?.find((x:any)=>x.id===a.external_id)?.contentDetails?.relatedPlaylists?.uploads;
    if(!playlist) throw new Error("Canal no verificable");
    const pl=await get(base+"playlistItems?part=contentDetails&maxResults=25&playlistId="+encodeURIComponent(playlist));
    const ids=(pl.items??[]).map((x:any)=>x.contentDetails.videoId);
    if(ids.length){
      const vs=await get(base+"videos?part=snippet,contentDetails,status&id="+ids.join(","));
      items=(vs.items??[]).filter((x:any)=>{
        const m=/^PT(?:(\d+)M)?(?:(\d+)S)?$/.exec(x.contentDetails?.duration??"");
        return x.status?.privacyStatus==="public" && m && (+ (m[1]||0)*60 + +(m[2]||0))<=180;
      }).map((x:any)=>({id:x.id,at:x.snippet.publishedAt,caption:x.snippet.description}));
    }
  }else if(a.platform==="instagram"){
    const {data:tok}=await db.rpc("svc_get_token",{p_account:a.id});
    const graph=tok?.extra?.api==="fb"?GRAPH:IG_GRAPH_LEGACY;
    const j=await get(graph+"/"+a.external_id+"/media?fields=id,caption,timestamp,media_product_type&limit=25");
    items=(j.data??[]).filter((x:any)=>x.media_product_type==="REELS").map((x:any)=>({id:x.id,at:x.timestamp,caption:x.caption}));
  }else if(a.platform==="tiktok"){
    const j=await call(await fetch("https://open.tiktokapis.com/v2/video/list/?fields=id,create_time,video_description,duration",{method:"POST",headers:{...H,"Content-Type":"application/json"},body:JSON.stringify({max_count:20}),signal:AbortSignal.timeout(12000)}),"TikTok lista");
    items=(j.data?.videos??[]).filter((x:any)=>x.duration<=180).map((x:any)=>({id:x.id,at:new Date(x.create_time*1000).toISOString(),caption:x.video_description}));
  }
  const {error}=await db.rpc("svc_record_remote",{p_account:a.id,p_items:items});
  if(error) throw new Error(error.message);
}
async function syncRecent(){
  const {data,error}=await db.from("social_accounts").select("id,platform,external_id,status").eq("status","active").in("platform",["youtube","instagram","tiktok"]);
  if(error){console.error("No se pudo consultar cuentas");return;}
  await Promise.all((data??[]).map(async(a:any)=>{try{await syncAccount(a);}catch(e){console.warn("Lectura no disponible",a.platform,String((e as Error).message).slice(0,180));}}));
}
function directUrl(u: string) {
  const g = u.match(/drive\.google\.com\/(?:file\/d\/|open\?id=|uc\?(?:export=download&)?id=)([\w-]+)/);
  if (g) return `https://drive.usercontent.google.com/download?id=${g[1]}&export=download&confirm=t`;
  if (/dropbox\.com/.test(u)) { const x = new URL(u); x.searchParams.set("dl", "1"); return x.toString(); }
  return u;
}

async function ingestMedia() {
  const { data } = await db.rpc("svc_pending_media", { p_limit: 2 });
  for (const m of (data ?? []) as any[]) {
    try {
      const res = await fetch(directUrl(m.source_url), { redirect: "follow" });
      if (!res.ok) throw new Error(`El enlace respondió HTTP ${res.status}`);
      const ct = (res.headers.get("content-type") || "").split(";")[0].trim().toLowerCase();
      if (ct.startsWith("text/html")) throw new Error("El enlace abre una página, no el archivo. Usa un enlace directo al .mp4 o uno de Drive compartido con 'Cualquiera con el enlace'.");
      const buf = new Uint8Array(await res.arrayBuffer());
      if (buf.length > 50 * 1024 * 1024) throw new Error("El vídeo pesa más de 50 MB");
      if (String.fromCharCode(...buf.slice(4, 8)) !== "ftyp") throw new Error("El archivo no parece un vídeo MP4/MOV");
      const mime = ct === "video/quicktime" ? "video/quicktime" : "video/mp4";
      const path = `videos/${m.id}.${mime === "video/quicktime" ? "mov" : "mp4"}`;
      const { error } = await db.storage.from("media").upload(path, buf, { contentType: mime, upsert: true });
      if (error) throw new Error(`Storage: ${error.message}`);
      await db.from("media").update({ storage_path: path, mime_type: mime, size_bytes: buf.length, status: "ready", error: null }).eq("id", m.id);
    } catch (e) {
      await db.from("media").update({ status: "error", error: String((e as Error).message).slice(0, 500) }).eq("id", m.id);
    }
  }
}

async function refreshSweep() {
  const { data } = await db.rpc("svc_accounts_needing_refresh");
  for (const a of (data ?? []) as any[]) {
    try {
      const { data: t } = await db.rpc("svc_get_token", { p_account: a.id });
      if (t) await refresh(a, t);
    } catch (e) {
      await db.from("social_accounts").update({ last_error: `Renovación de token: ${(e as Error).message}`.slice(0, 500) }).eq("id", a.id);
    }
  }
}

Deno.serve(async (req) => {
  const secret = req.headers.get("x-cron-secret") ?? "";
  const { data: ok } = await db.rpc("svc_check_cron_secret", { p_secret: secret });
  if (!ok) return new Response("forbidden", { status: 403 });

  const started = Date.now();
  let handled = 0;
  if(new Date().getUTCMinutes()%5===0) await syncRecent();
  await ingestMedia();
  // keep well under the edge function time limit
  while (Date.now() - started < 100_000) {
    const { data, error } = await db.rpc("svc_claim_due", { p_limit: 3 });
    if (error) return new Response(error.message, { status: 500 });
    const jobs = (data ?? []) as any[];
    if (!jobs.length) break;
    await Promise.all(jobs.map(processJob));
    handled += jobs.length;
  }
  if (new Date().getUTCMinutes() % 30 === 0) await refreshSweep();
  return new Response(JSON.stringify({ handled }), { headers: { "Content-Type": "application/json" } });
});

