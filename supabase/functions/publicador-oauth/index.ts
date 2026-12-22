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
const REJECTED_META_IDS = new Set(["17841464652208846", "146409205219148", "254295197760236"]);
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
    // Unified Login may issue a business/system-user token directly. Discover
    // the assigned IGUser before attempting the legacy long-lived exchange.
    const short = await jsonOrThrow(await fetch(
      `${GRAPH}/oauth/access_token?client_id=${c.client_id}&redirect_uri=${encodeURIComponent(r)}&client_secret=${encodeURIComponent(c.client_secret)}&code=${encodeURIComponent(code)}`,
    ), "Meta token");
    const expected = "11records11";
    // This is the Business Portfolio asset ID shown in the owner's Meta dialog,
    // not assumed to be the Graph IGUser ID used for publishing.
    const selectedAsset = "1510847855437407";
    const matches = (ig: any) => allowedMeta(ig?.id) &&
      String(ig?.username ?? "").replace(/^@/, "").toLowerCase() === expected;
    const diagnostics: string[] = [];
    const get = async (path: string, token: string, fields: string) => {
      const u = new URL(GRAPH + "/" + path);
      u.searchParams.set("fields", fields);
      u.searchParams.set("access_token", token);
      return jsonOrThrow(await fetch(u.toString(), { signal: AbortSignal.timeout(8000) }), "Meta " + path);
    };
    const list = async (path: string, token: string, fields: string) => {
      const items: any[] = [];
      const u = new URL(GRAPH + "/" + path);
      u.searchParams.set("fields", fields);
      u.searchParams.set("limit", "100");
      u.searchParams.set("access_token", token);
      let next: string | null = u.toString();
      for (let i = 0; next && i < 10; i++) {
        const url = new URL(next);
        if (url.origin !== new URL(GRAPH).origin) break;
        const result = await jsonOrThrow(await fetch(url.toString(), { signal: AbortSignal.timeout(8000) }), "Meta " + path);
        items.push(...(result.data ?? []));
        next = result.paging?.next ?? null;
      }
      return items;
    };
    async function commit(ig: any, token: string, tokenInfo: any, source: string, pageId?: string) {
      if (!matches(ig)) return false;
      let expires = inSeconds(Number(tokenInfo.expires_in) || undefined);
      // A Unified Login system-user token can be non-expiring. If Meta provides
      // an absolute expiry, use it; never invent a duration.
      if (!expires && !pageId) {
        try {
          const u = new URL(GRAPH + "/debug_token");
          u.searchParams.set("input_token", token);
          u.searchParams.set("access_token", c.client_id + "|" + c.client_secret);
          const d = await jsonOrThrow(await fetch(u.toString(), { signal: AbortSignal.timeout(8000) }), "Meta debug_token");
          if (d.data?.is_valid === false) return false;
          if (Number(d.data?.expires_at) > 0) expires = new Date(Number(d.data.expires_at) * 1000).toISOString();
        } catch (_) { /* optional token expiry discovery */ }
      }
      await upsert("instagram", {
        external_id: String(ig.id), username: ig.username, display_name: ig.name || ig.username,
        avatar_url: ig.profile_picture_url ?? null, access_token: token,
        expires_at: pageId ? null : expires,
        extra: { api: "fb", token: pageId ? "page" : "user", discovery: source, ...(pageId ? {page_id: pageId} : {}) },
      });
      return true;
    }
    async function discover(tokenInfo: any) {
      const token = tokenInfo.access_token;
      if (!token) return false;
      // Correct discovery endpoint for Unified Login (not /me/accounts).
      let assigned: any[] = [];
      try {
        assigned = await list("me/assigned_instagram_accounts", token, "id,username");
        diagnostics.push("asignadas:" + assigned.length);
      } catch (_) { diagnostics.push("asignadas:no disponible"); }
      for (let ig of assigned) {
        if (!allowedMeta(ig.id)) continue;
        if (!ig.username) {
          try { ig = await get(String(ig.id), token, "id,username"); } catch (_) { continue; }
        }
        if (!matches(ig)) continue;
        try { const profile = await get(String(ig.id), token, "id,username,name,profile_picture_url"); if (matches(profile)) ig = profile; } catch (_) { /* basic identity is sufficient */ }
        if (await commit(ig, token, tokenInfo, "assigned_instagram_accounts")) return true;
      }
      // Older Facebook Login flow: keep the page-token route, but only for
      // the explicitly requested Instagram username.
      let pages: any[] = [];
      try {
        pages = await list("me/accounts", token, "id,name,access_token,instagram_business_account{id,username,name,profile_picture_url}");
        diagnostics.push("páginas:" + pages.length);
      } catch (_) { diagnostics.push("páginas:no disponible"); }
      for (const pg of pages) {
        if (pg.access_token && allowedMeta(pg.id) && matches(pg.instagram_business_account) &&
            await commit(pg.instagram_business_account, pg.access_token, {}, "linked_page", String(pg.id))) return true;
      }
      // Fallback for a portfolio asset: do not treat its ID as an IGUser
      // unless Meta resolves the exact username and permits reading /media.
      try {
        const ig = await get(selectedAsset, token, "id,username");
        if (matches(ig)) {
          await get(String(ig.id) + "/media", token, "id");
          if (await commit(ig, token, tokenInfo, "verified_asset")) return true;
        }
        diagnostics.push("activo:no coincide");
      } catch (_) { diagnostics.push("activo:no disponible"); }
      return false;
    }
    if (await discover(short)) return 1;
    // Legacy tokens sometimes need the exchange, but it must not prevent
    // discovery with the original Unified Login token.
    let long: any;
    try {
      long = await jsonOrThrow(await fetch(
        `${GRAPH}/oauth/access_token?grant_type=fb_exchange_token&client_id=${c.client_id}&client_secret=${encodeURIComponent(c.client_secret)}&fb_exchange_token=${encodeURIComponent(short.access_token)}`,
      ), "Meta long-lived token");
    } catch (_) { diagnostics.push("intercambio:no disponible"); }
    if (long?.access_token && long.access_token !== short.access_token && await discover(long)) return 1;
    throw new Error("Meta autorizó la sesión, pero no devolvió @11records11 como cuenta accesible. Diagnóstico: " +
      diagnostics.join("; ") + ". No se guardó ninguna cuenta. Revisa que @11records11 esté compartida con 11 Records Studio.");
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
