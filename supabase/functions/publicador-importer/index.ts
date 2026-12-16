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

  for (const day of [yesterday, today]) {
    for (const nn of ["01", "02", "03", "04"]) {
      const id = `${day}-${nn}`;
      if (known.has(id)) continue;
      const out = await raw(cfg.import_repo, `salidas/${id}.json`);
      if (!out || out.estado !== "listo" || !/^https:\/\//.test(out.url ?? "")) continue;
      const g = (await raw(cfg.import_repo, `guiones/${id}.json`)) ?? {};
      const pub = g.publicacion ?? {};

      // suggested time: the slot for this number, today; if it already passed, in 10 minutes
      let when: Date | null = null;
      const slot = cfg.slots?.[nn];
      if (day === today && slot) {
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
    }
  }
  return Response.json({ imported });
});
