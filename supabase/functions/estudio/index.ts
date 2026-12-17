import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";

// Estudio de la fabrica de shorts: recibe voz, gestos (clips de video), "habla a camara" y marca sin llaves de GitHub.
// Protegido por un enlace secreto (parametro k).
// v2: gestos/ (8 clips sin hablar) y voz/ con 4 tomas; subida directa a Storage con URL firmada.
// v3: varias tomas por gesto (gestos/<gesto>__<n>.<ext>, hasta 5), borrar una toma, y habla/ (video + audio hablando).
// v5: tomas de pronunciacion (habla/pron1..pron7: vocales, silabas, numeros, futbol, nombres, frases, emociones).
// v4: calificaciones de tus videos (calificaciones/<video>.json) para que la fabrica aprenda.
const SECRETO = "0YtogzqxG1IbA8KKuOsmMh1f";
const BUCKET = "estudio";
const GESTOS = ["neutral", "asentir", "sorpresa", "sonrisa", "serio", "senalar", "pregunta", "emocion"];
const VOCES = ["narracion", "emocion", "pregunta", "cierre"];
const HABLA = ["habla1", "habla2", "habla3", "pron1", "pron2", "pron3", "pron4", "pron5", "pron6", "pron7"];
const MAX_TOMAS = 5;
const db = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!);
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "content-type",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};
const json = (d: unknown, s = 200) =>
  new Response(JSON.stringify(d), { status: s, headers: { ...CORS, "Content-Type": "application/json" } });

async function listar(carpeta: string) {
  const { data } = await db.storage.from(BUCKET).list(carpeta, { limit: 200 });
  return (data ?? []).filter((f) => f.name && !f.name.startsWith(".")).map((f) => (carpeta ? carpeta + "/" : "") + f.name);
}
const limpiaExt = (e: unknown, def: string) => (String(e || def).replace(/[^a-z0-9]/gi, "") || def).toLowerCase().slice(0, 5);
const base = (ruta: string) => ruta.split("/").pop()!.replace(/\.[^.]+$/, "");
const gestoDe = (ruta: string) => base(ruta).split("__")[0];

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });
  const url = new URL(req.url);
  if (url.searchParams.get("k") !== SECRETO) return json({ error: "Enlace no valido" }, 401);
  const accion = url.searchParams.get("accion") ?? "estado";

  try {
    if (req.method === "GET" && accion === "estado") {
      const voz = await listar("voz");
      const gestos = await listar("gestos");
      const assets = await listar("assets");
      const habla = await listar("habla");
      let marca = null;
      const m = await db.storage.from(BUCKET).download("marca.json");
      if (m.data) marca = JSON.parse(await m.data.text());
      return json({ voz, gestos, assets, habla, marca, max_tomas: MAX_TOMAS });
    }
    if (req.method === "GET" && accion === "lista") {
      // lo que la fabrica baja en cada video (habla/ no: son videos grandes que se usan aparte)
      const todo = [...(await listar("voz")), ...(await listar("gestos")), ...(await listar("assets")), ...(await listar("calificaciones"))];
      const m = await db.storage.from(BUCKET).download("marca.json");
      if (m.data) todo.push("marca.json");
      return json({ archivos: todo });
    }
    if (req.method === "GET" && accion === "videos") {
      // tus ultimos videos (bucket publico shorts) y cuales ya calificaste
      const { data } = await db.storage.from("shorts").list("", { limit: 40, sortBy: { column: "created_at", order: "desc" } });
      const base_url = Deno.env.get("SUPABASE_URL") + "/storage/v1/object/public/shorts/";
      const videos = (data ?? []).filter((f) => f.name.endsWith(".mp4"))
        .map((f) => ({ nombre: f.name, url: base_url + encodeURIComponent(f.name), fecha: f.created_at }));
      const calificados = (await listar("calificaciones")).map((r) => base(r));
      return json({ videos, calificados });
    }
    if (req.method === "GET" && accion === "calificacion") {
      const v = (url.searchParams.get("video") ?? "").replace(/\.mp4$/, "");
      if (!/^[\w.-]{1,120}$/.test(v)) return json({ error: "Video no valido" }, 400);
      const { data } = await db.storage.from(BUCKET).download(`calificaciones/${v}.json`);
      return json({ datos: data ? JSON.parse(await data.text()) : null });
    }
    if (req.method === "POST" && accion === "calificar") {
      const form = await req.formData();
      const v = String(form.get("video") || "").replace(/\.mp4$/, "");
      const texto = String(form.get("datos") || "");
      if (!/^[\w.-]{1,120}$/.test(v)) return json({ error: "Video no valido" }, 400);
      if (texto.length > 20000) return json({ error: "Calificacion muy larga" }, 400);
      const datos = JSON.parse(texto);
      datos.video = v + ".mp4";
      datos.fecha = new Date().toISOString();
      const { error } = await db.storage.from(BUCKET).upload(`calificaciones/${v}.json`,
        new Blob([JSON.stringify(datos)], { type: "application/json" }), { upsert: true });
      if (error) return json({ error: error.message }, 500);
      return json({ ok: true });
    }
    if (req.method === "GET" && accion === "lista_habla") {
      return json({ archivos: await listar("habla") });
    }
    if (req.method === "GET" && accion === "bajar") {
      const ruta = url.searchParams.get("ruta") ?? "";
      const { data, error } = await db.storage.from(BUCKET).download(ruta);
      if (error || !data) return json({ error: "No existe" }, 404);
      return new Response(data, { headers: { ...CORS, "Content-Type": "application/octet-stream" } });
    }
    if (req.method === "POST" && accion === "firmar") {
      // Devuelve una URL firmada para subir un archivo grande directo a Storage.
      const form = await req.formData();
      const tipo = String(form.get("tipo"));
      const nombre = String(form.get("nombre"));
      const modo = String(form.get("modo") || "reemplazar");
      let carpeta = "";
      if (tipo === "gesto" && GESTOS.includes(nombre)) carpeta = "gestos";
      else if (tipo === "voz" && VOCES.includes(nombre)) carpeta = "voz";
      else if (tipo === "habla" && HABLA.includes(nombre)) carpeta = "habla";
      else if (tipo === "prueba" && nombre === "prueba") carpeta = "prueba";   // para revisar que la subida funciona
      else return json({ error: "Tipo o nombre no valido" }, 400);
      const ext = limpiaExt(form.get("ext"), "webm");
      let ruta = `${carpeta}/${nombre}.${ext}`;
      const existentes = await listar(carpeta);
      if (carpeta === "gestos" && modo === "agregar") {
        // toma extra: no borra las anteriores
        const tomas = existentes.filter((r) => gestoDe(r) === nombre);
        if (tomas.length >= MAX_TOMAS) return json({ error: `Ya tienes ${MAX_TOMAS} tomas de este gesto. Borra una o usa Reemplazar.` }, 400);
        ruta = `gestos/${nombre}__${Date.now()}.${ext}`;
      } else {
        // reemplazar: borra la toma anterior del mismo nombre (y en gestos, todas sus tomas extra; en voz, la voz vieja de una sola toma)
        const viejos = existentes.filter((r) =>
          (carpeta === "gestos" ? gestoDe(r) === nombre : base(r) === nombre) || (carpeta === "voz" && base(r) === "mi_voz"));
        if (viejos.length) await db.storage.from(BUCKET).remove(viejos);
      }
      const { data, error } = await db.storage.from(BUCKET).createSignedUploadUrl(ruta, { upsert: true });
      if (error || !data) return json({ error: error?.message || "No se pudo firmar" }, 500);
      return json({ ok: true, ruta, url: data.signedUrl });
    }
    if (req.method === "POST" && accion === "borrar") {
      // borra una toma de gesto o de habla a camara
      const form = await req.formData();
      const ruta = String(form.get("ruta") || "");
      const carpeta = ruta.split("/")[0];
      if (!["gestos", "habla"].includes(carpeta) || ruta.includes("..")) return json({ error: "Ruta no valida" }, 400);
      if (!(await listar(carpeta)).includes(ruta)) return json({ error: "No existe" }, 404);
      const { error } = await db.storage.from(BUCKET).remove([ruta]);
      if (error) return json({ error: error.message }, 500);
      return json({ ok: true });
    }
    if (req.method === "POST" && accion === "subir") {
      const form = await req.formData();
      const tipo = String(form.get("tipo"));
      if (tipo === "marca") {
        const texto = String(form.get("datos"));
        JSON.parse(texto);
        await db.storage.from(BUCKET).upload("marca.json", new Blob([texto], { type: "application/json" }), { upsert: true });
        return json({ ok: true });
      }
      const archivo = form.get("archivo") as File;
      if (!archivo || archivo.size === 0) return json({ error: "Falta el archivo" }, 400);
      let ruta = "";
      if (tipo === "voz") {
        const ext = limpiaExt(form.get("ext"), "webm");
        const viejos = await listar("voz");
        if (viejos.length) await db.storage.from(BUCKET).remove(viejos);
        ruta = `voz/mi_voz.${ext}`;
      } else if (tipo === "cerrada" || tipo === "abierta") {
        ruta = `assets/avatar_${tipo}.png`;
      } else return json({ error: "Tipo no valido" }, 400);
      const { error } = await db.storage.from(BUCKET).upload(ruta, archivo, { upsert: true, contentType: archivo.type || "application/octet-stream" });
      if (error) return json({ error: error.message }, 500);
      return json({ ok: true, ruta });
    }
    return json({ error: "Accion no valida" }, 400);
  } catch (e) {
    return json({ error: String(e) }, 500);
  }
});
