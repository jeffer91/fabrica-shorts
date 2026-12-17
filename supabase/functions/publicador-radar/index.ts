// Radar de noticias (funcion "radar" del proyecto 11records Publisher).
// Cada 30 min: lee las fuentes (RSS, Google News, Reddit r/soccer), agrupa las noticias que cuentan lo mismo
// y les da una puntuacion de viralidad. Una vez al dia agrega efemerides de futbol (Wikipedia, "un dia como hoy").
import { createClient } from "npm:@supabase/supabase-js@2";
import { XMLParser } from "npm:fast-xml-parser@4.5.0";

const db = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, {
  auth: { persistSession: false },
});
const UA = "Mozilla/5.0 (compatible; 11recordsRadar/1.0; +https://jeffer91.github.io/fabrica-shorts/)";
const parser = new XMLParser({ ignoreAttributes: false, attributeNamePrefix: "@", textNodeName: "#t" });

const STOP = new Set((
  "the a an and or of to in on at for with from by as is are was were be been has have had it its this that after before over into vs " +
  "his her their they he she we you new says said will can could would how why what who when where than more most first last " +
  "el la los las un una unos unas y o de del al en con por para sin sobre tras ante entre como que se su sus es son fue ha han " +
  "lo le les mas muy ya pero este esta estos estas ese esa eso asi hoy ayer todo toda todos nuevo nueva gran sera puede " +
  "le la les des du et un une sur pour dans avec il elle au aux par est ce qui " +
  "il lo la gli le di da per con su che e un una del della dei nel " +
  "der die das und mit von zu im ist ein eine den dem auf fur bei nach " +
  "futbol football soccer video videos fotos foto live directo vivo ultima hora noticias news report").split(" "));

const norm = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
function keywords(title: string): string[] {
  const out = new Set<string>();
  for (const w of title.split(/[^\p{L}\p{N}]+/u)) {
    if (!w) continue;
    const n = norm(w);
    if (n.length < 3 || STOP.has(n) || /^\d+$/.test(n)) continue;
    out.add(n);
  }
  return [...out].slice(0, 25);
}
const textOf = (v: any): string => (v == null ? "" : typeof v === "string" ? v : v["#t"] ?? String(v));
const strip = (s: string) => s.replace(/<[^>]*>/g, " ").replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&quot;/g, '"')
  .replace(/&#39;|&apos;/g, "'").replace(/&#(\d+);/g, (_, n) => String.fromCharCode(+n))
  .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCharCode(parseInt(h, 16))).replace(/\s+/g, " ").trim();

type Item = { url: string; title: string; summary?: string; image?: string; published?: string; reddit?: number };

async function fetchSource(src: any): Promise<Item[]> {
  const r = await fetch(src.url, { headers: { "User-Agent": UA, Accept: "*/*" } });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  if (src.kind === "reddit") {
    const j = await r.json();
    return (j?.data?.children ?? []).map((c: any) => c.data).filter((d: any) => !d.stickied && d.title)
      .map((d: any) => ({
        url: "https://www.reddit.com" + d.permalink, title: strip(d.title), reddit: d.score ?? 0,
        published: new Date((d.created_utc ?? 0) * 1000).toISOString(),
      }));
  }
  const xml = parser.parse(await r.text());
  const raw = xml?.rss?.channel?.item ?? xml?.feed?.entry ?? [];
  const list = Array.isArray(raw) ? raw : [raw];
  return list.slice(0, 60).map((it: any) => {
    let title = strip(textOf(it.title));
    if (src.kind === "google") title = title.replace(/\s+-\s+[^-]+$/, "");
    const link = typeof it.link === "string" ? it.link : it.link?.["@href"] ?? textOf(it.link);
    const img = it["media:content"]?.["@url"] ?? it["media:thumbnail"]?.["@url"] ?? it.enclosure?.["@url"];
    return {
      url: String(link || textOf(it.guid)).trim(), title,
      summary: strip(textOf(it.description ?? it.summary)).slice(0, 500),
      image: img, published: textOf(it.pubDate ?? it.published ?? it.updated) || undefined,
    };
  }).filter((x: Item) => /^https?:\/\//.test(x.url) && x.title.length > 15);
}

function overlap(a: string[], b: string[]) {
  const sb = new Set(b); let n = 0;
  for (const x of a) if (sb.has(x)) n++;
  return n;
}

async function radarNews() {
  const { data: sources } = await db.from("news_sources").select("*").eq("enabled", true);
  const since = new Date(Date.now() - 36 * 3600e3).toISOString();
  const { data: clustersRaw } = await db.from("news_clusters").select("id, keywords, reddit_score")
    .eq("kind", "noticia").gte("last_seen", since);
  const clusters = (clustersRaw ?? []) as { id: string; keywords: string[]; reddit_score: number }[];
  const touched = new Set<string>();
  let added = 0;

  const results = await Promise.allSettled((sources ?? []).map(async (src: any) => ({ src, items: await fetchSource(src) })));
  for (let i = 0; i < results.length; i++) {
    const res = results[i];
    const src = (sources ?? [])[i];
    if (res.status === "rejected") {
      await db.from("news_sources").update({ last_error: String(res.reason).slice(0, 300) }).eq("id", src.id);
      continue;
    }
    const items = res.value.items;
    await db.from("news_sources").update({ last_ok: new Date().toISOString(), last_error: null, last_count: items.length }).eq("id", src.id);
    const urls = items.map((x) => x.url);
    const { data: known } = await db.from("news_items").select("url").in("url", urls.length ? urls : ["-"]);
    const knownSet = new Set((known ?? []).map((k: any) => k.url));
    for (const it of items) {
      if (knownSet.has(it.url)) {
        if (it.reddit) {   // refresh reddit votes
          const { data: row } = await db.from("news_items").select("cluster_id").eq("url", it.url).maybeSingle();
          if (row?.cluster_id) {
            const c = clusters.find((c) => c.id === row.cluster_id);
            if (c && it.reddit > c.reddit_score) { c.reddit_score = it.reddit; touched.add(c.id);
              await db.from("news_clusters").update({ reddit_score: it.reddit }).eq("id", c.id); }
          }
        }
        continue;
      }
      const kw = keywords(it.title);
      if (kw.length < 2) continue;
      let best: (typeof clusters)[number] | null = null, bestN = 0;
      for (const c of clusters) {
        const n = overlap(kw, c.keywords);
        if (n >= 2 && n / Math.min(kw.length, c.keywords.length) >= 0.34 && n > bestN) { best = c; bestN = n; }
      }
      let pub: string | null = null;
      try { pub = it.published ? new Date(it.published).toISOString() : null; } catch { pub = null; }
      if (!best) {
        const { data: nc } = await db.from("news_clusters").insert({
          kind: "noticia", title: it.title, summary: it.summary ?? null, keywords: kw, reddit_score: it.reddit ?? 0,
        }).select("id, keywords, reddit_score").single();
        if (!nc) continue;
        best = nc as any; clusters.push(best!);
      } else {
        const merged = [...new Set([...best.keywords, ...kw])].slice(0, 40);
        best.keywords = merged;
        const upd: any = { keywords: merged, last_seen: new Date().toISOString() };
        if ((it.reddit ?? 0) > best.reddit_score) { best.reddit_score = it.reddit!; upd.reddit_score = it.reddit; }
        await db.from("news_clusters").update(upd).eq("id", best.id);
      }
      touched.add(best!.id);
      await db.from("news_items").insert({
        url: it.url, source_id: src.id, title: it.title, summary: it.summary ?? null, image_url: it.image ?? null,
        published_at: pub, keywords: kw, cluster_id: best!.id,
      });
      added++;
    }
  }
  if (touched.size) await db.rpc("svc_rescore_clusters", { p_ids: [...touched] });
  return { added, clusters_touched: touched.size };
}

const EFE_RE = /f[uú]tbol|futbolista|Copa Mundial|Mundial de|FIFA|UEFA|Champions|Copa Am[eé]rica|Libertadores|Bal[oó]n de Oro|Eurocopa|selecci[oó]n (nacional|de)|Real Madrid|Barcelona|Boca Juniors|River Plate|Pel[eé]|Maradona|Messi|Cristiano Ronaldo|Cruyff|Di St[eé]fano|Zidane|Ronaldinho|estadio/i;

async function radarEfemerides() {
  const tz = "America/Guayaquil";
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()).split("-");
  const [yy, mm, dd] = parts;
  const { count } = await db.from("news_clusters").select("id", { count: "exact", head: true })
    .eq("kind", "efemeride").gte("created_at", new Date(Date.now() - 20 * 3600e3).toISOString());
  if ((count ?? 0) > 0) return { efemerides: 0 };
  const r = await fetch(`https://es.wikipedia.org/api/rest_v1/feed/onthisday/all/${mm}/${dd}`, { headers: { "User-Agent": UA } });
  if (!r.ok) return { efemerides: 0, error: `wiki ${r.status}` };
  const j = await r.json();
  const evs = [...(j.events ?? []), ...(j.selected ?? []), ...(j.births ?? []).map((b: any) => ({ ...b, nacimiento: true }))];
  const rows = [];
  const seen = new Set<string>();
  for (const e of evs) {
    const pages = (e.pages ?? []).map((p: any) => `${p.normalizedtitle ?? p.title} ${p.description ?? ""}`).join(" ");
    if (!EFE_RE.test(`${e.text} ${pages}`)) continue;
    const title = (e.nacimiento ? `Nace ${e.text}` : e.text) as string;
    if (seen.has(title)) continue; seen.add(title);
    const years = +yy - (e.year ?? +yy);
    const round = years > 0 && years % 25 === 0 ? 30 : years > 0 && years % 10 === 0 ? 20 : years > 0 && years % 5 === 0 ? 10 : 0;
    const score = Math.min(40, (e.pages?.length ?? 1) * 6) + round + (e.nacimiento ? 0 : 5);
    const links = (e.pages ?? []).slice(0, 3).map((p: any) => p.content_urls?.desktop?.page).filter(Boolean);
    rows.push({
      kind: "efemeride", title: `${e.year}: ${title}`.slice(0, 400),
      summary: `Hace ${years} años. ${(e.pages?.[0]?.extract ?? "").slice(0, 400)}`, keywords: keywords(title),
      score, event_date: e.year ? `${String(e.year).padStart(4, "0")}-${mm}-${dd}` : null,
      sources_count: links.length || 1,
    });
  }
  if (rows.length) await db.from("news_clusters").insert(rows.slice(0, 25));
  return { efemerides: rows.length };
}

Deno.serve(async (req) => {
  const { data: ok } = await db.rpc("svc_check_cron_secret", { p_secret: req.headers.get("x-cron-secret") ?? "" });
  if (!ok) return new Response("forbidden", { status: 403 });
  const news = await radarNews();
  let efe = {};
  try { efe = await radarEfemerides(); } catch (e) { efe = { error: String(e) }; }
  return Response.json({ ...news, ...efe });
});
