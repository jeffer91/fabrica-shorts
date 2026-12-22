// OAuth connect flow for YouTube, Instagram, Facebook Pages and TikTok.
// Routes:
//   GET /oauth/start?platform=<p>&state=<s>   -> redirects to the provider
//   GET /oauth/callback/<p>?code=..&state=..  -> stores tokens, redirects back to the panel
import { createClient } from "npm:@supabase/supabase-js@2";

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const SERVICE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const db = createClient(SUPABASE_URL, SERVICE_KEY, { auth: { persistSession: false } });

const FN_BASE = `${SUPABASE_URL}/functions/v1/oauth`;
const GRAPH = "https://graph.facebook.com/v25.0";

// Explicit exclusions for this single-brand publisher: these are the previously
// rejected CreciAula assets, not the user's 11 Records accounts.
const REJECTED_META_IDS = new Set(["17841464652208846", "146409205219148"]);
const allowedMeta = (id: unknown) => Boolean(id) && !REJECTED_META_IDS.has(String(id));
const metaNoAccount = (network: string) =>
  new Error("Meta no devolvió ninguna cuenta de " + network + " disponible para 11 Records. CreciAula está excluida. Revisa los activos autorizados en Integraciones comerciales de Facebook y vuelve a conectar.");

type Platform = "youtube" | "instagram" | "facebook" | "tiktok";
const PROVIDER: Record<Platform, string> = {
  youtube: "google",
  instagram: "instagram",
  facebook: "facebook",
  tiktok: "tiktok",
};

const redirectUri = (p: Platform) => `${FN_BASE}/callback/${p}`;

async function creds(p: Platform) {
  const { data, error } = await db.rpc("svc_get_provider_credentials", { p_provider: PROVIDER[p] });
  if (error) throw new Error(error.message);
  if (!data) throw new Error(`Faltan las credenciales de ${PROVIDER[p]}. Cárgalas en Ajustes del panel.`);
  return data as { client_id: string; client_secret: string; config_id?: string };
}

function text(msg: string, status = 200) {
  return new Response(msg, { status, headers: { "Content-Type": "text/plain; charset=utf-8" } });
}

function backTo(returnUrl: string | null, params: Record<string, string>) {
  if (!returnUrl) return text(params.error ? `Error: ${params.error}` : "Cuenta conectada. Ya puedes cerrar esta pestaña.");
  const u = new URL(returnUrl);
  for (const [k, v] of Object.entries(params)) u.searchParams.set(k, v);
  return Response.redirect(u.toString(), 302);
}

async function jsonOrThrow(res: Response, what: string) {
  const body = await res.text();
  let j: any;
  try { j = JSON.parse(body); } catch { j = { raw: body }; }
  const tiktokOk = j.error && typeof j.error === "object" && j.error.code === "ok";
  if (!res.ok || (j.error && !tiktokOk)) {
    const msg = j.error_description || j.error?.message || j.error_message || j.message ||
      (typeof j.error === "string" ? j.error : "") || body.slice(0, 300);
    throw new Error(`${what}: ${msg}`);
  }
  return j;
}

// ---------- authorize URLs ----------
function authorizeUrl(p: Platform, clientId: string, state: string, configId?: string) {
  const r = redirectUri(p);
  switch (p) {
    case "youtube": {
      const u = new URL("https://accounts.google.com/o/oauth2/v2/auth");
      u.search = new URLSearchParams({
        client_id: clientId, redirect_uri: r, response_type: "code", state,
        scope: [
          "https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/youtube.force-ssl",
        ].join(" "),
        access_type: "offline", prompt: "consent", include_granted_scopes: "true",
      }).toString();
      return u.toString();
    }
    case "instagram": {
      // Meta "inicio de sesion unificado": Facebook Login for Business con la configuracion de Instagram
      const u = new URL("https://www.facebook.com/v25.0/dialog/oauth");
      const q: Record<string, string> = { client_id: clientId, redirect_uri: r, response_type: "code", state };
      if (configId) { q.config_id = configId; q.override_default_response_type = "true"; }
      else { q.scope = "instagram_basic,instagram_content_publish,instagram_manage_comments,pages_show_list,pages_read_engagement,business_management"; q.auth_type = "rerequest"; }
      u.search = new URLSearchParams(q).toString();
      return u.toString();
    }
    case "facebook": {
      const u = new URL("https://www.facebook.com/v25.0/dialog/oauth");
      const q: Record<string, string> = { client_id: clientId, redirect_uri: r, response_type: "code", state };
      if (configId) { q.config_id = configId; q.override_default_response_type = "true"; }
      else { q.scope = "pages_show_list,pages_read_engagement,pages_manage_posts,pages_manage_engagement"; q.auth_type = "rerequest"; }
      u.search = new URLSearchParams(q).toString();
      return u.toString();
    }
    case "tiktok": {
      const u = new URL("https://www.tiktok.com/v2/auth/authorize/");
      u.search = new URLSearchParams({
        client_key: clientId, redirect_uri: r, response_type: "code", state,
        scope: "user.info.basic,video.upload,video.publish",
      }).toString();
      return u.toString();
    }
  }
}

const inSeconds = (s?: number) => (s ? new Date(Date.now() + s * 1000).toISOString() : null);

async function upsert(p: Platform, a: {
  external_id: string; username?: string | null; display_name?: string | null; avatar_url?: string | null;
  access_token: string; refresh_token?: string | null; expires_at?: string | null; scopes?: string | null; extra?: unknown;
}) {
  if ((p === "instagram" || p === "facebook") && !allowedMeta(a.external_id)) throw metaNoAccount(p);
  const { error } = await db.rpc("svc_upsert_account", {
    p_platform: p, p_external_id: a.external_id, p_username: a.username ?? null,
    p_display_name: a.display_name ?? null, p_avatar_url: a.avatar_url ?? null,
    p_access_token: a.access_token, p_refresh_token: a.refresh_token ?? null,
    p_expires_at: a.expires_at ?? null, p_scopes: a.scopes ?? null, p_extra: a.extra ?? {},
  });
  if (error) throw new Error(error.message);
}

// ---------- callbacks ----------
async function handleCallback(p: Platform, code: string): Promise<number> {
  const c = await creds(p);
  const r = redirectUri(p);

  if (p === "youtube") {
    const tok = await jsonOrThrow(await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ code, client_id: c.client_id, client_secret: c.client_secret, redirect_uri: r, grant_type: "authorization_code" }),
    }), "Google token");
    const ch = await jsonOrThrow(await fetch("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", {
      headers: { Authorization: `Bearer ${tok.access_token}` },
    }), "YouTube channels");
    const items = ch.items ?? [];
    if (!items.length) throw new Error("Esa cuenta de Google no tiene canal de YouTube.");
    for (const it of items) {
      await upsert(p, {
        external_id: it.id, username: it.snippet?.customUrl ?? null, display_name: it.snippet?.title,
        avatar_url: it.snippet?.thumbnails?.default?.url ?? null,
        access_token: tok.access_token, refresh_token: tok.refresh_token ?? null,
        expires_at: inSeconds(tok.expires_in), scopes: tok.scope,
      });
    }
    return items.length;
  }

  if (p === "instagram") {
    // unified login: Facebook user token -> pages -> linked Instagram professional accounts
    const short = await jsonOrThrow(await fetch(
      `${GRAPH}/oauth/access_token?client_id=${c.client_id}&redirect_uri=${encodeURIComponent(r)}&client_secret=${encodeURIComponent(c.client_secret)}&code=${encodeURIComponent(code)}`,
    ), "Meta token");
    const long = await jsonOrThrow(await fetch(
      `${GRAPH}/oauth/access_token?grant_type=fb_exchange_token&client_id=${c.client_id}&client_secret=${encodeURIComponent(c.client_secret)}&fb_exchange_token=${encodeURIComponent(short.access_token)}`,
    ), "Meta long-lived token");
    const pages = await jsonOrThrow(await fetch(
      `${GRAPH}/me/accounts?fields=id,name,access_token,instagram_business_account{id,username,name,profile_picture_url}&limit=100&access_token=${encodeURIComponent(long.access_token)}`,
    ), "Meta pages");
    // Only discover Instagram candidates. Never attach Facebook pages as a side effect.
    const igs = (pages.data ?? []).filter((pg: any) => pg.access_token && allowedMeta(pg.id) && allowedMeta(pg.instagram_business_account?.id));
    if (!igs.length) {
      // business login without a page: the Instagram accounts granted to the app are in the token's granular scopes
      const dbg = await jsonOrThrow(await fetch(
        `${GRAPH}/debug_token?input_token=${encodeURIComponent(long.access_token)}&access_token=${encodeURIComponent(c.client_id + "|" + c.client_secret)}`,
      ), "Meta debug_token");
      const ids = new Set<string>();
      for (const g of dbg.data?.granular_scopes ?? []) {
        if (/^instagram_/.test(g.scope)) for (const t of g.target_ids ?? []) if (allowedMeta(t)) ids.add(String(t));
      }
      if (!ids.size) {
        // also look in the business portfolios the user shared
        try {
          const biz = await jsonOrThrow(await fetch(
            `${GRAPH}/me/businesses?fields=id,owned_instagram_accounts{id},instagram_accounts{id}&limit=50&access_token=${encodeURIComponent(long.access_token)}`,
          ), "Meta businesses");
          for (const b of biz.data ?? []) for (const k of ["owned_instagram_accounts", "instagram_accounts"])
            for (const x of b[k]?.data ?? []) if (allowedMeta(x.id)) ids.add(String(x.id));
        } catch (_) { /* optional */ }
      }
      if (!ids.size) {
        try {
          const me = await jsonOrThrow(await fetch(`${GRAPH}/me/instagram_accounts?fields=id&access_token=${encodeURIComponent(long.access_token)}`), "me/instagram_accounts");
          for (const x of me.data ?? []) if (allowedMeta(x.id)) ids.add(String(x.id));
        } catch (_) { /* optional */ }
      }
      if (!ids.size) {
        const sc = (dbg.data?.granular_scopes ?? []).map((g: any) => `${g.scope}${g.target_ids ? "[" + g.target_ids.length + "]" : ""}`).join(", ");
        throw new Error(`${metaNoAccount("Instagram").message} Permisos: ${sc || (dbg.data?.scopes ?? []).join(", ")}.`);
      }
      const exp = long.expires_in ? inSeconds(long.expires_in) : (dbg.data?.expires_at ? new Date(dbg.data.expires_at * 1000).toISOString() : null);
      let found = 0;
      for (const id of ids) {
        const ig = await jsonOrThrow(await fetch(
          `${GRAPH}/${id}?fields=id,username,name,profile_picture_url&access_token=${encodeURIComponent(long.access_token)}`,
        ), "Instagram profile");
        if (!allowedMeta(ig.id)) continue;
        await upsert(p, {
          external_id: String(ig.id), username: ig.username ?? null, display_name: ig.name ?? ig.username,
          avatar_url: ig.profile_picture_url ?? null, access_token: long.access_token,
          expires_at: exp && !exp.startsWith("1970") ? exp : null, extra: { api: "fb", token: "user" },
        });
        found++;
      }
      if (!found) throw metaNoAccount("Instagram");
      return found;
    }
    for (const pg of igs) {
      const ig = pg.instagram_business_account;
      await upsert(p, {
        external_id: String(ig.id), username: ig.username ?? null, display_name: ig.name ?? ig.username,
        avatar_url: ig.profile_picture_url ?? null, access_token: pg.access_token, expires_at: null,
        extra: { api: "fb", page_id: pg.id },
      });
    }
    return igs.length;
  }

  if (p === "facebook") {
    const short = await jsonOrThrow(await fetch(
      `${GRAPH}/oauth/access_token?client_id=${c.client_id}&redirect_uri=${encodeURIComponent(r)}&client_secret=${encodeURIComponent(c.client_secret)}&code=${encodeURIComponent(code)}`,
    ), "Facebook token");
    const long = await jsonOrThrow(await fetch(
      `${GRAPH}/oauth/access_token?grant_type=fb_exchange_token&client_id=${c.client_id}&client_secret=${encodeURIComponent(c.client_secret)}&fb_exchange_token=${encodeURIComponent(short.access_token)}`,
    ), "Facebook long-lived token");
    const pages = await jsonOrThrow(await fetch(
      `${GRAPH}/me/accounts?fields=id,name,access_token,username,picture{url}&limit=100&access_token=${encodeURIComponent(long.access_token)}`,
    ), "Facebook pages");
    const list = (pages.data ?? []).filter((pg: any) => pg.access_token && allowedMeta(pg.id));
    if (!list.length) throw metaNoAccount("Facebook");
    for (const pg of list) {
      // Page tokens obtained from a long-lived user token do not expire.
      await upsert(p, {
        external_id: pg.id, username: pg.username ?? null, display_name: pg.name,
        avatar_url: pg.picture?.data?.url ?? null, access_token: pg.access_token, expires_at: null,
      });
    }
    return list.length;
  }

  // tiktok
  const tok = await jsonOrThrow(await fetch("https://open.tiktokapis.com/v2/oauth/token/", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ client_key: c.client_id, client_secret: c.client_secret, code, grant_type: "authorization_code", redirect_uri: r }),
  }), "TikTok token");
  let info: any = {};
  try {
    const u = await jsonOrThrow(await fetch("https://open.tiktokapis.com/v2/user/info/?fields=open_id,avatar_url,display_name", {
      headers: { Authorization: `Bearer ${tok.access_token}` },
    }), "TikTok user");
    info = u.data?.user ?? {};
  } catch (_) { /* profile is optional */ }
  await upsert(p, {
    external_id: tok.open_id, display_name: info.display_name ?? "TikTok", avatar_url: info.avatar_url ?? null,
    access_token: tok.access_token, refresh_token: tok.refresh_token,
    expires_at: inSeconds(tok.expires_in), scopes: tok.scope,
    extra: { refresh_expires_at: inSeconds(tok.refresh_expires_in) },
  });
  return 1;
}

Deno.serve(async (req) => {
  const url = new URL(req.url);
  const parts = url.pathname.split("/").filter(Boolean);
  const i = parts.indexOf("oauth");
  const route = parts.slice(i + 1); // ["start"] or ["callback", "<platform>"]

  try {
    if (route[0] === "start") {
      const p = url.searchParams.get("platform") as Platform;
      const state = url.searchParams.get("state") ?? "";
      if (!PROVIDER[p]) return text("Plataforma no válida", 400);
      const { data: st } = await db.rpc("svc_check_state", { p_state: state, p_consume: false });
      if (!st || st.platform !== p) return text("Enlace de conexión caducado. Vuelve a pulsar Conectar en el panel.", 400);
      const c = await creds(p);
      return Response.redirect(authorizeUrl(p, c.client_id, state, c.config_id), 302);
    }

    if (route[0] === "callback" && route[1]) {
      const p = route[1] as Platform;
      if (!PROVIDER[p]) return text("Plataforma no válida", 400);
      const state = url.searchParams.get("state") ?? "";
      const { data: st } = await db.rpc("svc_check_state", { p_state: state, p_consume: true });
      if (!st || st.platform !== p) return text("Estado OAuth no válido o caducado. Vuelve a intentarlo desde el panel.", 400);
      const returnUrl = st.return_url as string | null;
      const err = url.searchParams.get("error_description") || url.searchParams.get("error");
      if (err) return backTo(returnUrl, { error: `${p}: ${err}` });
      let code = url.searchParams.get("code") ?? "";
      code = code.replace(/#_$/, "");
      try {
        const n = await handleCallback(p, code);
        return backTo(returnUrl, { connected: p, count: String(n) });
      } catch (e) {
        return backTo(returnUrl, { error: (e as Error).message });
      }
    }
    return text("Not found", 404);
  } catch (e) {
    return text(`Error: ${(e as Error).message}`, 500);
  }
});
