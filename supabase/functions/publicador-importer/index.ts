// Importer: every 5 minutes reads the shorts factory repo (public GitHub) and turns each new
// finished video (salidas/<id>.json with estado "listo") into a post for every active account.
// By default the post is saved as a draft with its suggested time (the factory's review rule);
// with settings.auto_schedule it is scheduled directly.
import { createClient } from "npm:@supabase/supabase-js@2";

const db = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, {
  auth: { persistSession: false },
});

function ymd(d: Date, tz: string) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

// local wall time in tz -> UTC Date
function zonedToUtc(date: string, time: string, tz: string) {
  const guess = new Date(`${date}T${time}:00Z`);
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).formatToParts(guess).map((p) => [p.type, p.value]));
  const asLocal = Date.UTC(+parts.year, +parts.month - 1, +parts.day, +parts.hour, +parts.minute);
  return new Date(guess.getTime() - (asLocal - guess.getTime()));
}

async function raw(repo: string, path: string) {
  const r = await fetch(`https://raw.githubusercontent.com/${repo}/main/${path}?t=${Date.now()}`);
  if (!r.ok) return null;
  try { return await r.json(); } catch { return null; }
}

function caption(g: any, hashtags: string) {
  const pub = g?.publicacion ?? {};
  if (pub.texto) return String(pub.texto);
  let host = "";
  try { host = g?.fuente ? new URL(g.fuente).hostname.replace(/^www\./, "") : ""; } catch { /* ignore */ }
  return [g?.titular, g?.gancho, "", host ? `Fuente: ${host}` : "", hashtags].filter((x, i) => x || i === 2).join("\n").trim();
}

Deno.serve(async (req) => {
  const { data: ok } = await db.rpc("svc_check_cron_secret", { p_secret: req.headers.get("x-cron-secret") ?? "" });
  if (!ok) return new Response("forbidden", { status: 403 });

  const { data: cfg } = await db.rpc("svc_import_config");
  if (!cfg?.import_enabled) return Response.json({ skipped: "disabled" });
  const accounts = (cfg.accounts ?? []) as { id: string; platform: string }[];
  if (!accounts.length) return Response.json({ skipped: "no accounts" });

  const tz = cfg.timezone || "America/Guayaquil";
  const known = new Set<string>(cfg.known ?? []);
  const now = new Date();
  const today = ymd(now, tz);
  const yesterday = ymd(new Date(now.getTime() - 86400000), tz);
  const imported: string[] = [];
  const requests = (cfg.requests ?? []) as { id: string; format: string; guion_id: string; status: string }[];

  // pedidos de la pestaña Noticias: cuando su guion ya está en la fábrica, pasan a "en_fabrica"
  for (const r of requests.filter((r) => r.status === "listo" && r.guion_id)) {
    const path = r.format === "corto" ? `guiones/${r.guion_id}.json` : `largos/${r.guion_id}.json`;
    if (await raw(cfg.import_repo, path)) { await db.rpc("svc_request_status", { p_request: r.id, p_status: "en_fabrica" }); r.status = "en_fabrica"; }
  }
  const reqShort = new Map(requests.filter((r) => r.format === "corto" && r.guion_id).map((r) => [r.guion_id, r]));
  const ids: { day: string; nn: string; id: string }[] = [];
  for (const day of [yesterday, today]) for (const nn of ["01", "02", "03", "04"]) ids.push({ day, nn, id: `${day}-${nn}` });
  for (const gid of reqShort.keys()) ids.push({ day: gid.slice(0, 10), nn: gid.slice(11), id: gid });

  for (const { day, nn, id } of ids) {
    {
      if (known.has(id)) continue;
      const out = await raw(cfg.import_repo, `salidas/${id}.json`);
      if (!out || out.estado !== "listo" || !/^https:\/\//.test(out.url ?? "")) continue;
      const g = (await raw(cfg.import_repo, `guiones/${id}.json`)) ?? {};
      const pub = g.publicacion ?? {};

      // suggested time: the slot for this number, today; if it already passed, in 10 minutes
      let when: Date | null = null;
      const slot = reqShort.has(id) ? "00:00" : cfg.slots?.[nn];
      if ((day === today || reqShort.has(id)) && slot) {
        when = zonedToUtc(day, slot, tz);
        const soon = new Date(now.getTime() + 10 * 60000);
        if (when < soon) when = soon;
      }
      const title = String(pub.titulo_youtube ?? g.titular ?? "").slice(0, 100);
      const tags = Array.isArray(pub.etiquetas) ? pub.etiquetas : [];
      const isAi = cfg.is_ai !== false;
      const settingsFor = (p: string) =>
        p === "youtube" ? { title, tags, privacy: cfg.youtube_privacy ?? "public", is_ai: isAi, category_id: "17" }
        : p === "tiktok" ? { privacy_level: cfg.tiktok_privacy ?? "SELF_ONLY", disable_comment: false, is_ai: isAi, music_confirmed: true }
        : p === "facebook" ? { title }
        : {};
      const payload = {
        text: caption(g, cfg.hashtags ?? ""),
        first_comment: g.comentario ?? null,
        video_url: out.url,
        file_name: `${id}.mp4`,
        publish_at: when ? when.toISOString() : null,
        schedule: !!(cfg.auto_schedule && when),
        targets: accounts.map((a) => ({ account_id: a.id, settings: settingsFor(a.platform) })),
        source: { id, via: "fabrica-shorts", guion: `guiones/${id}.json`, fuente: g.fuente ?? null },
      };
      const { data: postId, error } = await db.rpc("svc_import_post", { p: payload });
      if (!error && postId) imported.push(id);
      const req = reqShort.get(id);
      if (!error && req) await db.rpc("svc_request_status", { p_request: req.id, p_status: "hecho" });
    }
  }

  // videos largos pedidos: horizontal para YouTube, vertical para el resto
  for (const r of requests.filter((r) => r.format !== "corto" && r.status === "en_fabrica" && r.guion_id)) {
    const out = await raw(cfg.import_repo, `salidas/largo/${r.guion_id}.json`);
    if (!out || out.estado !== "listo") continue;
    const lg = (await raw(cfg.import_repo, `largos/${r.guion_id}.json`)) ?? {};
    const vz = (await raw(cfg.import_repo, `voces/${r.guion_id}.json`)) ?? {};
    const pub = lg.publicacion ?? vz.publicacion ?? {};
    const title = String(pub.titulo_youtube ?? lg.titulo ?? "").slice(0, 100);
    const text = pub.texto ? String(pub.texto) : [lg.titulo, (vz.lineas ?? [])[0], "", cfg.hashtags ?? ""].filter((x, i) => x || i === 2).join("\n").trim();
    const when = new Date(now.getTime() + 10 * 60000).toISOString();
    const isAi = cfg.is_ai !== false;
    const yt = accounts.filter((a) => a.platform === "youtube"), rest = accounts.filter((a) => a.platform !== "youtube");
    const mk = (suffix: string, url: string, accs: typeof accounts) => accs.length && /^https:\/\//.test(url ?? "") ? db.rpc("svc_import_post", { p: {
      text, first_comment: vz.comentario ?? lg.comentario ?? null, video_url: url, file_name: `${r.guion_id}-${suffix}.mp4`,
      publish_at: when, schedule: !!cfg.auto_schedule,
      targets: accs.map((a) => ({ account_id: a.id, settings: a.platform === "youtube"
        ? { title, tags: pub.etiquetas ?? [], privacy: cfg.youtube_privacy ?? "public", is_ai: isAi, category_id: "17" }
        : a.platform === "tiktok" ? { privacy_level: cfg.tiktok_privacy ?? "SELF_ONLY", disable_comment: false, is_ai: isAi, music_confirmed: true }
        : a.platform === "facebook" ? { title } : {} })),
      source: { id: `${r.guion_id}-${suffix}`, via: "fabrica-largo", largo: `largos/${r.guion_id}.json` },
    } }) : null;
    await mk("h", out.horizontal, yt);
    await mk("v", out.vertical, rest);
    await db.rpc("svc_request_status", { p_request: r.id, p_status: "hecho" });
    imported.push(r.guion_id);
  }
  return Response.json({ imported });
});
